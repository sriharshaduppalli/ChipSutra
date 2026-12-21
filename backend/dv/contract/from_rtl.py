"""Verification contract from RTL.

Ports, parameters, clock, reset (with the style measured from the sensitivity
lists), protocol, a coarse design kind and the interface-library bindings. Nothing about intended behaviour is
read from the RTL: that would make any oracle built on it a copy of the
implementation.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from core.pin_roles import BIT_PERIOD_PARAMS
from dv.contract.schema import Clock, Contract, Design, Port, Reset, Timing, line_ref, text_digest
from rtl_ports import extract_modules
from spec_trace import rtl_reset_style
from tb_skeleton import classify_ports

logger = logging.getLogger("chipsutra.dv.contract")


def _kind(rtl: str, module: dict, has_clock: bool) -> str:
    try:
        from rtl_ir import extract_rtl_ir

        ir = extract_rtl_ir(rtl, [module])
    except Exception:
        ir = {}
    if not has_clock and not ir.get("always_ff"):
        return "combinational"
    if ir.get("fsm_states"):
        return "fsm"
    return "unknown"


def _protocol(rtl: str, module: dict) -> str:
    try:
        from dv_planner import classify_dut

        return str(classify_dut([module], rtl_text=rtl).get("protocol") or "generic")
    except Exception:
        return "generic"


def _interfaces(module: dict, clks_per_bit: Optional[int], src: str) -> List[Dict[str, Any]]:
    try:
        from dv.interfaces import bind_interfaces

        rows = bind_interfaces(module, clks_per_bit=clks_per_bit).rows()
    except Exception as exc:
        logger.warning("interface binding failed for %s: %s", module.get("name"), type(exc).__name__)
        return []
    for row in rows:
        row["src"] = src
    return rows


def contract_from_rtl(rtl: str, *, top: str = "", file_name: str = "") -> Optional[Contract]:
    """Contract for the named (or first) module with ports, or None."""
    mods = [m for m in extract_modules(rtl or "") if m.get("ports")]
    if not mods:
        return None
    module = next((m for m in mods if top and m.get("name") == top), mods[0])
    lines = (rtl or "").split("\n")
    prefix = f"rtl:{file_name}" if file_name else "rtl"

    roles = classify_ports(module.get("ports") or [])
    clk = (roles.get("clk") or {}).get("name") or ""
    rst = (roles.get("rst") or {}).get("name") or ""
    ports = [
        Port(
            name=p["name"],
            direction=(p.get("direction") or "").lower(),
            width=p.get("width") or "",
            bits=p.get("bits") if isinstance(p.get("bits"), int) and p.get("bits") > 0 else None,
            role="clock" if p["name"] == clk else "reset" if p["name"] == rst else "",
            src=line_ref(lines, p["name"], prefix),
        )
        for p in module.get("ports") or []
        if p.get("name")
    ]
    params = dict(module.get("parameters") or {})

    timing = Timing()
    upper = {str(k).upper(): (k, v) for k, v in params.items()}
    for name in BIT_PERIOD_PARAMS:
        if name in upper and isinstance(upper[name][1], int) and upper[name][1] > 0:
            timing.clks_per_bit = upper[name][1]
            timing.clks_per_bit_source = f"RTL parameter {upper[name][0]}"
            break

    return Contract(
        origin="rtl",
        design=Design(name=module.get("name") or "dut", kind=_kind(rtl, module, bool(clk)), protocol=_protocol(rtl, module)),
        ports=ports,
        parameters=params,
        clocks=[Clock(name=clk, src=line_ref(lines, clk, prefix))] if clk else [],
        resets=(
            [
                Reset(
                    name=rst,
                    active="low" if roles.get("active_low_reset") else "high",
                    style=rtl_reset_style(rtl, rst),
                    src=line_ref(lines, rst, prefix),
                )
            ]
            if rst
            else []
        ),
        timing=timing,
        interfaces=_interfaces(module, timing.clks_per_bit, prefix),
        provenance={"rtl_sha256": text_digest(rtl), "rtl_extractor": "rtl_ports"},
    )
