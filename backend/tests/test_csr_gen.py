"""Tests for deterministic APB3 CSR register-bank generation (`rtlgen.csr_gen`)."""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
MAS_DIR = BACKEND.parent / "docs" / "mas_examples"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from rtlgen.csr_gen import (
    extract_register_specs,
    render_apb_csr_rtl,
    render_apb_csr_tb,
)


def test_extract_and_render_spi_csr_bank():
    spec = (MAS_DIR / "02_ip_apb_spi_master_8.md").read_text(encoding="utf-8")
    regs = extract_register_specs(spec)
    assert len(regs) == 5
    by_name = {r.name: r for r in regs}
    assert by_name["CLKDIV"].reset == 4
    assert by_name["CTRL"].w1p_mask == 0x1
    assert by_name["STATUS"].w1c_mask == 0x2

    rtl = render_apb_csr_rtl("apb_spi_csr_bank", regs)
    assert "module apb_spi_csr_bank" in rtl
    assert "always_ff @(posedge pclk)" in rtl
    assert "32'h00000004" in rtl
    assert "pready  = 1'b1;" in rtl
    assert "pslverr = psel && penable && !addr_valid;" in rtl
    assert "assign irq_out = reg_status[1] && reg_ctrl[2];" in rtl

    tb = render_apb_csr_tb("apb_spi_csr_bank", regs)
    assert "module apb_spi_csr_bank_tb;" in tb
    assert "PASS: apb_spi_csr_bank_tb all CSR checks passed" in tb
    assert "w1p self-clear" in tb
    assert "unmapped read did not assert pslverr" in tb


def test_extract_and_render_periph_07_zero_llm():
    spec = (
        "## 17. Peripheral `periph_07` Register Map (Base `0x10070000`)\n"
        "| Offset | Name | Access | Reset | Bitfields |\n"
        "|---|---|---|---|---|\n"
        "| `0x00` | `CTRL_07` | RW | `32'h0` | `[0] en`, `[1] irq_en`, `[2] start` (W1P) |\n"
        "| `0x04` | `STATUS_07` | RO/W1C | `32'h0` | `[0] busy`, `[1] done` (W1C) |\n"
        "| `0x08` | `DATA_TX_07` | RW | `32'h0` | `[31:0] tx_word` |\n"
        "| `0x0C` | `DATA_RX_07` | RO | `32'h0` | `[31:0] rx_word` |\n"
    )
    regs = extract_register_specs(spec)
    assert [r.name for r in regs] == ["CTRL_07", "STATUS_07", "DATA_TX_07", "DATA_RX_07"]
    rtl = render_apb_csr_rtl("periph_07", regs)
    assert "reg_file" not in rtl
    assert "always_ff @(posedge pclk)" in rtl
    assert "reg_data_rx_07" in rtl
    assert "Read-only register DATA_RX_07: ignore writes" in rtl


def test_sideband_csr_ports_word_boundary_access():
    spec = (MAS_DIR / "02_ip_apb_spi_master_8.md").read_text(encoding="utf-8")
    regs = extract_register_specs(spec)
    rtl = render_apb_csr_rtl("apb_spi_csr_sb", regs, sideband=True)
    # "across frames" must NOT be misclassified as RO
    assert "output logic        rw_ctrl_cs_force_low" in rtl
    assert "output logic        w1p_ctrl_start" in rtl
    assert "input  logic        hw_set_status_done" in rtl
    assert "input  logic        hw_in_status_busy" in rtl
    assert "input  logic [7:0] hw_in_rxdata_rx_byte" in rtl

