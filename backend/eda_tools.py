"""EDA toolchain helpers: versions, file hashes, run manifests."""
from __future__ import annotations

import hashlib
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from core.toolchain import find_tool


def _run_version(cmd: List[str]) -> Optional[str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        out = (p.stdout or p.stderr or "").strip().splitlines()
        return out[0][:200] if out else None
    except Exception:
        return None


def _version(key: str, *flags: str) -> Optional[str]:
    """First output line of `<tool> <flags>`, "present" when it prints nothing, None when absent.

    Uses the same resolution as the runners (`core.toolchain.find_tool`). A plain
    `which verilator` returns None on Windows, where Verilator runs through the WSL
    shim; that once made the evidence record claim `tool_versions.verilator = null`
    for a sim that had actually run on Verilator 5.032.
    """
    path = find_tool(key)
    if not path:
        return None
    return (_run_version([path, *flags]) if flags else None) or "present"


def tool_versions() -> Dict[str, Optional[str]]:
    return {
        "verilator": _version("verilator", "--version"),
        "yosys": _version("yosys", "-V"),
        "sby": _version("sby", "--help"),
        "z3": _version("z3", "--version"),
        "eqy": _version("eqy"),
        "opensta": _version("sta", "-version"),
        "cocotb": _version("cocotb_config"),
        "iverilog": _version("iverilog", "-V"),
        "verible_lint": _version("verible_lint"),
        "slang": _version("slang", "--version"),
    }


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_paths(paths: Iterable[str | Path]) -> List[Dict[str, str]]:
    out = []
    for p in paths:
        pp = Path(p)
        if pp.is_file():
            out.append({"path": pp.name, "sha256": sha256_file(pp)})
    return out


def build_manifest(
    *,
    engine: str,
    mode: str,
    command: Optional[List[str]] = None,
    top_module: Optional[str] = None,
    file_hashes: Optional[List[Dict[str, str]]] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    doc: Dict[str, Any] = {
        "engine": engine,
        "mode": mode,
        "top_module": top_module,
        "command": command or [],
        "tool_versions": tool_versions(),
        "inputs": file_hashes or [],
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    if extra:
        doc.update(extra)
    return doc
