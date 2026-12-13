"""Sandboxed execution for untrusted RTL.

Why this exists
---------------
`dv_verify` compiles uploaded RTL with `verilator --binary` and then executes the
produced ELF. Verilator honours `$system`, `$fopen`, and `$readmem`, and a
testbench is user-supplied code. Running that directly on the API host means one
upload can read files, spawn processes, or exhaust memory for every tenant.

This module puts both the build and the run inside a bubblewrap sandbox:

  - filesystem: system dirs read-only; only the work dir is writable
  - network:    fully unshared (`--unshare-net`)
  - processes:  private PID namespace, dies with the parent
  - resources:  address-space, CPU-time, and file-size rlimits
  - user:       dropped to `nobody` so a crash cannot write outside the work dir

Degradation is explicit, never silent. If no sandbox is available we return
`mode="none"` and the caller decides whether to proceed; `require_sandbox()`
raises for deployments that must not run unprotected.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from typing import Dict, List, Optional

# Defaults chosen to keep a normal build working while stopping runaway processes.
# A Verilator build of a block-level DUT peaks well under 2 GB.
DEFAULT_MEM_MB = 2048
DEFAULT_CPU_SECONDS = 180
DEFAULT_FILE_MB = 256


def _wsl() -> Optional[str]:
    return shutil.which("wsl")


def _wsl_has(tool: str, distro: str = "Ubuntu") -> bool:
    if not _wsl():
        return False
    try:
        p = subprocess.run(
            ["wsl", "-d", distro, "-e", "sh", "-lc", f"command -v {tool}"],
            capture_output=True, text=True, timeout=15,
        )
        return p.returncode == 0 and bool((p.stdout or "").strip())
    except Exception:
        return False


def sandbox_mode() -> str:
    """What isolation is actually available here.

    "bwrap"   — bubblewrap in WSL (this is the Windows dev path)
    "native"  — bubblewrap on PATH (Linux server path)
    "none"    — no isolation available
    """
    want = (os.environ.get("CHIPSUTRA_SANDBOX") or "auto").strip().lower()
    if want in ("0", "off", "none", "false", "no"):
        return "none"
    if want == "bwrap":
        return "bwrap" if (_wsl_has("bwrap") or shutil.which("bwrap")) else "none"
    if shutil.which("bwrap"):
        return "native"
    if _wsl_has("bwrap"):
        return "bwrap"
    return "none"


def sandbox_required() -> bool:
    """Public/enterprise deployments must never execute RTL unsandboxed."""
    return (os.environ.get("CHIPSUTRA_REQUIRE_SANDBOX") or "").strip().lower() in (
        "1", "true", "yes",
    )


class SandboxUnavailable(RuntimeError):
    """Raised when isolation is required but absent."""


def require_sandbox() -> str:
    mode = sandbox_mode()
    if mode == "none" and sandbox_required():
        raise SandboxUnavailable(
            "CHIPSUTRA_REQUIRE_SANDBOX is set but no sandbox is available. "
            "Install bubblewrap (`apt install bubblewrap`) or set "
            "CHIPSUTRA_SANDBOX=off to accept running untrusted RTL unprotected."
        )
    return mode


def limits() -> Dict[str, int]:
    def _int(name: str, default: int) -> int:
        try:
            return max(1, int((os.environ.get(name) or str(default)).strip()))
        except (TypeError, ValueError):
            return default

    return {
        "mem_mb": _int("CHIPSUTRA_SANDBOX_MEM_MB", DEFAULT_MEM_MB),
        "cpu_s": _int("CHIPSUTRA_SANDBOX_CPU_S", DEFAULT_CPU_SECONDS),
        "file_mb": _int("CHIPSUTRA_SANDBOX_FILE_MB", DEFAULT_FILE_MB),
    }

# System paths the toolchain needs. Missing ones are skipped, not fatal.
# System paths are no longer allow-listed: the sandbox binds / read-only instead.


def _bwrap_argv(workdir: str, command: List[str], *, writable: bool = True) -> List[str]:
    """bwrap argv that keeps the toolchain usable and everything else locked down.

    MOUNT ORDER MATTERS. bwrap applies mounts in the order given, and a later
    mount shadows an earlier one. `tempfile.TemporaryDirectory()` puts the work
    dir under /tmp on Linux, so mounting `--tmpfs /tmp` *after* binding the work
    dir hid it completely:

        bwrap: Can't chdir to /tmp/dbg.cmb4: No such file or directory

    Both failures were recorded here because both surfaced as the misleading
    `exec: <path>: not found`:

    1. The shadowing above: every sandboxed build failed on Linux, while Windows
       dev looked fine because its temp dir is /mnt/c/... and never shadowed.
    2. `/usr/bin/verilator` is a **Perl script** (`#! /usr/bin/perl`), not an ELF
       binary. With an allow-list of system paths, a missing interpreter or lib
       path made execve return ENOENT and the error named verilator, not perl.

    A read-only root bind removes that whole class of bug, so the path allow-list
    is gone. Mount order still matters: /tmp must come before the work dir bind.
    """
    argv = ["bwrap", "--die-with-parent", "--new-session", "--unshare-net", "--unshare-pid"]
    # Everything read-only, including the Perl interpreter verilator needs.
    argv += ["--ro-bind", "/", "/"]
    # A private /tmp first, so it cannot shadow the work dir bound below.
    argv += ["--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp"]
    # The work dir is the only writable thing; the sim binary lives inside it.
    argv += ["--bind" if writable else "--ro-bind", workdir, workdir]
    # Drop privileges: a runaway TB cannot write outside the work dir.
    argv += ["--uid", "65534", "--gid", "65534"]
    argv += ["--chdir", workdir]
    return argv + command


def _posix_shell() -> Optional[str]:
    """A shell that understands `ulimit`. On Windows there is none."""
    if os.name == "nt":
        return None
    return shutil.which("sh")


def _wrap_limits(lm: Dict[str, int], command: List[str], *, force_shell: bool = False) -> List[str]:
    """Apply rlimits in the shell that execs the tool.

    `ulimit` is used rather than `prlimit` because it needs no extra package and
    applies to the child tree. When no POSIX shell exists (native Windows) the
    command is returned unwrapped: adding a `sh` prefix there would make every
    verification fail with FileNotFoundError, which is worse than no rlimit.

    force_shell: the command will run inside WSL, where `sh` exists even though
    this process is on Windows. Used for the bwrap path so rlimits apply there.
    """
    shell = "sh" if force_shell else _posix_shell()
    if not shell:
        return list(command)
    mem_kb = lm["mem_mb"] * 1024
    file_kb = lm["file_mb"] * 1024
    script = (
        f"ulimit -v {mem_kb} 2>/dev/null; "
        f"ulimit -t {lm['cpu_s']} 2>/dev/null; "
        f"ulimit -f {file_kb} 2>/dev/null; "
        "exec " + " ".join(_shquote(c) for c in command)
    )
    return [shell, "-lc", script]


def _shquote(s: str) -> str:
    if not s:
        return "''"
    if all(c.isalnum() or c in "-_./=:," for c in s):
        return s
    return "'" + s.replace("'", "'\\''") + "'"


def wrap_command(
    workdir: str,
    command: List[str],
    *,
    writable: bool = True,
    mode: Optional[str] = None,
) -> Dict[str, object]:
    """Return {argv, mode, limits} with `command` inside the best sandbox available.

    When no sandbox exists the command is returned unchanged with mode="none" so
    the caller can record that the run was unprotected.
    """
    lm = limits()
    m = mode or sandbox_mode()

    if m == "native":
        limited = _wrap_limits(lm, command)
        return {"argv": _bwrap_argv(workdir, limited, writable=writable), "mode": "native", "limits": lm}

    if m == "bwrap":
        # Windows dev path: bwrap inside WSL, translating the /mnt/<drive> path.
        # rlimits must be applied with WSL's own `sh`, not the Windows process.
        limited = _wrap_limits(lm, command, force_shell=True)
        inner = _bwrap_argv(_wsl_path(workdir), limited, writable=writable)
        argv = ["wsl", "-d", "Ubuntu", "-e", "bash", "-lc", " ".join(_shquote(c) for c in inner)]
        return {"argv": argv, "mode": "bwrap", "limits": lm}

    return {"argv": _wrap_limits(lm, command), "mode": "none", "limits": lm}


def _wsl_path(win_path: str) -> str:
    """C:\\Users\\x\\tmp -> /mnt/c/Users/x/tmp (WSL view of a Windows path)."""
    p = (win_path or "").replace("\\", "/")
    if len(p) > 1 and p[1] == ":":
        return "/mnt/" + p[0].lower() + p[2:]
    return p


def run_sandboxed(
    workdir: str,
    command: List[str],
    *,
    timeout_s: float = 180.0,
    writable: bool = True,
    mode: Optional[str] = None,
) -> Dict[str, object]:
    """Run `command` in the sandbox; never raises for tool failure.

    Returns {ok, returncode, stdout, stderr, mode, limits, timed_out}.
    """
    wrapped = wrap_command(workdir, command, writable=writable, mode=mode)
    argv = list(wrapped["argv"])  # type: ignore[arg-type]
    used = str(wrapped["mode"])
    if used == "native" and writable:
        # The sandbox runs as uid 65534 and must create obj_dir here. A
        # TemporaryDirectory is 0700 and owned by the API user, so whether that
        # works depends on how the kernel maps uids inside the user namespace —
        # it happened to work on WSL and could fail on a GitHub runner. Granting
        # the directory itself is the one permission the build actually needs
        # (not recursive), and the dir holds only generated RTL/TB and is removed
        # by TemporaryDirectory immediately after.
        try:
            os.chmod(workdir, 0o777)
        except OSError:
            pass
    try:
        proc = subprocess.run(
            argv,
            cwd=None if used == "bwrap" else workdir,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            encoding="utf-8",
            errors="replace",
        )
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": proc.stdout or "",
            "stderr": proc.stderr or "",
            "mode": used,
            "limits": wrapped["limits"],
            "timed_out": False,
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "returncode": None,
            "stdout": "",
            "stderr": f"sandboxed command timed out after {timeout_s}s",
            "mode": used,
            "limits": wrapped["limits"],
            "timed_out": True,
        }
    except Exception as exc:
        return {
            "ok": False,
            "returncode": None,
            "stdout": "",
            "stderr": f"{type(exc).__name__}: {exc}",
            "mode": used,
            "limits": wrapped["limits"],
            "timed_out": False,
        }
