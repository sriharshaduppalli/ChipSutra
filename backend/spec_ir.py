"""Spec IR v0 — requirements graph, ports, SVA stubs from natural-language specs.

Does not replace spec_checklist.py. Checklist = readiness score.
This module extracts a structured IR the LLM can emit against.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterator, List, Tuple

_PORT_LINE = re.compile(
    r"(?im)^\s*(?:[-*]\s+|•\s+|\d+[.)]\s+)?"
    r"(input|output|inout)\s+(?:wire|reg|logic\s+)?"
    r"(?:(\[[^\]]+\])\s+)?"
    r"([A-Za-z_]\w*)",
)
# Line-leading `[^\S\n]*` (not `\s*`): `^\s*` under re.M rescans every blank-line run.
_PORT_KV = re.compile(
    r"(?im)^[^\S\n]*(?:[-*•]\s+)?([A-Za-z_]\w*)\s*[:—-]\s*(input|output|inout|clock|reset)\b"
    r"(?:\s*(?:,\s*)?(\[[^\]]+\]|\d+\s*(?:-\s*)?bit))?",
)
_SYM_BIT_TAIL = re.compile(r"^[ \t]*(?:,[ \t]*)?([A-Z][A-Za-z0-9_]*)[ \t]*(?:-[ \t]*)?bit\b")
# Markdown / ASCII table row: | name | input | 8-bit | ...   (also "in"/"out")
_PORT_TABLE = re.compile(
    r"(?im)^[^\S\n]*(?:\|[^\S\n]*)?`?([A-Za-z_]\w*)`?\s*\|\s*(input|output|inout|in|out|clock|reset)\s*\|\s*([^|\n]*)",
)
# Tab-separated (TSV) port table row pasted from Docs/Notion/Word/Excel:
#   load_val\tInput\t8\tclk\tData loaded when load == 1
#   busy / done\tOutput\t1\tTransaction status / completion strobe
_PORT_TSV = re.compile(
    r"(?im)^[ ]*`?([A-Za-z_]\w*(?:[ ]*/[ ]*[A-Za-z_]\w*)*)`?[ ]*\t[ ]*(input|output|inout|in|out|clock|reset)\b[^\t\n]*(?:\t[ ]*([^\t\n]*))?",
)
_DIR_NORM = {"in": "input", "out": "output", "clock": "input", "reset": "input"}
_HEADING_NOISE = re.compile(
    r"^(?:(?:scope\s*&\s*)?overview|summary|introduction|background|interface(?:\s*/\s*port\s*list)?|"
    r"port\s*list|ports|i/o|functional\s+behaviou?r(?:\s*&\s*priority)?|behaviou?r|"
    r"clocking[,\s&]+(?:mode\s+timing|reset(?:\s*&\s*timing)?)|timing(?:\s*&\s*clocking)?|"
    r"internal\s+architecture(?:\s*&\s*fsm)?|architecture(?:\s*&\s*fsm)?|"
    r"(?:reset[,\s]+)?corner\s*cases?(?:\s*&\s*(?:lint(?:\s*rules?)?|verification))?|lint(?:\s*rules?)?|"
    r"verification(?:\s*&\s*sign[- ]?off(?:\s*checklist)?)?|sign[- ]?off(?:\s*checklist)?|"
    r"notes|references|appendix|glossary|ppa(?:\s*targets)?)$",
    re.I,
)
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
# Datasheet bullet: "- tx_data[7:0] (8-bit parallel data input, ...)". The direction
# comes from the parenthetical; a bullet whose description names no direction is
# skipped rather than guessed.
_DATASHEET_NAME = re.compile(r"`?([A-Za-z_]\w*)`?")
_DATASHEET_MAX_WIDTH = 40
_DATASHEET_MAX_DESC = 240
_DIR_WORDS_IN = re.compile(r"\b(?:input|clock|reset|trigger|enable|select|strobe|request)\b", re.I)
_DIR_WORDS_OUT = re.compile(r"\b(?:output|status|flag|indicator|interrupt|irq)\b", re.I)
_EXPLICIT_IN = re.compile(r"\binput\b", re.I)
_EXPLICIT_OUT = re.compile(r"\boutput\b", re.I)
_BIT_WIDTH = re.compile(r"\b(\d{1,4})(?:[ \t]*-)?[ \t]*bits?\b", re.I)
# "- Timing: ..." section bullets. Each word of the label starts with a letter, so
# the label and the space before ':' cannot both claim the same blank.
_SECTION = re.compile(
    r"(?im)^[^\S\n]*[-*•][^\S\n]+([A-Za-z][A-Za-z&/]*(?:[ \t]+[A-Za-z&/]+){0,5})[ \t]*:[ \t]+(\S[^\n]*)$",
)
_SECTION_KINDS = (
    ("timing", ("timing", "latency", "throughput", "performance", "clocking")),
    ("power", ("power",)),
    ("area", ("area", "footprint")),
    ("verification", ("verification", "verify", "test")),
    ("reset", ("reset",)),
    ("functional", ("function", "behavior", "behaviour", "operation", "protocol", "feature", "mode")),
)
_VERIFY = re.compile(r"\bverif(?:y|ies|ied)\b:?[ \t]*(\S[^.;\n]{2,399})", re.I)
_FREQ = re.compile(r"\b(\d{1,6}(?:\.\d{1,6})?)[ \t]*(GHz|MHz|kHz)\b", re.I)
_BAUD = re.compile(r"\b(\d{1,3}(?:,\d{3}){1,3}|\d{3,9})[ \t]*(?:bps|baud|bits?/s)\b", re.I)
_CLKS_PER_BIT = re.compile(
    r"\b(\d{1,7})[ \t]+(?:clock[ \t]+)?(?:cycles?|clocks?|clks?)[ \t]+(?:per|/)[ \t]*(?:bit|baud)\b"
    r"|\bclks?_per_bit\b[ \t]*=[ \t]*(\d{1,7})\b",
    re.I,
)
_FREQ_SCALE = {"ghz": 1e9, "mhz": 1e6, "khz": 1e3}


def _datasheet_ports(blob: str) -> Iterator[Tuple[str, str, str]]:
    """Yield (name, width, description) for bullets like "- tx_data[7:0] (...)".

    Scans line by line with anchored matches only, so the cost stays linear.
    """
    for line in blob.split("\n"):
        s = line.lstrip()
        if s[:1] in ("-", "*", "•"):
            s = s[1:]
        else:
            k = 0
            while k < len(s) and s[k].isdigit():
                k += 1
            if k == 0 or s[k : k + 1] not in (".", ")"):
                continue
            s = s[k + 1 :]
        if not s[:1].isspace():
            continue
        s = s.lstrip()
        m = _DATASHEET_NAME.match(s)
        if not m:
            continue
        name, s = m.group(1), s[m.end() :]
        width = ""
        if s.startswith("["):
            j = s.find("]")
            if not 1 < j <= _DATASHEET_MAX_WIDTH + 1:
                continue
            width, s = s[: j + 1], s[j + 1 :]
            if s.startswith("`"):
                s = s[1:]
        s = s.lstrip()
        if not s.startswith("("):
            continue
        j = s.find(")")
        if not 1 < j <= _DATASHEET_MAX_DESC + 1:
            continue
        yield name, width, s[1:j]


def _inside_parens(blob: str, pos: int, lookback: int = 240) -> bool:
    """True when pos sits inside an unclosed "(" earlier on the same line (bounded scan)."""
    start = max(blob.rfind("\n", max(0, pos - lookback), pos) + 1, pos - lookback, 0)
    seg = blob[start:pos]
    return seg.count("(") > seg.count(")")


def _port_direction(desc: str) -> str:
    ex_in, ex_out = bool(_EXPLICIT_IN.search(desc)), bool(_EXPLICIT_OUT.search(desc))
    if ex_in != ex_out:
        return "input" if ex_in else "output"
    if ex_in and ex_out:
        return ""
    w_in, w_out = bool(_DIR_WORDS_IN.search(desc)), bool(_DIR_WORDS_OUT.search(desc))
    if w_in != w_out:
        return "input" if w_in else "output"
    return ""


def _section_kind(label: str) -> str:
    low = label.lower()
    if any(k in low for k in ("port", "i/o", "pin", "signal")):
        return ""
    for kind, words in _SECTION_KINDS:
        if any(w in low for w in words):
            return kind
    return ""


def _verification_items(blob: str) -> List[Dict[str, str]]:
    items: List[Dict[str, str]] = []
    seen = set()
    for m in _VERIFY.finditer(blob):
        for raw in m.group(1).split(","):
            txt = raw.strip()
            low = txt.lower()
            for lead in ("and ", "or ", "the "):
                if low.startswith(lead):
                    txt, low = txt[len(lead):].strip(), low[len(lead):].strip()
            if len(txt) < 3 or low in seen:
                continue
            seen.add(low)
            items.append({"id": f"VER-{len(items) + 1}", "text": txt[:160]})
    return items[:24]


def _timing(blob: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for m in _FREQ.finditer(blob):
        out["clk_hz"] = int(float(m.group(1)) * _FREQ_SCALE[m.group(2).lower()])
        break
    m = _BAUD.search(blob)
    if m:
        out["baud"] = int(m.group(1).replace(",", ""))
    m = _CLKS_PER_BIT.search(blob)
    if m:
        out["clks_per_bit"] = int(m.group(1) or m.group(2))
        out["clks_per_bit_source"] = "stated"
    if out.get("clk_hz") and out.get("baud"):
        derived = int(round(out["clk_hz"] / out["baud"]))
        if "clks_per_bit" not in out:
            out["clks_per_bit"] = derived
            out["clks_per_bit_source"] = "derived"
        elif abs(derived - out["clks_per_bit"]) > 1:
            out["note"] = (
                f"stated {out['clks_per_bit']} clocks/bit disagrees with "
                f"{out['clk_hz']} Hz / {out['baud']} baud = {derived}"
            )
    return out


def _reset_style(blob: str) -> Dict[str, Any]:
    is_async = is_sync = False
    active = None
    for line in blob.splitlines():
        low = line.lower()
        if "reset" not in low and not _RST_NAME.search(line):
            continue
        a = bool(re.search(r"\basync(?:hronous(?:ly)?)?\b", low))
        s = bool(re.search(r"\bsync(?:hronous(?:ly)?)?\b", low))
        is_async |= a
        is_sync |= s
        if active is None:
            if re.search(r"\bactive[ \t-]*low\b", low):
                active = "low"
            elif re.search(r"\bactive[ \t-]*high\b", low):
                active = "high"
    kind = "mixed" if (is_async and is_sync) else "async" if is_async else "sync" if is_sync else None
    return {"kind": kind, "active": active}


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
        wm = re.search(r"(\[[^\]]+\]|\d+\s*-?\s*bits?|\b\d+\b)", cell, re.I)
        w = ""
        if wm:
            raw_w = wm.group(1).strip()
            w = f"{raw_w}-bit" if raw_w.isdigit() and int(raw_w) > 1 else ("" if raw_w.isdigit() else raw_w)
        _add(m.group(1), direction, w)
    symbolic_widths: Dict[str, str] = {}
    for m in _PORT_TSV.finditer(blob):
        raw_name = m.group(1)
        names = [part.strip() for part in raw_name.split("/") if part.strip()]
        if not names or all(n.lower() in ("port", "signal", "pin", "name") for n in names):
            continue
        direction = _DIR_NORM.get(m.group(2).lower(), m.group(2).lower())
        cell = (m.group(3) or "").strip()
        wm = re.search(r"(\[[^\]]+\]|\d+\s*-?\s*bits?|\b\d+\b)", cell, re.I)
        w = ""
        if wm:
            raw_w = wm.group(1).strip()
            w = f"{raw_w}-bit" if raw_w.isdigit() and int(raw_w) > 1 else ("" if raw_w.isdigit() else raw_w)
        else:
            sm = re.fullmatch(r"([A-Z][A-Z0-9_]{0,15})", cell)
            if sm:
                for n in names:
                    symbolic_widths[n] = sm.group(1)
        for n in names:
            if n.lower() not in ("port", "signal", "pin", "name"):
                _add(n, direction, w)
    for m in _PORT_KV.finditer(blob):
        direction = m.group(2).lower()
        if direction in ("clock",):
            direction = "input"
        if direction in ("reset",):
            direction = "input"
        w = m.group(3) or ""
        if not w:
            sm = _SYM_BIT_TAIL.match(blob[m.end():m.end() + 48])
            if sm and sm.group(1) not in ("Input", "Output", "Inout", "Clock", "Reset"):
                symbolic_widths[m.group(1)] = sm.group(1)
        _add(m.group(1), direction, w)
    # Inline prose: "input enable, output count[7:0]" — same line only, and never
    # an English word that happens to follow "output" ("the output shall ...").
    for m in re.finditer(
        r"\b(input|output|inout)[ \t]+(?:wire|reg|logic[ \t]+)?(?:(\[[^\]]+\])[ \t]+)?([A-Za-z_]\w*)(?:[ \t]*(\[[^\]]+\]))?",
        blob,
        re.I,
    ):
        if m.group(3).lower() in _PROSE_STOP and not (m.group(2) or m.group(4)):
            continue
        if m.group(3) in symbolic_widths.values() and not (m.group(2) or m.group(4)):
            continue
        if _inside_parens(blob, m.start()):
            # "- a[7:0] (8-bit input operand)" describes port `a`; `operand` is prose.
            continue
        _add(m.group(3), m.group(1), m.group(2) or m.group(4) or "")
    for name, width, desc in _datasheet_ports(blob):
        direction = _port_direction(desc)
        # A bracketed width makes even `a` a port name rather than an article.
        if not direction or (name.lower() in _PROSE_STOP and not width.startswith("[")):
            continue
        if not width:
            bw = _BIT_WIDTH.search(desc)
            width = f"{bw.group(1)}-bit" if bw and int(bw.group(1)) > 1 else ""
        _add(name, direction, width)
    for m in _CLK_NAME.finditer(blob):
        if m.group(0).lower() != "clock":
            _add(m.group(0), "input")
    for m in _RST_NAME.finditer(blob):
        if m.group(0).lower() != "reset":
            _add(m.group(0), "input")

    reqs: List[Dict[str, str]] = []
    seen_req = set()

    def _add_req(rid: str, body: str, kind: str = "") -> None:
        body = (body or "").strip()
        if len(body) < 8 or _HEADING_NOISE.match(body):
            return
        key = f"REQ-{rid}"
        if key in seen_req:
            return
        seen_req.add(key)
        if not kind:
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
    for m in _SECTION.finditer(blob):
        kind = _section_kind(m.group(1))
        if not kind:
            continue
        n = len(reqs) + 1
        while f"REQ-{n}" in seen_req:
            n += 1
        _add_req(str(n), f"{m.group(1).strip()}: {m.group(2)}", kind)

    clocks = sorted(
        {m.group(0) for m in _CLK_NAME.finditer(blob) if m.group(0).lower() != "clock"},
        key=str.lower,
    )
    resets = sorted(
        {m.group(0) for m in _RST_NAME.finditer(blob) if m.group(0).lower() != "reset"},
        key=str.lower,
    )
    ver_items = _verification_items(blob)
    return {
        "version": "0.2",
        "ports": ports[:32],
        "requirements": reqs[:24],
        "verification_items": ver_items,
        "timing": _timing(blob),
        "reset_style": _reset_style(blob),
        "clocks": clocks[:4],
        "resets": resets[:4],
        "symbolic_widths": symbolic_widths,
        "port_count": len(ports),
        "requirement_count": len(reqs),
        "verification_item_count": len(ver_items),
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
    rs = ir.get("reset_style") or {}
    if rs.get("kind") in ("sync", "async"):
        lines.append(
            f"reset: {'synchronous' if rs['kind'] == 'sync' else 'asynchronous'}"
            + (f", active-{rs['active']}" if rs.get("active") else "")
            + (" (sync: reset only inside always_ff @(posedge clk), never in the sensitivity list)"
               if rs["kind"] == "sync" else "")
        )
    tm = ir.get("timing") or {}
    if tm.get("clks_per_bit"):
        lines.append(
            f"timing: {tm['clks_per_bit']} clocks per bit ({tm.get('clks_per_bit_source')})"
            + (f"; clock {tm['clk_hz']} Hz" if tm.get("clk_hz") else "")
            + (f"; {tm['baud']} baud" if tm.get("baud") else "")
            + " — expose it as a parameter"
        )
    if ir.get("requirements"):
        lines.append("Requirements (implement + comment REQ-id):")
        for r in ir["requirements"][:12]:
            lines.append(f"  {r.get('id')} [{r.get('kind')}]: {r.get('text')}")
    if ir.get("verification_items"):
        lines.append("Verification items (the bench must exercise each):")
        for v in ir["verification_items"][:12]:
            lines.append(f"  {v.get('id')}: {v.get('text')}")
    stubs = sva_stubs_from_ir(ir)
    if stubs:
        lines.append("SVA stubs (emit in comments or a bind file, exact port names only):")
        lines.append(stubs)
    lines.append(
        "INSTRUCTION: Use only extracted ports. Do not invent AXI/CSR maps. "
        "If a requirement is ambiguous, implement the conservative case and // TODO it."
    )
    return "\n".join(lines)
