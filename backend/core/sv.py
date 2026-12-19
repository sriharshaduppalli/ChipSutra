"""SystemVerilog port / width / declaration / comment helpers shared by emitters and linters."""
from __future__ import annotations

import re
from typing import Iterable, List, Optional, Sequence

_RANGE_RE = re.compile(r"\[(\d+)\s*:\s*(\d+)\]")
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_LINE_COMMENT = re.compile(r"//[^\n]*")


def range_bits(packed: str) -> int:
    """Bits in a numeric packed range like `[7:0]`; 1 when absent or symbolic."""
    m = _RANGE_RE.match((packed or "").strip())
    return abs(int(m.group(1)) - int(m.group(2))) + 1 if m else 1


def width_bits(width: str, port: Optional[dict] = None) -> int:
    """Port width in bits. A parsed integer `bits` field wins over the width text."""
    if port and isinstance(port.get("bits"), int) and port["bits"] > 0:
        return int(port["bits"])
    return range_bits(width)


def port_bits(port: dict) -> int:
    return width_bits(port.get("width") or "", port)


def sv_type(width: str, port: Optional[dict] = None) -> str:
    bits = width_bits(width, port)
    return "logic" if bits == 1 else f"logic [{bits - 1}:0]"


def sv_field(
    name: str,
    bits: int,
    *,
    vec: str = "logic",
    scalar: str = "bit",
    rand: bool = False,
    indent: str = "  ",
) -> str:
    """One class-field declaration: `rand bit x;` / `logic [7:0] y;`."""
    head = f"{indent}{'rand ' if rand else ''}"
    if bits <= 1:
        return f"{head}{scalar} {name};"
    return f"{head}{vec} [{bits - 1}:0] {name};"


def raw_decl(port: dict, kind: str = "logic") -> str:
    """`logic [W-1:0] name` keeping the RTL width text verbatim (parameters survive)."""
    w = (port.get("width") or "").strip()
    return f"{kind} {w} {port.get('name')}" if w else f"{kind} {port.get('name')}"


def port_names(ports: Optional[Iterable[dict]], *, lower: bool = False) -> List[str]:
    """Non-empty port names in declaration order."""
    out: List[str] = []
    for p in ports or []:
        n = str((p or {}).get("name") or "").strip() if isinstance(p, dict) else ""
        if n:
            out.append(n.lower() if lower else n)
    return out


def module_port_names(modules: Optional[Sequence[dict]], *, lower: bool = False) -> List[str]:
    """Port names across all parsed modules, in order."""
    out: List[str] = []
    for m in modules or []:
        out.extend(port_names(m.get("ports"), lower=lower))
    return out


def strip_sv_comments(text: str, *, keep_lines: bool = True) -> str:
    """Remove `//` and `/* */` comments.

    keep_lines=True preserves line numbering (block comments become their newlines);
    keep_lines=False replaces each comment with a single space.
    """
    if keep_lines:
        t = _BLOCK_COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), text or "")
        return _LINE_COMMENT.sub("", t)
    t = _BLOCK_COMMENT.sub(" ", text or "")
    return _LINE_COMMENT.sub(" ", t)


def ports_brief(ports: Sequence[dict]) -> str:
    """Render parsed RTL/spec port dicts as compact indented declarations."""
    rows = []
    for p in ports or []:
        d = (p.get("direction") or "input").lower()
        raw_w = p.get("width")
        if raw_w is None or raw_w == "":
            raw_w = p.get("bits")
        if isinstance(raw_w, int):
            w = f"[{raw_w - 1}:0]" if raw_w > 1 else ""
        else:
            w = str(raw_w or "").strip()
        w_part = f" {w}" if w else ""
        rows.append(f"  {d}{w_part} {p.get('name')}")
    return "\n".join(rows)
