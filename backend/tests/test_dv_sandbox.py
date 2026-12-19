"""Sandbox contract for untrusted RTL.

A sandbox that "works" but leaks is worse than none — it creates false
confidence. These tests pin both behaviour and the security properties, and they
skip (rather than pass) when bubblewrap is unavailable, so a green run never
implies isolation was exercised.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

import dv_sandbox
from dv_sandbox import (
    SandboxUnavailable,
    limits,
    require_sandbox,
    run_sandboxed,
    sandbox_mode,
    wrap_command,
)


def _bwrap_available() -> bool:
    if shutil.which("bwrap"):
        return True
    if not shutil.which("wsl"):
        return False
    try:
        p = subprocess.run(
            ["wsl", "-d", "Ubuntu", "-e", "sh", "-lc", "command -v bwrap"],
            capture_output=True, text=True, timeout=15,
        )
        return p.returncode == 0 and bool((p.stdout or "").strip())
    except Exception:
        return False


needs_sandbox = pytest.mark.skipif(
    not _bwrap_available(), reason="bubblewrap not available on this host"
)


# ---------------- config surface ----------------
def test_mode_off_is_reported_as_none(monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_SANDBOX", "off")
    assert sandbox_mode() == "none"


def test_limits_have_sane_defaults(monkeypatch):
    for k in ("CHIPSUTRA_SANDBOX_MEM_MB", "CHIPSUTRA_SANDBOX_CPU_S", "CHIPSUTRA_SANDBOX_FILE_MB"):
        monkeypatch.delenv(k, raising=False)
    lm = limits()
    assert lm["mem_mb"] > 0 and lm["cpu_s"] > 0 and lm["file_mb"] > 0


def test_junk_limit_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_SANDBOX_MEM_MB", "not-a-number")
    assert limits()["mem_mb"] > 0


def test_require_sandbox_raises_when_required_and_absent(monkeypatch):
    """Silent degradation is the failure mode we must never have."""
    monkeypatch.setenv("CHIPSUTRA_SANDBOX", "off")
    monkeypatch.setenv("CHIPSUTRA_REQUIRE_SANDBOX", "1")
    with pytest.raises(SandboxUnavailable):
        require_sandbox()


def test_require_sandbox_raises_when_sandbox_does_not_work(monkeypatch):
    """"Required" must mean working, not merely installed.

    A bwrap binary that cannot set up a namespace is worse than none: it fails
    later with an error naming the tool rather than the sandbox.
    """
    import dv_sandbox

    monkeypatch.setenv("CHIPSUTRA_SANDBOX", "native")
    monkeypatch.setenv("CHIPSUTRA_REQUIRE_SANDBOX", "1")
    monkeypatch.setattr(
        dv_sandbox, "sandbox_selftest",
        lambda mode=None: {"ok": False, "mode": "native", "reason": "probe failed: EPERM"},
    )
    with pytest.raises(SandboxUnavailable) as exc:
        dv_sandbox.require_sandbox()
    assert "does not work" in str(exc.value) or "EPERM" in str(exc.value)


def test_selftest_is_cached_between_calls(monkeypatch):
    """The probe runs once; a build loop must not pay for it per call."""
    import dv_sandbox

    dv_sandbox.reset_selftest()
    calls = {"n": 0}
    real = dv_sandbox.subprocess.run

    def counting(*a, **k):
        calls["n"] += 1
        return real(*a, **k)

    monkeypatch.setattr(dv_sandbox.subprocess, "run", counting)
    first = dv_sandbox.sandbox_selftest("native")
    second = dv_sandbox.sandbox_selftest("native")
    assert first == second
    assert calls["n"] <= 1, "probe ran more than once"
    dv_sandbox.reset_selftest()


def test_require_sandbox_allows_opt_out(monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_SANDBOX", "off")
    monkeypatch.delenv("CHIPSUTRA_REQUIRE_SANDBOX", raising=False)
    assert require_sandbox() == "none"


# ---------------- command wrapping ----------------
def test_tmpfs_is_mounted_before_the_workdir(monkeypatch):
    """Mount order is load-bearing, not cosmetic.

    bwrap applies mounts in order and a later mount shadows an earlier one.
    `tempfile.TemporaryDirectory()` lives under /tmp on Linux, so mounting
    `--tmpfs /tmp` after binding the work dir hid it and every sandboxed build
    failed with:

        bwrap: Can't chdir to /tmp/...: No such file or directory

    Windows dev never caught it because its temp dir is /mnt/c/... .
    """
    monkeypatch.delenv("CHIPSUTRA_SANDBOX", raising=False)
    w = wrap_command("/tmp/work", ["true"], mode="native")
    argv = [str(c) for c in w["argv"]]  # type: ignore[arg-type]
    tmpfs_at = argv.index("--tmpfs")
    bind_at = argv.index("--bind")
    assert tmpfs_at < bind_at, (
        "--tmpfs /tmp must come before --bind <workdir>, otherwise it shadows "
        f"the work dir: {' '.join(argv)}"
    )


def test_workdir_is_bound_and_chdir_target(monkeypatch):
    monkeypatch.delenv("CHIPSUTRA_SANDBOX", raising=False)
    w = wrap_command("/tmp/work", ["true"], mode="native")
    argv = [str(c) for c in w["argv"]]  # type: ignore[arg-type]
    assert "--chdir" in argv
    assert argv[argv.index("--chdir") + 1] == "/tmp/work"
    # The same path is bound, so the chdir target exists inside the namespace.
    assert "/tmp/work" in argv[argv.index("--bind") : argv.index("--bind") + 3]


def test_unprivileged_uid_is_applied(monkeypatch):
    monkeypatch.delenv("CHIPSUTRA_SANDBOX", raising=False)
    w = wrap_command("/tmp/work", ["true"], mode="native")
    argv = [str(c) for c in w["argv"]]  # type: ignore[arg-type]
    assert argv[argv.index("--uid") + 1] == "65534"


def test_wrap_without_sandbox_still_applies_rlimits(monkeypatch):
    """No isolation must not mean no resource limits — where a POSIX shell exists."""
    monkeypatch.setenv("CHIPSUTRA_SANDBOX", "off")
    w = wrap_command("/tmp/x", ["echo", "hi"], mode="none")
    assert w["mode"] == "none"
    joined = " ".join(str(c) for c in w["argv"])
    if os.name == "nt" and not shutil.which("sh"):
        # Native Windows has no `ulimit`; wrapping with `sh` would break every
        # verification, so the command is passed through unchanged.
        assert joined.startswith("echo hi")
    else:
        assert "ulimit -v" in joined and "ulimit -t" in joined


def test_wrap_never_returns_an_unlimited_command(monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_SANDBOX", "off")
    w = wrap_command("/tmp/x", ["verilator", "--version"], mode="none")
    assert w["limits"]["mem_mb"] > 0


@needs_sandbox
def test_wrap_uses_sandbox_when_available(monkeypatch):
    monkeypatch.delenv("CHIPSUTRA_SANDBOX", raising=False)
    w = wrap_command("/tmp/x", ["echo", "hi"])
    assert w["mode"] in ("native", "bwrap")


# ---------------- security properties ----------------
@needs_sandbox
def test_network_is_unreachable(monkeypatch):
    monkeypatch.delenv("CHIPSUTRA_SANDBOX", raising=False)
    with tempfile.TemporaryDirectory() as tmp:
        r = run_sandboxed(
            tmp,
            ["python3", "-c",
             "import socket; socket.setdefaulttimeout(3); "
             "socket.create_connection(('1.1.1.1', 443)); print('OPENED')"],
            timeout_s=30,
        )
    # STDOUT only: a traceback echoes source lines containing the marker.
    assert "OPENED" not in (r["stdout"] or ""), "sandbox has network access"


@needs_sandbox
def test_file_outside_workdir_is_not_readable(monkeypatch):
    monkeypatch.delenv("CHIPSUTRA_SANDBOX", raising=False)
    with tempfile.TemporaryDirectory() as tmp:
        secret = Path(tmp, "secret.txt")
        secret.write_text("TOPSECRET", encoding="utf-8")
        work = Path(tmp, "work")
        work.mkdir()
        r = run_sandboxed(str(work), ["sh", "-c", f"cat {secret} 2>/dev/null || echo DENIED"], timeout_s=30)
    out = (r["stdout"] or "") + (r["stderr"] or "")
    assert "TOPSECRET" not in out, "sandbox leaked a file outside the work dir"
    assert "DENIED" in out


@needs_sandbox
def test_system_call_cannot_touch_host(monkeypatch):
    """$system in compiled RTL must not create a file on the host."""
    monkeypatch.delenv("CHIPSUTRA_SANDBOX", raising=False)
    with tempfile.TemporaryDirectory() as tmp:
        marker = Path(tmp, "pwned.txt")
        Path(tmp, "evil.sv").write_text(
            "module evil;\n  initial begin\n"
            f'    $system("touch {marker}");\n'
            '    $display("PASS");\n    $finish;\n  end\nendmodule\n',
            encoding="utf-8",
        )
        build = run_sandboxed(
            tmp,
            ["verilator", "--binary", "--timing", "-Wno-fatal", "--top-module", "evil", "evil.sv"],
            timeout_s=240,
        )
        if build["ok"] and Path(tmp, "obj_dir", "Vevil").exists():
            run_sandboxed(tmp, ["./obj_dir/Vevil"], timeout_s=30)
        assert not marker.exists(), "$system reached the host filesystem"


# ---------------- failure handling ----------------
def test_missing_tool_reports_failure_not_exception(monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_SANDBOX", "off")
    with tempfile.TemporaryDirectory() as tmp:
        r = run_sandboxed(tmp, ["definitely-not-a-real-binary-xyz"], timeout_s=10, mode="none")
    assert r["ok"] is False
    assert r["returncode"] != 0


def test_timeout_is_reported(monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_SANDBOX", "off")
    with tempfile.TemporaryDirectory() as tmp:
        # python is present on every platform; `sleep` is not (Windows).
        r = run_sandboxed(
            tmp, [sys.executable, "-c", "import time; time.sleep(10)"],
            timeout_s=1, mode="none",
        )
    assert r["ok"] is False
    assert r["timed_out"] is True


# ---------------- integration with dv_verify ----------------
@needs_sandbox
def test_verify_testbench_runs_sandboxed(monkeypatch):
    """The real path: a bench must compile and simulate inside the sandbox."""
    monkeypatch.delenv("CHIPSUTRA_SANDBOX", raising=False)
    from dv_verify import verilator_bin, verify_testbench

    if not verilator_bin():
        pytest.skip("verilator not installed")

    root = Path(__file__).resolve().parents[1]
    rtl = (root / "scripts/eval_suite/duts/counter_en.sv").read_text(encoding="utf-8")
    tb = (root / "scripts/eval_suite/chipsutra_out/counter_en_skeleton_tb.sv").read_text(encoding="utf-8")
    r = verify_testbench([("counter_en.sv", rtl)], tb, tb_name="counter_en_tb.sv", mode="run")
    assert r.get("sim_pass") is True
    assert r.get("sandbox") in ("native", "bwrap")
