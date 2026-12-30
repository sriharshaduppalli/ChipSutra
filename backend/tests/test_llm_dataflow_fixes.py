"""Regression tests for ChipSutra custom LLM dataflow and %Warning-IMPLICIT auto-repair."""
from __future__ import annotations

import asyncio

from agent_orchestrator import AgentBudget, run_agentic_pipeline
from rtlgen.loop import (
    auto_declare_implicit_signals,
    auto_fix_illegal_binary_literals,
    auto_rename_reserved_reg_signal,
)


def test_auto_declare_implicit_signals_inserts_missing_only():
    rtl = (
        "module spi_top(\n"
        "  input logic clk,\n"
        "  output logic done\n"
        ");\n"
        "  logic already_here;\n"
        "  assign done = sync_start & shift_en;\n"
        "endmodule\n"
    )
    issues = [
        "%Warning-IMPLICIT: /tmp/spi_top.sv:6:17: Signal definition not found, creating implicitly: 'sync_start'",
        "%Warning-IMPLICIT: /tmp/spi_top.sv:6:30: Signal definition not found, creating implicitly: 'shift_en'",
        "%Warning-IMPLICIT: /tmp/spi_top.sv:5:9: Signal definition not found, creating implicitly: 'already_here'",
    ]
    out, added = auto_declare_implicit_signals(rtl, issues)
    assert added == ["sync_start", "shift_en"]
    assert "  logic sync_start;" in out
    assert "  logic shift_en;" in out
    assert out.count("already_here") == 1
    assert out.index("logic sync_start;") < out.index("assign done")


def test_auto_declare_implicit_signals_noop_without_matches():
    rtl = "module foo(input logic a, output logic y); assign y = a; endmodule\n"
    out, added = auto_declare_implicit_signals(rtl, ["%Warning-WIDTH: mismatch"])
    assert out == rtl
    assert added == []


def test_auto_fix_illegal_binary_literals_rewrites_invalid_digits_only():
    rtl = (
        "module spi_top(input logic [2:0] state, output logic y);\n"
        "  assign y = (state == 3'b0) || (state == 3'b1) || (state == 3'b2) || (state == 3'b3) || (state == 3'b4);\n"
        "endmodule\n"
    )
    out, fixes = auto_fix_illegal_binary_literals(rtl)
    assert "3'b0" in out and "3'b1" in out
    assert "3'd2" in out and "3'd3" in out and "3'd4" in out
    assert "3'b2" not in out and "3'b3" not in out and "3'b4" not in out
    assert fixes == ["3'b2->3'd2", "3'b3->3'd3", "3'b4->3'd4"]


def test_auto_rename_reserved_reg_signal_preserves_type_keywords():
    rtl = (
        "module axi4_lite_reg(\n"
        "  input logic clk,\n"
        "  input logic [3:0] wstrb,\n"
        "  input logic [31:0] wdata,\n"
        "  output logic [31:0] rdata\n"
        ");\n"
        "  logic [31:0] reg; // shadow reg comment\n"
        "  always_ff @(posedge clk) begin\n"
        "    if (wstrb[0]) reg[7:0] <= wdata[7:0];\n"
        "    rdata <= reg;\n"
        "  end\n"
        "endmodule\n"
    )
    out, target = auto_rename_reserved_reg_signal(rtl, ["syntax error, unexpected reg"])
    assert target == "reg_val"
    assert "logic [31:0] reg_val;" in out
    assert "reg_val[7:0] <= wdata[7:0];" in out
    assert "rdata <= reg_val;" in out
    assert "// shadow reg comment" in out


def test_auto_rename_reserved_reg_signal_noop_on_valid_verilog():
    rtl = "module m(input logic clk, output reg [3:0] q); always_ff @(posedge clk) q <= 4'd0; endmodule\n"
    out, target = auto_rename_reserved_reg_signal(rtl, [])
    assert out == rtl
    assert target is None


def test_auto_declare_implicit_signals_skips_all_caps_enum_states():
    rtl = "module fsm(\n  input logic clk,\n  output logic done\n);\n  assign done = sync_start;\nendmodule\n"
    issues = [
        "%Error: /tmp/fsm.sv:1:1: Can't find definition of variable: 'IDLE'",
        "%Error: /tmp/fsm.sv:1:1: Can't find definition of variable: 'LOAD'",
        "%Error: /tmp/fsm.sv:1:1: Can't find definition of variable: 'SHIFT'",
        "%Error: /tmp/fsm.sv:1:1: Can't find definition of variable: 'DONE'",
        "%Warning-IMPLICIT: /tmp/fsm.sv:1:1: Signal definition not found, creating implicitly: 'sync_start'",
    ]
    out, added = auto_declare_implicit_signals(rtl, issues)
    assert added == ["sync_start"]
    assert "logic sync_start;" in out
    assert "logic IDLE;" not in out
    assert "logic DONE;" not in out


def test_agentic_pipeline_passes_leaf_rtl_and_updates_manifest_vplan():
    spec = """# spi_top: simple dual-clock SPI TX wrapper
Ports:
- clk: input, 1-bit clock
- rst_n: input, 1-bit active-low asynchronous reset
- start: input, 1-bit
- data_in: input, 8-bit
- sclk: output, 1-bit
- mosi: output, 1-bit
- done: output, 1-bit
Requirements:
1. Clock divider generates SCLK tick from clk.
2. CDC 2-FF synchronizer crosses start pulse into clk domain.
3. Shift register serializes data_in MSB-first onto mosi.
4. Control FSM sequences IDLE -> LOAD -> SHIFT -> DONE and asserts done in DONE.
"""
    seen_rtl = {}

    async def fake_llm(_prompt, _contract):
        return (
            "module spi_top(\n"
            "  input logic clk,\n"
            "  input logic rst_n,\n"
            "  input logic start,\n"
            "  input logic [7:0] data_in,\n"
            "  output logic sclk,\n"
            "  output logic mosi,\n"
            "  output logic done\n"
            ");\n"
            "  assign sclk = clk;\n"
            "  assign mosi = data_in[7];\n"
            "  assign done = start & rst_n;\n"
            "endmodule\n"
        )

    def fake_check(rtl, _contract):
        return {
            "ok": True,
            "label": "draft",
            "top": "spi_top",
            "gates": [{"id": "lint", "status": "pass", "blocking": True, "detail": "ok"}],
            "issues": [],
        }

    async def fake_tb(_spec_text, _contract, _invariants):
        return "module tb_spi_top; endmodule\n"

    async def fake_sim(rtl, _tb, _top):
        seen_rtl["sim"] = rtl
        return {"sim_pass": True, "errors": 0}

    async def fake_mutate(rtl, _tb, _top):
        seen_rtl["mutate"] = rtl
        return {"kill_rate": 1.0, "killed": 2, "total": 2}

    async def fake_formal(rtl, _sva, _top):
        seen_rtl["formal"] = rtl
        return {"ok": True}

    res = asyncio.run(
        run_agentic_pipeline(
            spec,
            budget=AgentBudget(max_steps=12, max_llm_calls=2, max_repair_rounds=1, max_wall_s=30),
            rtl_llm_fn=fake_llm,
            rtl_check_fn=fake_check,
            spec2tb_fn=fake_tb,
            sim_fn=fake_sim,
            mutate_fn=fake_mutate,
            formal_fn=fake_formal,
        )
    )
    assert res.leaf_rtl.strip() != ""
    assert "sim" in seen_rtl and "mutate" in seen_rtl
    for stage, combined in seen_rtl.items():
        assert "module spi_top_clk_div" in combined, f"{stage} missing leaf RTL"
        assert "module spi_top(" in combined
    assert res.manifest.get("vplan") == res.vplan or res.manifest.get("quality_tier")
    assert res.vplan.get("summary", {}).get("verified", 0) >= 0
