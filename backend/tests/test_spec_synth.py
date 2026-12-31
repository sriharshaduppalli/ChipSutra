"""Tests for deterministic spec-leaf synthesis & translation ledger (`rtlgen.spec_synth`)."""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
MAS_DIR = BACKEND.parent / "docs" / "mas_examples"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from rtlgen.spec_synth import extract_module_port_stubs, synthesize_deterministic_spec_leaves


def test_ip_spi_synthesizes_csr_and_fsm_with_port_stubs():
    spec = (MAS_DIR / "02_ip_apb_spi_master_8.md").read_text(encoding="utf-8")
    out = synthesize_deterministic_spec_leaves(spec, top_name="apb_spi_master_8")
    names = {lf["name"] for lf in out["leaves"]}
    assert "apb_spi_master_8_csr_bank" in names
    assert "apb_spi_master_8_fsm" in names
    assert out["ledger"]["tables_fully_translated"] is True
    # Port stubs contain headers only (no always_ff/always_comb bodies)
    assert "module apb_spi_master_8_csr_bank" in out["port_stubs"]
    assert "always_ff" not in out["port_stubs"]
    assert len(out["port_stubs"]) < len(out["leaf_rtl"]) * 0.6


def test_soc_synthesizes_addr_decode_irq_ctrl_and_cdc():
    spec = (MAS_DIR / "04_soc_mini_periph_soc_top.md").read_text(encoding="utf-8")
    out = synthesize_deterministic_spec_leaves(spec, top_name="mini_periph_soc_top")
    names = {lf["name"] for lf in out["leaves"]}
    assert "mini_periph_soc_top_addr_decode" in names
    assert "mini_periph_soc_top_irq_ctrl" in names
    assert "cdc_reset_sync" in out["cdc_templates"]
    assert out["ledger"]["tables_fully_translated"] is True


def test_extract_module_port_stubs_compact():
    rtl = (
        "module foo(input logic a, output logic b);\n"
        "  assign b = ~a;\n"
        "endmodule\n"
    )
    stub = extract_module_port_stubs(rtl)
    assert "module foo(input logic a, output logic b);" in stub
    assert "assign b = ~a;" not in stub
    assert stub.endswith("endmodule")
