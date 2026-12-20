"""
Extract SystemVerilog/Verilog module ports from source text (regex, no EDA deps).

Injected into Generate prompts so the model uses real interface names/widths.
Not a full parser — good enough for typical DUT headers; user RTL still wins on conflict.
"""
from __future__ import annotations

import math
import re
from typing import Dict, List, Optional, Tuple

from core.sv import sub_block_comments

_DIRECTION = r"(?:input|output|inout)"
_NETTYPE = r"(?:wire|reg|logic|bit|integer|int|signed|unsigned|tri|wand|wor)"
# ANSI port declaration start: input wire [7:0] foo
_ANSI_DECL = re.compile(
    rf"^\s*({_DIRECTION})\s+"
    rf"(?:(?:{_NETTYPE})\s+)*"
    rf"(?:(signed|unsigned)\s+)?"
    rf"(?:(\[[^\]]+\])\s*)?"
    rf"(.+?)\s*$",
    re.IGNORECASE,
)
_MODULE_NAME = re.compile(r"\bmodule\s+(\w+)", re.IGNORECASE)


def _skip_ws(text: str, i: int) -> int:
    while i < len(text) and text[i].isspace():
        i += 1
    return i


def _param_close(text: str, p0: int) -> Optional[Tuple[int, int]]:
    """(`)` index, port-list start) for the first `)\\s*(` after p0 with no `;` between."""
    semi = text.find(";", p0)
    limit = semi if semi >= 0 else len(text)
    i = p0
    while True:
        k = text.find(")", i, limit)
        if k < 0:
            return None
        t = _skip_ws(text, k + 1)
        if text.startswith("(", t):
            return k, t + 1
        i = k + 1


def _module_headers(text: str):
    """(name, params | None, ports, end) per match of
    `\\bmodule\\s+(\\w+)(?:\\s*#\\s*\\(([^;]*?)\\))?\\s*\\((.*?)\\);` (I, S) — linear.

    The regex rescans to EOF from every `module` and every `) (` candidate
    once no `);` follows; no later header can match then, so the scan stops.
    """
    pos = 0
    # [lo, hi) of param starts known to yield `memo`, so nested headers reuse one scan.
    lo = hi = -1
    memo: Optional[Tuple[int, int]] = None
    while True:
        m = _MODULE_NAME.search(text, pos)
        if not m:
            return
        params: Optional[str] = None
        t = _skip_ws(text, m.end())
        if text.startswith("#", t):
            t = _skip_ws(text, t + 1)
            if not text.startswith("(", t):
                pos = m.start() + 1
                continue
            p0 = t + 1
            if not lo <= p0 < hi:
                memo = _param_close(text, p0)
                semi = text.find(";", p0)
                lo, hi = p0, memo[0] + 1 if memo else (semi if semi >= 0 else len(text))
            if memo is None:
                pos = m.start() + 1
                continue
            params, q = text[p0 : memo[0]], memo[1]
        elif text.startswith("(", t):
            q = t + 1
        else:
            pos = m.start() + 1
            continue
        e = text.find(");", q)
        if e < 0:
            return
        pos = e + 2
        yield m.group(1), params, text[q:e], pos


# Non-ANSI: module m(a,b); input a; output [7:0] b;
_LEGACY_PORT = re.compile(
    rf"^\s*({_DIRECTION})\s+"
    rf"(?:(?:{_NETTYPE})\s+)*"
    rf"(?:(signed|unsigned)\s+)?"
    rf"(?:(\[[^\]]+\])\s*)?"
    rf"([\w\s,]+);",
    re.IGNORECASE | re.MULTILINE,
)
_PARAM_ASSIGN = re.compile(
    r"parameter\s+(?:(?:int|integer|logic|bit|longint)\s+)?"
    r"(?:\[[^\[\]]+\]\s+)?"
    r"(\w+)\s*=\s*(\d+)",
    re.IGNORECASE,
)
# typedef logic [7:0] byte_t;  /  typedef logic signed [15:0] sample_t;
_TYPEDEF_VEC = re.compile(
    rf"\btypedef\s+(?:{_NETTYPE})\s*(?:signed|unsigned)?\s*(\[[^\]]+\])?\s*(\w+)\s*;",
    re.IGNORECASE,
)
# typedef struct packed { logic [7:0] a; logic b; } pkt_t;
_TYPEDEF_STRUCT = re.compile(
    r"\btypedef\s+struct\s+packed\s*\{(.*?)\}\s*(\w+)\s*;",
    re.IGNORECASE | re.DOTALL,
)
_STRUCT_FIELD = re.compile(
    rf"(?:{_NETTYPE})\s*(?:signed|unsigned)?\s*(\[[^\]]+\])?\s*([\w\s,]+?)\s*;",
    re.IGNORECASE,
)
_PORT_KEYWORDS = {"input", "output", "inout", "ref", "parameter", "localparam"} | set(
    _NETTYPE.strip("(?:)").split("|")
)


def extract_typedefs(text: str) -> Dict[str, Tuple[str, int]]:
    """User types that resolve to a vector: {name: (width, bits)}."""
    out: Dict[str, Tuple[str, int]] = {}
    for m in _TYPEDEF_VEC.finditer(text):
        width, bits = resolve_width_expr(m.group(1) or "", {})
        out[m.group(2)] = (width, bits)
    for m in _TYPEDEF_STRUCT.finditer(text):
        total = 0
        for f in _STRUCT_FIELD.finditer(m.group(1)):
            _, bits = resolve_width_expr(f.group(1) or "", {})
            names = [n for n in re.split(r"[,\s]+", f.group(2)) if n]
            total += bits * max(len(names), 1)
        if total:
            out[m.group(2)] = (("" if total == 1 else f"[{total - 1}:0]"), total)
    return out


def _clean_port_list(body: str) -> str:
    # Strip // and /* */ comments roughly
    body = sub_block_comments(body, lambda c: " ")
    return re.sub(r"//[^\n]*", " ", body)


def _clog2(n: int) -> int:
    if n <= 1:
        return 0
    return int(math.ceil(math.log2(n)))


def extract_parameters(param_body: str) -> Dict[str, int]:
    """Parse simple numeric `parameter NAME = N` assignments."""
    params: Dict[str, int] = {}
    if not param_body:
        return params
    cleaned = _clean_port_list(param_body)
    for m in _PARAM_ASSIGN.finditer(cleaned):
        params[m.group(1)] = int(m.group(2))
    return params


def resolve_width_expr(width: str, params: Optional[Dict[str, int]] = None) -> Tuple[str, int]:
    """
    Resolve a port width expression to a concrete `[MSB:LSB]` string and bit count.
    Supports `[7:0]`, `[WIDTH-1:0]`, `[$clog2(DEPTH+1)-1:0]`.
    """
    w = (width or "").strip()
    params = params or {}
    if not w:
        return "", 1
    m = re.match(r"\[\s*(\d+)\s*:\s*(\d+)\s*\]", w)
    if m:
        bits = abs(int(m.group(1)) - int(m.group(2))) + 1
        return f"[{m.group(1)}:{m.group(2)}]", bits

    # [$clog2(DEPTH+1)-1:0] or [$clog2(DEPTH)-1:0]
    m = re.match(
        r"\[\s*\$clog2\s*\(\s*(\w+)(?:\s*([+-]\s*\d+))?\s*\)\s*-\s*1\s*:\s*0\s*\]",
        w,
        re.I,
    )
    if m:
        base = params.get(m.group(1))
        if base is not None:
            adj = m.group(2) or ""
            adj = adj.replace(" ", "")
            n = base + int(adj) if adj else base
            msb = max(_clog2(n) - 1, 0)
            return f"[{msb}:0]", msb + 1

    # [$clog2(DEPTH):0] — holds 0..DEPTH (one extra bit vs clog2-1)
    m = re.match(
        r"\[\s*\$clog2\s*\(\s*(\w+)(?:\s*([+-]\s*\d+))?\s*\)\s*:\s*0\s*\]",
        w,
        re.I,
    )
    if m:
        base = params.get(m.group(1))
        if base is not None:
            adj = m.group(2) or ""
            adj = adj.replace(" ", "")
            n = base + int(adj) if adj else base
            msb = max(_clog2(n), 1)
            return f"[{msb}:0]", msb + 1

    # [WIDTH-1:0]
    m = re.match(r"\[\s*(\w+)\s*-\s*1\s*:\s*0\s*\]", w, re.I)
    if m:
        base = params.get(m.group(1))
        if base is not None and base >= 1:
            msb = base - 1
            return f"[{msb}:0]", base

    # Fallbacks for common param names when expression left unresolved
    for key, default in (("WIDTH", 8), ("DATA_WIDTH", 8), ("DW", 8)):
        if key in w.upper() and key in params:
            bits = params[key]
            return f"[{bits - 1}:0]", bits
        if key in w.upper():
            return f"[{default - 1}:0]", default
    return w, 1


def _interface_port_name(chunk: str) -> Optional[str]:
    """`my_if.slave bus` / `my_if bus` → "bus"; None when not an interface-style port."""
    toks = chunk.strip().rstrip(",").split()
    if len(toks) != 2:
        return None
    head, name = toks
    if not re.match(r"^\w+(\.\w+)?$", head) or not re.match(r"^\w+$", name):
        return None
    if head.lower() in _PORT_KEYWORDS or head.lower() in ("signed", "unsigned"):
        return None
    return name


def extract_modules(rtl: str) -> List[dict]:
    """Return list of {name, ports: [...], parameters: {NAME: int}}.

    Also reports what the regex parser cannot bench honestly:
    `interface_ports` (modport-typed ports) and `unsupported_ports`
    (unpacked array ports), so callers can refuse instead of guessing.
    """
    if not rtl or not rtl.strip():
        return []
    text = _clean_port_list(rtl)
    typedefs = extract_typedefs(text)
    modules: List[dict] = []
    for name, param_body, port_body, hdr_end in _module_headers(text):
        param_body = param_body or ""
        params = extract_parameters(param_body)
        ports: List[dict] = []
        interface_ports: List[str] = []
        unsupported: List[dict] = []
        seen: set[str] = set()
        # Split on direction keywords so `output logic full, empty` yields both names.
        chunks = re.split(
            rf"(?=(?:^|,)\s*(?:{_DIRECTION})\b)",
            port_body,
            flags=re.IGNORECASE | re.MULTILINE,
        )
        for chunk in chunks:
            chunk = chunk.strip().lstrip(",").strip()
            if not chunk:
                continue
            pm = _ANSI_DECL.match(chunk.rstrip(",").strip())
            if not pm:
                for piece in chunk.split(","):
                    iname = _interface_port_name(piece)
                    if iname:
                        interface_ports.append(iname)
                continue
            direction = pm.group(1).lower()
            raw_w = (pm.group(3) or "").strip()
            width, bits = resolve_width_expr(raw_w, params)
            for raw in pm.group(4).split(","):
                toks = raw.strip().split()
                if not toks:
                    continue
                p_width, p_bits = width, bits
                unpacked = ""
                # `data [0:3]` → unpacked array port (not benchable by the regex path)
                if len(toks) >= 2 and toks[-1].startswith("[") and re.match(r"^\w+$", toks[-2]):
                    unpacked = toks[-1]
                    toks = toks[:-1]
                pname = toks[-1]
                if len(toks) >= 2:
                    head = toks[0]
                    if head in typedefs and not raw_w:
                        p_width, p_bits = typedefs[head]
                    elif (
                        "." in head
                        or (
                            head.lower() not in _PORT_KEYWORDS
                            and head.lower() not in ("signed", "unsigned")
                            and head not in typedefs
                            and not head.startswith("[")
                        )
                    ) and len(toks) == 2:
                        interface_ports.append(pname)
                        continue
                if not pname or not re.match(r"^\w+$", pname):
                    continue
                if pname.lower() in ("input", "output", "inout"):
                    continue
                if pname in seen:
                    continue
                seen.add(pname)
                if unpacked:
                    unsupported.append({"name": pname, "why": f"unpacked array port {unpacked}"})
                ports.append(
                    {
                        "direction": direction,
                        "width": p_width,
                        "bits": p_bits,
                        "name": pname,
                        **({"unpacked": unpacked} if unpacked else {}),
                    }
                )
        if not ports:
            # Non-ANSI: names in header, decls after
            header_names = [n.strip() for n in port_body.split(",") if n.strip() and re.match(r"^\w+$", n.strip())]
            after = text[hdr_end : hdr_end + 4000]
            for pm in _LEGACY_PORT.finditer(after):
                raw_w = (pm.group(3) or "").strip()
                width, bits = resolve_width_expr(raw_w, params)
                direction = pm.group(1).lower()
                for raw in pm.group(4).split(","):
                    pname = raw.strip().split()[-1] if raw.strip() else ""
                    if not pname or not re.match(r"^\w+$", pname):
                        continue
                    if pname in seen:
                        continue
                    seen.add(pname)
                    ports.append(
                        {
                            "direction": direction,
                            "width": width,
                            "bits": bits,
                            "name": pname,
                        }
                    )
            # Preserve header order when possible
            if header_names and ports:
                order = {n: i for i, n in enumerate(header_names)}
                ports.sort(key=lambda p: order.get(p["name"], 999))
        mod = {"name": name, "ports": ports, "parameters": params}
        if interface_ports:
            mod["interface_ports"] = interface_ports
        if unsupported:
            mod["unsupported_ports"] = unsupported
        modules.append(mod)
    return modules


_VHDL_ENTITY = re.compile(r"\bentity\s+\w+\s+is\b", re.IGNORECASE)


def looks_like_vhdl(text: str) -> bool:
    return bool(_VHDL_ENTITY.search(text or "")) and next(_module_headers(_clean_port_list(text or "")), None) is None


def format_port_context(modules: List[dict], *, max_modules: int = 5) -> str:
    if not modules:
        return ""
    lines = [
        "Parsed DUT interfaces (from user RTL — use these exact names/widths; do not invent ports):"
    ]
    for mod in modules[:max_modules]:
        lines.append(f"module {mod['name']}")
        if not mod["ports"]:
            lines.append("  (ports not parsed — read the RTL header carefully)")
            continue
        for p in mod["ports"]:
            w = f" {p['width']}" if p["width"] else ""
            lines.append(f"  {p['direction']}{w} {p['name']}")
    return "\n".join(lines)


def extract_port_context_from_texts(texts: List[str], *, max_modules: int = 5) -> str:
    """Merge modules from multiple file bodies."""
    all_mods: List[dict] = []
    seen_names: set[str] = set()
    for t in texts:
        for mod in extract_modules(t or ""):
            if mod["name"] in seen_names:
                continue
            seen_names.add(mod["name"])
            all_mods.append(mod)
    return format_port_context(all_mods, max_modules=max_modules)


def rtl_ports_status() -> dict:
    sample = extract_modules(
        "module counter(input wire clk, input wire rst, output reg [7:0] q); endmodule"
    )
    return {
        "enabled": True,
        "parser": "regex_ansi_legacy",
        "sample_ok": bool(sample and sample[0]["ports"] and len(sample[0]["ports"]) == 3),
    }
