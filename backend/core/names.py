"""Identifier and filename sanitisation primitives (distinct guarantees kept explicit)."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

_NON_IDENT = re.compile(r"[^A-Za-z0-9_]")
_NON_FILE = re.compile(r"[^A-Za-z0-9_.\-]")


def sv_ident(
    name: str,
    fallback: str = "dut",
    *,
    digit_prefix: Optional[str] = None,
    max_len: Optional[int] = None,
) -> str:
    """Legal ASCII SystemVerilog identifier from arbitrary text.

    Empty input becomes `fallback`. A leading digit gets `digit_prefix`
    (default `"{fallback}_"`). `max_len` truncates the result.
    """
    s = _NON_IDENT.sub("_", (name or "").strip())
    if not s:
        s = fallback
    elif s[0].isdigit():
        s = (f"{fallback}_" if digit_prefix is None else digit_prefix) + s
    return s[:max_len] if max_len else s


def _basename(name: str) -> str:
    return Path((name or "").replace("\\", "/")).name


def safe_source_name(name: str, fallback: str = "dut.sv") -> str:
    """Sanitise an SV/Verilog filename (basename only) and guarantee a `.v`/`.sv` suffix."""
    base = _basename(name or fallback)
    n = _NON_FILE.sub("_", base or fallback)
    if not n.endswith((".v", ".sv")):
        n += ".sv"
    return n


def safe_basename(name: str, idx: int = 0, *, stem: str = "f") -> str:
    """Strip directory components (`/` or `\\`) and sanitise, falling back to `{stem}{idx}.sv`."""
    return _NON_FILE.sub("_", _basename(name)) or f"{stem}{idx}.sv"
