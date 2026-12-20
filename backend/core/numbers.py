"""Tolerant numeric parsers (Python, hex/bin, and SystemVerilog literals)."""
from __future__ import annotations

import re
from typing import Any, Optional, overload

_SV_LIT = re.compile(
    r"^(?:\d+\s*')?\s*(?:([sS])\s*)?([hHdDbBoO])\s*([0-9a-fA-F_xXzZ]+)$"
)


@overload
def as_int(val: Any, default: None = None) -> Optional[int]: ...


@overload
def as_int(val: Any, default: int) -> int: ...


def as_int(val: Any, default: Optional[int] = None) -> Optional[int]:
    """Parse hex/bin/oct/dec ints, including SV literals like `32'hFF` / `8'b1010`."""
    if val is None or val == "":
        return default
    if isinstance(val, bool):
        return int(val)
    if isinstance(val, int):
        return val
    s = str(val).strip().replace("_", "")
    if not s:
        return default

    m = _SV_LIT.match(s)
    if m:
        base_ch = m.group(2).lower()
        digits = m.group(3).lower().replace("x", "0").replace("z", "0")
        base = {"h": 16, "d": 10, "b": 2, "o": 8}[base_ch]
        try:
            return int(digits, base)
        except ValueError:
            return default

    try:
        return int(s, 0)
    except ValueError:
        return default
