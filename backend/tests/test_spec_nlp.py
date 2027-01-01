"""Tests for lossless pure-Python spec NLP & structured data processing."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
MAS_DIR = BACKEND.parent / "docs" / "mas_examples"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from spec_nlp import (
    audit_req_coverage,
    lint_spec_conflicts,
    parse_spec_doc,
    slice_spec_for_stage,
)


MAS_FILES = [
    "01_block_axis_skid_buf_32.md",
    "02_ip_apb_spi_master_8.md",
    "03_subsystem_dma_periph_subsys.md",
    "04_soc_mini_periph_soc_top.md",
]


@pytest.mark.parametrize("fname", MAS_FILES)
def test_lossless_parse_and_100pct_stage_coverage(fname):
    raw = (MAS_DIR / fname).read_text(encoding="utf-8")
    doc = parse_spec_doc(raw)
    assert doc.sections
    assert doc.tables
    assert doc.clauses

    rtl_txt, rtl_ids = slice_spec_for_stage(doc, "rtl", include_ascii=False)
    tb_txt, tb_ids = slice_spec_for_stage(doc, "tb", include_ascii=False)
    formal_txt, formal_ids = slice_spec_for_stage(doc, "formal", include_ascii=False)

    assert rtl_txt and tb_txt and formal_txt
    audit = audit_req_coverage(doc, {"rtl": rtl_ids, "tb": tb_ids, "formal": formal_ids})
    assert audit["lossless"] is True
    assert audit["uncovered_sections"] == []
    assert audit["uncovered_clauses"] == []


def test_ip_spi_extracts_register_table_and_obligations():
    raw = (MAS_DIR / "02_ip_apb_spi_master_8.md").read_text(encoding="utf-8")
    doc = parse_spec_doc(raw)
    reg_tables = [t for t in doc.tables if t.kind == "registers"]
    assert len(reg_tables) == 1
    assert len(reg_tables[0].rows) == 5
    names = {r["Name"].strip("`") for r in reg_tables[0].rows}
    assert {"CTRL", "STATUS", "TXDATA", "RXDATA", "CLKDIV"} == names
    assert any(c.obligation == "must_not" for c in doc.clauses)
    assert any("SPI" in c.entities["protocols"] for c in doc.clauses)
    assert lint_spec_conflicts(doc) == []


def test_soc_address_map_has_no_overlaps_and_detects_bad_overlap():
    raw = (MAS_DIR / "04_soc_mini_periph_soc_top.md").read_text(encoding="utf-8")
    doc = parse_spec_doc(raw)
    addr_tables = [t for t in doc.tables if t.kind == "address_map"]
    assert len(addr_tables) == 1
    assert len(addr_tables[0].rows) >= 7
    assert lint_spec_conflicts(doc) == []

    bad = (
        "# Bad Address Map\n"
        "| Base Address | End Address | Module |\n"
        "|---|---|---|\n"
        "| `0x1000_0000` | `0x1000_0FFF` | `a` |\n"
        "| `0x1000_0800` | `0x1000_17FF` | `b` |\n"
    )
    bad_doc = parse_spec_doc(bad)
    conflicts = lint_spec_conflicts(bad_doc)
    assert any(c["kind"] == "address_overlap" for c in conflicts)


def test_sub_block_slice_prioritizes_matching_sections():
    raw = (MAS_DIR / "02_ip_apb_spi_master_8.md").read_text(encoding="utf-8")
    doc = parse_spec_doc(raw)
    full_rtl, _ = slice_spec_for_stage(doc, "rtl", include_ascii=False)
    txt, _ids = slice_spec_for_stage(doc, "rtl", sub_block="spi_shift_core", include_ascii=False)
    assert "spi_shift_core" in txt
    assert "ST_IDLE" in txt
    assert len(txt) < len(full_rtl)


def test_universal_formats_bom_rst_allcaps_multispace_and_split_csr():
    from rtlgen.csr_gen import extract_register_specs, render_apb_csr_rtl

    raw = (
        "\ufeffSystem Overview\r\n"
        "===============\r\n"
        "Moves 32\u2013bit words \u201csafely\u201d \u2192 512\u00d732b.\r\n\r\n"
        "CLOCKING\r\n\r\n"
        "Clock   Freq      Source\r\n"
        "sys_clk 200MHz    PLL\r\n"
        "tx_clk  125MHz    PLL\r\n\r\n"
        "## Register Map\r\n"
        "| Offset | Name | Access | Reset | Field | Bits | Description |\r\n"
        "|---|---|---|---|---|---|---|\r\n"
        "| 0x00 | CTRL | RW | 0x0 | EN | [0] | Enable |\r\n"
        "| 0x00 | CTRL | W1P | 0x0 | START | [1] | Start pulse |\r\n"
        "| 0x04 | STATUS | W1C | 0x0 | DONE | [0] | Done sticky |\r\n"
    )
    doc = parse_spec_doc(raw)
    titles = [s.title for s in doc.sections]
    assert "System Overview" in titles
    assert "CLOCKING" in titles
    assert "Register Map" in titles
    assert len(doc.tables) == 2
    assert doc.tables[0].headers == ["Clock", "Freq", "Source"]
    assert len(doc.tables[0].rows) == 2
    assert "\r" not in doc.raw_text
    assert "\ufeff" not in doc.raw_text

    regs = extract_register_specs(doc)
    assert len(regs) == 2
    sv = render_apb_csr_rtl("split_col_csr", regs, sideband=True)
    assert "rw_ctrl_en" in sv
    assert "rw_ctrl_start" in sv or "w1p_ctrl_start" in sv
    assert "hw_set_status_done" in sv
