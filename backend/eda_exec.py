"""One place that launches EDA tools for the API routes.

The route handlers (Verilator sim, SymbiYosys, Yosys, EQY, cocotb, STA, CDC) used to call
`asyncio.create_subprocess_exec` directly, so only the DV verifier was sandboxed. A
testbench or RTL file is user-supplied code (`$system`, `$fopen`, `$readmem`, a cocotb
Python test), so every route that executes it needs the same isolation.

Behaviour, deliberately conservative so a working lab install does not change:

  * Linux with bubblewrap ("native")      -> always sandboxed.
  * CHIPSUTRA_REQUIRE_SANDBOX=1           -> sandboxed, or the run is refused. Never silent.
  * Windows dev (bwrap inside WSL)        -> unchanged unless required (path arguments are
                                             not translated for WSL, so wrapping by default
                                             would break local runs).
  * No sandbox available, not required    -> runs as before, and `last_mode()` reports it.
"""
from __future__ import annotations

import asyncio
import contextvars
import functools
import os
from typing import Any, List, Optional

import dv_sandbox

_LAST_MODE: contextvars.ContextVar = contextvars.ContextVar("eda_last_mode", default="none")


@functools.lru_cache(maxsize=8)
def _detect(env_value: str) -> str:
    # Keyed on the env value so a changed CHIPSUTRA_SANDBOX is honoured, but the
    # `wsl` probe (slow on Windows) runs once per setting instead of once per run.
    return dv_sandbox.sandbox_mode()


def resolve_mode() -> str:
    """Sandbox mode to use for this launch; raises SandboxUnavailable when required."""
    if dv_sandbox.sandbox_required():
        return dv_sandbox.require_sandbox()
    return _detect(os.environ.get("CHIPSUTRA_SANDBOX") or "auto")


def should_wrap(mode: str) -> bool:
    if mode == "native":
        return True
    return mode == "bwrap" and dv_sandbox.sandbox_required()


def last_mode() -> str:
    """Isolation actually used by the most recent launch in this context."""
    return _LAST_MODE.get()


def build_argv(cwd: str, cmd: List[str], mode: str) -> dict:
    """argv + working directory for `cmd`, wrapped when the mode calls for it."""
    argv = [str(c) for c in cmd]
    if not should_wrap(mode):
        return {"argv": argv, "cwd": cwd, "mode": "none"}
    wrapped = dv_sandbox.wrap_command(cwd, argv, writable=True, mode=mode)
    if mode == "native":
        try:  # the sandbox runs as `nobody` and must create obj_dir/ in the work dir
            os.chmod(cwd, 0o777)
        except OSError:
            pass
    return {
        "argv": list(wrapped["argv"]),  # type: ignore[arg-type]
        "cwd": None if mode == "bwrap" else cwd,
        "mode": mode,
    }


async def sandboxed_exec(
    *cmd: Any,
    cwd: str,
    stdout: Optional[int] = None,
    stderr: Optional[int] = None,
    env: Optional[dict] = None,
):
    """Drop-in for `asyncio.create_subprocess_exec(*cmd, cwd=..., stdout=..., stderr=...)`."""
    mode = resolve_mode()
    plan = build_argv(cwd, list(cmd), mode)
    _LAST_MODE.set(plan["mode"])
    kwargs: dict = {"cwd": plan["cwd"], "stdout": stdout, "stderr": stderr}
    if env is not None:
        kwargs["env"] = env
    return await asyncio.create_subprocess_exec(*plan["argv"], **kwargs)
