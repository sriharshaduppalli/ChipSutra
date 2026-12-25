"""Verification contract from a natural-language specification.

Rule-based layer only: everything here comes from `spec_ir`, so each entry is
something the spec states. Fields the rules cannot read (behaviour,
transactions, latency, coverage bins) stay empty instead of being guessed.
"""
from __future__ import annotations

from typing import Any, Dict, List

from bench_claim import spec_dut_name, spec_width
from dv.contract.schema import (
    REQUIREMENT_KINDS,
    Ambiguity,
    Clock,
    Contract,
    Design,
    NonFunctional,
    Port,
    Requirement,
    Reset,
    Timing,
    VerificationItem,
    line_ref,
    text_digest,
)
from spec_ir import extract_spec_ir
from tb_skeleton import classify_ports

_CLOCK_WORDS = ("clock", "clk", "posedge", "rising edge", "cycle")


def _text_ref(lines: List[str], text: str) -> str:
    snippet = (text or "").strip()[:24]
    if snippet:
        for i, line in enumerate(lines, start=1):
            if snippet in line:
                return f"spec:L{i}"
    return "spec"


def _protocol(ports: List[Dict[str, Any]]) -> str:
    if not ports:
        return "generic"
    try:
        from dv_planner import classify_dut

        return str(classify_dut([{"name": "dut", "ports": ports, "parameters": {}}]).get("protocol") or "generic")
    except Exception:
        return "generic"


def _ambiguities(ir: Dict[str, Any], blob: str, contract: Contract) -> List[Ambiguity]:
    out: List[Ambiguity] = []

    def add(question: str, default: str, blocking: bool, src: str = "spec") -> None:
        out.append(Ambiguity(id=f"AMB-{len(out) + 1}", question=question, default=default, blocking=blocking, src=src))

    low = blob.lower()
    if contract.ports and not contract.clocks and any(w in low for w in _CLOCK_WORDS):
        add("The spec mentions a clock but lists no clock port. Is the design combinational?", "combinational", False)
    style = (ir.get("reset_style") or {}).get("kind")
    if contract.resets:
        rst = contract.resets[0]
        if style == "mixed":
            add(
                f"The spec calls reset `{rst.name}` both synchronous and asynchronous. Which is it?",
                "",
                True,
            )
        elif not style:
            add(f"Is reset `{rst.name}` synchronous or asynchronous?", "sync", False)
        if not (ir.get("reset_style") or {}).get("active"):
            add(f"Is reset `{rst.name}` active-low or active-high?", rst.active, False)
    note = (ir.get("timing") or {}).get("note")
    if note:
        add(f"Timing is inconsistent: {note}. Which value is correct?", "stated clocks per bit", True)
    sym_widths = ir.get("symbolic_widths") or {}
    if sym_widths:
        pairs = ", ".join(f"`{k}`={v}" for k, v in sym_widths.items())
        add(
            f"Symbolic port width(s) need concrete bit widths or parameter defaults: {pairs}.",
            "",
            True,
        )
    return out


def contract_from_spec(text: str, *, prompt: str = "") -> Contract:
    """Contract for a specification; ports may be empty when the spec has none."""
    blob = f"{prompt or ''}\n{text or ''}".strip()
    lines = blob.split("\n")
    ir = extract_spec_ir(text or "", prompt=prompt or "")

    port_dicts: List[Dict[str, Any]] = []
    for p in ir.get("ports") or []:
        name = (p.get("name") or "").strip()
        direction = (p.get("direction") or "").lower()
        if not name or direction not in ("input", "output", "inout"):
            continue
        width, bits = spec_width(p.get("width") or "")
        port_dicts.append({"name": name, "direction": direction, "width": width, "bits": bits})
    roles = classify_ports(port_dicts)
    clk = (roles.get("clk") or {}).get("name") or ""
    rst = (roles.get("rst") or {}).get("name") or ""

    ports = [
        Port(
            name=p["name"],
            direction=p["direction"],
            width=p["width"],
            bits=p["bits"],
            role="clock" if p["name"] == clk else "reset" if p["name"] == rst else "",
            src=line_ref(lines, p["name"], "spec"),
        )
        for p in port_dicts
    ]

    tm = ir.get("timing") or {}
    timing = Timing(
        clk_hz=tm.get("clk_hz"),
        baud=tm.get("baud"),
        clks_per_bit=tm.get("clks_per_bit"),
        clks_per_bit_source=str(tm.get("clks_per_bit_source") or ""),
        note=str(tm.get("note") or ""),
    )
    clocks = [Clock(name=clk, freq_hz=timing.clk_hz, src=line_ref(lines, clk, "spec"))] if clk else []
    rs = ir.get("reset_style") or {}
    resets = []
    if rst:
        resets.append(
            Reset(
                name=rst,
                active=rs.get("active") or ("low" if roles.get("active_low_reset") else "high"),
                style=rs.get("kind") or "",
                src=line_ref(lines, rst, "spec"),
            )
        )

    requirements: List[Requirement] = []
    non_functional: List[NonFunctional] = []
    for r in ir.get("requirements") or []:
        rid = str(r.get("id") or f"REQ-{len(requirements) + 1}")
        kind = r.get("kind") if r.get("kind") in REQUIREMENT_KINDS else "other"
        req_text = str(r.get("text") or "")
        src = _text_ref(lines, req_text)
        requirements.append(Requirement(id=rid, kind=kind, text=req_text, src=src))
        if kind in ("power", "area"):
            non_functional.append(
                NonFunctional(id=f"NF-{len(non_functional) + 1}", kind=kind, text=req_text, src=src)
            )
    items = [
        VerificationItem(
            id=str(v.get("id") or f"VER-{i}"),
            text=str(v.get("text") or ""),
            src=_text_ref(lines, str(v.get("text") or "")),
        )
        for i, v in enumerate(ir.get("verification_items") or [], start=1)
    ]

    kind = "combinational" if ports and not clk else "unknown"
    contract = Contract(
        origin="spec",
        design=Design(name=spec_dut_name(text or "", prompt=prompt or ""), kind=kind, protocol=_protocol(port_dicts)),
        ports=ports,
        clocks=clocks,
        resets=resets,
        requirements=requirements,
        verification_items=items,
        non_functional=non_functional,
        timing=timing,
        provenance={"spec_sha256": text_digest(blob), "spec_extractor": f"spec_ir {ir.get('version')}"},
    )
    contract.ambiguities = _ambiguities(ir, blob, contract)
    return contract
