"""Tests for HSIR (Hardware Specification Intermediate Representation) & taxonomy."""
from __future__ import annotations

import asyncio

from agent_orchestrator import AgentBudget, run_agentic_pipeline
from hsir import (
    assign_quality_tier,
    build_execution_manifest,
    build_hsir,
    hsir_prompt_block,
    validate_hsir,
)

FIFO_SPEC = """# fifo_sync_8x16
Synchronous 8-bit wide, 16-deep FIFO.
Signal\tDirection\tWidth
clk\tInput\t1
rst_n\tInput\t1
wr_en\tInput\t1
rd_en\tInput\t1
din\tInput\t8
dout\tOutput\t8
full\tOutput\t1
empty\tOutput\t1
"""

SPI_SPEC = """
1. Scope & Overview
• Role: 4-wire SPI Master/Slave interface. 8-bit MSB-first frames, Modes 0-3 (CPOL/CPHA).
• Clocking: 100 MHz clk divided to generate sclk; 3-FF CDC synchronizer.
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
"""

MUX_SPEC = """# mux2
Ports:
- a: input, 8-bit
- b: input, 8-bit
- sel: input, 1-bit
- y: output, 8-bit
"""


def test_hsir_fifo_classifies_family_and_detects_gaps():
    h = build_hsir(FIFO_SPEC)
    assert h.design_family["id"] == "D05"
    assert h.hierarchy_level["id"] == "L1"
    gap_ids = {g["id"] for g in h.spec_gaps}
    assert gap_ids == {"GAP-FIFO-OVF", "GAP-FIFO-UDF", "GAP-FIFO-SIMUL", "GAP-FIFO-LAT"}
    assert len(h.ports) == 8


def test_hsir_spi_extracts_ip_level_fsm_and_unresolved_widths():
    h = build_hsir(SPI_SPEC)
    assert h.design_family["id"] == "D07"
    assert h.hierarchy_level["id"] == "L2"
    assert h.state_machines and h.state_machines[0]["states"] == ["IDLE", "LOAD", "SHIFT", "DONE"]
    assert any(u["blocking"] for u in h.unresolved_items)
    assert len(h.ports) == 14


def test_hsir_mux_is_primitive_l0():
    h = build_hsir(MUX_SPEC)
    assert h.design_family["id"] == "D01"
    assert h.hierarchy_level["id"] == "L0"
    assert h.spec_gaps == []


def test_orchestrator_attaches_hsir():
    res = asyncio.run(
        run_agentic_pipeline(
            FIFO_SPEC,
            budget=AgentBudget(max_steps=6, max_llm_calls=0, max_repair_rounds=0, max_wall_s=30.0),
        )
    )
    assert res.hsir["hsir_version"] == "0.1"
    assert res.hsir["design_family"]["id"] == "D05"
    assert res.hsir_validation["ok"] is True
    assert len(res.hsir_validation["warnings"]) >= 4
    assert res.manifest["design_family"] == "D05"
    assert res.manifest["rtl_template"] == "fifo_sync"
    assert res.manifest["is_tool_of_record"] is False
    assert res.rtl_engine == "template"
    assert res.rtl_template == "fifo_sync"


def test_quality_tiers_and_manifest_never_auto_q6():
    assert assign_quality_tier({})["tier"] == "Q0"
    assert assign_quality_tier({"hsir": {"ports": [{"name": "a"}]}})["tier"] == "Q1"
    assert assign_quality_tier({"rtl_summary": {"label": "lint_clean"}})["tier"] == "Q3"
    assert assign_quality_tier({"verdict": "verified_oss"})["tier"] == "Q4"
    q5 = assign_quality_tier({
        "verdict": "verified_oss",
        "mutation": {"total": 2, "kill_rate": 1.0},
        "formal": {"status": "pass"},
    })
    assert q5["tier"] == "Q5"
    # Manifest records honest provenance
    h = build_hsir(SPI_SPEC).to_dict()
    man = build_execution_manifest({"hsir": h, "verdict": "unproven", "rtl_engine": "llm_tier2"}, model_id="test-m")
    assert man["design_family"] == "D07"
    assert man["hierarchy_level"] == "L2"
    assert man["is_tool_of_record"] is False
    assert man["quality_tier"] == "Q1"


def test_hsir_prompt_block_surfaces_unresolved_and_gaps():
    p_spi = hsir_prompt_block(build_hsir(SPI_SPEC).to_dict())
    assert "D07" in p_spi and "IDLE -> LOAD -> SHIFT -> DONE" in p_spi and "UNRESOLVED:" in p_spi
    p_fifo = hsir_prompt_block(build_hsir(FIFO_SPEC).to_dict())
    assert "SPEC_GAPS" in p_fifo and "GAP-FIFO-OVF" in p_fifo


def test_validate_hsir_catches_errors_and_warnings():
    assert validate_hsir({})["ok"] is False
    bad = {
        "ports": [
            {"name": "a", "direction": "input", "bits": 1},
            {"name": "a", "direction": "bogus", "bits": 0},
        ],
        "resets": [{"name": "rst_n", "style": "mixed"}],
        "unresolved_items": [{"id": "AMB-1", "blocking": True, "question": "width?"}],
        "spec_gaps": [{"id": "GAP-FIFO-OVF", "question": "overflow?"}],
    }
    res = validate_hsir(bad)
    assert res["ok"] is False
    err_codes = {e["code"] for e in res["errors"]}
    warn_codes = {w["code"] for w in res["warnings"]}
    assert err_codes == {"duplicate_port", "invalid_direction", "invalid_width"}
    assert warn_codes == {"mixed_reset", "blocking_ambiguity", "spec_gap"}
    ok_res = validate_hsir(build_hsir(MUX_SPEC).to_dict())
    assert ok_res["ok"] is True and ok_res["errors"] == []


def test_symbolic_kv_width_surfaces_blocking_ambiguity():
    alu_spec = """# mystery_alu: N-bit ALU
Ports:
- a: input, N-bit
- b: input, N-bit
- op: input, 2-bit
- y: output, N-bit
Requirements:
1. Supports add, sub, and, xor.
"""
    h = build_hsir(alu_spec).to_dict()
    assert h["design_family"]["id"] == "D04"
    val = validate_hsir(h)
    warn_codes = {w["code"] for w in val["warnings"]}
    assert "blocking_ambiguity" in warn_codes
    assert any("N" in w["detail"] for w in val["warnings"])
