"""Tests for pure-stdlib hierarchical decomposition planner and sub-block RTL."""
from __future__ import annotations

import asyncio

from dv.contract import contract_from_spec
from rtlgen.decompose import (
    plan_decomposition,
    render_cdc_sync_sv,
    render_clk_div_sv,
    synthesize_sub_blocks,
)

SIMPLE_SPEC = """# mux2
Ports:
- a: input, 8-bit data
- b: input, 8-bit data
- sel: input, 1-bit select
- y: output, 8-bit out
"""

SPI_SPEC = """
1. Scope & Overview
• Role: 4-wire SPI Master/Slave interface.
• Modes: All four SPI modes (Modes 0-3).

2. Interface / Port List
Signal\tDirection\tWidth\tActive / Notes
clk\tInput\t1\tSystem clock
rst_n\tInput\t1\tAsync active-low reset
start\tInput\t1\tStart
cpol\tInput\t1\tCPOL
cpha\tInput\t1\tCPHA
clk_div\tInput\tN\tDivider
tx_data\tInput\t8\tTX word
rx_data\tOutput\t8\tRX word
busy / done\tOutput\t1\tStatus
sclk\tOutput (Master) / Input (Slave)\t1\tSCLK
ss_n\tOutput (Master) / Input (Slave)\tM\tSS
mosi\tOutput (Master) / Input (Slave)\t1\tMOSI
miso\tInput (Master) / Output (Slave)\t1\tMISO

4. Internal Architecture & FSM
• Master FSM: IDLE -> LOAD -> SHIFT -> DONE.
• Slave CDC: 3-flip-flop synchronizers on sclk, ss_n, and mosi.
"""


def test_simple_spec_does_not_decompose():
    c = contract_from_spec(SIMPLE_SPEC)
    plan = plan_decomposition(c, SIMPLE_SPEC)
    assert plan.should_decompose is False
    assert plan.sub_blocks == []


def test_spi_spec_decomposes_into_templates_and_small_llm_blocks():
    c = contract_from_spec(SPI_SPEC)
    plan = plan_decomposition(c, SPI_SPEC)
    assert plan.should_decompose is True
    ids = [b.id for b in plan.sub_blocks]
    assert ids == ["clk_div", "cdc_sync", "shift_reg", "fsm_ctrl", "top_wrapper"]
    assert plan.template_count == 3
    assert plan.llm_count == 2

    clk_blk = next(b for b in plan.sub_blocks if b.id == "clk_div")
    assert "tick" in clk_blk.rtl and "negedge rst_n" in clk_blk.rtl

    cdc_blk = next(b for b in plan.sub_blocks if b.id == "cdc_sync")
    assert "STAGES = 3" in cdc_blk.rtl and "rise_pulse" in cdc_blk.rtl

    fsm_blk = next(b for b in plan.sub_blocks if b.id == "fsm_ctrl")
    assert fsm_blk.states == ["IDLE", "LOAD", "SHIFT", "DONE"]
    assert fsm_blk.engine_hint == "llm_tier1"

    top_blk = next(b for b in plan.sub_blocks if b.id == "top_wrapper")
    assert top_blk.depends_on == ["clk_div", "cdc_sync", "shift_reg", "fsm_ctrl"]


def test_render_sub_block_active_high_reset():
    cd = render_clk_div_sv("my_div", div_bits=6, active_low_rst=False)
    assert "posedge rst" in cd and "parameter int DIV_W = 6" in cd
    cs = render_cdc_sync_sv("my_sync", stages=2, active_low_rst=False)
    assert "posedge rst" in cs and "parameter int STAGES = 2" in cs


def test_synthesize_sub_blocks_lints_templates_and_runs_bounded_llm():
    c = contract_from_spec(SPI_SPEC)
    plan = plan_decomposition(c, SPI_SPEC)
    seen = []

    def fake_check(rtl, spec):
        return {"gates": [{"id": "lint", "status": "pass"}], "label": "lint_clean"}

    async def fake_llm(prompt, spec):
        seen.append(prompt)
        return "module sub; endmodule"

    out = asyncio.run(
        synthesize_sub_blocks(plan, check_fn=fake_check, llm_fn=fake_llm, spec=c, max_llm_calls=2)
    )
    assert out["llm_calls"] == 2
    assert len(seen) == 2
    by_id = {r["id"]: r for r in out["results"]}
    assert by_id["clk_div"]["status"] == "template_ok"
    assert by_id["cdc_sync"]["status"] == "template_ok"
    assert by_id["shift_reg"]["status"] == "template_ok"
    assert by_id["fsm_ctrl"]["status"] == "llm_generated"
    assert by_id["top_wrapper"]["status"] == "llm_generated"
    assert "module dut_clk_div" in out["leaf_rtl"]
    assert "module dut_cdc_sync" in out["leaf_rtl"]
    assert "module dut_shift_reg" in out["leaf_rtl"]
