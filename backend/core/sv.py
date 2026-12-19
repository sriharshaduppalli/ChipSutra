"""SystemVerilog port-formatting helpers."""
from __future__ import annotations

from typing import Sequence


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
