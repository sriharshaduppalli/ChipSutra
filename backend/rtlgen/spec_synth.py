"""Deterministic spec-table-to-RTL leaf bundle & translation ledger (`M5`).

Orchestrates all zero-LLM generators (`csr_gen`, `addr_decode_gen`,
`irq_ctrl_gen`, `fsm_gen`, and CDC template matching) over a `ParsedSpecDoc`
from `spec_nlp.py` so every structured spec table produces verified leaf RTL,
an oracle-isolated TB, compact port stubs for the top wrapper, and an explicit
`translation_ledger` tracking what was implemented deterministically vs what
remains for custom LLM synthesis.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from rtlgen.addr_decode_gen import (
    extract_address_slots,
    render_apb_addr_decode_rtl,
    render_apb_addr_decode_tb,
)
from rtlgen.csr_gen import (
    extract_register_specs,
    render_apb_csr_rtl,
    render_apb_csr_tb,
)
from rtlgen.fsm_gen import (
    detect_cdc_templates,
    extract_fsm_states,
    render_fsm_rtl,
    render_fsm_tb,
)
from rtlgen.irq_ctrl_gen import (
    extract_irq_sources,
    render_irq_ctrl_rtl,
    render_irq_ctrl_tb,
)
from spec_nlp import ParsedSpecDoc, parse_spec_doc

_MODULE_HEADER_RE = re.compile(
    r"(^\s*module\s+[A-Za-z_][A-Za-z0-9_$]*\s*(?:#\s*\(.*?\)\s*)?\(.*?\)\s*;)",
    re.MULTILINE | re.DOTALL,
)


def extract_module_port_stubs(rtl_text: str) -> str:
    """Return compact `module ... (...); endmodule` stubs without leaf bodies."""
    stubs = [f"{m.group(1).strip()}\nendmodule" for m in _MODULE_HEADER_RE.finditer(rtl_text or "")]
    return "\n\n".join(stubs)


def synthesize_deterministic_spec_leaves(
    spec_text_or_doc: str | ParsedSpecDoc,
    *,
    top_name: str = "dut",
    sideband_csr: bool = True,
) -> Dict[str, Any]:
    """Synthesize all table-driven RTL leaves and build the translation ledger."""
    doc = spec_text_or_doc if isinstance(spec_text_or_doc, ParsedSpecDoc) else parse_spec_doc(spec_text_or_doc)
    base = re.sub(r"[^A-Za-z0-9_]", "_", (top_name or "dut")).strip("_") or "dut"

    leaves: List[Dict[str, Any]] = []
    claimed_kinds: List[str] = []

    regs = extract_register_specs(doc)
    if regs:
        nm = f"{base}_csr_bank"
        leaves.append(
            {
                "id": f"det:csr:{nm}",
                "name": nm,
                "kind": "registers",
                "engine": "csr_gen",
                "rtl": render_apb_csr_rtl(nm, regs, sideband=sideband_csr),
                "tb_sv": render_apb_csr_tb(nm, regs),
                "items": len(regs),
            }
        )
        claimed_kinds.append("registers")

    slots = extract_address_slots(doc)
    if slots:
        nm = f"{base}_addr_decode"
        leaves.append(
            {
                "id": f"det:addr_decode:{nm}",
                "name": nm,
                "kind": "address_map",
                "engine": "addr_decode_gen",
                "rtl": render_apb_addr_decode_rtl(nm, slots),
                "tb_sv": render_apb_addr_decode_tb(nm, slots),
                "items": len(slots),
            }
        )
        claimed_kinds.append("address_map")

    irq_w, irq_srcs = extract_irq_sources(doc)
    if irq_srcs:
        nm = f"{base}_irq_ctrl"
        leaves.append(
            {
                "id": f"det:irq_ctrl:{nm}",
                "name": nm,
                "kind": "interrupts",
                "engine": "irq_ctrl_gen",
                "rtl": render_irq_ctrl_rtl(nm, irq_w, irq_srcs),
                "tb_sv": render_irq_ctrl_tb(nm, irq_w, irq_srcs),
                "items": len(irq_srcs),
            }
        )
        claimed_kinds.append("interrupts")

    states = extract_fsm_states(doc)
    if len(states) >= 2:
        nm = f"{base}_fsm"
        leaves.append(
            {
                "id": f"det:fsm:{nm}",
                "name": nm,
                "kind": "fsm",
                "engine": "fsm_gen",
                "rtl": render_fsm_rtl(nm, states),
                "tb_sv": render_fsm_tb(nm, states),
                "items": len(states),
            }
        )
        claimed_kinds.append("fsm")

    cdc_templates = detect_cdc_templates(doc)
    if cdc_templates:
        claimed_kinds.append("cdc")

    table_kinds = sorted({t.kind for t in doc.tables if t.kind in ("registers", "address_map", "interrupts", "fsm")})
    unimplemented_kinds = [k for k in table_kinds if k not in claimed_kinds]
    leaf_rtl = "\n\n".join(lf["rtl"].strip() for lf in leaves)
    port_stubs = extract_module_port_stubs(leaf_rtl)

    ledger: Dict[str, Any] = {
        "spec_hash": doc.spec_hash,
        "implemented_kinds": sorted(set(claimed_kinds)),
        "table_kinds_present": table_kinds,
        "unimplemented_table_kinds": unimplemented_kinds,
        "deterministic_leaf_count": len(leaves),
        "deterministic_leaves": [
            {"id": lf["id"], "name": lf["name"], "kind": lf["kind"], "engine": lf["engine"], "items": lf["items"]}
            for lf in leaves
        ],
        "cdc_templates": cdc_templates,
        "tables_fully_translated": len(unimplemented_kinds) == 0,
    }

    return {
        "leaves": leaves,
        "leaf_rtl": leaf_rtl,
        "port_stubs": port_stubs,
        "cdc_templates": cdc_templates,
        "ledger": ledger,
    }
