"""Tests for the pure-Python VLSI Knowledge Graph (GraphRAG)."""
from __future__ import annotations

from knowledge_graph import get_default_graph
from rtlgen.loop import _targeted_repair_hints


def test_default_graph_has_expected_nodes_and_edges():
    g = get_default_graph()
    st = g.stats()
    assert st["node_count"] >= 50
    assert st["edge_count"] >= 50
    assert st["node_types"]["protocol"] >= 10
    assert st["node_types"]["verilator_code"] >= 8
    assert st["node_types"]["template"] >= 6


def test_lookup_protocol_distinguishes_axi3_axi4_axi_lite():
    g = get_default_graph()
    assert "proto:axi3" in g.lookup_protocol("slave", ["aclk", "aresetn", "wid", "awlen"])
    assert "proto:axi4_lite" in g.lookup_protocol(
        "register slave",
        ["clk", "rst_n", "awvalid", "awready", "wvalid", "wready", "arvalid", "arready"],
    )
    assert "proto:axi4" in g.lookup_protocol("burst slave", ["aclk", "awlen", "arlen"])
    assert "proto:axis" in g.lookup_protocol("skid", ["s_tvalid", "s_tready", "s_tdata"])
    assert "proto:apb" in g.lookup_protocol("csr", ["psel", "penable", "pwrite"])


def test_graph_neighbors_and_verilator_fix_lookup():
    g = get_default_graph()
    spi_blocks = [n.label for n in g.neighbors("proto:spi", rel="DECOMPOSES_INTO")]
    assert {"clk_div", "cdc_2ff", "shift_reg", "fsm_ctrl"} <= set(spi_blocks)
    tpls = [n.label for n in g.neighbors("proto:axi4_lite", rel="USES_TEMPLATE")]
    assert "axi_lite_slave" in tpls
    assert "always_ff" in (g.lookup_verilator_fix("%Error-BLKANDNBLK") or "")
    assert "default" in (g.lookup_verilator_fix("%Warning-CASEINCOMPLETE") or "")
    assert g.lookup_verilator_fix("%Warning-NONEXISTENT") is None


def test_format_context_is_compact_and_high_signal():
    g = get_default_graph()
    ctx = g.format_context_for_spec(
        "SPI master controller",
        port_names=["clk", "sclk", "mosi", "miso"],
        verilator_codes=["%Warning-WIDTHEXPAND"],
        max_chars=520,
    )
    assert len(ctx) <= 520
    assert "SPI:" in ctx
    assert "template=spi_master" in ctx
    assert "Fix %Warning-WIDTHEXPAND:" in ctx


def test_loop_targeted_repair_hints_uses_knowledge_graph():
    hints = _targeted_repair_hints(["%Warning-CASEINCOMPLETE: missing default branch"])
    assert any("default" in h for h in hints)
