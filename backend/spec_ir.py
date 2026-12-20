"""Spec IR v0 — requirements graph, ports, SVA stubs from natural-language specs.

Does not replace spec_checklist.py. Checklist = readiness score.
This module extracts a structured IR the LLM can emit against.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

_PORT_LINE = re.compile(
    r"(?im)^\s*(?:[-*]\s+|•\s+|\d+[.)]\s+)?"
    r"(input|output|inout)\s+(?:wire|reg|logic\s+)?"
    r"(?:(\[[^\]]+\])\s+)?"
    r"([A-Za-z_]\w*)",
)
# Line-leading `[^\S\n]*` (not `\s*`): `^\s*` under re.M rescans every blank-line run.
_PORT_KV = re.compile(
    r"(?im)^[^\S\n]*(?:[-*]\s+)?([A-Za-z_]\w*)\s*[:—-]\s*(input|output|inout|clock|reset)\b"
    r"(?:\s*(?:,\s*)?(\[[^\]]+\]|\d+\s*(?:-\s*)?bit))?",
)
# Markdown / ASCII table row: | name | input | 8-bit | ...   (also "in"/"out")
_PORT_TABLE = re.compile(
    r"(?im)^[^\S\n]*(?:\|[^\S\n]*)?`?([A-Za-z_]\w*)`?\s*\|\s*(input|output|inout|in|out|clock|reset)\s*\|\s*([^|\n]*)",
)
_DIR_NORM = {"in": "input", "out": "output", "clock": "input", "reset": "input"}
# English that follows "input"/"output" in prose without naming a pin.
_PROSE_STOP = {
    "shall", "must", "should", "will", "may", "can", "is", "are", "was", "be", "been",
    "of", "the", "a", "an", "to", "and", "or", "that", "which", "when", "if", "then",
    "port", "ports", "pin", "pins", "signal", "signals", "side", "stage", "value", "values",
    "bit", "bits", "bus", "line", "lines", "register", "registers", "width", "list",
    "interface", "interfaces", "clock", "reset", "edge", "level", "vector", "word", "words",
    "wire", "reg", "logic", "with", "from", "for", "on", "at", "in", "by", "as", "it", "its",
    "buffer", "buffers", "stream", "streams", "channel", "channels", "section", "table",
}
_REQ = re.compile(
    r"(?im)^[^\S\n]*(?:(?:REQ[-_]?|R)(\d+)[.:)]\s+|(\d+)[.)]\s+"
    r"|[-*]\s+(?:The DUT |DUT shall |shall |must )[^\S\n]*)"
    r"(\S.*)$",
)
_CLK_NAME = re.compile(r"\b(clk|clock|aclk|pclk|hclk|sclk)\b", re.I)
_RST_NAME = re.compile(r"\b(rst_n|rstn|reset_n|aresetn|presetn|hresetn|rst|reset)\b", re.I)


def extract_spec_ir(text: str = "", *, prompt: str = "") -> Dict[str, Any]:
    blob = f"{prompt or ''}\n{text or ''}".strip()
    ports: List[Dict[str, str]] = []
    seen = set()

    def _add(name: str, direction: str, width: str = "") -> None:
        n = (name or "").strip()
        if not n or n.lower() in seen:
            return
        seen.add(n.lower())
        ports.append({"name": n, "direction": direction.lower(), "width": (width or "").strip()})

    for m in _PORT_LINE.finditer(blob):
        _add(m.group(3), m.group(1), m.group(2) or "")
    for m in _PORT_TABLE.finditer(blob):
        direction = _DIR_NORM.get(m.group(2).lower(), m.group(2).lower())
        cell = (m.group(3) or "").strip()
        wm = re.search(r"(\[[^\]]+\]|\d+\s*-?\s*bits?)", cell, re.I)
        _add(m.group(1), direction, wm.group(1) if wm else "")
    for m in _PORT_KV.finditer(blob):
        direction = m.group(2).lower()
        if direction in ("clock",):
            direction = "input"
        if direction in ("reset",):
            direction = "input"
        _add(m.group(1), direction, m.group(3) or "")
    # Inline prose: "input enable, output count[7:0]" — same line only, and never
    # an English word that happens to follow "output" ("the output shall ...").
    for m in re.finditer(
        r"\b(input|output|inout)[ \t]+(?:wire|reg|logic[ \t]+)?(?:(\[[^\]]+\])[ \t]+)?([A-Za-z_]\w*)(?:[ \t]*(\[[^\]]+\]))?",
        blob,
        re.I,
    ):
        if m.group(3).lower() in _PROSE_STOP and not (m.group(2) or m.group(4)):
            continue
        _add(m.group(3), m.group(1), m.group(2) or m.group(4) or "")
    for m in _CLK_NAME.finditer(blob):
        if m.group(0).lower() != "clock":
            _add(m.group(0), "input")
    for m in _RST_NAME.finditer(blob):
        if m.group(0).lower() != "reset":
            _add(m.group(0), "input")

    reqs: List[Dict[str, str]] = []
    seen_req = set()

    def _add_req(rid: str, body: str) -> None:
        body = (body or "").strip()
        if len(body) < 8:
            return
        key = f"REQ-{rid}"
        if key in seen_req:
            return
        seen_req.add(key)
        kind = "functional"
        low = body.lower()
        if any(k in low for k in ("assert", "never", "shall not", "must not")):
            kind = "safety"
        elif any(k in low for k in ("cover", "reach")):
            kind = "cover"
        reqs.append({"id": key, "kind": kind, "text": body[:240]})

    for m in _REQ.finditer(blob):
        _add_req(m.group(1) or m.group(2) or str(len(reqs) + 1), m.group(3) or "")
    for m in re.finditer(r"\bREQ[-_]?(\d+)\s*[:.)]\s*(\S.*?)(?:\.|$)", blob, re.I):
        _add_req(m.group(1), m.group(2) or "")

    clocks = sorted(
        {m.group(0) for m in _CLK_NAME.finditer(blob) if m.group(0).lower() != "clock"},
        key=str.lower,
    )
    resets = sorted(
        {m.group(0) for m in _RST_NAME.finditer(blob) if m.group(0).lower() != "reset"},
        key=str.lower,
    )
    return {
        "version": "0.1",
        "ports": ports[:32],
        "requirements": reqs[:24],
        "clocks": clocks[:4],
        "resets": resets[:4],
        "port_count": len(ports),
        "requirement_count": len(reqs),
    }


def sva_stubs_from_ir(ir: Dict[str, Any]) -> str:
    """Comment-form SVA stubs — bind to real clocks/ports only."""
    clk = (ir.get("clocks") or ["clk"])[0]
    rst = (ir.get("resets") or ["rst_n"])[0]
    lines = [
        f"// Spec IR SVA stubs (exploratory) — clock {clk}, disable iff (!{rst})",
    ]
    for req in (ir.get("requirements") or [])[:8]:
        rid = req.get("id") or "REQ"
        kind = req.get("kind") or "functional"
        txt = (req.get("text") or "").replace("\n", " ")[:100]
        if kind == "cover":
            lines.append(f"// cover property (@(posedge {clk}) /* {rid}: {txt} */);")
        else:
            lines.append(
                f"// assert property (@(posedge {clk}) disable iff (!{rst}) /* {rid}: {txt} */);"
            )
    if len(lines) == 1:
        lines.append("// (no numbered requirements found — add REQ-1 … in the spec)")
    return "\n".join(lines)


def spec_ir_prompt_block(ir: Dict[str, Any]) -> str:
    if not ir:
        return ""
    lines = [
        "--- Spec IR (ChipSutra) ---",
        f"ports={ir.get('port_count') or 0} requirements={ir.get('requirement_count') or 0}",
    ]
    if ir.get("clocks"):
        lines.append("clocks: " + ", ".join(ir["clocks"]))
    if ir.get("resets"):
        lines.append("resets: " + ", ".join(ir["resets"]))
    if ir.get("ports"):
        lines.append("I/O:")
        for p in ir["ports"][:16]:
            w = (p.get("width") or "").strip()
            lines.append(f"  {p.get('direction')} {w} {p.get('name')}".replace("  ", " "))
    if ir.get("requirements"):
        lines.append("Requirements (implement + comment REQ-id):")
        for r in ir["requirements"][:12]:
            lines.append(f"  {r.get('id')} [{r.get('kind')}]: {r.get('text')}")
    stubs = sva_stubs_from_ir(ir)
    if stubs:
        lines.append("SVA stubs (emit in comments or a bind file, exact port names only):")
        lines.append(stubs)
    lines.append(
        "INSTRUCTION: Use only extracted ports. Do not invent AXI/CSR maps. "
        "If a requirement is ambiguous, implement the conservative case and // TODO it."
    )
    return "\n".join(lines)
