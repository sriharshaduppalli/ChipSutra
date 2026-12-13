"""Deterministic formal properties from RTL ports and/or spec IR.

No LLM. No invented clocks, VIP, or CSR maps. Unmapped requirements stay
comments — never tautological `1'b1` asserts labeled as the requirement.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from rtl_ports import extract_modules
from spec_ir import extract_spec_ir

_CLK = {"clk", "clock", "aclk", "pclk", "hclk", "sclk"}
_RST_N = {"rst_n", "rstn", "reset_n", "aresetn", "presetn", "hresetn"}
_RST_P = {"rst", "reset"}
_HOLD = ("count", "q", "out", "data", "dout", "rd_data", "qout")
_SKIP_IO = _CLK | _RST_N | _RST_P


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def _safe(s: str, fallback: str = "dut") -> str:
    out = re.sub(r"[^A-Za-z0-9_]", "_", (s or fallback).strip()) or fallback
    if out[0].isdigit():
        out = f"d_{out}"
    return out[:48]


def _width(p: dict) -> str:
    w = (p.get("width") or "").strip()
    return f"{w} " if w else ""


def _pick(names: Dict[str, str], *needles: str) -> Optional[str]:
    for n in needles:
        if n in names:
            return names[n]
    for n in needles:
        for k, v in names.items():
            if n in k:
                return v
    return None


def ir_from_module(mod: Optional[dict]) -> Dict[str, Any]:
    mod = mod or {}
    ports = [p for p in (mod.get("ports") or []) if p.get("name")]
    clocks = [p["name"] for p in ports if p["name"].lower() in _CLK]
    resets = [p["name"] for p in ports if p["name"].lower() in (_RST_N | _RST_P)]
    return {
        "dut": mod.get("name") or "dut",
        "ports": ports,
        "clocks": clocks,
        "resets": resets,
        "requirements": [],
        "source": "rtl",
    }


def merge_formal_ir(*irs: Dict[str, Any], dut: str = "") -> Dict[str, Any]:
    ports: List[dict] = []
    seen = set()
    clocks: List[str] = []
    resets: List[str] = []
    reqs: List[dict] = []
    name = dut
    for ir in irs:
        if not ir:
            continue
        name = name or ir.get("dut") or ""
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
    return (rst or "").lower() in _RST_N or (rst or "").lower().endswith("_n")


def infer_properties(ir: Dict[str, Any]) -> List[Dict[str, str]]:
    """Port-name contracts only. Empty if there is no clock to sample."""
    ports = ir.get("ports") or []
    names = {(p.get("name") or "").lower(): p["name"] for p in ports if p.get("name")}
    clk = next((c for c in (ir.get("clocks") or []) if (c or "").lower() in ("clk", "aclk", "pclk")), None)
    clk = clk or (ir.get("clocks") or [None])[0] or _pick(names, "clk", "aclk", "pclk", "hclk", "sclk", "clock")
    rst = next((r for r in (ir.get("resets") or []) if (r or "").lower() in _RST_N), None)
    rst = rst or (ir.get("resets") or [None])[0] or _pick(names, *tuple(_RST_N), *tuple(_RST_P))
    if not clk:
        return []

    disable = ""
    if rst:
        disable = f" disable iff (!{rst})" if _rst_active_low(rst) else f" disable iff ({rst})"

    def clocked(body: str, use_disable: bool = True) -> str:
        iff = disable if use_disable and disable else ""
        return f"@(posedge {clk}){iff}\n    {body}"

    props: List[Dict[str, str]] = []

    if rst:
        released = rst if _rst_active_low(rst) else f"!{rst}"
        asserted = f"!{rst}" if _rst_active_low(rst) else rst
        props.append(
            {
                "name": "a_reset_released",
                "kind": "assume",
                "sv": f"assume property (@(posedge {clk}) ##[0:8] {released});",
                "hint": "BMC environment: leave reset within 8 cycles. Review polarity.",
            }
        )
        props.append(
            {
                "name": "c_out_of_reset",
                "kind": "cover",
                "sv": f"cover property (@(posedge {clk}) {released});",
                "hint": "Reachability: reset deasserted.",
            }
        )
        held = _pick(names, *(_HOLD))
        if held:
            props.append(
                {
                    "name": "p_rst_clears",
                    "kind": "assert",
                    "sv": (
                        f"property p_rst_clears;\n"
                        f"    @(posedge {clk}) {asserted} |=> ({held} == '0);\n"
                        f"  endproperty\n"
                        f"  assert property (p_rst_clears);"
                    ),
                    "hint": f"After reset, {held} is zero. Disable if the DUT resets to another constant.",
                }
            )

    en = _pick(names, "enable", "en")
    held = _pick(names, *(_HOLD))
    if en and held:
        props.append(
            {
                "name": "p_hold_when_disabled",
                "kind": "assert",
                "sv": (
                    f"property p_hold_when_disabled;\n"
                    f"    {clocked(f'!{en} |=> $stable({held})')};\n"
                    f"  endproperty\n"
                    f"  assert property (p_hold_when_disabled);"
                ),
                "hint": f"{held} is stable while {en} is low.",
            }
        )
        props.append(
            {
                "name": "c_enable_high",
                "kind": "cover",
                "sv": f"cover property (@(posedge {clk}) {en});",
                "hint": f"Reach {en}==1 after reset.",
            }
        )

    wr = _pick(names, "wr_en", "wen", "write", "push")
    rd = _pick(names, "rd_en", "ren", "read", "pop")
    cnt = _pick(names, "count", "lvl", "occupancy")
    if wr and rd and cnt:
        props.append(
            {
                "name": "p_idle_holds_count",
                "kind": "assert",
                "sv": (
                    f"property p_idle_holds_count;\n"
                    f"    {clocked(f'!{wr} && !{rd} |=> $stable({cnt})')};\n"
                    f"  endproperty\n"
                    f"  assert property (p_idle_holds_count);"
                ),
                "hint": "FIFO/level is stable when neither write nor read is requested.",
            }
        )
    empty = _pick(names, "empty")
    full = _pick(names, "full")
    if empty and full:
        props.append(
            {
                "name": "p_not_empty_and_full",
                "kind": "assert",
                "sv": (
                    f"property p_not_empty_and_full;\n"
                    f"    {clocked(f'!({empty} && {full})')};\n"
                    f"  endproperty\n"
                    f"  assert property (p_not_empty_and_full);"
                ),
                "hint": "Typical FIFO: empty and full are mutex. Review if DEPTH==0.",
            }
        )

    valid = _pick(names, "valid", "tvalid", "m_axis_tvalid", "s_axis_tvalid")
    ready = _pick(names, "ready", "tready", "m_axis_tready", "s_axis_tready")
    if valid and ready:
        props.append(
            {
                "name": "p_valid_held",
                "kind": "assert",
                "sv": (
                    f"property p_valid_held;\n"
                    f"    {clocked(f'{valid} && !{ready} |=> {valid}')};\n"
                    f"  endproperty\n"
                    f"  assert property (p_valid_held);"
                ),
                "hint": "Valid stays high until ready (AXI-Stream / ready-valid). Skip if the DUT may drop valid.",
            }
        )

    psel = _pick(names, "psel", "PSEL")
    penable = _pick(names, "penable", "PENABLE")
    if psel and penable:
        props.append(
            {
                "name": "p_apb_setup_to_access",
                "kind": "assert",
                "sv": (
                    f"property p_apb_setup_to_access;\n"
                    f"    {clocked(f'{psel} && !{penable} |=> ({penable} || !{psel})')};\n"
                    f"  endproperty\n"
                    f"  assert property (p_apb_setup_to_access);"
                ),
                "hint": "APB setup cycle is followed by access or abort. No invented PADDR map.",
            }
        )

    csn = _pick(names, "cs_n", "csn", "nss", "ss_n")
    if csn:
        props.append(
            {
                "name": "c_cs_asserted",
                "kind": "cover",
                "sv": f"cover property (@(posedge {clk}) !{csn});",
                "hint": "Reach chip-select asserted. No SPI golden.",
            }
        )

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
                    "sv": f"// {rid}: {txt}\n  cover property (@(posedge {clk}) {sig});",
                    "hint": f"Cover mapped from spec {rid} onto port {sig}.",
                }
            )
        elif mentioned and f"p_{rid}" not in used:
            # Spec text named real ports but we cannot synthesize a legal implication.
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
    props = infer_properties(ir)
    clk = next((c for c in (ir.get("clocks") or []) if (c or "").lower() in ("clk", "aclk", "pclk")), None)
    clk = clk or (ir.get("clocks") or [None])[0]
    rst = next((r for r in (ir.get("resets") or []) if (r or "").lower() in _RST_N), None)
    rst = rst or (ir.get("resets") or [None])[0]
    used_names = {clk, rst}
    for pr in props:
        for p in ports:
            n = p.get("name")
            if n and re.search(rf"\b{re.escape(n)}\b", pr.get("sv") or ""):
                used_names.add(n)

    decls: List[str] = []
    bind_conns: List[str] = []
    by_name = {p.get("name"): p for p in ports if p.get("name")}
    ordered = []
    for n in (clk, rst):
        if n and n not in ordered:
            ordered.append(n)
    for n in used_names:
        if n and n not in ordered:
            ordered.append(n)
    for n in ordered:
        if not n:
            continue
        p = by_name.get(n) or {"name": n, "width": ""}
        decls.append(f"  input logic {_width(p)}{n};".replace("  input logic  ", "  input logic "))
        bind_conns.append(f"  .{n}({n})")

    if not props:
        body = (
            "  // No clocked ports parsed — ChipSutra will not invent clk/rst or a protocol golden.\n"
            "  // Combo-only DUTs: prove via Simulate, or add a clock in the spec/RTL header.\n"
        )
    else:
        chunks = []
        for pr in props:
            chunks.append(f"  // {pr['name']}: {pr.get('hint') or pr['kind']}\n  {pr['sv']}")
        body = "\n\n".join(chunks) + "\n"

    decl_s = "\n".join(decls) if decls else "  // (no ports)"
    bind = ""
    if decls and props:
        bind = (
            f"\nbind {dut_id} {dut_id}_sva u_chipsutra_sva (\n"
            + ",\n".join(bind_conns)
            + "\n);\n"
        )
    return f"""// ChipSutra auto-formal from parsed RTL / spec IR — exploratory, not sign-off.
// Bind is skipped under Verilator (`ifndef VERILATOR). No invented VIP / CSR map.
`ifndef VERILATOR
module {dut_id}_sva (
{decl_s}
);
{body}
endmodule
{bind}`endif
"""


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
        "Community BMC pack — SymbiYosys/Z3, not Jasper/VC Formal sign-off.",
        "Properties are port-name contracts (reset/enable/FIFO/handshake). Unmapped REQs stay TODOs.",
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
