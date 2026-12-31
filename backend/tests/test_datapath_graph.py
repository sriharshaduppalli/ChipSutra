"""Tests for typed Dataflow Graph IR (`rtlgen.datapath_graph`, DG-1 to DG-4)."""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from rtlgen.addr_decode_gen import AddressSlot
from rtlgen.csr_gen import RegFieldSpec, RegisterSpec
from rtlgen.datapath_graph import (
    DataflowGraph,
    build_counter_datapath_from_spec,
    render_fifo_async_gray_sv,
    render_fifo_sync_sv,
    render_leaf_tb,
    render_lfsr_sv,
    render_shift_reg_sv,
    render_skid_buf_sv,
)
from rtlgen.fsm_gen import FsmStateSpec
from rtlgen.irq_ctrl_gen import IrqSourceSpec


def test_counter_datapath_graph_is_valid_and_renders_clean_sv():
    g = build_counter_datapath_from_spec("axis_pkt_counter")
    assert g.validate() == []
    d = g.to_dict()
    assert d["node_count"] == 12
    assert d["edge_count"] == 10
    sv = g.render_sv()
    assert "module axis_pkt_counter" in sv
    assert "assign beat_en = s_tvalid && s_tready;" in sv
    assert "assign pkt_en = beat_en && s_tlast;" in sv
    assert "always_ff @(posedge clk)" in sv


def test_validate_catches_unsync_cdc_and_width_mismatch():
    g = DataflowGraph("cdc_bad")
    g.add_node("a", "input", width=8, clock="clk_a")
    g.add_node("b", "reg", width=16, clock="clk_b", reset="rst_b")
    g.add_node("y", "output", width=16, clock="clk_b")
    g.add_edge("a", "b", port="d")
    g.add_edge("b", "y", port="in")
    kinds = {i["kind"] for i in g.validate()}
    assert "width_mismatch" in kinds
    assert "unsync_cdc_crossing" in kinds


def test_dg2_unified_leaf_kinds_render_hierarchy():
    g = DataflowGraph("mini_subsys_graph")
    g.add_node("regs", "csr_bank", regs=[RegisterSpec(name="CTRL", offset=0, access="RW", reset=0, fields=[RegFieldSpec(name="EN", msb=0, lsb=0, access="RW", reset=0)])])
    g.add_node("dec", "addr_decode", slots=[AddressSlot(slot="s0", module="periph0", base=0x0, end=0xFF)])
    g.add_node("irq", "irq_ctrl", irq_width=4, sources=[IrqSourceSpec(bit=0, source="dma", event="DONE")])
    g.add_node("ctrl_fsm", "fsm", states=[FsmStateSpec(name="ST_IDLE", transitions=["ST_RUN"]), FsmStateSpec(name="ST_RUN", transitions=["ST_IDLE"])])
    g.add_node("q_sync", "fifo_sync", width=8, depth=8)
    g.add_node("q_async", "fifo_async_gray", width=8, depth=4)
    g.add_node("skid", "skid_buf", width=32)
    g.add_node("shreg", "shift_reg", width=8, direction="right")
    g.add_node("prbs", "lfsr", width=15)

    assert g.validate() == []
    hier = g.render_hierarchy_sv()
    for name in ("regs", "dec", "irq", "ctrl_fsm", "q_sync", "q_async", "skid", "shreg", "prbs", "mini_subsys_graph"):
        assert name in hier
        assert f"module {name}" in hier[name]

    assert "module f_s" in render_fifo_sync_sv("f_s", width=8, depth=8)
    assert "module f_a" in render_fifo_async_gray_sv("f_a", width=8, depth=4)
    assert "module sk" in render_skid_buf_sv("sk", width=16)
    assert "module sr" in render_shift_reg_sv("sr", width=8, direction="left")
    assert "module lf" in render_lfsr_sv("lf", width=8)


def test_dg3_auto_insert_cdc_synchronizers():
    g = DataflowGraph("multi_cdc_top")
    g.add_node("clk_a", "input", width=1, clock="clk_a")
    g.add_node("rst_a_n", "input", width=1, clock="clk_a")
    g.add_node("clk_b", "input", width=1, clock="clk_b")
    g.add_node("rst_b_n", "input", width=1, clock="clk_b")

    g.add_node("flag_a", "input", width=1, clock="clk_a", reset="rst_a_n")
    g.add_node("pulse_a", "input", width=1, clock="clk_a", reset="rst_a_n")
    g.add_node("bus_a", "input", width=8, clock="clk_a", reset="rst_a_n")

    g.add_node("flag_b", "output", width=1, clock="clk_b", reset="rst_b_n")
    g.add_node("pulse_b", "output", width=1, clock="clk_b", reset="rst_b_n")
    g.add_node("bus_b", "output", width=8, clock="clk_b", reset="rst_b_n")

    g.add_edge("flag_a", "flag_b", port="in")
    g.add_edge("pulse_a", "pulse_b", port="in", label="pulse")
    g.add_edge("bus_a", "bus_b", port="in")

    before = {i["kind"] for i in g.validate()}
    assert "unsync_cdc_crossing" in before

    inserted = g.insert_cdc_synchronizers()
    assert len(inserted) == 3
    kinds = [x["kind"] for x in inserted]
    assert "cdc_2ff" in kinds
    assert "cdc_pulse_toggle" in kinds
    assert "fifo_async_gray" in kinds
    assert g.validate() == []

    sv = g.render_sv()
    assert "fifo_async_gray" in sv
    assert "always_ff @(posedge clk_b)" in sv


def test_dg4_custom_op_scoped_synthesis_and_hierarchy():
    g = DataflowGraph("hybrid_top")
    g.add_node("clk", "input", width=1, clock="clk")
    g.add_node("rst_n", "input", width=1, clock="clk")
    g.add_node("x", "input", width=8, clock="clk")
    g.add_node(
        "crc_step",
        "custom_op",
        width=8,
        clock="clk",
        reset="rst_n",
        req_id="REQ-042",
        req_clause="Output y equals x rotated left by 1 bit on every posedge clk.",
        out_port="y",
    )
    g.add_node("out_y", "output", width=8, clock="clk")
    g.add_edge("x", "crc_step", port="x")
    g.add_edge("crc_step", "out_y", port="in")

    assert any(i["kind"] == "unsynthesized_custom_op" for i in g.validate())

    def fake_llm(prompt: str) -> str:
        assert "REQ-042" in prompt
        assert "rotated left by 1 bit" in prompt
        return (
            "```systemverilog\n"
            "module crc_step (\n"
            "  input  logic       clk,\n"
            "  input  logic       rst_n,\n"
            "  input  logic [7:0] x,\n"
            "  output logic [7:0] y\n"
            ");\n"
            "  always_ff @(posedge clk) begin\n"
            "    if (!rst_n) y <= 8'd0;\n"
            "    else y <= {x[6:0], x[7]};\n"
            "  end\n"
            "endmodule\n"
            "```"
        )

    res = g.synthesize_custom_op("crc_step", fake_llm, lint_fn=lambda m, s: (True, "clean"))
    assert res["ok"] is True
    assert g.validate() == []
    hier = g.render_hierarchy_sv()
    assert "crc_step" in hier and "hybrid_top" in hier
    assert "crc_step u_crc_step" in hier["hybrid_top"]


def test_phase4_render_leaf_tb_for_all_dg2_kinds():
    g = DataflowGraph("tb_bundle")
    g.add_node("fs", "fifo_sync", width=8, depth=4)
    g.add_node("fa", "fifo_async_gray", width=8, depth=4)
    g.add_node("sk", "skid_buf", width=32)
    g.add_node("sr", "shift_reg", width=8, direction="right")
    g.add_node("lf", "lfsr", width=15)
    for n in g.nodes:
        tb = render_leaf_tb(n)
        assert tb is not None
        assert f"module {n.id}_tb" in tb
        assert "PASS:" in tb


def test_deterministic_multi_leaf_top_wrapper_instantiation():
    g = DataflowGraph("wired_chain_top")
    g.add_node("clk", "input", width=1, clock="clk")
    g.add_node("rst_n", "input", width=1, clock="clk")
    g.add_node("en", "input", width=1, clock="clk")
    g.add_node("prbs", "lfsr", width=8, clock="clk", reset="rst_n")
    g.add_node("sh", "shift_reg", width=8, clock="clk", reset="rst_n")
    g.add_node("q", "fifo_sync", width=8, depth=4, clock="clk", reset="rst_n")
    g.add_node("dout", "output", width=8, clock="clk")
    g.add_edge("en", "prbs", port="en")
    g.add_edge("prbs", "sh", port="par_in")
    g.add_edge("en", "sh", port="shift_en")
    g.add_edge("sh", "q", port="wr_data")
    g.add_edge("en", "q", port="wr_en")
    g.add_edge("en", "q", port="rd_en")
    g.add_edge("q", "dout", port="in")
    assert g.validate() == []
    hier = g.render_hierarchy_sv()
    top = hier["wired_chain_top"]
    assert "prbs u_prbs" in top
    assert "sh u_sh" in top
    assert "q u_q" in top
