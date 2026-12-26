"""Tests that agentic pipeline repairs auto-record into fail->fix learning loops."""
from __future__ import annotations

import asyncio

import agent_orchestrator as ao
from agent_orchestrator import AgentBudget, run_agentic_pipeline


SPEC = """# simple_reg: 1-bit register
Ports:
- clk: input, 1-bit clock
- rst_n: input, 1-bit active-low reset
- d: input, 1-bit
- q: output, 1-bit
Requirements:
1. On rising edge of clk, q <= d; active-low reset sets q <= 1'b0.
"""


def test_agentic_compile_repair_records_failfix_and_hint(monkeypatch):
    pairs = []
    hints = []
    monkeypatch.setattr(ao, "record_failfix_pair", lambda **kw: pairs.append(kw))
    monkeypatch.setattr(ao, "append_failfix", lambda rec: hints.append(rec))

    calls = {"n": 0}

    async def fake_llm(_prompt, _contract):
        calls["n"] += 1
        if calls["n"] == 1:
            return "module simple_reg(input logic clk, input logic rst_n, input logic d, output logic q); assign q = d; endmodule\n"
        return (
            "module simple_reg(input logic clk, input logic rst_n, input logic d, output logic q);\n"
            "  always_ff @(posedge clk or negedge rst_n) if (!rst_n) q <= 1'b0; else q <= d;\n"
            "endmodule\n"
        )

    def fake_check(rtl, _contract):
        if "always_ff" in rtl:
            return {
                "ok": True,
                "label": "draft",
                "top": "simple_reg",
                "gates": [{"id": "lint", "status": "pass", "blocking": True, "detail": "ok"}],
                "issues": [],
            }
        return {
            "ok": False,
            "label": "failing",
            "top": "simple_reg",
            "gates": [{"id": "lint", "status": "fail", "blocking": True, "detail": "err"}],
            "issues": ["%Warning-BLKANDNBLK: q mixed assignment"],
        }

    res = asyncio.run(
        run_agentic_pipeline(
            SPEC,
            budget=AgentBudget(max_steps=8, max_llm_calls=3, max_repair_rounds=2, max_wall_s=30),
            rtl_llm_fn=fake_llm,
            rtl_check_fn=fake_check,
        )
    )
    assert res.rtl_engine == "llm_repaired"
    assert len(pairs) == 1
    assert pairs[0]["stage"] == "compile_repair"
    assert pairs[0]["verified"] is True
    assert pairs[0]["dut_name"] == "simple_reg"
    assert len(hints) == 1
    assert hints[0]["verified"] is True
    assert "BLKANDNBLK" in hints[0]["error_code"]


def test_agentic_debug_patch_records_sim_repair(monkeypatch):
    pairs = []
    hints = []
    monkeypatch.setattr(ao, "record_failfix_pair", lambda **kw: pairs.append(kw))
    monkeypatch.setattr(ao, "append_failfix", lambda rec: hints.append(rec))

    sim_calls = {"n": 0}

    async def fake_llm(_prompt, _contract):
        return "module simple_reg(input logic clk, input logic rst_n, input logic d, output logic q); assign q = ~d; endmodule\n"

    def fake_check(_rtl, _contract):
        return {
            "ok": True,
            "label": "draft",
            "top": "simple_reg",
            "gates": [{"id": "lint", "status": "pass", "blocking": True, "detail": "ok"}],
            "issues": [],
        }

    async def fake_tb(_spec_text, _contract, _invariants):
        return "module tb_simple_reg; endmodule\n"

    async def fake_sim(_rtl, _tb, _top):
        sim_calls["n"] += 1
        if sim_calls["n"] == 1:
            return {"sim_pass": False, "errors": 1, "summary": "mismatch on q"}
        return {"sim_pass": True, "errors": 0}

    async def fake_debug(_rtl, _tb, _top, _sim):
        return {
            "patched": True,
            "summary": "Fixed inverted q assignment",
            "rtl": "module simple_reg(input logic clk, input logic rst_n, input logic d, output logic q); assign q = d; endmodule\n",
        }

    res = asyncio.run(
        run_agentic_pipeline(
            SPEC,
            budget=AgentBudget(max_steps=10, max_llm_calls=2, max_repair_rounds=1, max_wall_s=30),
            rtl_llm_fn=fake_llm,
            rtl_check_fn=fake_check,
            spec2tb_fn=fake_tb,
            sim_fn=fake_sim,
            debug_fn=fake_debug,
        )
    )
    assert res.sim.get("sim_pass") is True
    assert len(pairs) == 1
    assert pairs[0]["stage"] == "sim_repair"
    assert pairs[0]["verified"] is True
    assert len(hints) == 1
    assert "inverted q" in hints[0]["fix_summary"]
