"""Deterministic, verified block RTL templates (Phase 2 of docs/AGENTIC_AI_PLAN.md).

Mirrors spec2tb's 0-token speed for common building blocks when the parsed
spec `Contract` matches unambiguously. Returns ``None`` on any mismatch so
the LLM path handles general designs.

Honesty invariants:
- Never invents a clock on a combinational module.
- Never invents, drops, or renames ports.
- Output is always passed through `check_rtl()` (parse + contract + lint).
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from dv.contract.schema import Contract, Port
from rtlgen.shell import module_name, rtl_header

_COUNTER_RE = re.compile(r"(?<![A-Za-z0-9])counter(?![A-Za-z0-9])|\bincrement(?:s|ing)?\b|\bwraps?\s+from\b", re.I)
_SAT_ADD_RE = re.compile(r"\bsaturat(?:ing|e|ion)\s+add(?:er)?\b|(?<![A-Za-z0-9])sat_add(?![A-Za-z0-9])|\bclamp(?:s|ed)?\b", re.I)
_MUX2_RE = re.compile(r"\b2\s*[:to]+\s*1\s*mux\b|(?<![A-Za-z0-9])mux\s*2(?![A-Za-z0-9])|\bmultiplexer\b", re.I)
_SHIFT_REG_RE = re.compile(r"(?<![A-Za-z0-9])shift\s*(?:_|\s)?reg(?:ister)?(?![A-Za-z0-9])|\bshifts?\s+in\b", re.I)
_ADDER_RE = re.compile(r"\b(?:n-?bit\s+)?(?<![A-Za-z0-9])adder(?![A-Za-z0-9])|\bsum\s+(?:of|is|equals)\b", re.I)


def _bits(p: Port) -> int:
    if isinstance(p.bits, int) and p.bits >= 1:
        return p.bits
    w = (p.width or "").strip()
    m = re.fullmatch(r"\[\s*(\d+)\s*:\s*(\d+)\s*\]", w)
    if m:
        return abs(int(m.group(1)) - int(m.group(2))) + 1
    return 1


def _by_dir(c: Contract) -> Tuple[List[Port], List[Port]]:
    ins = [p for p in c.ports if p.direction == "input"]
    outs = [p for p in c.ports if p.direction == "output"]
    return ins, outs


def _req_blob(c: Contract) -> str:
    return "\n".join(
        [c.design.name or "", *(r.text or "" for r in c.requirements)]
    )


def _match_sat_add(c: Contract) -> Optional[Tuple[str, str]]:
    """Combinational saturating adder: a[W], b[W] -> y[W], sat[1]."""
    if c.clocks or c.resets:
        return None
    ins, outs = _by_dir(c)
    if len(ins) != 2 or len(outs) != 2:
        return None
    if not _SAT_ADD_RE.search(_req_blob(c)):
        return None
    w = _bits(ins[0])
    if w < 1 or _bits(ins[1]) != w:
        return None
    out_data = [p for p in outs if _bits(p) == w]
    out_flag = [p for p in outs if _bits(p) == 1]
    if w == 1 or len(out_data) != 1 or len(out_flag) != 1:
        return None

    a, b = ins[0].name, ins[1].name
    y, sat = out_data[0].name, out_flag[0].name
    head = rtl_header(c, name=module_name(c, "sat_add"))
    max_lit = f"{w}'h{(1 << w) - 1:X}"
    body = [
        head,
        f"  logic [{w}:0] sum_ext;",
        "  always_comb begin",
        f"    sum_ext = {{1'b0, {a}}} + {{1'b0, {b}}};",
        f"    {sat} = sum_ext[{w}];",
        f"    {y} = sum_ext[{w}] ? {max_lit} : sum_ext[{w - 1}:0];",
        "  end",
        "endmodule",
        "",
    ]
    return "sat_add", "\n".join(body)


def _match_mux2(c: Contract) -> Optional[Tuple[str, str]]:
    """Combinational 2:1 mux: a[W], b[W], sel[1] -> y[W]."""
    if c.clocks or c.resets:
        return None
    ins, outs = _by_dir(c)
    if len(ins) != 3 or len(outs) != 1:
        return None
    if not _MUX2_RE.search(_req_blob(c)):
        return None
    y = outs[0]
    w = _bits(y)
    sel_cands = [p for p in ins if p.name.lower() in {"sel", "select", "s"} and _bits(p) == 1]
    if len(sel_cands) != 1:
        return None
    sel = sel_cands[0]
    data_in = [p for p in ins if p.name != sel.name]
    if len(data_in) != 2 or any(_bits(p) != w for p in data_in):
        return None

    head = rtl_header(c, name=module_name(c, "mux2"))
    d0, d1 = data_in[0].name, data_in[1].name
    body = [
        head,
        "  always_comb begin",
        f"    {y.name} = {sel.name} ? {d1} : {d0};",
        "  end",
        "endmodule",
        "",
    ]
    return "mux2", "\n".join(body)


def _match_counter_en(c: Contract) -> Optional[Tuple[str, str]]:
    """Synchronous N-bit counter with optional enable and sync/async reset."""
    if len(c.clocks) != 1 or len(c.resets) != 1:
        return None
    ins, outs = _by_dir(c)
    if len(outs) != 1 or len(ins) not in (2, 3):
        return None
    if not _COUNTER_RE.search(_req_blob(c)):
        return None

    clk = c.clocks[0].name
    rst = c.resets[0]
    out = outs[0]
    w = _bits(out)
    if w < 1:
        return None

    other_ins = [p for p in ins if p.name not in {clk, rst.name}]
    en_name: Optional[str] = None
    if len(other_ins) == 1:
        en_p = other_ins[0]
        if _bits(en_p) != 1 or en_p.name.lower() not in {"en", "enable", "ce", "cnt_en"}:
            return None
        en_name = en_p.name
    elif len(other_ins) != 0:
        return None

    if rst.style == "async":
        edge = "negedge" if rst.active == "low" else "posedge"
        sens = f"posedge {clk} or {edge} {rst.name}"
    else:
        sens = f"posedge {clk}"
    rst_cond = f"!{rst.name}" if rst.active == "low" else rst.name
    one_lit = f"{w}'d1" if w > 1 else "1'b1"
    zero_lit = f"{w}'d0" if w > 1 else "1'b0"

    head = rtl_header(c, name=module_name(c, "counter_en"))
    lines = [
        head,
        f"  always_ff @({sens}) begin",
        f"    if ({rst_cond}) begin",
        f"      {out.name} <= {zero_lit};",
    ]
    if en_name:
        lines += [
            f"    end else if ({en_name}) begin",
            f"      {out.name} <= {out.name} + {one_lit};",
            "    end",
        ]
    else:
        lines += [
            "    end else begin",
            f"      {out.name} <= {out.name} + {one_lit};",
            "    end",
        ]
    lines += [
        "  end",
        "endmodule",
        "",
    ]
    return "counter_en", "\n".join(lines)


def _match_shift_reg(c: Contract) -> Optional[Tuple[str, str]]:
    """Synchronous N-bit shift register: clk, rst, [en], serial_in[1] -> q[W]."""
    if len(c.clocks) != 1 or len(c.resets) != 1:
        return None
    ins, outs = _by_dir(c)
    if len(outs) != 1 or len(ins) not in (3, 4):
        return None
    if not _SHIFT_REG_RE.search(_req_blob(c)):
        return None

    clk = c.clocks[0].name
    rst = c.resets[0]
    out = outs[0]
    w = _bits(out)
    if w < 2:
        return None

    other_ins = [p for p in ins if p.name not in {clk, rst.name}]
    en_p = next((p for p in other_ins if p.name.lower() in {"en", "enable", "shift_en", "ce"} and _bits(p) == 1), None)
    data_ins = [p for p in other_ins if en_p is None or p.name != en_p.name]
    if len(data_ins) != 1 or _bits(data_ins[0]) != 1:
        return None
    din = data_ins[0].name

    if rst.style == "async":
        edge = "negedge" if rst.active == "low" else "posedge"
        sens = f"posedge {clk} or {edge} {rst.name}"
    else:
        sens = f"posedge {clk}"
    rst_cond = f"!{rst.name}" if rst.active == "low" else rst.name
    zero_lit = f"{w}'d0"

    head = rtl_header(c, name=module_name(c, "shift_reg"))
    lines = [
        head,
        f"  always_ff @({sens}) begin",
        f"    if ({rst_cond}) begin",
        f"      {out.name} <= {zero_lit};",
    ]
    shift_expr = f"{{{out.name}[{w - 2}:0], {din}}}"
    if en_p is not None:
        lines += [
            f"    end else if ({en_p.name}) begin",
            f"      {out.name} <= {shift_expr};",
            "    end",
        ]
    else:
        lines += [
            "    end else begin",
            f"      {out.name} <= {shift_expr};",
            "    end",
        ]
    lines += [
        "  end",
        "endmodule",
        "",
    ]
    return "shift_reg", "\n".join(lines)


def _match_adder(c: Contract) -> Optional[Tuple[str, str]]:
    """Combinational N-bit adder: a[W], b[W] -> sum[W], [cout[1]]."""
    if c.clocks or c.resets:
        return None
    if _SAT_ADD_RE.search(_req_blob(c)):
        return None
    ins, outs = _by_dir(c)
    if len(ins) != 2 or len(outs) not in (1, 2):
        return None
    if not _ADDER_RE.search(_req_blob(c)):
        return None
    w = _bits(ins[0])
    if w < 1 or _bits(ins[1]) != w:
        return None
    a, b = ins[0].name, ins[1].name
    head = rtl_header(c, name=module_name(c, "adder"))
    if len(outs) == 1 and _bits(outs[0]) == w:
        y = outs[0].name
        body = [
            head,
            "  always_comb begin",
            f"    {y} = {a} + {b};",
            "  end",
            "endmodule",
            "",
        ]
        return "adder", "\n".join(body)
    if len(outs) == 2 and w > 1:
        sum_cands = [p for p in outs if _bits(p) == w]
        cout_cands = [p for p in outs if _bits(p) == 1]
        if len(sum_cands) == 1 and len(cout_cands) == 1:
            y, co = sum_cands[0].name, cout_cands[0].name
            body = [
                head,
                "  always_comb begin",
                f"    {{{co}, {y}}} = {{1'b0, {a}}} + {{1'b0, {b}}};",
                "  end",
                "endmodule",
                "",
            ]
            return "adder", "\n".join(body)
    return None


def match_block_rtl_template(c: Optional[Contract]) -> Optional[Dict[str, str]]:
    """Return ``{"template": id, "rtl": sv}`` on an exact deterministic match, else ``None``."""
    if c is None or not c.ports:
        return None
    for matcher in (_match_sat_add, _match_mux2, _match_adder, _match_counter_en, _match_shift_reg):
        hit = matcher(c)
        if hit is not None:
            tpl_id, sv = hit
            return {"template": tpl_id, "rtl": sv}
    return None
