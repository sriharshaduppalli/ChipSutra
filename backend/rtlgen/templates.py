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

import contextvars
import re
from typing import Dict, List, Optional, Tuple

_CURRENT_SPEC_TEXT: contextvars.ContextVar[str] = contextvars.ContextVar("_CURRENT_SPEC_TEXT", default="")

from dv.contract.schema import Contract, Port
from rtlgen.shell import module_name, rtl_header

_COUNTER_RE = re.compile(r"(?<![A-Za-z0-9])counter(?![A-Za-z0-9])|\bincrement(?:s|ing)?\b|\bwraps?\s+from\b", re.I)
_SAT_ADD_RE = re.compile(r"\bsaturat(?:ing|e|ion)\s+add(?:er)?\b|(?<![A-Za-z0-9])sat_add(?![A-Za-z0-9])|\bclamp(?:s|ed)?\b", re.I)
_MUX2_RE = re.compile(r"\b2\s*[:to]+\s*1\s*mux\b|(?<![A-Za-z0-9])mux\s*2(?![A-Za-z0-9])|\bmultiplexer\b", re.I)
_SHIFT_REG_RE = re.compile(r"(?<![A-Za-z0-9])shift\s*(?:_|\s)?reg(?:ister)?(?![A-Za-z0-9])|\bshifts?\s+in\b", re.I)
_ADDER_RE = re.compile(r"\b(?:n-?bit\s+)?(?<![A-Za-z0-9])adder(?![A-Za-z0-9])|\bsum\s+(?:of|is|equals)\b", re.I)
_EDGE_DET_RE = re.compile(r"(?<![A-Za-z0-9])edge[-_ ]?det(?:ector)?(?![A-Za-z0-9])|\b(?:rising|falling)\s+edge\s+det(?:ector)?\b", re.I)
_PWM_RE = re.compile(r"(?<![A-Za-z0-9])pwm(?![A-Za-z0-9])|\bpulse[- ]width\s+modulat", re.I)
_FIFO_SYNC_RE = re.compile(r"(?<![A-Za-z0-9])fifo(?:[-_ ]?sync)?(?![A-Za-z0-9])", re.I)
_PRIORITY_ENC_RE = re.compile(r"\bpriority\s+enc(?:oder)?\b|(?<![A-Za-z0-9])prio[-_ ]?enc(?![A-Za-z0-9])", re.I)
_DEBOUNCER_RE = re.compile(r"\bdebounc(?:er|e|ing)\b", re.I)
_PIPELINE_REG_RE = re.compile(r"\b(?:pipeline|data|input|output|sync)\s+reg(?:ister)?\b|(?<![A-Za-z0-9])(?:pipe|d)[-_ ]?reg(?![A-Za-z0-9])|\bregister\s+stage\b", re.I)
_GRAY_COUNTER_RE = re.compile(r"\bgray[-_ ]?(?:code\s+)?counter\b|(?<![A-Za-z0-9])gray[-_ ]?cnt(?![A-Za-z0-9])", re.I)
_REGFILE_RE = re.compile(r"\breg(?:ister)?[-_ ]?file\b|(?<![A-Za-z0-9])regfile(?![A-Za-z0-9])", re.I)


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


def _req_blob(c: Contract, spec_text: str = "") -> str:
    extra = spec_text or _CURRENT_SPEC_TEXT.get()
    return "\n".join(
        [c.design.name or "", extra, *(r.text or "" for r in c.requirements)]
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


def _match_counter_up_down_load(c: Contract) -> Optional[Tuple[str, str]]:
    """Synchronous N-bit counter with optional en, up_down, load/load_val, and registered wrap."""
    if len(c.clocks) != 1 or len(c.resets) != 1:
        return None
    if not _COUNTER_RE.search(_req_blob(c)):
        return None

    clk = c.clocks[0].name
    rst = c.resets[0]
    ins, outs = _by_dir(c)
    if len(outs) not in (1, 2):
        return None

    count_cands = [p for p in outs if _bits(p) >= 2]
    wrap_cands = [p for p in outs if _bits(p) == 1 and p.name.lower() in {"wrap", "ovf", "overflow", "tc"}]
    if len(count_cands) != 1:
        return None
    if len(outs) == 2 and len(wrap_cands) != 1:
        return None
    count_p = count_cands[0]
    wrap_p = wrap_cands[0] if wrap_cands else None
    w = _bits(count_p)

    other_ins = [p for p in ins if p.name not in {clk, rst.name}]
    en_p = up_down_p = load_p = load_val_p = None
    for p in other_ins:
        low = p.name.lower()
        b = _bits(p)
        if b == 1 and low in {"en", "enable", "ce", "cnt_en"} and en_p is None:
            en_p = p
        elif b == 1 and low in {"up_down", "up_dn", "dir", "up"} and up_down_p is None:
            up_down_p = p
        elif b == 1 and low in {"load", "ld", "load_en"} and load_p is None:
            load_p = p
        elif b == w and low in {"load_val", "din", "d_in", "data_in", "load_data"} and load_val_p is None:
            load_val_p = p
        else:
            return None

    # Require at least one extended feature (otherwise _match_counter_en handles it).
    if not (up_down_p or load_p or wrap_p):
        return None
    if (load_p is None) != (load_val_p is None):
        return None

    if rst.style == "async":
        edge = "negedge" if rst.active == "low" else "posedge"
        sens = f"posedge {clk} or {edge} {rst.name}"
    else:
        sens = f"posedge {clk}"
    rst_cond = f"!{rst.name}" if rst.active == "low" else rst.name
    zero_lit = f"{w}'h0"
    max_lit = f"{w}'h{(1 << w) - 1:X}"
    one_lit = f"{w}'d1"

    head = rtl_header(c, name=module_name(c, "counter_udl"))
    lines = [head]
    if rst.style == "mixed":
        lines.append("  // NOTE: spec mentions both sync and async reset; defaulting to sync (resolve AMB-1).")
    lines += [
        f"  always_ff @({sens}) begin",
        f"    if ({rst_cond}) begin",
        f"      {count_p.name} <= {zero_lit};",
    ]
    if wrap_p:
        lines.append(f"      {wrap_p.name} <= 1'b0;")
    if load_p and load_val_p:
        lines += [
            f"    end else if ({load_p.name}) begin",
            f"      {count_p.name} <= {load_val_p.name};",
        ]
        if wrap_p:
            lines.append(f"      {wrap_p.name} <= 1'b0;")

    def _emit_step(indent: str) -> None:
        if up_down_p:
            lines.append(f"{indent}if ({up_down_p.name}) begin")
            lines.append(f"{indent}  {count_p.name} <= {count_p.name} + {one_lit};")
            if wrap_p:
                lines.append(f"{indent}  {wrap_p.name} <= ({count_p.name} == {max_lit});")
            lines.append(f"{indent}end else begin")
            lines.append(f"{indent}  {count_p.name} <= {count_p.name} - {one_lit};")
            if wrap_p:
                lines.append(f"{indent}  {wrap_p.name} <= ({count_p.name} == {zero_lit});")
            lines.append(f"{indent}end")
        else:
            lines.append(f"{indent}{count_p.name} <= {count_p.name} + {one_lit};")
            if wrap_p:
                lines.append(f"{indent}{wrap_p.name} <= ({count_p.name} == {max_lit});")

    if en_p:
        lines.append(f"    end else if ({en_p.name}) begin")
        _emit_step("      ")
        lines.append("    end else begin")
        lines.append(f"      {count_p.name} <= {count_p.name};")
        if wrap_p:
            lines.append(f"      {wrap_p.name} <= 1'b0;")
        lines.append("    end")
    else:
        lines.append("    end else begin")
        _emit_step("      ")
        lines.append("    end")

    lines += ["  end", "endmodule", ""]
    return "counter_up_down_load", "\n".join(lines)


def _match_edge_det(c: Contract) -> Optional[Tuple[str, str]]:
    """Synchronous rising/falling edge detector."""
    if len(c.clocks) != 1 or len(c.resets) != 1:
        return None
    if not _EDGE_DET_RE.search(_req_blob(c)):
        return None
    clk = c.clocks[0].name
    rst = c.resets[0]
    ins, outs = _by_dir(c)
    data_ins = [p for p in ins if p.name not in {clk, rst.name}]
    if len(data_ins) != 1 or _bits(data_ins[0]) != 1:
        return None
    sig = data_ins[0].name
    rise_p = next((p for p in outs if _bits(p) == 1 and p.name.lower() in {"rise", "rising", "posedge_det", "rise_pulse"}), None)
    fall_p = next((p for p in outs if _bits(p) == 1 and p.name.lower() in {"fall", "falling", "negedge_det", "fall_pulse"}), None)
    if not (rise_p or fall_p):
        return None
    if len(outs) != (int(rise_p is not None) + int(fall_p is not None)):
        return None

    if rst.style == "async":
        edge = "negedge" if rst.active == "low" else "posedge"
        sens = f"posedge {clk} or {edge} {rst.name}"
    else:
        sens = f"posedge {clk}"
    rst_cond = f"!{rst.name}" if rst.active == "low" else rst.name

    head = rtl_header(c, name=module_name(c, "edge_det"))
    lines = [
        head,
        "  logic sig_d;",
        f"  always_ff @({sens}) begin",
        f"    if ({rst_cond}) begin",
        "      sig_d <= 1'b0;",
    ]
    if rise_p:
        lines.append(f"      {rise_p.name} <= 1'b0;")
    if fall_p:
        lines.append(f"      {fall_p.name} <= 1'b0;")
    lines += [
        "    end else begin",
        f"      sig_d <= {sig};",
    ]
    if rise_p:
        lines.append(f"      {rise_p.name} <= {sig} & ~sig_d;")
    if fall_p:
        lines.append(f"      {fall_p.name} <= ~{sig} & sig_d;")
    lines += ["    end", "  end", "endmodule", ""]
    return "edge_det", "\n".join(lines)


def _match_pwm(c: Contract) -> Optional[Tuple[str, str]]:
    """Programmable N-bit PWM generator with duty, period, and optional enable."""
    if len(c.clocks) != 1 or len(c.resets) != 1:
        return None
    if not _PWM_RE.search(_req_blob(c)):
        return None
    clk = c.clocks[0].name
    rst = c.resets[0]
    ins, outs = _by_dir(c)
    if len(outs) != 1 or _bits(outs[0]) != 1:
        return None
    out = outs[0].name
    other_ins = [p for p in ins if p.name not in {clk, rst.name}]
    duty_p = next((p for p in other_ins if p.name.lower() in {"duty", "duty_cycle", "compare", "cmp"}), None)
    period_p = next((p for p in other_ins if p.name.lower() in {"period", "top", "max_cnt"}), None)
    en_p = next((p for p in other_ins if _bits(p) == 1 and p.name.lower() in {"en", "enable", "ce"}), None)
    if duty_p is None or _bits(duty_p) < 2:
        return None
    w = _bits(duty_p)
    if period_p is not None and _bits(period_p) != w:
        return None
    expected_n = 1 + int(period_p is not None) + int(en_p is not None)
    if len(other_ins) != expected_n:
        return None

    if rst.style == "async":
        edge = "negedge" if rst.active == "low" else "posedge"
        sens = f"posedge {clk} or {edge} {rst.name}"
    else:
        sens = f"posedge {clk}"
    rst_cond = f"!{rst.name}" if rst.active == "low" else rst.name
    zero_lit = f"{w}'d0"
    one_lit = f"{w}'d1"

    head = rtl_header(c, name=module_name(c, "pwm"))
    lines = [
        head,
        f"  logic [{w - 1}:0] cnt_q;",
        f"  always_ff @({sens}) begin",
        f"    if ({rst_cond}) begin",
        f"      cnt_q <= {zero_lit};",
        f"      {out} <= 1'b0;",
    ]
    if en_p:
        lines.append(f"    end else if ({en_p.name}) begin")
    else:
        lines.append("    end else begin")
    if period_p:
        lines += [
            f"      cnt_q <= (cnt_q >= {period_p.name}) ? {zero_lit} : (cnt_q + {one_lit});",
        ]
    else:
        lines.append(f"      cnt_q <= cnt_q + {one_lit};")
    lines.append(f"      {out} <= (cnt_q < {duty_p.name});")
    if en_p:
        lines += [
            "    end else begin",
            f"      cnt_q <= {zero_lit};",
            f"      {out} <= 1'b0;",
            "    end",
        ]
    else:
        lines.append("    end")
    lines += ["  end", "endmodule", ""]
    return "pwm", "\n".join(lines)


def _match_fifo_sync(c: Contract) -> Optional[Tuple[str, str]]:
    """Synchronous single-clock FIFO (power-of-two depth, default 16)."""
    if len(c.clocks) != 1 or len(c.resets) != 1:
        return None
    blob = _req_blob(c)
    if not _FIFO_SYNC_RE.search(blob):
        return None
    clk = c.clocks[0].name
    rst = c.resets[0]
    ins, outs = _by_dir(c)
    other_ins = [p for p in ins if p.name not in {clk, rst.name}]

    wr_en = next((p for p in other_ins if _bits(p) == 1 and p.name.lower() in {"wr_en", "push", "we", "wr"}), None)
    rd_en = next((p for p in other_ins if _bits(p) == 1 and p.name.lower() in {"rd_en", "pop", "re", "rd"}), None)
    din = next((p for p in other_ins if p.name.lower() in {"din", "wr_data", "data_in", "d_in", "wdata"}), None)
    dout = next((p for p in outs if p.name.lower() in {"dout", "rd_data", "data_out", "d_out", "rdata"}), None)
    full = next((p for p in outs if _bits(p) == 1 and p.name.lower() in {"full", "is_full"}), None)
    empty = next((p for p in outs if _bits(p) == 1 and p.name.lower() in {"empty", "is_empty"}), None)
    if not (wr_en and rd_en and din and dout and full and empty):
        return None
    if len(other_ins) != 3 or len(outs) != 3:
        return None
    w = _bits(din)
    if w < 1 or _bits(dout) != w:
        return None

    m = re.search(r"x\s*(\d+)|\b(\d+)[- ]deep\b", blob, re.I)
    depth = int(m.group(1) or m.group(2)) if m else 16
    if depth < 2:
        depth = 16
    # Round up to next power of 2 for clean pointer arithmetic
    addr_w = (depth - 1).bit_length()
    depth_p2 = 1 << addr_w

    if rst.style == "async":
        edge = "negedge" if rst.active == "low" else "posedge"
        sens = f"posedge {clk} or {edge} {rst.name}"
    else:
        sens = f"posedge {clk}"
    rst_cond = f"!{rst.name}" if rst.active == "low" else rst.name

    head = rtl_header(c, name=module_name(c, "fifo_sync"))
    lines = [
        head,
        f"  localparam int DEPTH = {depth_p2};",
        f"  localparam int ADDR_W = {addr_w};",
        f"  logic [{w - 1}:0] mem [0:DEPTH-1];",
        "  logic [ADDR_W:0] wr_ptr, rd_ptr;",
        "  logic do_wr, do_rd;",
        f"  assign {empty.name} = (wr_ptr == rd_ptr);",
        f"  assign {full.name}  = (wr_ptr[ADDR_W] != rd_ptr[ADDR_W]) && (wr_ptr[ADDR_W-1:0] == rd_ptr[ADDR_W-1:0]);",
        f"  assign do_wr = {wr_en.name} && !{full.name};",
        f"  assign do_rd = {rd_en.name} && !{empty.name};",
        f"  assign {dout.name} = mem[rd_ptr[ADDR_W-1:0]];",
        f"  always_ff @({sens}) begin",
        f"    if ({rst_cond}) begin",
        "      wr_ptr <= '0;",
        "      rd_ptr <= '0;",
        "    end else begin",
        "      if (do_wr) begin",
        f"        mem[wr_ptr[ADDR_W-1:0]] <= {din.name};",
        "        wr_ptr <= wr_ptr + 1'b1;",
        "      end",
        "      if (do_rd) begin",
        "        rd_ptr <= rd_ptr + 1'b1;",
        "      end",
        "    end",
        "  end",
        "endmodule",
        "",
    ]
    return "fifo_sync", "\n".join(lines)


def _match_priority_enc(c: Contract) -> Optional[Tuple[str, str]]:
    """Combinational priority encoder: req[W] -> idx[ceil(log2(W))], valid[1]."""
    if c.clocks or c.resets:
        return None
    blob = _req_blob(c)
    if not _PRIORITY_ENC_RE.search(blob):
        return None
    ins, outs = _by_dir(c)
    if len(ins) != 1 or len(outs) != 2:
        return None
    req = ins[0]
    w = _bits(req)
    if w < 2:
        return None
    idx_w = (w - 1).bit_length()
    valid = next((p for p in outs if _bits(p) == 1 and p.name.lower() in {"valid", "vld", "any", "found"}), None)
    idx = next((p for p in outs if _bits(p) == idx_w and p != valid), None)
    if not (valid and idx):
        return None
    msb_first = bool(re.search(r"\b(?:msb|highest)\b", blob, re.I))
    head = rtl_header(c, name=module_name(c, "prio_enc"))
    loop_hdr = f"    for (int i = 0; i < {w}; i++) begin" if msb_first else f"    for (int i = {w - 1}; i >= 0; i--) begin"
    lines = [
        head,
        "  always_comb begin",
        f"    {valid.name} = 1'b0;",
        f"    {idx.name}   = '0;",
        loop_hdr,
        f"      if ({req.name}[i]) begin",
        f"        {valid.name} = 1'b1;",
        f"        {idx.name}   = {idx_w}'(i);",
        "      end",
        "    end",
        "  end",
        "endmodule",
        "",
    ]
    return "priority_enc", "\n".join(lines)


def _match_debouncer(c: Contract) -> Optional[Tuple[str, str]]:
    """Synchronous 2-FF input synchronizer + saturating debounce counter."""
    if len(c.clocks) != 1 or len(c.resets) != 1:
        return None
    blob = _req_blob(c)
    if not _DEBOUNCER_RE.search(blob):
        return None
    clk = c.clocks[0].name
    rst = c.resets[0]
    ins, outs = _by_dir(c)
    other_ins = [p for p in ins if p.name not in {clk, rst.name}]
    if len(other_ins) != 1 or len(outs) != 1:
        return None
    din, dout = other_ins[0], outs[0]
    if _bits(din) != 1 or _bits(dout) != 1:
        return None
    m = re.search(r"\b(\d+)\s*(?:cycles?|clks?|ticks?)\b", blob, re.I)
    cycles = int(m.group(1)) if m else 16
    if cycles < 2:
        cycles = 16
    cnt_w = (cycles - 1).bit_length()
    max_val = cycles - 1
    if rst.style == "async":
        edge = "negedge" if rst.active == "low" else "posedge"
        sens = f"posedge {clk} or {edge} {rst.name}"
    else:
        sens = f"posedge {clk}"
    rst_cond = f"!{rst.name}" if rst.active == "low" else rst.name
    head = rtl_header(c, name=module_name(c, "debouncer"))
    lines = [
        head,
        f"  localparam logic [{cnt_w - 1}:0] DEBOUNCE_MAX = {cnt_w}'d{max_val};",
        "  logic sync_0, sync_1;",
        f"  logic [{cnt_w - 1}:0] cnt;",
        f"  always_ff @({sens}) begin",
        f"    if ({rst_cond}) begin",
        "      sync_0 <= 1'b0;",
        "      sync_1 <= 1'b0;",
        "      cnt    <= '0;",
        f"      {dout.name} <= 1'b0;",
        "    end else begin",
        f"      sync_0 <= {din.name};",
        "      sync_1 <= sync_0;",
        f"      if (sync_1 == {dout.name}) begin",
        "        cnt <= '0;",
        "      end else if (cnt == DEBOUNCE_MAX) begin",
        f"        {dout.name} <= sync_1;",
        "        cnt <= '0;",
        "      end else begin",
        f"        cnt <= cnt + {cnt_w}'d1;",
        "      end",
        "    end",
        "  end",
        "endmodule",
        "",
    ]
    return "debouncer", "\n".join(lines)


def _match_pipeline_reg(c: Contract) -> Optional[Tuple[str, str]]:
    """Synchronous pipeline register stage: clk, rst, [en], d[W] -> q[W]."""
    if len(c.clocks) != 1 or len(c.resets) != 1:
        return None
    blob = _req_blob(c)
    if not _PIPELINE_REG_RE.search(blob):
        return None
    clk = c.clocks[0].name
    rst = c.resets[0]
    ins, outs = _by_dir(c)
    other_ins = [p for p in ins if p.name not in {clk, rst.name}]
    if len(outs) != 1 or len(other_ins) not in (1, 2):
        return None
    q = outs[0]
    w = _bits(q)
    if len(other_ins) == 1:
        en = None
        d = other_ins[0]
    else:
        en = next((p for p in other_ins if _bits(p) == 1 and p.name.lower() in {"en", "enable", "valid", "ce", "ld", "load"}), None)
        if en is None:
            return None
        d = next(p for p in other_ins if p != en)
    if _bits(d) != w:
        return None
    if rst.style == "async":
        edge = "negedge" if rst.active == "low" else "posedge"
        sens = f"posedge {clk} or {edge} {rst.name}"
    else:
        sens = f"posedge {clk}"
    rst_cond = f"!{rst.name}" if rst.active == "low" else rst.name
    head = rtl_header(c, name=module_name(c, "pipe_reg"))
    if en is not None:
        update_lines = [
            f"    end else if ({en.name}) begin",
            f"      {q.name} <= {d.name};",
        ]
    else:
        update_lines = [
            "    end else begin",
            f"      {q.name} <= {d.name};",
        ]
    lines = [
        head,
        f"  always_ff @({sens}) begin",
        f"    if ({rst_cond}) begin",
        f"      {q.name} <= '0;",
        *update_lines,
        "    end",
        "  end",
        "endmodule",
        "",
    ]
    return "pipeline_reg", "\n".join(lines)


def _match_gray_counter(c: Contract) -> Optional[Tuple[str, str]]:
    """Synchronous binary-to-Gray counter: clk, rst, [en] -> gray[W] [, bin[W]]."""
    if len(c.clocks) != 1 or len(c.resets) != 1:
        return None
    blob = _req_blob(c)
    if not _GRAY_COUNTER_RE.search(blob):
        return None
    clk = c.clocks[0].name
    rst = c.resets[0]
    ins, outs = _by_dir(c)
    other_ins = [p for p in ins if p.name not in {clk, rst.name}]
    if len(other_ins) > 1 or len(outs) not in (1, 2):
        return None
    en = None
    if len(other_ins) == 1:
        if _bits(other_ins[0]) != 1:
            return None
        en = other_ins[0]
    gray = next((p for p in outs if "gray" in p.name.lower()), outs[0])
    w = _bits(gray)
    if w < 2:
        return None
    bin_out = next((p for p in outs if p != gray and _bits(p) == w), None)
    if len(outs) == 2 and bin_out is None:
        return None
    if rst.style == "async":
        edge = "negedge" if rst.active == "low" else "posedge"
        sens = f"posedge {clk} or {edge} {rst.name}"
    else:
        sens = f"posedge {clk}"
    rst_cond = f"!{rst.name}" if rst.active == "low" else rst.name
    head = rtl_header(c, name=module_name(c, "gray_cnt"))
    lines = [
        head,
        f"  logic [{w - 1}:0] bin_q, bin_n;",
        f"  assign bin_n = bin_q + {w}'d1;",
        f"  always_ff @({sens}) begin",
        f"    if ({rst_cond}) begin",
        "      bin_q <= '0;",
        f"      {gray.name} <= '0;",
        *(
            [f"    end else if ({en.name}) begin"]
            if en is not None
            else ["    end else begin"]
        ),
        "      bin_q <= bin_n;",
        f"      {gray.name} <= bin_n ^ (bin_n >> 1);",
        "    end",
        "  end",
        *([f"  assign {bin_out.name} = bin_q;"] if bin_out is not None else []),
        "endmodule",
        "",
    ]
    return "gray_counter", "\n".join(lines)


def _match_regfile(c: Contract) -> Optional[Tuple[str, str]]:
    """Single-clock 1W1R register file (sync write, comb read)."""
    if len(c.clocks) != 1 or len(c.resets) != 1:
        return None
    blob = _req_blob(c)
    if not _REGFILE_RE.search(blob):
        return None
    clk = c.clocks[0].name
    rst = c.resets[0]
    ins, outs = _by_dir(c)
    other_ins = [p for p in ins if p.name not in {clk, rst.name}]
    if len(other_ins) != 4 or len(outs) != 1:
        return None
    we = next((p for p in other_ins if _bits(p) == 1 and p.name.lower() in {"we", "wr_en", "w_en", "write_en"}), None)
    waddr = next((p for p in other_ins if p.name.lower() in {"waddr", "wr_addr", "w_addr"}), None)
    raddr = next((p for p in other_ins if p.name.lower() in {"raddr", "rd_addr", "r_addr"}), None)
    wdata = next((p for p in other_ins if p.name.lower() in {"wdata", "wr_data", "w_data", "din", "data_in"}), None)
    rdata = outs[0]
    if not (we and waddr and raddr and wdata):
        return None
    aw = _bits(waddr)
    dw = _bits(wdata)
    if aw < 1 or _bits(raddr) != aw or dw < 1 or _bits(rdata) != dw:
        return None
    depth = 1 << aw
    if rst.style == "async":
        edge = "negedge" if rst.active == "low" else "posedge"
        sens = f"posedge {clk} or {edge} {rst.name}"
    else:
        sens = f"posedge {clk}"
    rst_cond = f"!{rst.name}" if rst.active == "low" else rst.name
    head = rtl_header(c, name=module_name(c, "regfile"))
    lines = [
        head,
        f"  localparam int DEPTH = {depth};",
        f"  logic [{dw - 1}:0] mem [0:DEPTH-1];",
        f"  assign {rdata.name} = mem[{raddr.name}];",
        f"  always_ff @({sens}) begin",
        f"    if ({rst_cond}) begin",
        "      for (int i = 0; i < DEPTH; i++) begin",
        "        mem[i] <= '0;",
        "      end",
        f"    end else if ({we.name}) begin",
        f"      mem[{waddr.name}] <= {wdata.name};",
        "    end",
        "  end",
        "endmodule",
        "",
    ]
    return "regfile", "\n".join(lines)


def match_block_rtl_template(c: Optional[Contract], *, spec_text: str = "") -> Optional[Dict[str, str]]:
    """Return ``{"template": id, "rtl": sv}`` on an exact deterministic match, else ``None``."""
    if c is None or not c.ports:
        return None
    tok = _CURRENT_SPEC_TEXT.set(spec_text or "")
    try:
        for matcher in (
            _match_sat_add,
            _match_mux2,
            _match_adder,
            _match_priority_enc,
            _match_gray_counter,
            _match_counter_en,
            _match_counter_up_down_load,
            _match_edge_det,
            _match_pwm,
            _match_debouncer,
            _match_pipeline_reg,
            _match_regfile,
            _match_fifo_sync,
            _match_shift_reg,
        ):
            hit = matcher(c)
            if hit is not None:
                tpl_id, sv = hit
                return {"template": tpl_id, "rtl": sv}
        return None
    finally:
        _CURRENT_SPEC_TEXT.reset(tok)
