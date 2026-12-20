"""Verification strategy registry, profiles, recommender and zero-trust advisor."""
from __future__ import annotations

import asyncio

import pytest

from rtl_ports import extract_modules
from verify_strategies import (
    GOALS,
    PROFILES,
    STRATEGIES,
    advise_plan,
    apply_advisor_reply,
    build_advisor_prompt,
    build_plan,
    catalog,
    design_traits,
    plan_runs,
    recommend_profile,
)

ALU4 = """module alu4 (
  input  wire [3:0] a,
  input  wire [3:0] b,
  input  wire [1:0] op,
  output reg  [3:0] y
);
  always @* begin
    case (op)
      2'b00: y = a + b;
      2'b01: y = a - b;
      2'b10: y = a & b;
      default: y = a | b;
    endcase
  end
endmodule
"""

COUNTER = """module counter_en (
  input  wire       clk,
  input  wire       rst_n,
  input  wire       en,
  output reg  [3:0] count
);
  always @(posedge clk or negedge rst_n)
    if (!rst_n) count <= 4'd0;
    else if (en) count <= count + 4'd1;
endmodule
"""

ALL_TOOLS = {"verilator": True, "sby": True, "yosys": True, "eqy": True}
VERILATOR_ONLY = {"verilator": True, "sby": False, "yosys": False, "eqy": False}
NO_TOOLS = {"verilator": False, "sby": False, "yosys": False, "eqy": False}


def _traits(rtl: str, **kw):
    mod = extract_modules(rtl)[0]
    return design_traits(mod, rtl_text=rtl, **kw)


def _row(plan, sid):
    return next(r for r in plan["strategies"] if r["id"] == sid)


def test_registry_is_self_consistent():
    for pid, prof in PROFILES.items():
        for sid in prof["strategies"]:
            assert sid in STRATEGIES, f"{pid} references unknown strategy {sid}"
    for goal, pid in GOALS.items():
        assert pid in PROFILES, goal
    for sid, st in STRATEGIES.items():
        assert st["proof_strength"] in ("bug_finding", "bounded", "complete"), sid
        assert st["scope"] in ("any", "sequential", "combinational"), sid


def test_catalog_exposes_profiles_strategies_and_tools():
    cat = catalog()
    assert {s["id"] for s in cat["strategies"]} == set(STRATEGIES)
    assert {p["id"] for p in cat["profiles"]} == set(PROFILES)
    assert set(cat["tools"]) == {"verilator", "sby", "yosys", "eqy"}
    assert all("requires" not in s for s in cat["strategies"])


def test_traits_combinational_vs_sequential():
    comb = _traits(ALU4)
    assert comb["combinational"] is True
    assert comb["input_bits"] == 10
    assert comb["exhaustive_feasible"] is True
    assert comb["clock_domains"] == 0

    seq = _traits(COUNTER)
    assert seq["combinational"] is False
    assert seq["exhaustive_feasible"] is False
    assert seq["has_reset"] is True
    assert seq["clock_domains"] == 1


def test_recommend_rules_in_priority_order():
    comb = _traits(ALU4)
    assert recommend_profile(comb, goal="bugs", tools=ALL_TOOLS)["profile"] == "bug_hunt"
    assert recommend_profile(comb, goal="ci_regression", tools=ALL_TOOLS)["profile"] == "ci_regression"
    assert recommend_profile(comb, budget="low", tools=ALL_TOOLS)["profile"] == "quick_smoke"
    assert recommend_profile(_traits(ALU4, has_reference=True), tools=ALL_TOOLS)["profile"] == "equivalence_eco"
    assert recommend_profile(comb, tools=ALL_TOOLS)["profile"] == "formal_proof"

    fifo = _traits(COUNTER, analysis={"protocol": "fifo"}, claim="golden")
    assert recommend_profile(fifo, tools=ALL_TOOLS)["profile"] == "formal_proof"
    no_sby = recommend_profile(fifo, tools=VERILATOR_ONLY)
    assert no_sby["profile"] == "bug_hunt"
    assert any("SymbiYosys not installed" in r for r in no_sby["reasons"])

    assert recommend_profile(_traits(COUNTER, claim="unproven"), tools=ALL_TOOLS)["profile"] == "bug_hunt"
    assert recommend_profile(_traits(COUNTER, claim="golden"), tools=ALL_TOOLS)["profile"] == "standard"


def test_standard_plan_keeps_original_flow():
    plan = build_plan(_traits(COUNTER, claim="golden"), profile="standard", tools=VERILATOR_ONLY)
    assert plan["profile"] == "standard"
    assert plan["knobs"]["seeds"] == [1, 7]
    assert plan["knobs"]["formal_modes"] == ["bmc"]
    assert _row(plan, "llm_scoreboard")["status"] == "skipped"
    assert "golden" in _row(plan, "llm_scoreboard")["reason"]
    for sid in ("directed_smoke", "sva_bmc", "mutation", "cdc"):
        assert plan_runs(plan, sid), sid


def test_plan_engines_report_honest_proof_strength():
    seq = _traits(COUNTER, claim="golden")
    no_sby = build_plan(seq, profile="formal_proof", tools=VERILATOR_ONLY)
    prove = _row(no_sby, "formal_prove")
    assert prove["status"] == "run"
    assert "bounded fallback" in prove["engine"]
    assert prove["proof_strength"] == "bounded"
    assert no_sby["knobs"]["formal_modes"] == ["bmc", "prove", "cover"]

    with_sby = build_plan(seq, profile="formal_proof", tools=ALL_TOOLS)
    assert _row(with_sby, "formal_prove")["proof_strength"] == "complete"

    comb = build_plan(_traits(ALU4), profile="formal_proof", tools=VERILATOR_ONLY)
    assert _row(comb, "exhaustive")["proof_strength"] == "oracle_dependent"
    assert _row(comb, "sva_bmc")["status"] == "skipped"
    assert comb["knobs"]["formal_modes"] == []


def test_plan_skips_with_reasons_and_auto_adds():
    plan = build_plan(_traits(ALU4), profile="standard", tools=NO_TOOLS)
    assert _row(plan, "directed_smoke")["status"] == "skipped"
    assert "verilator" in _row(plan, "directed_smoke")["reason"]
    assert plan_runs(plan, "cdc")
    assert "exhaustive" in [r["id"] for r in plan["strategies"]]

    ref = build_plan(_traits(ALU4, has_reference=True), profile="standard", tools=VERILATOR_ONLY)
    eq = _row(ref, "equivalence")
    assert eq["status"] == "run"
    assert eq["engine"] == "verilator_exhaustive"
    assert eq["proof_strength"] == "complete"

    seq_ref = build_plan(_traits(COUNTER, has_reference=True), profile="standard", tools=VERILATOR_ONLY)
    assert _row(seq_ref, "equivalence")["proof_strength"] == "bug_finding"

    no_ref = build_plan(_traits(COUNTER), profile="equivalence_eco", tools=VERILATOR_ONLY)
    assert _row(no_ref, "equivalence")["status"] == "skipped"
    assert "reference" in _row(no_ref, "equivalence")["reason"]


def test_plan_user_overrides_are_clamped():
    plan = build_plan(
        _traits(COUNTER, claim="unproven"),
        profile="bug_hunt",
        tools=VERILATOR_ONLY,
        enable=["formal_prove"],
        disable=["mutation", "cdc"],
        knobs={"seeds": list(range(20)), "best_of_n": 99, "cycles": 5000, "formal_depth": 1, "bogus": 1},
    )
    k = plan["knobs"]
    assert len(k["seeds"]) == 8
    assert k["best_of_n"] == 4
    assert k["cycles"] == 256
    assert k["formal_depth"] == 4
    assert "bogus" not in k
    assert not plan_runs(plan, "mutation")
    assert plan_runs(plan, "cdc"), "always-on strategies cannot be disabled"
    assert plan_runs(plan, "formal_prove")


def test_llm_strategies_skip_when_model_disabled():
    plan = build_plan(_traits(COUNTER, claim="unproven"), profile="ci_regression", tools=VERILATOR_ONLY,
                      enable=["best_of_n"])
    assert plan["knobs"]["use_llm"] is False
    assert _row(plan, "best_of_n")["status"] == "skipped"
    assert "model calls disabled" in _row(plan, "best_of_n")["reason"]


def test_advisor_merge_is_zero_trust():
    plan = build_plan(_traits(COUNTER, claim="golden"), profile="standard", tools=VERILATOR_ONLY)
    reply = (
        "Counters wrap; add cover reachability.\n"
        "ADD: cover_reachability\n"
        "ADD: exhaustive\n"
        "ADD: rm_rf_everything\n"
        "ADD: sva_bmc\n"
    )
    out = apply_advisor_reply(plan, reply)
    adv = out["advisor"]
    assert adv["added"] == ["cover_reachability"]
    assert set(adv["rejected"]) == {"exhaustive", "rm_rf_everything"}
    assert "ADD:" not in (adv["rationale"] or "")
    assert _row(out, "cover_reachability")["added_by"] == "chipsutra-vlsi"
    assert out["knobs"]["formal_modes"] == ["bmc", "cover"]
    assert plan["knobs"]["formal_modes"] == ["bmc"], "input plan must not be mutated"


def test_advisor_prompt_and_async_paths():
    plan = build_plan(_traits(ALU4), profile="formal_proof", tools=VERILATOR_ONLY)
    prompt = build_advisor_prompt(plan, spec_text="4-bit ALU")
    assert "alu4" in prompt and "Never claim a bounded" in prompt
    assert "ADD: <id>" in prompt

    assert asyncio.run(advise_plan(plan))["advisor"] is None

    async def _boom(_p):
        raise RuntimeError("ollama down")

    failed = asyncio.run(advise_plan(plan, llm_complete=_boom))
    assert "error" in failed["advisor"]
    assert failed["run_ids"] == plan["run_ids"]

    async def _ok(_p):
        return "Exhaustive covers it.\nADD: mutation"

    ok = asyncio.run(advise_plan(plan, llm_complete=_ok, model_name="chipsutra-vlsi:7b"))
    assert ok["advisor"]["model"] == "chipsutra-vlsi:7b"
    assert ok["advisor"]["added"] == ["mutation"]
    assert plan_runs(ok, "mutation")


@pytest.mark.parametrize("pid", sorted(PROFILES))
def test_every_profile_builds_for_both_design_kinds(pid):
    for rtl in (ALU4, COUNTER):
        plan = build_plan(_traits(rtl, claim="unproven"), profile=pid, tools=VERILATOR_ONLY)
        assert plan["profile"] == pid
        assert plan["run_ids"], pid
        assert plan["estimated_cost"] == sum(r["cost"] for r in plan["strategies"] if r["status"] == "run")
