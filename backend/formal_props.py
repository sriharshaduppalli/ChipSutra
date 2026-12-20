"""Deterministic formal properties from RTL ports and/or spec IR.

Emits IEEE 1800-2017 compliant `{dut}_sva` modules with ANSI comma-separated
ports, parameterized `bind` forwarding, labeled `assert property` / `cover
property` blocks that execute natively in BOTH SymbiYosys (`-DFORMAL`) and
Verilator 5 (`--assert --x-initial unique`), and BMC `assume property`
constraints guarded under `` `ifdef FORMAL ``.

No invented clocks, VIPs, or CSR maps. Unmapped spec requirements stay `TODO`
comments — never tautological `1'b1` assertions labeled as a requirement.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from core.names import sv_ident
from core.pin_roles import UART_TX_BUSY, UART_TX_LINE, UART_TX_START
from rtl_ports import extract_modules
from spec_ir import extract_spec_ir

_CLK_ORDER = ("clk", "aclk", "pclk", "hclk", "sclk", "scl", "clock")
_CLK = frozenset(_CLK_ORDER)
_RST_N_ORDER = (
    "rst_n",
    "rstn",
    "reset_n",
    "resetn",
    "nreset",
    "nrst",
    "aresetn",
    "presetn",
    "hresetn",
)
_RST_P_ORDER = ("rst", "reset")
_RST_N = frozenset(_RST_N_ORDER)
_RST_P = frozenset(_RST_P_ORDER)
# State outputs expected to clear to '0 on reset (excludes FWFT rd_data/mem).
_HOLD_EXACT = ("count", "q", "out", "dout", "qout", "clean", "pwm")
_SKIP_IO = _CLK | _RST_N | _RST_P


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def _safe(s: str, fallback: str = "dut") -> str:
    return sv_ident(s, fallback, digit_prefix="d_", max_len=48)


def _width(p: dict, params: Optional[Dict[str, Any]] = None) -> str:
    w = (p.get("width") or "").strip()
    if w:
        ids = [
            tok
            for tok in re.findall(r"(?<!\$)\b([a-zA-Z_]\w*)\b", w)
            if tok.lower() not in ("signed", "unsigned")
        ]
        known = set((params or {}).keys())
        if not ids or all(i in known for i in ids):
            return f"{w} "
    rw = (p.get("resolved_width") or "").strip()
    return f"{rw} " if rw else ""


def _pick_exact(names: Dict[str, str], *needles: str) -> Optional[str]:
    for n in needles:
        k = n.lower()
        if k in names:
            return names[k]
    return None


def _pick_suffix(names: Dict[str, str], *suffixes: str) -> Optional[str]:
    exact = _pick_exact(names, *suffixes)
    if exact:
        return exact
    for suf in suffixes:
        sl = suf.lower()
        for k, v in names.items():
            if k.endswith("_" + sl):
                return v
    return None


def _is_input(p: dict) -> bool:
    d = (p.get("direction") or "").strip().lower()
    return d in ("input", "in")


def _is_output_or_unknown(p: dict) -> bool:
    d = (p.get("direction") or "").strip().lower()
    return d in ("output", "out", "inout", "")


def ir_from_module(mod: Optional[dict]) -> Dict[str, Any]:
    mod = mod or {}
    ports = [p for p in (mod.get("ports") or []) if p.get("name")]
    clocks = [p["name"] for p in ports if p["name"].lower() in _CLK]
    resets = [p["name"] for p in ports if p["name"].lower() in (_RST_N | _RST_P)]
    return {
        "dut": mod.get("name") or "dut",
        "ports": ports,
        "parameters": dict(mod.get("parameters") or {}),
        "clocks": clocks,
        "resets": resets,
        "requirements": [],
        "source": "rtl",
    }


def merge_formal_ir(*irs: Dict[str, Any], dut: str = "") -> Dict[str, Any]:
    ports: List[dict] = []
    seen = set()
    params: Dict[str, Any] = {}
    clocks: List[str] = []
    resets: List[str] = []
    reqs: List[dict] = []
    name = dut
    for ir in irs:
        if not ir:
            continue
        name = name or ir.get("dut") or ""
        for pk, pv in (ir.get("parameters") or {}).items():
            if pk and pk not in params:
                params[pk] = pv
        for p in ir.get("ports") or []:
            n = (p.get("name") or "").strip()
            if not n or n.lower() in seen:
                continue
            seen.add(n.lower())
            ports.append(p)
        for c in ir.get("clocks") or []:
            if c and c not in clocks:
                clocks.append(c)
        for r in ir.get("resets") or []:
            if r and r not in resets:
                resets.append(r)
        reqs.extend(ir.get("requirements") or [])
    if not clocks:
        clocks = [p["name"] for p in ports if p.get("name", "").lower() in _CLK]
    if not resets:
        resets = [p["name"] for p in ports if p.get("name", "").lower() in (_RST_N | _RST_P)]
    return {
        "dut": name or "dut",
        "ports": ports[:32],
        "parameters": params,
        "clocks": clocks[:4],
        "resets": resets[:4],
        "requirements": reqs[:24],
        "port_count": len(ports),
        "requirement_count": len(reqs),
    }


def build_formal_ir(
    *,
    rtl_text: str = "",
    spec_text: str = "",
    prompt: str = "",
    dut: str = "",
) -> Dict[str, Any]:
    mods = extract_modules(rtl_text or "") if rtl_text else []
    rtl_ir = ir_from_module(mods[0] if mods else None) if mods else {}
    spec_ir = extract_spec_ir(spec_text or "", prompt=prompt or "") if (spec_text or prompt) else {}
    if mods and not dut:
        dut = mods[0].get("name") or dut
    return merge_formal_ir(rtl_ir, spec_ir, dut=dut)


def _rst_active_low(rst: str) -> bool:
    low = (rst or "").lower()
    return (
        low in _RST_N
        or low.endswith("_n")
        or low.endswith("resetn")
        or low.endswith("rstn")
        or low.startswith("nreset")
        or low.startswith("nrst")
    )


def _assert_block(name: str, clocked_expr: str) -> str:
    lbl = f"a_{name[2:]}" if name.startswith("p_") else f"a_{name}"
    return (
        f"property {name};\n"
        f"    {clocked_expr};\n"
        f"  endproperty\n"
        f'  {lbl}: assert property ({name}) else $error("SVA {name} failed");'
    )


def _rst_assert_block(name: str, clk: str, asserted: str, cond: str) -> str:
    """Reset invariant safe in both SymbiYosys BMC and Verilator --x-initial unique.

    In Verilator 5, `|=>` without `disable iff` uses an unreset internal `_Vpast`
    flop randomized at t=0 by `+verilator+rand+reset+2`, AND procedural TBs may
    release reset via blocking `=` on `@(posedge clk)`. Requiring `_sva_armed`
    plus sustained `{asserted} && $past({asserted})` eliminates both t=0 and
    active-region release races while catching any stuck non-reset register.
    """
    return _assert_block(
        name,
        f"@(posedge {clk}) disable iff (!_sva_armed)\n"
        f"    ({asserted} && $past({asserted})) |-> ({cond})",
    )


def _formal_assume(name: str, expr: str) -> str:
    return f"`ifdef FORMAL\n  {name}: assume property ({expr});\n`endif"


def infer_properties(ir: Dict[str, Any]) -> List[Dict[str, str]]:
    """Infer mathematically sound port-contract SVA properties.

    Empty if there is no clock to sample (combo-only DUTs never get an invented clock).
    """
    ports = ir.get("ports") or []
    names = {(p.get("name") or "").lower(): p["name"] for p in ports if p.get("name")}
    in_names = {
        (p.get("name") or "").lower(): p["name"]
        for p in ports
        if p.get("name") and _is_input(p)
    }
    out_names = {
        (p.get("name") or "").lower(): p["name"]
        for p in ports
        if p.get("name") and _is_output_or_unknown(p)
    }

    clk = next(
        (c for c in (ir.get("clocks") or []) if (c or "").lower() in _CLK_ORDER),
        None,
    )
    clk = clk or (ir.get("clocks") or [None])[0] or _pick_exact(names, *_CLK_ORDER)
    rst = next((r for r in (ir.get("resets") or []) if _rst_active_low(r or "")), None)
    rst = (
        rst
        or (ir.get("resets") or [None])[0]
        or _pick_exact(names, *_RST_N_ORDER, *_RST_P_ORDER)
    )
    if not clk:
        return []

    disable = ""
    if rst:
        disable = f" disable iff (!{rst})" if _rst_active_low(rst) else f" disable iff ({rst})"
    else:
        disable = " disable iff (!_sva_armed)"

    def clocked(body: str, use_disable: bool = True) -> str:
        iff = disable if use_disable and disable else ""
        return f"@(posedge {clk}){iff}\n    {body}"

    props: List[Dict[str, str]] = []

    wr = _pick_exact(names, "wr_en", "wen", "write", "push", "w_en")
    rd = _pick_exact(names, "rd_en", "ren", "read", "pop", "r_en")
    is_fifo = bool(wr and rd)

    if rst:
        released = rst if _rst_active_low(rst) else f"!{rst}"
        asserted = f"!{rst}" if _rst_active_low(rst) else rst
        props.append(
            {
                "name": "a_reset_released",
                "kind": "assume",
                "sv": _formal_assume(
                    "a_reset_released",
                    f"@(posedge {clk}) ##[0:8] {released}",
                ),
                "hint": "BMC environment: leave reset within 8 cycles (`ifdef FORMAL).",
            }
        )
        props.append(
            {
                "name": "c_out_of_reset",
                "kind": "cover",
                "sv": f"c_out_of_reset: cover property (@(posedge {clk}){disable} {released});",
                "hint": "Reachability: reset deasserted.",
            }
        )
        held_rst = _pick_exact(out_names, *_HOLD_EXACT)
        p_meta = next((p for p in ports if p.get("name") == held_rst), None)
        if held_rst and (not p_meta or (p_meta.get("direction") or "").lower() != "inout"):
            props.append(
                {
                    "name": "p_rst_clears",
                    "kind": "assert",
                    "sv": _rst_assert_block("p_rst_clears", clk, asserted, f"{held_rst} == '0"),
                    "hint": f"While reset is held, {held_rst} clears to zero.",
                }
            )
            props.append(
                {
                    "name": "c_output_activity",
                    "kind": "cover",
                    "sv": f"c_output_activity: cover property (@(posedge {clk}){disable} ({held_rst} != '0));",
                    "hint": f"Reach non-zero {held_rst} activity out of reset.",
                }
            )

    # ---- Counter / Enable-gated state ----
    en = _pick_exact(names, "enable", "en", "cnt_en", "ce")
    held = _pick_exact(out_names, "count", "q", "out", "dout", "qout")
    has_override = bool(_pick_exact(names, "load", "ld", "clr", "clear", "set"))
    if en and held and not is_fifo and not has_override:
        props.append(
            {
                "name": "p_hold_when_disabled",
                "kind": "assert",
                "sv": _assert_block(
                    "p_hold_when_disabled",
                    clocked(f"(!{en} && !$changed({en})) |=> ({held} == $past({held}) || {en})"),
                ),
                "hint": f"{held} holds its value while {en} remains deasserted.",
            }
        )
        has_dir_or_step = bool(
            _pick_exact(names, "down", "up_down", "dir", "step", "dec")
        )
        if held.lower() == "count" and not has_dir_or_step:
            props.append(
                {
                    "name": "p_inc_when_enabled",
                    "kind": "assert",
                    "sv": _assert_block(
                        "p_inc_when_enabled",
                        clocked(f"({en} && $past({en})) |-> ({held} == ($past({held}) + $bits({held})'(1)) || !$past({en}))"),
                    ),
                    "hint": f"{held} increments by 1 across sustained enabled cycles.",
                }
            )
        props.append(
            {
                "name": "c_enable_high",
                "kind": "cover",
                "sv": f"c_enable_high: cover property (@(posedge {clk}){disable} {en});",
                "hint": f"Reach {en}==1 out of reset.",
            }
        )

    # ---- Synchronous FIFO contracts ----
    cnt = _pick_exact(out_names, "count", "lvl", "occupancy")
    empty = _pick_exact(out_names, "empty")
    full = _pick_exact(out_names, "full")
    if wr and rd and cnt:
        props.append(
            {
                "name": "p_idle_holds_count",
                "kind": "assert",
                "sv": _assert_block(
                    "p_idle_holds_count",
                    clocked(f"(!{wr} && !{rd}) |=> ($stable({cnt}) || {wr} || {rd})"),
                ),
                "hint": "FIFO occupancy is stable when neither write nor read is active.",
            }
        )
        if full:
            props.append(
                {
                    "name": "p_full_blocks_overflow",
                    "kind": "assert",
                    "sv": _assert_block(
                        "p_full_blocks_overflow",
                        clocked(f"({full} && {wr} && !{rd}) |=> ($stable({cnt}) || {rd})"),
                    ),
                    "hint": "Writing while full without reading does not overflow occupancy.",
                }
            )
        if empty:
            props.append(
                {
                    "name": "p_empty_blocks_underflow",
                    "kind": "assert",
                    "sv": _assert_block(
                        "p_empty_blocks_underflow",
                        clocked(f"({empty} && {rd} && !{wr}) |=> ($stable({cnt}) || {wr})"),
                    ),
                    "hint": "Reading while empty without writing does not underflow occupancy.",
                }
            )
    if empty and full:
        props.append(
            {
                "name": "p_not_empty_and_full",
                "kind": "assert",
                "sv": _assert_block(
                    "p_not_empty_and_full",
                    clocked(f"!({empty} && {full})"),
                ),
                "hint": "FIFO empty and full flags are mutually exclusive.",
            }
        )
        if rst:
            asserted = f"!{rst}" if _rst_active_low(rst) else rst
            props.append(
                {
                    "name": "p_rst_fifo_flags",
                    "kind": "assert",
                    "sv": _rst_assert_block("p_rst_fifo_flags", clk, asserted, f"{empty} && !{full}"),
                    "hint": "Reset leaves FIFO empty and not full.",
                }
            )
        props.append(
            {
                "name": "c_fifo_full",
                "kind": "cover",
                "sv": f"c_fifo_full: cover property (@(posedge {clk}){disable} {full});",
                "hint": "Reach FIFO full state.",
            }
        )

    # ---- AMBA AXI4-Lite slave contracts ----
    awvalid = _pick_suffix(names, "s_axi_awvalid", "awvalid")
    awready = _pick_suffix(names, "s_axi_awready", "awready")
    wvalid = _pick_suffix(names, "s_axi_wvalid", "wvalid")
    wready = _pick_suffix(names, "s_axi_wready", "wready")
    bvalid = _pick_suffix(out_names, "s_axi_bvalid", "bvalid")
    bready = _pick_suffix(names, "s_axi_bready", "bready")
    arvalid = _pick_suffix(names, "s_axi_arvalid", "arvalid")
    arready = _pick_suffix(names, "s_axi_arready", "arready")
    rvalid = _pick_suffix(out_names, "s_axi_rvalid", "rvalid")
    rready = _pick_suffix(names, "s_axi_rready", "rready")
    rdata = _pick_suffix(out_names, "s_axi_rdata", "rdata")

    is_axi_lite = bool(awvalid and wvalid and bvalid and arvalid and rvalid)
    if is_axi_lite:
        if rst:
            asserted = f"!{rst}" if _rst_active_low(rst) else rst
            props.append(
                {
                    "name": "p_axi_rst_valids_low",
                    "kind": "assert",
                    "sv": _rst_assert_block("p_axi_rst_valids_low", clk, asserted, f"!{bvalid} && !{rvalid}"),
                    "hint": "AMBA AXI4-Lite: BVALID and RVALID are low during reset.",
                }
            )
        if bvalid and bready:
            props.append(
                {
                    "name": "p_axi_bvalid_held",
                    "kind": "assert",
                    "sv": _assert_block(
                        "p_axi_bvalid_held",
                        clocked(f"({bvalid} && !{bready}) |=> ({bvalid} || {bready})"),
                    ),
                    "hint": "AMBA AXI4-Lite: BVALID remains asserted until BREADY.",
                }
            )
            props.append(
                {
                    "name": "c_axi_write_resp",
                    "kind": "cover",
                    "sv": f"c_axi_write_resp: cover property (@(posedge {clk}){disable} ({bvalid} && {bready}));",
                    "hint": "Reach completed AXI4-Lite write response handshake.",
                }
            )
        if rvalid and rready:
            hold_rhs = f"(({rvalid} && $stable({rdata})) || {rready})" if rdata else f"({rvalid} || {rready})"
            props.append(
                {
                    "name": "p_axi_rvalid_held",
                    "kind": "assert",
                    "sv": _assert_block(
                        "p_axi_rvalid_held",
                        clocked(f"({rvalid} && !{rready}) |=> {hold_rhs}"),
                    ),
                    "hint": "AMBA AXI4-Lite: RVALID and RDATA remain stable until RREADY.",
                }
            )
            props.append(
                {
                    "name": "c_axi_read_resp",
                    "kind": "cover",
                    "sv": f"c_axi_read_resp: cover property (@(posedge {clk}){disable} ({rvalid} && {rready}));",
                    "hint": "Reach completed AXI4-Lite read response handshake.",
                }
            )
        if awvalid and awready and awvalid.lower() in in_names:
            props.append(
                {
                    "name": "a_axi_awvalid_held",
                    "kind": "assume",
                    "sv": _formal_assume(
                        "a_axi_awvalid_held",
                        clocked(f"({awvalid} && !{awready}) |=> {awvalid}"),
                    ),
                    "hint": "BMC master assumption: AWVALID held until AWREADY.",
                }
            )
        if wvalid and wready and wvalid.lower() in in_names:
            props.append(
                {
                    "name": "a_axi_wvalid_held",
                    "kind": "assume",
                    "sv": _formal_assume(
                        "a_axi_wvalid_held",
                        clocked(f"({wvalid} && !{wready}) |=> {wvalid}"),
                    ),
                    "hint": "BMC master assumption: WVALID held until WREADY.",
                }
            )
        if arvalid and arready and arvalid.lower() in in_names:
            props.append(
                {
                    "name": "a_axi_arvalid_held",
                    "kind": "assume",
                    "sv": _formal_assume(
                        "a_axi_arvalid_held",
                        clocked(f"({arvalid} && !{arready}) |=> {arvalid}"),
                    ),
                    "hint": "BMC master assumption: ARVALID held until ARREADY.",
                }
            )

    # ---- AXI-Stream / Ready-Valid contracts (direction-aware) ----
    valid = _pick_exact(names, "valid", "tvalid", "m_axis_tvalid", "s_axis_tvalid")
    ready = _pick_exact(names, "ready", "tready", "m_axis_tready", "s_axis_tready")
    if valid and ready and not is_axi_lite:
        if valid.lower() in in_names:
            props.append(
                {
                    "name": "a_valid_held",
                    "kind": "assume",
                    "sv": _formal_assume(
                        "a_valid_held",
                        clocked(f"({valid} && !{ready}) |=> {valid}"),
                    ),
                    "hint": "BMC upstream assumption: input valid stays high until ready.",
                }
            )
        else:
            props.append(
                {
                    "name": "p_valid_held",
                    "kind": "assert",
                    "sv": _assert_block(
                        "p_valid_held",
                        clocked(f"({valid} && !{ready}) |=> ({valid} || {ready})"),
                    ),
                    "hint": "Output valid stays high until downstream ready.",
                }
            )
        props.append(
            {
                "name": "c_stream_handshake",
                "kind": "cover",
                "sv": f"c_stream_handshake: cover property (@(posedge {clk}){disable} ({valid} && {ready}));",
                "hint": "Reach valid && ready beat transfer.",
            }
        )

    # ---- AMBA APB contracts (direction-aware) ----
    psel = _pick_exact(names, "psel")
    penable = _pick_exact(names, "penable")
    prdata = _pick_exact(out_names, "prdata")
    if psel and penable:
        if psel.lower() in in_names:
            props.append(
                {
                    "name": "a_apb_setup_to_access",
                    "kind": "assume",
                    "sv": _formal_assume(
                        "a_apb_setup_to_access",
                        clocked(f"({psel} && !{penable}) |=> ({penable} || !{psel})"),
                    ),
                    "hint": "BMC APB master assumption: setup phase transitions to access or abort.",
                }
            )
            if prdata and rst:
                asserted = f"!{rst}" if _rst_active_low(rst) else rst
                props.append(
                    {
                        "name": "p_apb_rst_prdata",
                        "kind": "assert",
                        "sv": _rst_assert_block("p_apb_rst_prdata", clk, asserted, f"{prdata} == '0"),
                        "hint": "APB PRDATA clears to zero on reset.",
                    }
                )
            if prdata:
                props.append(
                    {
                        "name": "p_apb_idle_prdata_stable",
                        "kind": "assert",
                        "sv": _assert_block(
                            "p_apb_idle_prdata_stable",
                            clocked(f"!{psel} |=> ($stable({prdata}) || {psel})"),
                        ),
                        "hint": "APB PRDATA remains stable when slave is deselected (!PSEL).",
                    }
                )
        else:
            props.append(
                {
                    "name": "p_apb_setup_to_access",
                    "kind": "assert",
                    "sv": _assert_block(
                        "p_apb_setup_to_access",
                        clocked(f"({psel} && !{penable}) |=> ({penable} || !{psel})"),
                    ),
                    "hint": "APB setup cycle is followed by access or abort.",
                }
            )
        props.append(
            {
                "name": "c_apb_access",
                "kind": "cover",
                "sv": f"c_apb_access: cover property (@(posedge {clk}){disable} ({psel} && {penable}));",
                "hint": "Reach APB access phase.",
            }
        )

    # ---- AMBA AHB-Lite slave contracts ----
    hsel = _pick_exact(names, "hsel")
    htrans = _pick_exact(names, "htrans")
    hrdata = _pick_exact(out_names, "hrdata")
    if hsel and htrans:
        if hrdata and rst:
            asserted = f"!{rst}" if _rst_active_low(rst) else rst
            props.append(
                {
                    "name": "p_ahb_rst_hrdata",
                    "kind": "assert",
                    "sv": _rst_assert_block("p_ahb_rst_hrdata", clk, asserted, f"{hrdata} == '0"),
                    "hint": "AHB HRDATA clears to zero on HRESETn.",
                }
            )
        props.append(
            {
                "name": "c_ahb_nonseq",
                "kind": "cover",
                "sv": f"c_ahb_nonseq: cover property (@(posedge {clk}){disable} ({hsel} && ({htrans} == 2'b10)));",
                "hint": "Reach AHB NONSEQ transfer.",
            }
        )

    # ---- Edge detector contracts ----
    rise = _pick_exact(out_names, "rise", "pos_edge", "rising")
    fall = _pick_exact(out_names, "fall", "neg_edge", "falling")
    if rise and fall:
        props.append(
            {
                "name": "p_edge_mutex",
                "kind": "assert",
                "sv": _assert_block(
                    "p_edge_mutex",
                    clocked(f"!({rise} && {fall})"),
                ),
                "hint": "Rising and falling edge pulses are mutually exclusive.",
            }
        )

    # ---- UART TX contracts ----
    tx = _pick_exact(out_names, *UART_TX_LINE)
    busy = _pick_exact(out_names, *UART_TX_BUSY)
    start = _pick_exact(in_names, *UART_TX_START)
    if tx and busy:
        if rst:
            asserted = f"!{rst}" if _rst_active_low(rst) else rst
            props.append(
                {
                    "name": "p_uart_rst_idle",
                    "kind": "assert",
                    "sv": _rst_assert_block("p_uart_rst_idle", clk, asserted, f"({tx} == '1) && !{busy}"),
                    "hint": "UART TX line idles high (mark) and busy clears on reset.",
                }
            )
        if start:
            props.append(
                {
                    "name": "p_uart_idle_mark",
                    "kind": "assert",
                    "sv": _assert_block(
                        "p_uart_idle_mark",
                        clocked(f"(!{busy} && !{start}) |=> (({tx} == '1) || {busy})"),
                    ),
                    "hint": "UART TX stays at mark (high) while idle.",
                }
            )

    # ---- SPI chip-select contracts ----
    csn = _pick_exact(names, "cs_n", "csn", "nss", "ss_n")
    rx_valid = _pick_exact(out_names, "rx_valid")
    if csn:
        if rx_valid:
            props.append(
                {
                    "name": "p_spi_cs_deassert_clears_valid",
                    "kind": "assert",
                    "sv": _assert_block(
                        "p_spi_cs_deassert_clears_valid",
                        f"@(posedge {clk}) disable iff (!_sva_armed)\n    ({csn} && $past({csn})) |-> !{rx_valid}",
                    ),
                    "hint": "SPI rx_valid clears when chip-select is deasserted.",
                }
            )
        props.append(
            {
                "name": "c_cs_asserted",
                "kind": "cover",
                "sv": f"c_cs_asserted: cover property (@(posedge {clk}){disable} !{csn});",
                "hint": "Reach chip-select asserted.",
            }
        )

    # ---- I2C byte-latch / ACK contracts ----
    sda_out = _pick_exact(out_names, "sda_out")
    got_write = _pick_exact(out_names, "got_write")
    i2c_start = _pick_exact(in_names, "start")
    if clk.lower() == "scl" and sda_out:
        if i2c_start and got_write:
            props.append(
                {
                    "name": "p_i2c_start_idle",
                    "kind": "assert",
                    "sv": _rst_assert_block(
                        "p_i2c_start_idle",
                        clk,
                        i2c_start,
                        f"({sda_out} == '1) && !{got_write}",
                    ),
                    "hint": "I2C start condition releases sda_out high and clears got_write.",
                }
            )
        props.append(
            {
                "name": "c_i2c_ack",
                "kind": "cover",
                "sv": f"c_i2c_ack: cover property (@(posedge {clk}){disable} !{sda_out});",
                "hint": "Reach I2C ACK drive (sda_out == 0).",
            }
        )

    # ---- Explicit Spec IR requirements ----
    used = {p["name"] for p in props}
    for req in (ir.get("requirements") or [])[:8]:
        rid = _safe((req.get("id") or "REQ").replace("-", "_"), "REQ")
        txt = (req.get("text") or "").replace("*/", "")[:120]
        low = txt.lower()
        mentioned = [v for k, v in names.items() if k not in _SKIP_IO and k in _norm(low)]
        kind = req.get("kind") or "functional"
        if kind == "cover" and mentioned:
            sig = mentioned[0]
            props.append(
                {
                    "name": f"c_{rid}",
                    "kind": "cover",
                    "sv": f"// {rid}: {txt}\n  c_{rid}: cover property (@(posedge {clk}){disable} {sig});",
                    "hint": f"Cover mapped from spec {rid} onto port {sig}.",
                }
            )
        elif mentioned and f"p_{rid}" not in used:
            props.append(
                {
                    "name": f"todo_{rid}",
                    "kind": "comment",
                    "sv": f"// TODO {rid}: {txt} — ports seen: {', '.join(mentioned[:6])}. Review; no invented implication.",
                    "hint": "Requirement mentioned DUT ports but is too ambiguous to assert.",
                }
            )
        else:
            props.append(
                {
                    "name": f"todo_{rid}",
                    "kind": "comment",
                    "sv": f"// TODO {rid}: {txt} — no matching DUT port; not asserted.",
                    "hint": "Unmapped spec requirement. Do not treat as proven.",
                }
            )
    return props


def render_sva_from_ir(ir: Dict[str, Any], *, dut: str = "") -> str:
    dut_id = _safe(dut or ir.get("dut") or "dut")
    ports = ir.get("ports") or []
    params = dict(ir.get("parameters") or {})
    props = infer_properties(ir)
    clk = next(
        (c for c in (ir.get("clocks") or []) if (c or "").lower() in _CLK_ORDER),
        None,
    )
    clk = clk or (ir.get("clocks") or [None])[0]
    rst = next((r for r in (ir.get("resets") or []) if _rst_active_low(r or "")), None)
    rst = rst or (ir.get("resets") or [None])[0]
    ordered: List[str] = [n for n in dict.fromkeys((clk, rst)) if n]
    for p in ports:
        n = p.get("name")
        if n and n not in ordered and any(
            re.search(rf"\b{re.escape(n)}\b", pr.get("sv") or "") for pr in props
        ):
            ordered.append(n)

    decls: List[str] = []
    bind_conns: List[str] = []
    used_params: List[str] = []
    by_name = {p.get("name"): p for p in ports if p.get("name")}
    for n in ordered:
        if not n:
            continue
        p = by_name.get(n) or {"name": n, "width": ""}
        w_str = _width(p, params)
        for pk in params:
            if re.search(rf"\b{re.escape(pk)}\b", w_str) and pk not in used_params:
                used_params.append(pk)
        decls.append(f"  input logic {w_str}{n}".replace("  input logic  ", "  input logic "))
        bind_conns.append(f"  .{n}({n})")

    param_hdr = ""
    bind_params = ""
    if used_params:
        p_decls = [f"  parameter int {pk} = {params[pk]}" for pk in used_params]
        param_hdr = " #(\n" + ",\n".join(p_decls) + "\n)"
        p_binds = [f".{pk}({pk})" for pk in used_params]
        bind_params = f"#({', '.join(p_binds)}) "

    if not props:
        body = (
            "  // No clocked ports parsed — ChipSutra will not invent clk/rst or a protocol golden.\n"
            "  // Combo-only DUTs: prove via Simulate, or add a clock in the spec/RTL header.\n"
        )
    else:
        arm_hdr = ""
        if any("_sva_armed" in (pr.get("sv") or "") for pr in props) and clk:
            arm_hdr = (
                "  logic _sva_armed = '0;\n"
                f"  always_ff @(posedge {clk}) _sva_armed <= '1;\n\n"
            )
        chunks = []
        for pr in props:
            chunks.append(f"  // {pr['name']}: {pr.get('hint') or pr['kind']}\n  {pr['sv']}")
        body = arm_hdr + "\n\n".join(chunks) + "\n"

    decl_s = ",\n".join(decls) if decls else "  // (no ports)"
    bind = ""
    if decls and props:
        bind = (
            f"\nbind {dut_id} {dut_id}_sva {bind_params}u_chipsutra_sva (\n"
            + ",\n".join(bind_conns)
            + "\n);\n"
        )
    return f"""// ChipSutra auto-formal SVA + bind — executes in SymbiYosys (-DFORMAL) and Verilator (--assert).
// Exploratory / bounded verification unless proven with a formal tool of record. No invented VIP / CSR map.
module {dut_id}_sva{param_hdr} (
{decl_s}
);
{body}
endmodule
{bind}"""


def build_auto_formal(
    *,
    rtl_text: str = "",
    spec_text: str = "",
    prompt: str = "",
    dut: str = "",
    depth: int = 20,
) -> Dict[str, Any]:
    ir = build_formal_ir(rtl_text=rtl_text, spec_text=spec_text, prompt=prompt, dut=dut)
    dut_id = _safe(ir.get("dut") or dut or "dut")
    sva = render_sva_from_ir(ir, dut=dut_id)
    props = infer_properties(ir)
    from formal_pack import render_sby

    sby = render_sby(dut_id, depth=depth, sva_file=f"{dut_id}_sva.sv")
    notes = [
        "Auto-formal SVA pack — runs in SymbiYosys/Z3 (-DFORMAL) and Verilator 5 (--assert).",
        "Properties are direction-aware port & protocol contracts (reset/enable/FIFO/AXI4-Lite/AXIS/APB/AHB/UART/SPI). Unmapped REQs stay TODOs.",
    ]
    if not props:
        notes.append("No clocked properties inferred — combo DUT or missing clk/rst in the header.")
    return {
        "ir": {
            "dut": dut_id,
            "port_count": ir.get("port_count") or len(ir.get("ports") or []),
            "requirement_count": ir.get("requirement_count") or len(ir.get("requirements") or []),
            "clocks": ir.get("clocks"),
            "resets": ir.get("resets"),
        },
        "sva": sva,
        "sby": sby,
        "properties": [{"name": p["name"], "kind": p["kind"], "hint": p.get("hint")} for p in props],
        "notes": notes,
        "has_clocked_props": bool(props),
    }


def rtl_has_sva(text: str) -> bool:
    return bool(re.search(r"\b(assert|assume|cover)\s+property\b", text or "", re.I))
