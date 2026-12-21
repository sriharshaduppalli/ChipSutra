"""Merge a spec contract with an RTL contract and report where they disagree.

The RTL is the design under test, so ports, parameters, measured reset style and
interface bindings come from it. Intent (requirements, verification items, non-functional targets,
ambiguities, timing) comes from the spec. Each disagreement becomes a finding;
port names that do not line up at all are `unbound` (a binding problem, not yet
a contradiction).
"""
from __future__ import annotations

import copy
from dataclasses import replace
from typing import Any, Dict, List, Optional

from core.pin_roles import BIT_PERIOD_PARAMS
from dv.contract.schema import Contract, Design, Finding
from spec_trace import bit_period_check, reset_style_finding

_MAX_LISTED = 6


def _names(items: List[str]) -> str:
    shown = ", ".join(f"`{n}`" for n in items[:_MAX_LISTED])
    return shown + (f" and {len(items) - _MAX_LISTED} more" if len(items) > _MAX_LISTED else "")


def port_finding(spec: Contract, rtl: Contract) -> Optional[Finding]:
    if not spec.ports:
        return None
    conflicts: List[str] = []
    missing: List[str] = []
    for sp in spec.ports:
        rp = rtl.port(sp.name)
        if rp is None:
            missing.append(sp.name)
            continue
        if sp.direction != rp.direction:
            conflicts.append(f"`{sp.name}` is {sp.direction} in the spec but {rp.direction} in the RTL")
        if isinstance(sp.bits, int) and isinstance(rp.bits, int) and sp.bits != rp.bits:
            conflicts.append(f"`{sp.name}` is {sp.bits} bit(s) in the spec but {rp.bits} in the RTL")
    matched = len(spec.ports) - len(missing)
    extra = [p.name for p in rtl.ports if spec.port(p.name) is None]
    if conflicts:
        detail = "; ".join(conflicts[:_MAX_LISTED])
        if missing:
            detail += f"; spec ports missing in the RTL: {_names(missing)}"
        return Finding("ports", "mismatch", detail)
    if missing and matched * 2 >= len(spec.ports):
        return Finding("ports", "mismatch", f"spec ports missing in the RTL: {_names(missing)}")
    if missing:
        return Finding(
            "ports",
            "unbound",
            f"only {matched} of {len(spec.ports)} spec port names appear in the RTL; "
            "bind the spec signals to RTL ports before comparing them",
        )
    detail = f"all {len(spec.ports)} spec ports found in the RTL with matching direction and width"
    if extra:
        detail += f"; RTL adds {_names(extra)}"
    return Finding("ports", "match", detail)


def reset_finding(spec: Contract, rtl: Contract) -> Optional[Finding]:
    if not spec.resets or not rtl.resets:
        return None
    f = reset_style_finding(spec.resets[0].style, rtl.resets[0].style, rtl.resets[0].name)
    return Finding(f["check"], f["status"], f["detail"]) if f else None


def bit_period_finding(spec: Contract, rtl: Contract) -> Optional[Finding]:
    f = bit_period_check({"clks_per_bit": spec.timing.clks_per_bit}, rtl.parameters, BIT_PERIOD_PARAMS)
    return Finding(f["check"], f["status"], f["detail"]) if f else None


def merged_interfaces(rtl: Contract, clks_per_bit: Optional[int], source: str) -> List[Dict[str, Any]]:
    """RTL interface bindings; a UART line with no bit period takes the spec's."""
    rows = [copy.deepcopy(r) for r in rtl.interfaces]
    if not clks_per_bit:
        return rows
    for row in rows:
        params = row.get("params") or {}
        if row.get("protocol") == "uart_line" and not params.get("clks_per_bit"):
            params.update(clks_per_bit=clks_per_bit, clks_per_bit_source=source or "specification")
            row["params"] = params
            row["notes"] = [n for n in row.get("notes") or [] if not str(n).startswith("bit period unknown")]
    return rows


def merge_contracts(spec: Optional[Contract], rtl: Optional[Contract]) -> Optional[Contract]:
    """One contract for the design under test, with spec/RTL findings attached."""
    if spec is None or rtl is None:
        return rtl or spec
    findings = [f for f in (port_finding(spec, rtl), reset_finding(spec, rtl), bit_period_finding(spec, rtl)) if f]

    clocks = list(rtl.clocks)
    if spec.timing.clk_hz and len(clocks) == 1:
        clocks = [replace(clocks[0], freq_hz=spec.timing.clk_hz)]
    timing = replace(spec.timing)
    if not timing.clks_per_bit and rtl.timing.clks_per_bit:
        timing.clks_per_bit = rtl.timing.clks_per_bit
        timing.clks_per_bit_source = rtl.timing.clks_per_bit_source

    return Contract(
        origin="merged",
        design=Design(
            name=rtl.design.name,
            kind=rtl.design.kind if rtl.design.kind != "unknown" else spec.design.kind,
            protocol=rtl.design.protocol if rtl.design.protocol != "generic" else spec.design.protocol,
        ),
        ports=list(rtl.ports),
        parameters=dict(rtl.parameters),
        clocks=clocks,
        resets=list(rtl.resets),
        requirements=list(spec.requirements),
        verification_items=list(spec.verification_items),
        non_functional=list(spec.non_functional),
        ambiguities=list(spec.ambiguities),
        timing=timing,
        interfaces=merged_interfaces(rtl, timing.clks_per_bit, timing.clks_per_bit_source),
        findings=findings,
        provenance={**spec.provenance, **rtl.provenance},
    )
