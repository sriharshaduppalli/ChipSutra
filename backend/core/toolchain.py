"""Backend toolchain: model tags, local Ollama URL, and every external binary.

`toolchain.json` at the repo root is the source of truth. The backend image is built
from `backend/` alone and cannot read it, so the constants below are a copy that
`python scripts/toolchain.py check` verifies in CI (`sync` rewrites them).

Every binary the backend runs is listed in TOOLS and resolved by `find_tool`:

1. its env override (`CHIPSUTRA_<KEY>_BIN` unless the entry names another), as a file
   path or a name on PATH; an override that does not resolve means "absent", never a
   silent fallback to some other binary the operator did not ask for;
2. each candidate name on PATH, in order;
3. a shim under `backend/tools` for this platform only (the Windows `.bat` shim shells
   into WSL; on Linux it exists in the checkout but cannot be exec'd);
4. `$<root_env>/bin/<name>` (for example `VERILATOR_ROOT`).
"""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from core.layout import TOOLS_DIR

MODEL_DEFAULT = "chipsutra-vlsi:7b"
MODEL_FAST = "chipsutra-vlsi:3b"
MODEL_LARGE = "chipsutra-vlsi:14b"
OLLAMA_PORT = 11434
OLLAMA_LOCAL_URL = f"http://127.0.0.1:{OLLAMA_PORT}"
BACKEND_PORT = 8001
PYTHON_VERSION = "3.12"

# Where distro packages install tools; used inside a Linux sandbox, whose login shell
# does not inherit this process's PATH.
LINUX_BIN_DIR = "/usr/bin"
WSL_DISTRO_DEFAULT = "Ubuntu"


@dataclass(frozen=True)
class Tool:
    names: Tuple[str, ...]
    env: str = ""
    shims_nt: Tuple[str, ...] = ()
    shims_posix: Tuple[str, ...] = ()
    root_env: str = ""


TOOLS: Dict[str, Tool] = {
    "verilator": Tool(
        ("verilator",),
        shims_nt=("verilator.bat", "verilator.cmd"),
        shims_posix=("verilator",),
        root_env="VERILATOR_ROOT",
    ),
    "verilator_coverage": Tool(("verilator_coverage",)),
    "yosys": Tool(("yosys",)),
    "sby": Tool(("sby",)),
    "eqy": Tool(("eqy",)),
    "z3": Tool(("z3",)),
    "sta": Tool(("sta", "opensta")),
    "iverilog": Tool(("iverilog",)),
    "cocotb_config": Tool(("cocotb-config",)),
    "verible_lint": Tool(("verible-verilog-lint",)),
    "verible_syntax": Tool(("verible-verilog-syntax",)),
    "slang": Tool(("slang",)),
    "fst2vcd": Tool(("fst2vcd",)),
    "vcd2fst": Tool(("vcd2fst",)),
    "make": Tool(("make", "mingw32-make")),
    "bwrap": Tool(("bwrap",)),
    "wsl": Tool(("wsl",)),
    "sh": Tool(("sh",)),
    # AsFigo BYOL linters (never vendored); their env names predate this registry.
    "svalint": Tool(("svalint.py", "svalint"), env="CHIPSUTRA_SVALINT"),
    "fcovlint": Tool(("fcovlint.py", "fcovlint"), env="CHIPSUTRA_FCOVLINT"),
    "pyslint": Tool(("pyslint.py", "pyslint"), env="CHIPSUTRA_PYSLINT"),
    "yoyolint": Tool(("yoyolint.py", "yoyolint"), env="CHIPSUTRA_YOYOLINT"),
    "svck": Tool(("svck.py", "svck"), env="CHIPSUTRA_SVCK"),
    "fpgalint": Tool(("fpgalint.py", "fpgalint"), env="CHIPSUTRA_FPGALINT"),
}


def tool_env_var(key: str) -> str:
    return TOOLS[key].env or f"CHIPSUTRA_{key.upper()}_BIN"


def _override(raw: str) -> Optional[str]:
    if Path(raw).is_file():
        return str(Path(raw))
    return shutil.which(raw)


def find_tool(key: str) -> Optional[str]:
    """Absolute path of tool `key` (see module docstring for the order), or None."""
    tool = TOOLS[key]
    raw = (os.environ.get(tool_env_var(key)) or "").strip()
    if raw:
        return _override(raw)
    for name in tool.names:
        found = shutil.which(name)
        if found:
            return found
    for name in tool.shims_nt if os.name == "nt" else tool.shims_posix:
        cand = TOOLS_DIR / name
        if cand.is_file() and os.access(str(cand), os.X_OK):
            return str(cand)
    root = (os.environ.get(tool.root_env) or "").strip() if tool.root_env else ""
    if root:
        for name in tool.names:
            for cand in (Path(root) / "bin" / name, Path(root) / name):
                if cand.is_file():
                    return str(cand)
    return None


def has_tool(key: str) -> bool:
    return find_tool(key) is not None


def sandbox_tool(key: str) -> str:
    """Path for running `key` inside a sandbox: absolute on Linux, never a Windows shim.

    On Windows the sandbox is WSL, where the bare name resolves on WSL's own PATH.
    """
    found = find_tool(key)
    if found and not found.lower().endswith((".bat", ".cmd")):
        return found
    name = TOOLS[key].names[0]
    return name if os.name == "nt" else f"{LINUX_BIN_DIR}/{name}"


def wsl_distro() -> str:
    return (os.environ.get("CHIPSUTRA_WSL_DISTRO") or "").strip() or WSL_DISTRO_DEFAULT


def wsl_argv(*argv: str) -> List[str]:
    """`wsl -d <distro> -e <argv...>` for the configured distro."""
    return [find_tool("wsl") or "wsl", "-d", wsl_distro(), "-e", *argv]
