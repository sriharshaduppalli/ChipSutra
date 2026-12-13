"""Spec IR → SVA + SymbiYosys pack. Conservative properties only.

Never invent clocks, ports, or protocol maps. CEX logs feed debug_classify.
"""
from __future__ import annotations

from typing import Any, Dict

from debug_classify import classify_log
from formal_props import build_auto_formal, render_sva_from_ir


def render_sva(ir: Dict[str, Any], *, dut: str = "dut") -> str:
    """Legal SVA + bind from parsed IR. No tautological REQ asserts."""
    return render_sva_from_ir(ir, dut=dut)


def render_sby(dut: str = "dut", *, depth: int = 20, sva_file: str = "properties.sv") -> str:
    return f"""[options]
mode bmc
depth {max(4, min(64, int(depth)))}

[engines]
smtbmc z3

[script]
read -sv {dut}.sv {sva_file}
prep -top {dut}

[files]
{dut}.sv
{sva_file}
"""


def build_formal_pack(
    spec_text: str = "",
    *,
    prompt: str = "",
    dut: str = "dut",
    depth: int = 20,
    rtl_text: str = "",
) -> Dict[str, Any]:
    return build_auto_formal(
        rtl_text=rtl_text,
        spec_text=spec_text,
        prompt=prompt,
        dut=dut,
        depth=depth,
    )


def classify_cex(sby_log: str = "", prior_sva: str = "") -> Dict[str, Any]:
    """Map a failing SBY log to debug templates (CEX → next debug step)."""
    classified = classify_log(sby_log or "", prior_code=prior_sva or "")
    classified["source"] = "formal_cex"
    if not classified.get("findings") and sby_log:
        classified["findings"] = [
            {
                "title": "Formal CEX",
                "severity": "error",
                "hint": "Open the CEX VCD, check reset polarity, then tighten the failing property.",
                "category": "formal",
            }
        ]
    return classified
