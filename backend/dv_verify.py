"""Post-generate Verilator verify for ChipSutra TB outputs.

Runs lint-only by default (fast). Skips cleanly when Verilator is not installed.
See docs/ADVANCED_DV_ARCHITECTURE.md — Verifier loop v0.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from core.errors import public_error
from core.toolchain import find_tool, sandbox_tool, wsl_argv


def verilator_bin() -> Optional[str]:
    """Resolve Verilator: PATH first, then a platform-appropriate local shim.

    The `.bat` shim is Windows-only (it shells into WSL). It is committed to the
    repo, so on Linux it exists and `os.access` may even report it executable
    through a mount, but execve fails regardless:

        /usr/bin/sh: 1: exec: .../backend/tools/verilator.bat: Permission denied

    That only showed up on a CI job that does not install Verilator, where the
    PATH lookup returns None and the fallback silently picked the Windows shim.
    Every earlier error message ("exec: /usr/bin/verilator: not found") was a
    downstream symptom of this one. Resolution lives in `core.toolchain`.
    """
    return find_tool("verilator")


from core.names import safe_source_name as _safe_name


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


_PASS_RE = re.compile(r"\bPASS(?:ED)?\b")
_FAIL_RE = re.compile(r"\bFAIL\b|%Error|\$fatal|mismatch", re.I)
_FAILED_RE = re.compile(r"\bFAILED\b")


def sim_log_verdict(sim_log: str) -> bool:
    """True when the simulation log prints PASS/PASSED and nothing that reads as a failure."""
    log = sim_log or ""
    if _FAIL_RE.search(log) or _FAILED_RE.search(log):
        return False
    return bool(_PASS_RE.search(log))


TOOLCHAIN_REASON = "toolchain_unavailable"

# Output of the launcher, not of Verilator or the bench: the WSL shim failing
# ("Catastrophic failure / Error code: Wsl/Service/E_UNEXPECTED"), a shell that
# cannot exec the tool, or Windows not finding it. Seen live: WSL died mid-run,
# the text was read as a parse error, and two LLM repair rounds rewrote a bench
# that passes unchanged once WSL is back.
_TOOLCHAIN_SIGNATURES = (
    "error code: wsl/",
    "catastrophic failure",
    "windows subsystem for linux",
    "there is no distribution with the supplied name",
    "is not recognized as an internal or external command",
    "exec format error",
)
_TOOL_NAMES = ("verilator", "obj_dir/v")


def _is_exec_failure(line: str) -> bool:
    low = line.lower()
    if not any(t in low for t in _TOOL_NAMES):
        return False
    return ("exec:" in low and ("not found" in low or "permission denied" in low)) or (
        "command not found" in low
    )


def toolchain_failure(log: str) -> Optional[str]:
    """The launcher error line when `log` is a toolchain outage rather than a verdict.

    Returns None whenever Verilator itself spoke (%Error/%Warning) or the bench
    printed a verdict, so a real compile error or FAIL is never reclassified.
    """
    text = log or ""
    if "%Error" in text or "%Warning" in text or _PASS_RE.search(text) or _FAIL_RE.search(text):
        return None
    for line in text.splitlines():
        low = line.strip().lower()
        if low and (any(s in low for s in _TOOLCHAIN_SIGNATURES) or _is_exec_failure(low)):
            return line.strip()[:200]
    return None


def is_toolchain_failure(result: Dict) -> bool:
    """True when a verify result is an infrastructure outage, not a bench/DUT verdict."""
    return (result or {}).get("reason") == TOOLCHAIN_REASON


def verify_skip_message(result: Dict) -> str:
    """One progress line explaining why a verify result was skipped."""
    if is_toolchain_failure(result):
        detail = (result or {}).get("toolchain_error") or "launcher error"
        return f"Verilator toolchain unavailable ({detail}) — not verified; fix the toolchain and rerun"
    return "Verilator not installed — skipped"


def _sim_exec_cmd(vbin: str, top: str) -> List[str]:
    """Command to execute the built sim binary from the temp cwd.

    When verilator is the WSL shim (verilator.bat), the binary is a Linux ELF
    and must run inside WSL too; WSL maps the Windows cwd automatically.
    """
    rel = f"obj_dir/V{top}"
    # +verilator+rand+reset+2 pairs with --x-initial unique (random power-up).
    plusargs = ["+verilator+rand+reset+2"]
    if vbin.lower().endswith((".bat", ".cmd")):
        return wsl_argv(f"./{rel}") + plusargs
    return [os.path.join(".", rel)] + plusargs


def verify_sv_sources(
    sources: List[Tuple[str, str]],
    *,
    top_module: Optional[str] = None,
    mode: str = "lint",
    timeout_s: float = 45.0,
    sandbox: Optional[str] = None,
    coverage: bool = False,
    zero_init: bool = False,
    lint_args: Sequence[str] = (),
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
    zero_init: start every register at 0 instead of randomized power-up
          state. Only for comparing two copies of a design that has no reset,
          where independent random init would diverge for reasons unrelated
          to the logic under comparison.
    lint_args: extra Verilator flags for mode "lint" only (for example
          ``("-Wall",)`` for generated RTL). Warnings never fail the run
          (``-Wno-fatal``); callers read them from the log.

    Verilator 5.032 coverage instrumentation stops class-method writes from
    re-evaluating combinational DUT logic, so a correct bench FAILs only when
    instrumented. A failing coverage run is therefore re-run uninstrumented;
    if that passes, its verdict stands, coverage is reported as not collected
    and ``coverage_perturbed`` is set, never a fabricated number.
    """
    res = _verify_sv_sources_once(
        sources, top_module=top_module, mode=mode, timeout_s=timeout_s,
        sandbox=sandbox, coverage=coverage, zero_init=zero_init, lint_args=lint_args,
    )
    if coverage and mode == "run" and res.get("sim_pass") is False:
        plain = _verify_sv_sources_once(
            sources, top_module=top_module, mode=mode, timeout_s=timeout_s,
            sandbox=sandbox, coverage=False, zero_init=zero_init,
        )
        if plain.get("ok"):
            plain["coverage"] = None
            plain["coverage_perturbed"] = True
            plain["coverage_note"] = (
                "Simulation passes uninstrumented but fails under Verilator coverage "
                "instrumentation; verdict taken from the uninstrumented run, coverage not collected."
            )
            return plain
    return res


def _verify_sv_sources_once(
    sources: List[Tuple[str, str]],
    *,
    top_module: Optional[str],
    mode: str,
    timeout_s: float,
    sandbox: Optional[str],
    coverage: bool,
    zero_init: bool,
    lint_args: Sequence[str] = (),
) -> Dict:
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
        tmp_root = os.path.realpath(tmp)
        paths: List[str] = []
        for fname, body in sources:
            if not (body or "").strip():
                continue
            local = os.path.basename(_safe_name(fname, f"src_{len(paths)}.sv"))
            dest = os.path.realpath(os.path.join(tmp_root, local))
            if not dest.startswith(tmp_root + os.sep):
                raise ValueError(f"Unsafe source path rejected: {local!r}")
            with open(dest, "w", encoding="utf-8") as fh:
                fh.write(body)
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
        tool = sandbox_tool("verilator") if sandboxed else vbin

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
            ]
            # Short RTL sims & mutation runs are compile-bound (g++ -O3 dominates
            # on 2-vCPU hosts); -O0 gives identical behavior with much faster builds.
            if os.environ.get("CHIPSUTRA_VERILATOR_FAST_BUILD", "1").lower() not in ("0", "false", "no"):
                cmd += ["-CFLAGS", "-O0"]
            cmd += basenames
            # Coverage must be enabled at build time; the data is written when
            # the sim exits. Only meaningful for a run.
            if coverage and mode == "run":
                cmd += ["--coverage-line", "--coverage-toggle"]
        else:
            # --timing: TBs use #delays / @(posedge) — required for lint since Verilator 5.
            cmd = [tool, "--lint-only", "--timing", *lint_args, "-Wno-fatal", "--top-module", top] + basenames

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

            def _toolchain_out(text: str, line: str) -> Dict:
                out_tc = {
                    "ok": None,
                    "skipped": True,
                    "engine": "verilator",
                    "mode": mode,
                    "reason": TOOLCHAIN_REASON,
                    "toolchain_error": line,
                    "log": text[-2000:],
                    "errors": [],
                    "top_module": top,
                    "returncode": proc_rc,
                    "command": cmd,
                    "sandbox": sbx_mode,
                }
                if mode == "run":
                    out_tc["sim_pass"] = None
                return out_tc

            tc_line = None if ok else toolchain_failure(log)
            if tc_line:
                return _toolchain_out(log, tc_line)

            sim_pass: Optional[bool] = None
            sim_log = ""
            if mode == "run" and ok:
                # +verilator+rand+reset+2 pairs with --x-initial unique.
                plusargs = ["+verilator+rand+reset+0" if zero_init else "+verilator+rand+reset+2"]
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
                    sim_pass = bool(sproc_res.get("ok")) and sim_log_verdict(sim_log)
                    tc_line = None if sim_pass else toolchain_failure(sim_log)
                    if tc_line:
                        return _toolchain_out(sim_log, tc_line)
                except Exception as exc:
                    sim_pass = False
                    sim_log = public_error(exc, "Simulation")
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
            note = public_error(e, "Verilator")
            return {
                "ok": False,
                "skipped": False,
                "engine": "verilator",
                "mode": mode,
                "reason": "exec_error",
                "log": note,
                "errors": [note],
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
        if result.get("sim_pass") is False:
            sim_log = (result.get("sim_log") or "").strip()
            if sim_log:
                tail = "\n".join(line for line in sim_log.splitlines() if line.strip())[-1200:]
                tail_lines = tail.splitlines()[-12:]
                if tail_lines:
                    out["sim_log_tail"] = "\n".join(tail_lines)
    if result.get("coverage_perturbed"):
        out["coverage_perturbed"] = True
        out["coverage_note"] = result.get("coverage_note")
    return out
