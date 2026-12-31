"""Tests for typed Dataflow Graph IR (`rtlgen.datapath_graph`)."""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from rtlgen.datapath_graph import DataflowGraph, build_counter_datapath_from_spec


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
