"""End-to-end workflow and data-flow contract tests for ChipSutra's agentic pipeline.

Locks in:
- Every key consumed by frontend/src/components/AgenticRunPanel.jsx is emitted by AgentResult.to_dict().
- Live HSIR dict keys stay in exact 1-to-1 parity with schemas/hsir.schema.json.
- Honesty & isolation invariants: is_tool_of_record is always False, oracle_isolated is always True.
- Routing, classification, decomposition, template matching, ambiguity/spec-gap detection, and verdicts.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from agent_orchestrator import run_agentic_pipeline
from rtlgen import check_rtl

_UI_KEYS = (
    "verdict",
    "is_tool_of_record",
    "oracle_isolated",
    "rtl_engine",
    "rtl_template",
    "rtl_route",
    "escalation_reason",
    "sub_block_results",
    "hsir",
    "hsir_validation",
    "vplan",
    "manifest",
)

_HSIR_SCHEMA_PATH = Path(__file__).resolve().parents[2] / "schemas" / "hsir.schema.json"


def _stub_check_ok(sv, contract):
    return check_rtl(
        sv,
        contract,
        lint_fn=lambda a, b: {"ok": True, "errors": [], "warnings": []},
        synth_fn=lambda a, b: {"skipped": True, "reason": "offline e2e"},
    )


def _run(spec_text: str):
    return asyncio.run(run_agentic_pipeline(spec_text, rtl_check_fn=_stub_check_ok))


def test_hsir_matches_checked_in_json_schema_keys():
    schema = json.loads(_HSIR_SCHEMA_PATH.read_text(encoding="utf-8"))
    res = _run(
        "# mux2: 8-bit 2:1 mux\n"
        "Ports:\n"
        "- a: input, 8-bit\n- b: input, 8-bit\n- sel: input, 1-bit\n- y: output, 8-bit\n"
        "Requirements:\n1. Combinational 2:1 mux.\n"
    )
    h = res.to_dict()["hsir"]
    assert [k for k in schema["required"] if k not in h] == []
    assert [k for k in h if k not in schema["properties"]] == []
    assert [k for k in schema["properties"] if k not in h] == []


def test_tier0_pipeline_reg_classifies_as_d02_not_d11():
    res = _run(
        "# pipe_reg32_en: 32-bit enabled pipeline register\n"
        "Ports:\n"
        "- clk: input, 1-bit clock\n"
        "- rst_n: input, 1-bit active-low asynchronous reset\n"
        "- en: input, 1-bit\n"
        "- d: input, 32-bit\n"
        "- q: output, 32-bit\n"
        "Requirements:\n1. Pipeline register stage capturing d on rising clk when en is high.\n"
    )
    payload = res.to_dict()
    for k in _UI_KEYS:
        assert k in payload
    assert payload["is_tool_of_record"] is False
    assert payload["oracle_isolated"] is True
    assert payload["hsir"]["design_family"]["id"] == "D02"
    assert payload["hsir"]["hierarchy_level"]["id"] == "L1"
    assert payload["rtl_route"]["tier"] == 0
    assert payload["rtl_engine"] == "template"
    assert payload["rtl_template"] == "pipeline_reg"
    assert payload["verdict"] == "draft"


def test_tsv_symbolic_fifo_honestly_stays_unproven_with_warnings():
    res = _run(
        "# param_fifo_tsv: parameterized FIFO\n"
        "Port\tDirection\tWidth\tDescription\n"
        "clk\tInput\t1\tSystem clock\n"
        "rst_n\tInput\t1\tActive-low synchronous reset\n"
        "wr_en\tInput\t1\tWrite enable\n"
        "rd_en\tInput\t1\tRead enable\n"
        "din\tInput\tWIDTH\tWrite data bus\n"
        "dout\tOutput\tWIDTH\tRead data bus\n"
        "full / empty\tOutput\t1\tStatus flags\n"
        "Requirements:\n1. Synchronous FIFO storing entries written when wr_en && !full.\n"
    )
    payload = res.to_dict()
    assert payload["is_tool_of_record"] is False
    assert payload["oracle_isolated"] is True
    assert payload["hsir"]["design_family"]["id"] == "D05"
    assert payload["verdict"] == "unproven"
    codes = {w["code"] for w in payload["hsir_validation"]["warnings"]}
    assert "blocking_ambiguity" in codes
    assert "spec_gap" in codes


def test_tier2_dma_decomposes_and_lints_leaf_templates():
    res = _run(
        "# axi_dma_top: dual-clock AXI-Lite DMA engine\n"
        "Ports:\n"
        "- clk_cfg: input, 1-bit clock\n"
        "- clk_mem: input, 1-bit clock\n"
        "- rst_n: input, 1-bit active-low asynchronous reset\n"
        "- start: input, 1-bit\n"
        "- done: output, 1-bit\n"
        "Requirements:\n"
        "1. Clock divider generates pacing tick from clk_mem.\n"
        "2. CDC 2-FF synchronizer bridges start/done between clk_cfg and clk_mem.\n"
        "3. AXI-Lite CSR interface configures descriptor length and base address.\n"
        "4. Synchronous 16-deep FIFO buffers burst data.\n"
        "5. Control FSM sequences IDLE -> FETCH -> STREAM -> DONE.\n"
    )
    payload = res.to_dict()
    for k in _UI_KEYS:
        assert k in payload
    assert payload["is_tool_of_record"] is False
    assert payload["oracle_isolated"] is True
    assert payload["hsir"]["design_family"]["id"] == "D08"
    assert payload["hsir"]["hierarchy_level"]["id"] == "L2"
    assert payload["rtl_route"]["tier"] == 2
    by_id = {x["id"]: x["status"] for x in payload["sub_block_results"]}
    assert by_id.get("clk_div") == "template_ok"
    assert by_id.get("cdc_sync") == "template_ok"
    assert "module axi_dma_top_clk_div" in payload["leaf_rtl"]
    assert "module axi_dma_top_cdc_sync" in payload["leaf_rtl"]


def test_tier2_llm_receives_verified_leaf_rtl_while_spec2tb_stays_isolated():
    seen_rtl_prompts = []
    seen_tb_specs = []

    async def fake_rtl_llm(prompt, spec):
        seen_rtl_prompts.append(prompt)
        return "module spi_top(input logic clk, input logic rst_n, output logic done); assign done = 1'b0; endmodule"

    async def fake_spec2tb(spec_txt, spec, invariants):
        seen_tb_specs.append(spec_txt)
        return "module spi_top_tb; endmodule"

    spec = (
        "# spi_top: dual-clock SPI master\n"
        "Ports:\n"
        "- clk: input, 1-bit clock\n"
        "- rst_n: input, 1-bit active-low asynchronous reset\n"
        "- done: output, 1-bit\n"
        "Requirements:\n"
        "1. Clock divider generates SCLK.\n"
        "2. CDC 2-FF synchronizer crosses start pulse.\n"
        "3. Shift register serializes TX byte.\n"
        "4. Control FSM sequences IDLE -> LOAD -> SHIFT -> DONE.\n"
    )
    res = asyncio.run(
        run_agentic_pipeline(
            spec,
            rtl_llm_fn=fake_rtl_llm,
            spec2tb_fn=fake_spec2tb,
            rtl_check_fn=_stub_check_ok,
        )
    )
    assert res.oracle_isolated is True
    assert seen_rtl_prompts, "expected RTL LLM to be invoked"
    assert "VERIFIED SUB-BLOCKS" in seen_rtl_prompts[0]
    assert "module spi_top_clk_div" in seen_rtl_prompts[0]
    assert "module spi_top_cdc_sync" in seen_rtl_prompts[0]
    assert "module spi_top_shift_reg" in seen_rtl_prompts[0]
    # Strict oracle isolation: spec2tb MUST NEVER see leaf RTL or generated RTL
    assert seen_tb_specs and "VERIFIED SUB-BLOCKS" not in seen_tb_specs[0]
    assert "module spi_top_clk_div" not in seen_tb_specs[0]
    # Phase 4: independent spec2tb output carries spec-only vPlan traceability header
    assert res.tb_sv.startswith("// vPlan v0.1 (spi_top)")
    assert "// Covers: VP-RST-001" in res.tb_sv
    assert "tool_of_record=false" in res.tb_sv
