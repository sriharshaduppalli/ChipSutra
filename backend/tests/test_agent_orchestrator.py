"""End-to-end tests for the bounded Agentic AI orchestrator and verified repair memory."""
import asyncio
import json

from agent_orchestrator import AgentBudget, run_agentic_pipeline
from failfix_log import append_failfix, retrieve_failfix_hint
from rtlgen.loop import repair_prompt

SAT_ADD_SPEC = """# sat_add: 8-bit saturating adder

Ports:
- a: input, 8-bit
- b: input, 8-bit
- y: output, 8-bit
- sat: output, 1-bit

Requirements:
1. When a + b <= 255, y equals a + b and sat is 0.
2. When a + b > 255, y is 255 (8'hFF) and sat is 1.
3. Combinational: y and sat update immediately with a and b.
"""

COUNTER_SPEC = """# counter_en: 4-bit enabled synchronous counter

Ports:
- clk: input, 1-bit clock
- rst_n: input, 1-bit active-low synchronous reset
- enable: input, 1-bit
- count: output, 4-bit

Requirements:
1. count is 0 after reset (rst_n == 0).
2. On each rising edge of clk when enable == 1, count increments by 1 and wraps from 15 to 0.
3. When enable == 0, count holds its current value.
"""


def _ok_check(rtl, spec):
    return {
        "ok": True,
        "label": "draft",
        "top": spec.design.name if spec else "dut",
        "gates": [{"id": "lint", "blocking": True, "status": "pass", "detail": "ok"}],
        "issues": [],
        "warnings": [],
    }


def test_full_chain_uses_0_token_template_and_preserves_oracle_isolation():
    tb_args_seen = {}

    async def spec2tb(spec_txt, contract, invariants):
        tb_args_seen["spec_txt"] = spec_txt
        tb_args_seen["top"] = contract.design.name
        return "module sat_add_tb; endmodule"

    async def sim(rtl, tb, top):
        assert "sum_ext" in rtl
        return {"sim_pass": True}

    async def mutate(rtl, tb, top):
        return {"killed": 4, "total": 4, "kill_rate": 1.0}

    async def llm_never(*a, **k):
        raise AssertionError("LLM must not be called when a deterministic template matches")

    res = asyncio.run(
        run_agentic_pipeline(
            SAT_ADD_SPEC,
            rtl_llm_fn=llm_never,
            rtl_check_fn=_ok_check,
            spec2tb_fn=spec2tb,
            sim_fn=sim,
            mutate_fn=mutate,
        )
    )
    assert res.verdict == "verified_oss"
    assert res.is_tool_of_record is False
    assert res.oracle_isolated is True
    assert res.llm_calls == 0
    assert res.rtl_engine == "template"
    assert res.rtl_template == "sat_add"
    assert tb_args_seen["top"] == "sat_add"
    assert "sum_ext" not in tb_args_seen["spec_txt"]
    assert [e["stage"] for e in res.events] == ["parse_spec", "spec2rtl", "spec2tb", "simulate", "mutate", "verdict"]


def test_sim_fail_invokes_debug_agent_and_resimulates():
    sim_calls = {"n": 0}

    async def spec2tb(spec_txt, contract, invariants):
        return "module counter_en_tb; endmodule"

    async def sim(rtl, tb, top):
        sim_calls["n"] += 1
        return {"sim_pass": sim_calls["n"] >= 2}

    async def debug(rtl, tb, top, sim_res):
        return {"patched": True, "rtl": rtl + "// patched\n"}

    async def mutate(rtl, tb, top):
        return {"killed": 3, "total": 4, "kill_rate": 0.75}

    res = asyncio.run(
        run_agentic_pipeline(
            COUNTER_SPEC,
            rtl_check_fn=_ok_check,
            spec2tb_fn=spec2tb,
            sim_fn=sim,
            debug_fn=debug,
            mutate_fn=mutate,
        )
    )
    assert sim_calls["n"] == 2
    assert res.debug["patched"] is True
    assert "debug_patched" in res.rtl_engine
    assert res.verdict == "verified_oss"


def test_sim_pass_without_mutation_is_honestly_unproven():
    async def spec2tb(spec_txt, contract, invariants):
        return "module sat_add_tb; endmodule"

    async def sim(rtl, tb, top):
        return {"sim_pass": True}

    res = asyncio.run(
        run_agentic_pipeline(
            SAT_ADD_SPEC,
            rtl_check_fn=_ok_check,
            spec2tb_fn=spec2tb,
            sim_fn=sim,
        )
    )
    assert res.verdict == "sim_pass_unproven"
    assert res.is_tool_of_record is False


def test_budget_stops_pipeline_cleanly():
    res = asyncio.run(
        run_agentic_pipeline(
            SAT_ADD_SPEC,
            budget=AgentBudget(max_steps=1),
            rtl_check_fn=_ok_check,
        )
    )
    assert res.stopped_reason == "max_steps"
    assert res.steps == 1


def test_retrieve_failfix_hint_ignores_unverified_and_feeds_repair_prompt(tmp_path):
    log = tmp_path / "failfix.jsonl"
    append_failfix(
        {"error_code": "%Error-BLKANDNBLK", "fix_summary": "unverified guess", "verified": False},
        path=log,
    )
    assert retrieve_failfix_hint(["BLKANDNBLK"], path=log) is None

    append_failfix(
        {"error_code": "%Error-BLKANDNBLK", "fix_summary": "Keep count inside one always_ff with <=", "verified": True},
        path=log,
    )
    assert retrieve_failfix_hint(["BLKANDNBLK"], path=log) == "Keep count inside one always_ff with <="
    assert retrieve_failfix_hint(["WIDTHTRUNC"], path=log) is None

    p = repair_prompt("module c; endmodule", {"top": "c", "issues": ["%Error-BLKANDNBLK: bad"]})
    assert "ONE always_ff block only using <=" in p


def test_agentic_debug_multi_round_retries_and_passes():
    attempts = {"sim": 0, "dbg": 0}

    async def sim_fn(rtl, tb_sv, top):
        attempts["sim"] += 1
        return {"ok": attempts["sim"] >= 3, "sim_pass": attempts["sim"] >= 3}

    async def debug_fn(rtl, tb_sv, top, sim):
        attempts["dbg"] += 1
        return {"patched": True, "rtl": f"{rtl}\n// patch {attempts['dbg']}", "summary": f"p{attempts['dbg']}"}

    async def tb_fn(spec_text, spec, inv):
        return "module sat_add_8_tb; endmodule"

    res = asyncio.run(
        run_agentic_pipeline(
            SAT_ADD_SPEC,
            budget=AgentBudget(max_steps=10, max_debug_rounds=2),
            rtl_check_fn=_ok_check,
            spec2tb_fn=tb_fn,
            sim_fn=sim_fn,
            debug_fn=debug_fn,
        )
    )
    assert attempts["dbg"] == 2
    assert attempts["sim"] == 3
    assert res.sim["sim_pass"] is True
    assert res.debug is not None and res.debug["round"] == 2


def test_agentic_enable_llm_subblocks_synthesizes_leaf_without_wrapper():
    spec = """# custom_spi_fsm
Ports:
- clk: input, 1-bit clock
- rst_n: input, 1-bit active-low reset
- start: input, 1-bit
- sclk: output, 1-bit
- mosi: output, 1-bit
- done: output, 1-bit
Requirements:
1. Clock divider and shift register driven by FSM states: IDLE -> LOAD -> SHIFT -> DONE.
"""
    prompts = []

    async def llm_fn(prompt, spec_c):
        prompts.append(prompt)
        if "custom_spi_fsm_fsm" in prompt:
            return "module custom_spi_fsm_fsm(input logic clk); endmodule"
        return "module custom_spi_fsm(input logic clk, input logic rst_n, input logic start, output logic sclk, output logic mosi, output logic done); assign sclk=0; assign mosi=0; assign done=0; endmodule"

    res = asyncio.run(
        run_agentic_pipeline(
            spec,
            budget=AgentBudget(max_steps=8, max_llm_calls=4, max_repair_rounds=0, enable_llm_subblocks=True),
            rtl_llm_fn=llm_fn,
            rtl_check_fn=_ok_check,
        )
    )
    assert len(prompts) == 2
    assert "custom_spi_fsm_fsm" in res.leaf_rtl
    assert any(r.get("status") == "llm_ok" for r in res.sub_block_results)


def test_agent_goal_blocks_verified_oss_when_kill_rate_below_bar():
    from agent_orchestrator import AgentGoal

    async def tb_fn(spec_text, spec, inv):
        return "module sat_add_8_tb; endmodule"

    async def sim_fn(rtl, tb_sv, top):
        return {"ok": True, "sim_pass": True}

    async def mut_fn(rtl, tb_sv, top):
        return {"killed": 1, "total": 4, "kill_rate": 0.25}

    res = asyncio.run(
        run_agentic_pipeline(
            SAT_ADD_SPEC,
            goal=AgentGoal(target_verdict="verified_oss", min_mutation_kill_rate=0.60, require_formal_pass=True),
            rtl_check_fn=_ok_check,
            spec2tb_fn=tb_fn,
            sim_fn=sim_fn,
            mutate_fn=mut_fn,
        )
    )
    assert res.goal_met is False
    assert res.verdict == "sim_pass_unproven"
    assert "mutation_kill_rate:0.25<0.60" in res.goal_gaps
    assert "formal_not_passed" in res.goal_gaps


def test_agent_goal_met_when_all_bars_pass():
    from agent_orchestrator import AgentGoal

    async def tb_fn(spec_text, spec, inv):
        return "module sat_add_8_tb; endmodule"

    async def sim_fn(rtl, tb_sv, top):
        return {"ok": True, "sim_pass": True}

    async def mut_fn(rtl, tb_sv, top):
        return {"killed": 4, "total": 5, "kill_rate": 0.80}

    res = asyncio.run(
        run_agentic_pipeline(
            SAT_ADD_SPEC,
            goal=AgentGoal(target_verdict="verified_oss", min_mutation_kill_rate=0.60),
            rtl_check_fn=_ok_check,
            spec2tb_fn=tb_fn,
            sim_fn=sim_fn,
            mutate_fn=mut_fn,
        )
    )
    assert res.goal_met is True
    assert res.goal_gaps == []
    assert res.verdict == "verified_oss"


def test_rtl_with_leaves_deduplicates_by_module_name():
    from agent_orchestrator import rtl_with_leaves

    leaf = "module sub_a(input logic x, output logic y);\n  assign y = x;\nendmodule"
    top_reformatted = (
        "module sub_a (input logic x, output logic y);\n"
        "  assign y = ~x;\nendmodule\n\n"
        "module top(input logic a, output logic b);\n  sub_a u(.x(a), .y(b));\nendmodule"
    )
    merged = rtl_with_leaves(top_reformatted, leaf)
    assert merged == top_reformatted
    assert merged.count("module sub_a") == 1


def test_agent_goal_downgrades_on_formal_failure_even_without_mutation_bar():
    from agent_orchestrator import AgentGoal

    async def tb_fn(spec_text, spec, inv):
        return "module sat_add_8_tb; endmodule"

    async def sim_fn(rtl, tb_sv, top):
        return {"ok": True, "sim_pass": True}

    async def mut_fn(rtl, tb_sv, top):
        return {"killed": 2, "total": 4, "kill_rate": 0.5}

    res = asyncio.run(
        run_agentic_pipeline(
            SAT_ADD_SPEC,
            goal=AgentGoal(target_verdict="verified_oss", min_mutation_kill_rate=0.0, require_formal_pass=True),
            rtl_check_fn=_ok_check,
            spec2tb_fn=tb_fn,
            sim_fn=sim_fn,
            mutate_fn=mut_fn,
        )
    )
    assert res.goal_met is False
    assert "formal_not_passed" in res.goal_gaps
    assert res.verdict == "sim_pass_unproven"


def test_default_debug_adapter_matches_repair_design_contract(monkeypatch):
    import debug_agent
    from agent_orchestrator import build_default_adapters

    seen = {}

    async def fake_repair(rtl_sources, tb_sv, *, top_module=None, tb_name="dut_tb.sv", **kwargs):
        seen["top_module"] = top_module
        seen["tb_name"] = tb_name
        return {
            "status": "repaired",
            "patched_rtl": "module dut(output logic y); assign y = 1'b1; endmodule",
            "chosen": {"op": "invert_const", "source": "cone"},
            "llm_used": False,
            "reason": "line 1: fixed constant",
        }

    monkeypatch.setattr(debug_agent, "repair_design", fake_repair)
    adapters = build_default_adapters()
    out = asyncio.run(adapters["debug_fn"]("module dut; endmodule", "module dut_tb; endmodule", "dut", {"errors": ["boom"]}))
    assert seen == {"top_module": "dut", "tb_name": "dut_tb.sv"}
    assert out["patched"] is True
    assert out["fixed_by"] == "deterministic"
    assert out["strategy"] == "invert_const"
    assert "assign y = 1'b1" in out["rtl"]


def test_compact_spec_for_llm_strips_ascii_and_vplan():
    from pathlib import Path
    from agent_orchestrator import compact_spec_for_llm

    mas_path = Path(__file__).resolve().parents[2] / "docs" / "mas_examples" / "02_ip_apb_spi_master_8.md"
    raw = mas_path.read_text(encoding="utf-8")
    compacted = compact_spec_for_llm(raw, max_chars=2400)
    assert len(compacted) <= 2500
    assert len(compacted) < len(raw) * 0.65
    assert "apb_spi_master_8" in compacted
    assert "Register Map" in compacted
    assert "+---" not in compacted
    assert "Verification Plan" not in compacted


def test_agent_goal_flags_unimplemented_table_kinds():
    from agent_orchestrator import AgentGoal, AgentResult, evaluate_goal

    res = AgentResult(
        verdict="verified_oss",
        rtl_summary={"label": "draft"},
        sim={"sim_pass": True},
        translation_ledger={
            "table_kinds_present": ["fsm", "registers"],
            "unimplemented_table_kinds": ["fsm"],
            "tables_fully_translated": False,
        },
    )
    ok, gaps = evaluate_goal(res, AgentGoal(target_verdict="verified_oss", require_tables_translated=True))
    assert ok is False
    assert "unimplemented_tables:fsm" in gaps





