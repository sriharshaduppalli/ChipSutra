"""Post-generate Verilator verify for ChipSutra TB outputs.

Runs lint-only by default (fast). Skips cleanly when Verilator is not installed.
See docs/ADVANCED_DV_ARCHITECTURE.md — Verifier loop v0.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple


def verilator_bin() -> Optional[str]:
    """Resolve Verilator: PATH first, then a platform-appropriate local shim.

    The `.bat` shim is Windows-only (it shells into WSL). It is committed to the
    repo, so on Linux it exists and `os.access` may even report it executable
    through a mount, but execve fails regardless:

        /usr/bin/sh: 1: exec: .../backend/tools/verilator.bat: Permission denied

    That only showed up on a CI job that does not install Verilator, where the
    PATH lookup returns None and the fallback silently picked the Windows shim.
    Every earlier error message ("exec: /usr/bin/verilator: not found") was a
    downstream symptom of this one.
    """
    found = shutil.which("verilator")
    if found:
        return found

    tools = Path(__file__).resolve().parent / "tools"
    # Only consider shell-specific shims on the platform they target.
    candidates = (
        ("verilator.bat", "verilator.BAT", "verilator.cmd")
        if os.name == "nt"
        else ("verilator",)
    )
    for name in candidates:
        cand = tools / name
        if cand.is_file() and os.access(str(cand), os.X_OK):
            return str(cand)

    env = (os.environ.get("VERILATOR_ROOT") or "").strip()
    if env:
        for name in ("bin/verilator", "verilator"):
            cand = Path(env) / name
            if cand.is_file():
                return str(cand)
    return None


def _safe_name(name: str, fallback: str) -> str:
    n = re.sub(r"[^A-Za-z0-9_.\-]", "_", name or fallback)
    if not n.endswith((".v", ".sv")):
        n += ".sv"
    return n


def _tb_module_name(sv: str) -> Optional[str]:
    m = re.search(r"\bmodule\s+([A-Za-z_]\w*)", sv or "")
    return m.group(1) if m else None


def verilator_build_jobs() -> int:
    """Parallelism for `verilator --binary` (its -j flag).

    Serial builds spend most of their time in the C++ compile step. Measured on
    a 14-core laptop: 8.8s serial vs 4.6s at -j 4 (1.91x), and 7.8s -> 4.7s
    through the real dv_verify path. Capped by default so a multi-tenant box
    does not thrash every core for one user's build.

    CHIPSUTRA_VERILATOR_JOBS: explicit job count; 1 forces serial (debugging).

    ccache: tried and rejected. Through the WSL shim it measured 1.03x (noise)
    because Verilator regenerates obj_dir per invocation. A stable build dir
    avoids the rebuild outright, which is the real saving.
    """
    raw = (os.environ.get("CHIPSUTRA_VERILATOR_JOBS") or "").strip()
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            pass
    return max(1, min(4, os.cpu_count() or 2))


def _sim_exec_cmd(vbin: str, top: str) -> List[str]:
    """Command to execute the built sim binary from the temp cwd.

    When verilator is the WSL shim (verilator.bat), the binary is a Linux ELF
    and must run inside WSL too; WSL maps the Windows cwd automatically.
    """
    rel = f"obj_dir/V{top}"
    # +verilator+rand+reset+2 pairs with --x-initial unique (random power-up).
    plusargs = ["+verilator+rand+reset+2"]
    if vbin.lower().endswith((".bat", ".cmd")):
        return ["wsl", "-d", "Ubuntu", "-e", f"./{rel}"] + plusargs
    return [os.path.join(".", rel)] + plusargs


def verify_sv_sources(
    sources: List[Tuple[str, str]],
    *,
    top_module: Optional[str] = None,
    mode: str = "lint",
    timeout_s: float = 45.0,
    sandbox: Optional[str] = None,
    coverage: bool = False,
) -> Dict:
    """
    Verify SystemVerilog sources with Verilator.

    sources: list of (filename, content)
    mode: "lint" (default), "compile" (--binary build only),
          or "run" (build + execute; ok requires the sim to print PASS,
          never print FAIL, and exit cleanly)
    sandbox: None = auto (see dv_sandbox.sandbox_mode), "none" to disable,
          or an explicit mode. Untrusted RTL must never run unprotected, so
          CHIPSUTRA_REQUIRE_SANDBOX raises SandboxUnavailable instead of
          silently degrading.
    coverage: collect line+toggle coverage when mode is "run". Adds a
          "coverage" entry to the result. None means "not collected", which is
          not the same claim as 0%.
    """
    if not sources:
        return {
            "ok": False,
            "skipped": False,
            "engine": "verilator",
            "mode": mode,
            "reason": "no_sources",
            "log": "",
            "errors": ["no_sources"],
            "top_module": top_module,
        }

    vbin = verilator_bin()
    if not vbin:
        return {
            "ok": None,
            "skipped": True,
            "engine": "none",
            "mode": mode,
            "reason": "verilator_not_on_path",
            "log": "",
            "errors": [],
            "top_module": top_module,
        }

    # ignore_cleanup_errors: WSL/Verilator can briefly lock obj_dir on Windows
    with tempfile.TemporaryDirectory(
        prefix="chipsutra_dv_verify_", ignore_cleanup_errors=True
    ) as tmp:
        paths: List[str] = []
        for fname, body in sources:
            if not (body or "").strip():
                continue
            local = _safe_name(fname, f"src_{len(paths)}.sv")
            p = os.path.join(tmp, local)
            Path(p).write_text(body, encoding="utf-8")
            paths.append(local)

        if not paths:
            return {
                "ok": False,
                "skipped": False,
                "engine": "verilator",
                "mode": mode,
                "reason": "empty_sources",
                "log": "",
                "errors": ["empty_sources"],
                "top_module": top_module,
            }

        top = top_module or _tb_module_name(sources[-1][1]) or "tb"
        basenames = [os.path.basename(p) for p in paths]

        # Untrusted RTL: never execute it unprotected when a sandbox works.
        from dv_sandbox import require_sandbox, run_sandboxed, sandbox_selftest

        sbx_mode = require_sandbox() if sandbox is None else sandbox
        sandboxed = sbx_mode in ("native", "bwrap")
        sbx_reason = ""
        if sandboxed and sandbox is None:
            # Presence of bwrap does not mean it works: containerised CI runners
            # often disable unprivileged user namespaces, and the failure then
            # surfaces as a misleading `exec: <tool>: not found`. Probe once and
            # degrade explicitly rather than reporting a tool error that isn't.
            probe = sandbox_selftest(sbx_mode)
            if not probe.get("ok"):
                sbx_reason = str(probe.get("reason") or "sandbox probe failed")
                sbx_mode = "none"
                sandboxed = False
        # Inside a Linux namespace use an absolute tool path. The bare name
        # failed on a GitHub runner with `sh: exec: verilator: not found` even
        # though it is on PATH outside, because the login shell the sandbox
        # spawns does not reproduce this process's PATH. The Windows .bat shim
        # also cannot run inside a namespace, so resolve past it.
        if sandboxed:
            tool = (
                shutil.which("verilator")
                or ("/usr/bin/verilator" if os.name != "nt" else "verilator")
            )
        else:
            tool = vbin

        if mode in ("compile", "run"):
            # --assert is REQUIRED: without it Verilator drops assert statements
            # entirely, so the standard `assert(txn.randomize())` idiom never
            # randomizes and the TB silently tests nothing.
            # --x-initial unique: randomize register power-up state so missing
            # resets are observable (2-state sim otherwise hides them as 0).
            # -j N: parallel C++ build (1.9x measured); see verilator_build_jobs().
            cmd = [
                tool, "--binary", "--timing", "--assert", "--x-initial", "unique",
                "-Wno-fatal", "-j", str(verilator_build_jobs()), "--top-module", top,
            ] + basenames
            # Coverage must be enabled at build time; the data is written when
            # the sim exits. Only meaningful for a run.
            if coverage and mode == "run":
                cmd += ["--coverage-line", "--coverage-toggle"]
        else:
            # --timing: TBs use #delays / @(posedge) — required for lint since Verilator 5.
            cmd = [tool, "--lint-only", "--timing", "-Wno-fatal", "--top-module", top] + basenames

        try:
            build_timeout = timeout_s if mode == "lint" else max(timeout_s, 180.0)
            run_sbx = run_sandboxed(tmp, cmd, timeout_s=build_timeout, mode=sbx_mode)
            log = ((run_sbx.get("stdout") or "") + "\n" + (run_sbx.get("stderr") or "")).strip()
            errors = [
                ln.strip()
                for ln in log.splitlines()
                if "%Error" in ln or "error:" in ln.lower()
            ][:20]
            ok = bool(run_sbx.get("ok"))
            proc_rc = run_sbx.get("returncode")

            sim_pass: Optional[bool] = None
            sim_log = ""
            if mode == "run" and ok:
                # +verilator+rand+reset+2 pairs with --x-initial unique.
                plusargs = ["+verilator+rand+reset+2"]
                if sandboxed:
                    exe_cmd = [f"./obj_dir/V{top}"] + plusargs
                else:
                    exe_cmd = _sim_exec_cmd(vbin, top) + plusargs
                try:
                    sproc_res = run_sandboxed(
                        tmp, exe_cmd, timeout_s=60.0, mode=sbx_mode
                    )
                    sim_log = (
                        (sproc_res.get("stdout") or "") + "\n" + (sproc_res.get("stderr") or "")
                    ).strip()
                    printed_pass = bool(re.search(r"\bPASS\b", sim_log))
                    printed_fail = bool(
                        re.search(r"\bFAIL\b|%Error|\$fatal|mismatch", sim_log, re.I)
                    )
                    sim_pass = bool(sproc_res.get("ok")) and printed_pass and not printed_fail
                except Exception as exc:
                    sim_pass = False
                    sim_log = f"simulation error: {exc}"[:400]
                ok = bool(sim_pass)

            # Coverage data is written during the run and lives inside the temp
            # dir, so it must be collected before that dir is cleaned up.
            cov_summary = None
            if coverage and mode == "run":
                try:
                    from coverage_parse import collect_coverage

                    cov_summary = collect_coverage(tmp, sandbox=sbx_mode)
                except Exception as exc:
                    logger = __import__("logging").getLogger("chipsutra.dv_verify")
                    logger.debug("coverage collection failed: %s", exc)
                    cov_summary = None

            out = {
                "ok": ok,
                "skipped": False,
                "engine": "verilator",
                "mode": mode,
                "reason": "pass" if ok else (
                    "sim_failed" if (mode == "run" and sim_pass is False) else "verilator_failed"
                ),
                "log": log[-6000:],
                "errors": errors,
                "top_module": top,
                "returncode": proc_rc,
                "command": cmd,
                "sandbox": sbx_mode,
            }
            if sbx_reason:
                out["sandbox_degraded"] = sbx_reason
            if mode == "run":
                out["sim_pass"] = sim_pass
                out["sim_log"] = sim_log[-4000:]
            if coverage:
                # None = not collected; a dict (even 0%) = measured.
                out["coverage"] = cov_summary
            return out
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "skipped": False,
                "engine": "verilator",
                "mode": mode,
                "reason": "timeout",
                "log": f"verilator timed out after {timeout_s}s",
                "errors": ["timeout"],
                "top_module": top,
            }
        except Exception as e:
            return {
                "ok": False,
                "skipped": False,
                "engine": "verilator",
                "mode": mode,
                "reason": "exec_error",
                "log": str(e)[:500],
                "errors": [str(e)[:200]],
                "top_module": top,
            }


def verify_testbench(
    rtl_texts: List[Tuple[str, str]],
    tb_sv: str,
    *,
    tb_name: str = "dut_tb.sv",
    mode: str = "lint",
    timeout_s: float = 45.0,
    coverage: bool = False,
    sandbox: Optional[str] = None,
) -> Dict:
    """Verify TB + DUT RTL together."""
    sources = list(rtl_texts or [])
    sources.append((tb_name, tb_sv or ""))
    top = _tb_module_name(tb_sv)
    return verify_sv_sources(
        sources,
        top_module=top,
        mode=mode,
        timeout_s=timeout_s,
        coverage=coverage,
        sandbox=sandbox,
    )


def verify_status_for_learning(result: Dict) -> Dict:
    """Compact dict for generation.learning."""
    out = {
        "verify_ok": result.get("ok"),
        "verify_skipped": bool(result.get("skipped")),
        "verify_engine": result.get("engine"),
        "verify_reason": result.get("reason"),
        "verify_errors": (result.get("errors") or [])[:8],
        "verify_mode": result.get("mode"),
    }
    if "sim_pass" in result:
        out["sim_pass"] = result.get("sim_pass")
    return out
