"""Tests for automatic Spec -> DataflowGraph builder (`rtlgen.spec_to_graph`)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from rtlgen.spec_to_graph import augment_graph_with_custom_nodes, build_graph_from_spec


def _read_mas(name: str) -> str:
    return (REPO / "docs" / "mas_examples" / name).read_text(encoding="utf-8")


def test_mas_01_skid_buffer_auto_graph():
    g, rep = build_graph_from_spec(_read_mas("01_block_axis_skid_buf_32.md"), top_name="axis_skid_buf_32")
    assert "skid_buf" in rep["claimed_kinds"]
    assert "axis_skid_buf_32_skid_buf" in rep["deterministic_leaves"]
    hier = g.render_hierarchy_sv()
    assert "axis_skid_buf_32_skid_buf" in hier


def test_mas_02_spi_master_auto_graph():
    g, rep = build_graph_from_spec(_read_mas("02_ip_apb_spi_master_8.md"), top_name="apb_spi_master_8")
    assert "registers" in rep["claimed_kinds"]
    assert "fsm" in rep["claimed_kinds"]
    assert "shift_reg" in rep["claimed_kinds"]
    hier = g.render_hierarchy_sv()
    for nm in ("apb_spi_master_8_csr_bank", "apb_spi_master_8_fsm", "apb_spi_master_8_shift_reg"):
        assert nm in hier


def test_mas_03_dma_subsys_auto_graph():
    g, rep = build_graph_from_spec(_read_mas("03_subsystem_dma_periph_subsys.md"), top_name="dma_periph_subsys")
    assert "registers" in rep["claimed_kinds"]
    assert "fifo_async_gray" in rep["claimed_kinds"]
    assert len(g.render_hierarchy_sv()) >= 3


def test_mas_04_mini_soc_auto_graph():
    g, rep = build_graph_from_spec(_read_mas("04_soc_mini_periph_soc_top.md"), top_name="mini_periph_soc_top")
    assert "address_map" in rep["claimed_kinds"]
    assert "interrupts" in rep["claimed_kinds"]
    hier = g.render_hierarchy_sv()
    assert "mini_periph_soc_top_addr_decode" in hier
    assert "mini_periph_soc_top_irq_ctrl" in hier


def test_augment_graph_with_custom_nodes_and_auto_cdc():
    spec = "# Custom Dual-Clock Filter\n\n## Overview\nFilters an 8-bit stream from `clk_a` to `clk_b`.\n\n## Custom Core\nApply rotating XOR mask.\n"
    g, rep = build_graph_from_spec(spec, top_name="dual_clk_filter")
    plan = {
        "nodes": [
            {"id": "in_data", "kind": "input", "width": 8, "clock": "clk_a", "reset": "rst_a_n"},
            {"id": "xor_core", "kind": "custom_op", "width": 8, "clock": "clk_b", "reset": "rst_b_n", "req_id": "REQ-001", "req_clause": "XOR rotate"},
            {"id": "out_data", "kind": "output", "width": 8, "clock": "clk_b", "reset": "rst_b_n"},
        ],
        "edges": [
            {"src": "in_data", "dst": "xor_core", "port": "x"},
            {"src": "xor_core", "dst": "out_data", "port": "in"},
        ],
    }
    res = augment_graph_with_custom_nodes(g, rep["unclaimed_sections"], lambda _p: f"```json\n{json.dumps(plan)}\n```")
    assert res["valid"] is True
    assert "xor_core" in res["added_nodes"]
    assert len(res["cdc_inserted"]) == 1
    assert res["cdc_inserted"][0]["kind"] == "fifo_async_gray"


def test_plaintext_tsv_bullet_fsm_and_ascii_box_fifos():
    spec = (
        "1. System Overview\n"
        "| TX Async FIFO|    | RX Async FIFO|\n"
        "|  (512 x 37b) |    |  (512 x 38b) |\n\n"
        "2. TX MAC Finite State Machine (tx_clk domain):\n"
        "• IDLE: wait\n"
        "• PREAMBLE: send 0x55\n"
        "• DATA: send payload\n\n"
        "3. Control & Status Register (CSR) Map (APB3)\n"
        "Offset\tRegister Name\tAccess\tReset Value\tBitfield Description\n"
        "0x000\tMAC_CTRL\tRW\t0x0000_0000\t[0] TX_EN\n"
        "[1] RX_EN\n"
        "0x100\tCNT_TX_OK\tRO\t0x0000_0000\t32-bit counter\n"
    )
    g, rep = build_graph_from_spec(spec, top_name="eth_mac_mini")
    assert "registers" in rep["claimed_kinds"]
    assert "fsm" in rep["claimed_kinds"]
    assert "fifo_async_gray" in rep["claimed_kinds"]
    assert "eth_mac_mini_tx_fifo_async" in rep["deterministic_leaves"]
    assert "eth_mac_mini_rx_fifo_async" in rep["deterministic_leaves"]
    nmap = g.node_map()
    assert nmap["eth_mac_mini_csr_bank"].attrs["addr_width"] == 12
    assert nmap["eth_mac_mini_tx_fifo_async"].width == 37
    assert nmap["eth_mac_mini_rx_fifo_async"].width == 38
