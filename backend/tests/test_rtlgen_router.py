"""Tests for pure-stdlib complexity scoring and tiered spec2rtl escalation."""
from __future__ import annotations

import asyncio

from agent_orchestrator import AgentBudget, run_agentic_pipeline
from dv.contract import contract_from_spec
from rtlgen import score_spec_complexity, should_escalate_after_round

SIMPLE_SPEC = """# mux2
Ports:
- a: input, 8-bit data
- b: input, 8-bit data
- sel: input, 1-bit select
- y: output, 8-bit out
"""

CNT8_SPEC = """
1. Overview
• Module Name: cnt8_sync
• Function: 8-bit counter with up/down, parallel load, and wraparound.

2. Interface / Port List
Port\tDirection\tWidth\tClock Domain\tDescription
clk\tInput\t1\t—\tClock
rst_n\tInput\t1\tclk\tActive-low synchronous reset (or async assert / sync deassert)
en\tInput\t1\tclk\tEnable
up_down\tInput\t1\tclk\tDirection
load\tInput\t1\tclk\tLoad enable
load_val\tInput\t8\tclk\tLoad value
count\tOutput\t8\tclk\tCount
wrap\tOutput\t1\tclk\tWrap pulse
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


def test_simple_spec_scores_tier1():
    c = contract_from_spec(SIMPLE_SPEC)
    rep = score_spec_complexity(c, SIMPLE_SPEC)
    assert rep.score <= 1
    assert rep.tier == 1
    assert rep.decompose_suggested is False


def test_cnt8_sync_scores_tier2():
    c = contract_from_spec(CNT8_SPEC)
    rep = score_spec_complexity(c, CNT8_SPEC)
    assert rep.tier == 2
    assert any(r.startswith("many_ports:") for r in rep.reasons)
    assert "blocking_ambiguity" in rep.reasons


def test_spi_spec_scores_tier2_with_decompose_suggested():
    c = contract_from_spec(SPI_SPEC)
    rep = score_spec_complexity(c, SPI_SPEC)
    assert rep.tier == 2
    assert rep.decompose_suggested is True
    assert "fsm" in rep.reasons
    assert "cdc" in rep.reasons
    assert "protocol:spi" in rep.reasons
    assert "blocking_ambiguity" in rep.reasons


def test_should_escalate_after_round():
    assert should_escalate_after_round(None) is True
    assert should_escalate_after_round({"label": "unparsed"}) is True
    assert should_escalate_after_round({"label": "lint_failed"}) is True
    assert should_escalate_after_round({"label": "lint_clean"}) is False
    assert should_escalate_after_round({"label": "synth_clean"}) is False


def test_pipeline_direct_tier2_escalation():
    calls = []

    async def tier1(prompt, spec):
        calls.append("tier1")
        return "module bad; endmodule"

    async def tier2(prompt, spec):
        calls.append("tier2")
        return "module spi_top(input logic clk); endmodule"

    def fake_check(rtl, spec):
        ok = "spi_top" in rtl
        return {
            "gates": [{"id": "lint", "status": "pass" if ok else "fail", "blocking": True, "detail": "stub"}],
            "label": "lint_clean" if ok else "lint_failed",
        }

    res = asyncio.run(
        run_agentic_pipeline(
            SPI_SPEC,
            budget=AgentBudget(max_steps=6, max_llm_calls=3, max_repair_rounds=0, max_wall_s=30.0),
            rtl_llm_fn=tier1,
            escalate_llm_fn=tier2,
            rtl_check_fn=fake_check,
        )
    )
    assert calls == ["tier2"]
    assert res.rtl_engine == "llm_tier2"
    assert res.escalation_reason is not None
    assert res.escalation_reason.startswith("complexity:")
    assert res.rtl_route["decompose_suggested"] is True


def test_pipeline_fallback_tier1_to_tier2():
    calls = []
    novel = """# tiny_blk
Ports:
- clk: input, 1-bit clock
- x: input, 1-bit in
- y: output, 1-bit out
"""

    async def tier1(prompt, spec):
        calls.append("tier1")
        return "not valid sv"

    async def tier2(prompt, spec):
        calls.append("tier2")
        return "module tiny_blk(input logic clk, input logic x, output logic y); assign y = x; endmodule"

    def fake_check(rtl, spec):
        ok = "assign y = x" in rtl
        return {
            "gates": [{"id": "lint", "status": "pass" if ok else "fail", "blocking": True, "detail": "stub"}],
            "label": "lint_clean" if ok else "lint_failed",
        }

    res = asyncio.run(
        run_agentic_pipeline(
            novel,
            budget=AgentBudget(max_steps=6, max_llm_calls=3, max_repair_rounds=0, max_wall_s=30.0),
            rtl_llm_fn=tier1,
            escalate_llm_fn=tier2,
            rtl_check_fn=fake_check,
        )
    )
    assert calls == ["tier1", "tier2"]
    assert res.rtl_engine == "llm_tier2"
    assert res.escalation_reason == "tier1_failed:lint_failed"


def test_pipeline_records_tier2_unavailable_honestly():
    async def tier1(prompt, spec):
        return "module spi_top(input logic clk); endmodule"

    def fake_check(rtl, spec):
        return {
            "gates": [{"id": "lint", "status": "pass", "blocking": True, "detail": "stub"}],
            "label": "lint_clean",
        }

    res = asyncio.run(
        run_agentic_pipeline(
            SPI_SPEC,
            budget=AgentBudget(max_steps=6, max_llm_calls=2, max_repair_rounds=0, max_wall_s=30.0),
            rtl_llm_fn=tier1,
            rtl_check_fn=fake_check,
        )
    )
    assert res.rtl_engine == "llm"
    assert res.escalation_reason == "recommended_tier2_unavailable"


def test_score_spec_complexity_detects_axi3_by_wid_or_4bit_awlen():
    spec = """# axi3_slave: AXI3 slave with WID
Ports:
- aclk: input, 1-bit clock
- aresetn: input, 1-bit active-low asynchronous reset
- awlen: input, 4-bit
- wid: input, 4-bit
- arlen: input, 4-bit
"""
    rep = score_spec_complexity(contract_from_spec(spec), spec)
    assert "protocol:axi3" in rep.reasons
    assert "protocol:axi4" not in rep.reasons


def test_score_spec_complexity_routes_ethernet_mac_to_tier2_decompose():
    spec = """# ethernet_mac: 1G Ethernet MAC with RGMII and AXI4-Stream
Ports:
- sys_clk: input, 1-bit clock
- sys_rst_n: input, 1-bit active-low reset
- rgmii_rxc: input, 1-bit clock
- rgmii_rxd: input, 4-bit
- rgmii_txd: output, 4-bit
- s_axis_tx_tdata: input, 32-bit
- m_axis_rx_tdata: output, 32-bit
- irq: output, 1-bit
"""
    rep = score_spec_complexity(contract_from_spec(spec), spec)
    assert rep.tier == 2
    assert rep.decompose_suggested is True
    assert "multi_block:ethernet_mac" in rep.reasons
    assert "tx_mac_crc32" in rep.suggested_subblocks

