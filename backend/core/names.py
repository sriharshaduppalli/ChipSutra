"""Filename sanitisation primitives (distinct guarantees kept explicit)."""
from __future__ import annotations

import re
from pathlib import Path


def safe_source_name(name: str, fallback: str = "dut.sv") -> str:
    """Sanitise an SV/Verilog filename (basename only) and guarantee a `.v`/`.sv` suffix."""
    base = Path((name or fallback).replace("\\", "/")).name
    n = re.sub(r"[^A-Za-z0-9_.\-]", "_", base or fallback)
    if not n.endswith((".v", ".sv")):
        n += ".sv"
    return n


def safe_basename(name: str, idx: int = 0) -> str:
    """Strip directory components and sanitise basename, falling back to `f{idx}.sv`."""
    cleaned = re.sub(r"[^A-Za-z0-9_.-]", "_", Path(name or "").name)
    return cleaned or f"f{idx}.sv"
