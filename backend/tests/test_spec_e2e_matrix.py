"""End-to-end multi-format specification regression matrix (6 input formats).

Proves ChipSutra handles:
  1. Markdown CSR + FSM + FIFO spec
  2. Prose-only behavioral spec (no tables) + LLM gap-fill
  3. DOCX spec with native OOXML `<w:tbl>` tables
  4. CMSIS-SVD `.svd` register spec
  5. Real vendor PDF (`tn15_spi_interface_specification.pdf`) when present locally
  6. Real multi-block TXT/ASCII spec (`sample_design_spec_ethernet.txt`) when present locally
"""
from __future__ import annotations

import io
import json
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from rtlgen.coverage_report import build_coverage_report
from rtlgen.reg_importers import detect_and_import_registers
from rtlgen.spec_ir import build_spec_ir_deterministic
from rtlgen.spec_ir_llm import enrich_spec_ir_with_llm
from rtlgen.spec_to_graph import build_graph_from_spec
from rtlgen.sva_gen import render_spec_checks_sv
from spec_ingest import load_spec_bundle

import os

_TN15_PDF = Path(os.environ.get("CHIPSUTRA_TN15_PDF", "")) if os.environ.get("CHIPSUTRA_TN15_PDF") else None
_ETH_TXT = Path(os.environ.get("CHIPSUTRA_ETH_SPEC", "")) if os.environ.get("CHIPSUTRA_ETH_SPEC") else None


def _make_minimal_docx(rows: list[list[str]]) -> bytes:
    """Create a valid in-memory `.docx` containing a heading paragraph and native `<w:tbl>`."""
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    tr_xml = []
    for row in rows:
        tcs = "".join(
            f"<w:tc><w:p><w:r><w:t>{cell}</w:t></w:r></w:p></w:tc>" for cell in row
        )
        tr_xml.append(f"<w:tr>{tcs}</w:tr>")
    doc_xml = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{w}"><w:body>'
        f"<w:p><w:r><w:t>1. Register Map</w:t></w:r></w:p>"
        f"<w:p><w:r><w:t>Table 1. Control Registers</w:t></w:r></w:p>"
        f"<w:tbl>{''.join(tr_xml)}</w:tbl>"
        f"</w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", doc_xml)
    return buf.getvalue()


def test_matrix_1_markdown_csr_fsm_fifo():
    md = """# UART Mini Core

## Clocks and Resets
Primary clock: clk (active-low rst_n)

## Register Map
| Offset | Name | Width | Access | Reset | Field | Bits |
|---|---|---|---|---|---|---|
| 0x00 | CTRL | 32 | RW | 0x0 | en | [0] |
| 0x04 | STAT | 32 | RO | 0x0 | busy | [0] |

## State Machine
| State | Next State | Condition |
|---|---|---|
| IDLE | ACTIVE | start |
| ACTIVE | DONE | last |
| DONE | IDLE | 1 |

## Data Buffers
TX Async FIFO (16x8b) between clk and tx_clk.
"""
    b = load_spec_bundle(md)
    ir = build_spec_ir_deterministic(b, top_name="uart_mini")
    g, rep = build_graph_from_spec(b.clean_text, top_name="uart_mini")
    files = g.render_hierarchy_sv()
    files["uart_mini_checks"] = render_spec_checks_sv(ir)
    cov = build_coverage_report(ir, graph_report=rep, lint_ok=True, sim_ok=False)

    assert len(ir.registers) >= 2
    assert len(ir.fsms) >= 1
    assert len(ir.datapaths) >= 1
    assert "uart_mini" in files
    assert "uart_mini_checks" in files
    assert cov.digital_total >= 4
    assert rep["issues"] == []


def test_matrix_2_prose_only_with_llm_gap_fill():
    prose = """# Watchdog Arbiter

The watchdog arbiter monitors a heartbeat pulse from the CPU and asserts a reset
request if no heartbeat arrives within 1024 cycles. Soft disable is ignored once
the lock bit has been written.
"""
    b = load_spec_bundle(prose)
    ir = build_spec_ir_deterministic(b, top_name="wdt_arb")
    assert ir.unmapped_items

    def fake_llm(_prompt: str) -> str:
        return json.dumps({
            "ports": [
                {"name": "heartbeat_i", "direction": "input", "width": 1, "active_low": False, "description": "CPU pulse"},
                {"name": "wdt_rst_req_o", "direction": "output", "width": 1, "active_low": False, "description": "timeout reset"},
            ],
            "behavioral_rules": [
                {
                    "id": "LLM-001",
                    "source_section": "Watchdog Arbiter",
                    "action": "Assert wdt_rst_req_o if no heartbeat within 1024 cycles",
                    "obligation": "must",
                    "quote": "no heartbeat arrives within 1024 cycles",
                }
            ],
            "blocks": [
                {"id": "wdt_core", "kind": "custom_op", "is_top_module": False, "implementation_mode": "custom_llm", "description": "counter"}
            ],
        })

    ir2, llm_rep = enrich_spec_ir_with_llm(ir, llm_call=fake_llm)
    cov = build_coverage_report(ir2, lint_ok=True, sim_ok=False)
    checks_sv = render_spec_checks_sv(ir2)

    assert llm_rep["status"] == "ok"
    assert llm_rep["added"]["ports"] == 2
    assert llm_rep["added"]["behavioral_rules"] == 1
    assert cov.covered >= 3
    assert "module wdt_arb_checks" in checks_sv


def test_matrix_3_docx_native_ooxml_tables():
    docx_bytes = _make_minimal_docx([
        ["Offset", "Name", "Access", "Reset", "Field", "Bits"],
        ["0x00", "CFG", "RW", "0x1", "enable", "[0]"],
        ["0x04", "STS", "W1C", "0x0", "irq_err", "[0]"],
    ])
    b = load_spec_bundle(docx_bytes, filename="regs.docx")
    assert b.extractor_used == "docx_xml"
    assert len(b.tables) == 1
    assert b.tables[0].caption == "Table 1. Control Registers"
    assert len(b.tables[0].rows) == 2

    ir = build_spec_ir_deterministic(b, top_name="docx_ip")
    assert len(ir.registers) == 2


def test_matrix_4_cmsis_svd_register_spec():
    svd = b"""<?xml version="1.0" encoding="utf-8"?>
<device>
  <name>SOC</name>
  <size>32</size>
  <peripheral>
    <name>TIM0</name>
    <baseAddress>0x40001000</baseAddress>
    <registers>
      <register>
        <name>CR</name>
        <addressOffset>0x00</addressOffset>
        <resetValue>0x00000001</resetValue>
        <fields>
          <field><name>EN</name><bitOffset>0</bitOffset><bitWidth>1</bitWidth><access>read-write</access></field>
        </fields>
      </register>
    </registers>
  </peripheral>
</device>
"""
    res = detect_and_import_registers(svd, filename="tim0.svd")
    assert res is not None
    regs, _ = res
    assert len(regs) == 1
    assert regs[0].name == "CR"
    assert regs[0].offset == 0x40001000


@pytest.mark.skipif(_TN15_PDF is None or not _TN15_PDF.exists(), reason="Set CHIPSUTRA_TN15_PDF to run vendor PDF E2E test")
def test_matrix_5_real_vendor_pdf_tn15():
    assert _TN15_PDF is not None
    b = load_spec_bundle(_TN15_PDF)
    ir = build_spec_ir_deterministic(b, top_name="vti_spi_slave")
    g, rep = build_graph_from_spec(b.clean_text, top_name="vti_spi_slave")
    files = g.render_hierarchy_sv()
    files["vti_spi_slave_checks"] = render_spec_checks_sv(ir)
    cov = build_coverage_report(ir, graph_report=rep, lint_ok=True, sim_ok=True)

    assert len(ir.ports) == 4
    assert len(ir.commands) == 6
    assert len(files) == 3
    assert cov.coverage_pct >= 95.0


@pytest.mark.skipif(_ETH_TXT is None or not _ETH_TXT.exists(), reason="Set CHIPSUTRA_ETH_SPEC to run Ethernet MAC E2E test")
def test_matrix_6_real_multiblock_eth_mac():
    assert _ETH_TXT is not None
    b = load_spec_bundle(_ETH_TXT)
    ir = build_spec_ir_deterministic(b, top_name="eth_mac")
    g, rep = build_graph_from_spec(b.clean_text, top_name="eth_mac")
    files = g.render_hierarchy_sv()
    files["eth_mac_checks"] = render_spec_checks_sv(ir)
    cov = build_coverage_report(ir, graph_report=rep, lint_ok=True, sim_ok=False)

    assert len(ir.registers) == 14
    assert len(ir.connections) == 7
    assert len(files) == 13
    assert "u_csr_bank" in files["eth_mac"]
    assert "u_rgmii_ddr_shim" in files["eth_mac"]
    assert "u_mdio_master" in files["eth_mac"]
    assert cov.coverage_pct >= 80.0
