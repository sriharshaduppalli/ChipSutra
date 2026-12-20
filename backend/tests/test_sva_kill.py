"""Assertion mutation scoring and mutation-guided assertion synthesis."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

import sva_kill
from dv_verify import verilator_bin
from formal_props import build_auto_formal
from rtl_ports import extract_modules
from signoff_autopilot import run_auto_verify_pipeline
from sva_kill import (
    _greedy_cover,
    _parse_clocked,
    add_to_checker,
    assertion_kill_view,
    const_eval,
    instrument_for_scoring,
    parse_assertions,
    prepare_candidate,
    score_assertions,
    signal_table,
    strengthen_assertions,
    summarize,
)
from verify_strategies import build_plan, design_traits

DUTS = Path(__file__).resolve().parents[1] / "scripts" / "eval_suite" / "duts"
COUNTER = (DUTS / "counter_en.sv").read_text(encoding="utf-8")
PWM = (DUTS / "pwm8.sv").read_text(encoding="utf-8")
FIFO = (DUTS / "sync_fifo8.sv").read_text(encoding="utf-8")

CNT_INC = (
    "```systemverilog\n"
    "property p_cnt_inc;\n"
    "  @(posedge clk) disable iff (!rst_n) $past(rst_n) |-> (cnt == $past(cnt) + 8'd1);\n"
    "endproperty\n"
    'a_cnt_inc: assert property (p_cnt_inc) else $error("SVA p_cnt_inc failed");\n'
    "```"
)
WRONG_ON_CLEAN = (
    "```systemverilog\n"
    "property p_bad;\n"
    "  @(posedge clk) disable iff (!rst_n) rst_n |-> (cnt == 8'd3);\n"
    "endproperty\n"
    'a_bad: assert property (p_bad) else $error("x");\n'
    "```"
)


def _sva(rtl: str) -> str:
    return build_auto_formal(rtl_text=rtl)["sva"]


# ---- parsing & instrumentation ----

def test_parse_assertions_resolves_properties_and_skips_formal_env():
    rows = parse_assertions(_sva(COUNTER))
    keys = [r["key"] for r in rows]
    assert keys == ["p_rst_clears", "p_hold_when_disabled", "p_inc_when_enabled"]
    assert "a_reset_released" not in [r["label"] for r in rows]
    inc = rows[2]["clocked"]
    assert inc["clock"] == "clk" and inc["disable"] == "!rst_n" and inc["op"] == "|->"
    assert inc["antecedent"] == "(enable && $past(enable))"


def test_parse_inline_and_unlabeled_asserts():
    sva = (
        "module m_sva(input logic clk, input logic a, input logic b);\n"
        "  a_x: assert property (@(posedge clk) a |=> b) else $error(\"x\");\n"
        "  assert property (@(posedge clk) b);\n"
        "endmodule\n"
    )
    rows = parse_assertions(sva)
    assert [r["key"] for r in rows] == ["p_x", "p_anon_1"]
    assert rows[0]["property"] is None and rows[0]["clocked"]["op"] == "|=>"
    assert rows[1]["clocked"]["antecedent"] is None


def test_parse_clocked_keeps_nested_disable_and_implication():
    c = _parse_clocked("@(negedge ck) disable iff (!(r && q)) (x == (y | z)) |=> $stable(w);")
    assert (c["edge"], c["clock"], c["disable"]) == ("negedge", "ck", "!(r && q)")
    assert c["antecedent"] == "(x == (y | z))" and c["consequent"] == "$stable(w)"


def test_instrumentation_counts_instead_of_stopping():
    inst, rows = instrument_for_scoring(_sva(COUNTER), "counter_en")
    assert len(rows) == 3
    for r in rows:
        i = r["index"]
        assert f"else _ck_fail_{i} = _ck_fail_{i} + 1;" in inst
        assert f'SVA_KILL_FAIL {i} %0d' in inst
        assert f"_ck_ante_{i}" in inst
    assert inst.index("int unsigned _ck_fail_0") < inst.index("a_rst_clears:")
    assert 'else $error("SVA p_rst_clears failed")' not in inst


def test_temporal_antecedent_is_not_vacuity_measured():
    sva = (
        "module d_sva(input logic clk, input logic a, input logic b);\n"
        "  a_t: assert property (@(posedge clk) a ##1 a |-> b) else $error(\"x\");\n"
        "endmodule\n"
    )
    inst, rows = instrument_for_scoring(sva, "d")
    assert rows[0]["vacuity_measured"] is False and "_ck_ante_0" not in inst


# ---- constant evaluation & signals ----

def test_const_eval_handles_params_clog2_ternary_and_literals():
    env = {"DEPTH": 8, "WIDTH": 8}
    assert const_eval("WIDTH-1", env) == 7
    assert const_eval("$clog2(DEPTH)", env) == 3
    assert const_eval("(DEPTH <= 2) ? 1 : $clog2(DEPTH)", env) == 3
    assert const_eval("8'd5 + 4'hA", env) == 15
    assert const_eval("UNKNOWN + 1", env) is None
    assert const_eval("__import__('os')", env) is None


def test_signal_table_resolves_internal_widths():
    mod = extract_modules(FIFO)[0]
    sigs, env = signal_table(FIFO, mod)
    assert env["AW"] == 3
    assert sigs["wptr"] == "[2:0] " and sigs["rptr"] == "[2:0] "
    assert sigs["count"] == "[3:0] " and sigs["do_wr"] == ""
    assert "mem" not in sigs


# ---- candidate gate ----

def _pwm_ctx():
    mod = extract_modules(PWM)[0]
    sigs, env = signal_table(PWM, mod)
    return sigs, env


def test_prepare_candidate_renames_and_normalises():
    sigs, env = _pwm_ctx()
    cand = prepare_candidate(CNT_INC, tag="off_by_one", signals=sigs, env=env, allow_armed=True)
    assert cand.get("reason") is None
    assert cand["keys"] == ["p_ck_off_by_one_0"]
    assert cand["signals"] == ["clk", "rst_n", "cnt"]
    assert 'a_ck_off_by_one_0: assert property (p_ck_off_by_one_0) else $error("SVA p_ck_off_by_one_0 failed");' in cand["snippet"]


@pytest.mark.parametrize(
    "raw, reason",
    [
        ("no sva here", "no assert property"),
        ("a_x: assert property (p_missing) else $error(\"x\");", "undefined property"),
        ("a_x: assert property (cnt == 8'd0) else $error(\"x\");", "not clocked"),
        ("a_x: assert property (@(posedge clk) ghost |-> pwm) else $error(\"x\");", "unknown signal"),
        ("a_x: assert property (@(posedge clk) $display(cnt)) else $error(\"x\");", "not allowed"),
    ],
)
def test_prepare_candidate_rejects(raw, reason):
    sigs, env = _pwm_ctx()
    out = prepare_candidate(raw, tag="t", signals=sigs, env=env, allow_armed=False)
    assert reason in out["reason"]


def test_prepare_candidate_substitutes_parameters():
    mod = extract_modules(FIFO)[0]
    sigs, env = signal_table(FIFO, mod)
    raw = "a_c: assert property (@(posedge clk) disable iff (!rst_n) 1'b1 |-> count <= DEPTH) else $error(\"x\");"
    cand = prepare_candidate(raw, tag="t", signals=sigs, env=env, allow_armed=False)
    assert cand.get("reason") is None
    assert "count <= 8" in cand["snippet"] and "DEPTH" not in cand["snippet"]


def test_add_to_checker_extends_ports_and_bind():
    sva = _sva(PWM)
    sigs, env = _pwm_ctx()
    cand = prepare_candidate(CNT_INC, tag="t", signals=sigs, env=env, allow_armed=True)
    out = add_to_checker(sva, "pwm8", cand["snippet"], {n: sigs[n] for n in cand["signals"]})
    assert "input logic [7:0] cnt" in out and ".cnt(cnt)" in out
    assert out.count("input logic clk") == 1
    assert out.index("p_ck_t_0") < out.index("endmodule") < out.index("bind pwm8")


def test_greedy_cover_picks_minimal_set():
    kills = {"p_a": ["m1", "m2"], "p_b": ["m2"], "p_c": ["m3"], "p_d": []}
    assert _greedy_cover(kills) == ["p_a", "p_c"]


# ---- strategy registry ----

def test_registry_places_assertion_strategies_in_profiles():
    seq = design_traits(extract_modules(PWM)[0], rtl_text=PWM)
    tools = {"verilator": True, "sby": False, "yosys": False, "eqy": False}
    plan = build_plan(seq, profile="bug_hunt", tools=tools)
    assert {"assertion_kill", "llm_assertion_synthesis"} <= set(plan["run_ids"])
    assert plan["knobs"]["assertion_kill_min"] == 0.0
    tape = build_plan(seq, profile="tapeout_signoff", tools=tools)
    assert tape["knobs"]["assertion_kill_min"] == 0.5 and tape["knobs"]["assertion_mutants"] == 8
    no_llm = build_plan(seq, profile="bug_hunt", knobs={"use_llm": False}, tools=tools)
    row = next(r for r in no_llm["strategies"] if r["id"] == "llm_assertion_synthesis")
    assert row["status"] == "skipped" and "assertion_kill" in no_llm["run_ids"]

    combo = design_traits(extract_modules((DUTS / "alu4.sv").read_text(encoding="utf-8"))[0])
    cplan = build_plan(combo, profile="bug_hunt", tools=tools)
    row = next(r for r in cplan["strategies"] if r["id"] == "assertion_kill")
    assert row["status"] == "skipped" and "combinational" in row["reason"]


# ---- strengthening loop (simulator mocked) ----

def _fake_scored(assertions, mutants, sva="SVA"):
    valid = [m for m in mutants if m["status"] != "invalid_mutant"]
    killed = [m for m in valid if m["status"] == "killed"]
    return {
        "status": "scored", "top_module": "pwm8", "sva": sva, "assertions": assertions,
        "mutants": mutants, "killed": len(killed), "total": len(valid),
        "kill_ratio": round(len(killed) / len(valid), 3) if valid else None,
        "survivors": [m["mutant"] for m in valid if m["status"] == "survived"],
        "fails_on_clean": [], "vacuous": [], "redundant": [], "minimal_set": [],
    }


def test_strengthen_accepts_only_verified_drafts_and_feeds_back(monkeypatch):
    sva = _sva(PWM)
    base = _fake_scored(
        [{"key": "p_rst_clears", "status": "killer", "kills": ["drop_reset"]}],
        [
            {"mutant": "off_by_one", "status": "survived", "killed_by": []},
            {"mutant": "minus_for_plus", "status": "survived", "killed_by": []},
            {"mutant": "drop_reset", "status": "killed", "killed_by": ["p_rst_clears"]},
        ],
        sva=sva,
    )
    calls = []

    def fake_score(_rtl, *, sva_text=None, only_mutants=None, **_kw):
        calls.append(only_mutants)
        if only_mutants is None:
            return _fake_scored(
                [{"key": "p_ck_off_by_one_0", "status": "killer", "kills": ["off_by_one", "minus_for_plus"]}],
                [{"mutant": m, "status": "killed", "killed_by": ["x"]} for m in ("off_by_one", "minus_for_plus", "drop_reset")],
                sva=sva_text,
            )
        if "cnt == 8'd3" in sva_text:
            return _fake_scored([{"key": "p_ck_off_by_one_0", "status": "fails_on_clean", "kills": []}], [], sva_text)
        return _fake_scored(
            [{"key": "p_ck_off_by_one_0", "status": "killer", "kills": ["off_by_one", "minus_for_plus"]}],
            [{"mutant": "off_by_one", "status": "killed", "killed_by": []}],
            sva_text,
        )

    monkeypatch.setattr(sva_kill, "score_assertions", fake_score)
    prompts = []

    async def llm(p):
        prompts.append(p)
        return WRONG_ON_CLEAN if len(prompts) == 1 else CNT_INC

    res = asyncio.run(strengthen_assertions([("pwm8.sv", PWM)], llm_complete=llm, baseline=base, max_targets=3))
    assert len(prompts) == 2 and "PREVIOUS ATTEMPT REJECTED" in prompts[1]
    assert "ORIGINAL RTL" in prompts[1] and "cnt" in prompts[0]
    assert res["rejected"][0]["reason"].startswith("assertion fired on the ORIGINAL RTL")
    assert [a["target"] for a in res["accepted"]] == ["off_by_one"]
    assert res["accepted"][0]["also_kills"] == ["minus_for_plus"]
    assert calls[0] == ["off_by_one", "minus_for_plus"] and calls[-1] is None
    assert "p_ck_off_by_one_0" in res["sva"] and ".cnt(cnt)" in res["sva"]
    assert res["after"]["kill_ratio"] == 1.0
    view = assertion_kill_view(res)
    assert view["before_killed"] == 1 and view["killed"] == 3 and view["is_proof"] is False
    assert "was 1/3" in summarize(res)


def test_strengthen_without_llm_or_survivors_only_scores(monkeypatch):
    base = _fake_scored([{"key": "p", "status": "killer", "kills": ["m"]}], [{"mutant": "m", "status": "killed", "killed_by": ["p"]}])
    monkeypatch.setattr(sva_kill, "score_assertions", lambda *_a, **_k: pytest.fail("must not re-score"))

    async def llm(_p):
        raise AssertionError("no survivors: model must not be called")

    res = asyncio.run(strengthen_assertions([("pwm8.sv", PWM)], llm_complete=llm, baseline=base))
    assert res["llm_used"] is False and res["after"] is base


def test_score_skips_without_verilator(monkeypatch):
    monkeypatch.setattr(sva_kill, "verilator_bin", lambda: None)
    out = score_assertions([("pwm8.sv", PWM)])
    assert out["status"] == "skipped" and out["is_proof"] is False


def test_score_not_applicable_for_combinational():
    if not verilator_bin():
        pytest.skip("verilator not installed")
    out = score_assertions([("alu4.sv", (DUTS / "alu4.sv").read_text(encoding="utf-8"))])
    assert out["status"] == "not_applicable"


# ---- API ----

def test_assertion_score_endpoint_persists_view(monkeypatch):
    from fastapi import HTTPException

    import server
    from tests.test_multi_algo_pipeline import _fake_server, _Runs

    srv, db = _fake_server(monkeypatch, [
        {"id": "f1", "kind": "rtl", "original_filename": "pwm8.sv", "text": PWM},
    ])
    db.assertion_kill_runs = _Runs()

    async def _find_one(_q, *_a, **_k):
        return None

    db.files.find_one = _find_one
    seen = {}

    async def fake_strengthen(rtl, **kw):
        seen.update(kw)
        base = _fake_scored([{"key": "p", "status": "killer", "kills": ["m"]}], [{"mutant": "m", "status": "killed", "killed_by": ["p"]}])
        return {"engine": sva_kill.ENGINE, "proof_kind": sva_kill.PROOF_KIND, "before": base, "after": base,
                "sva": "SVA", "accepted": [], "rejected": [], "llm_used": False}

    monkeypatch.setattr(server, "strengthen_assertions", fake_strengthen)
    user = {"id": "u1"}
    out = asyncio.run(srv.project_assertion_score(
        "p1", srv.AssertionScoreIn(rtl_file_ids=["f1"], max_mutants=99, seeds=[1, 2, 3, 4, 5]), user=user))
    assert out["status"] == "scored" and out["kill_ratio"] == 1.0 and out["is_proof"] is False
    assert out["strengthened_sva"] is None and "_id" not in out
    assert seen["max_mutants"] == 10 and seen["seeds"] == (1, 2, 3, 4) and seen["llm_complete"] is None
    assert db.assertion_kill_runs.inserted[0]["rtl_file_ids"] == ["f1"]
    with pytest.raises(HTTPException):
        asyncio.run(srv.project_assertion_score(
            "p1", srv.AssertionScoreIn(rtl_file_ids=["f1"], sva_file_id="missing"), user=user))


# ---- end-to-end (Verilator) ----

@pytest.mark.serial
@pytest.mark.verilator
@pytest.mark.skipif(not verilator_bin(), reason="verilator not installed")
def test_score_counter_full_matrix():
    out = score_assertions([("counter_en.sv", COUNTER)], seeds=(1,), max_mutants=8)
    assert out["status"] == "scored" and out["kill_ratio"] == 1.0
    rows = {a["key"]: a for a in out["assertions"]}
    assert rows["p_inc_when_enabled"]["status"] == "killer"
    assert {"off_by_one", "minus_for_plus"} <= set(rows["p_inc_when_enabled"]["kills"])
    assert rows["p_rst_clears"]["antecedent_hits"] > 0
    assert rows["p_hold_when_disabled"]["status"] == "no_kill"
    assert not out["fails_on_clean"] and out["minimal_set"]


@pytest.mark.serial
@pytest.mark.verilator
@pytest.mark.skipif(not verilator_bin(), reason="verilator not installed")
def test_score_flags_assertion_that_fails_on_clean_rtl():
    sva = _sva(COUNTER).replace("(count == '0);", "(count == 4'd5);", 1)
    out = score_assertions([("counter_en.sv", COUNTER)], sva_text=sva, seeds=(1,), max_mutants=2)
    rows = {a["key"]: a for a in out["assertions"]}
    assert rows["p_rst_clears"]["status"] == "fails_on_clean" and rows["p_rst_clears"]["kills"] == []
    assert out["fails_on_clean"] == ["p_rst_clears"]


@pytest.mark.serial
@pytest.mark.verilator
@pytest.mark.skipif(not verilator_bin(), reason="verilator not installed")
def test_pipeline_strengthens_assertions_and_gates_kill_score():
    async def llm(_p):
        return CNT_INC

    events = []

    async def _run():
        async for ev in run_auto_verify_pipeline(
            project_id="p", generation_id="g",
            rtl_sources=[("pwm8.sv", PWM)],
            strategy_profile="formal_proof",
            disable_strategies=["llm_signoff_review", "llm_sva_enrichment", "cover_reachability", "formal_prove"],
            knob_overrides={"seeds": [1], "assertion_targets": 1, "assertion_mutants": 5, "assertion_kill_min": 1.0},
            llm_assertion_complete=llm,
        ):
            events.append(ev)

    asyncio.run(_run())
    res = next(e for e in events if e["type"] == "pipeline_result")
    ak = res["strategy_results"]["assertion_kill"]
    assert ak["before_killed"] == 1 and ak["killed"] >= 3
    assert ak["accepted"] and ak["accepted"][0]["keys"] == ["p_ck_off_by_one_0"]
    assert "p_ck_off_by_one_0" in res["sva_sv"] and ".cnt(cnt)" in res["sva_sv"]
    assert res["formal_result"]["ok"] is True
    finding = next(f for f in res["findings"] if f["id"] == "assertion_kill")
    assert finding["blocking"] is True and finding["status"] == "below_target" and finding["proof"] is False
    gate = next(g for g in res["signoff_record"]["gates"] if g["id"] == "g_strategies")
    assert gate["status"] == "fail"
    assert any(e.get("stage") == "assertions" and e.get("status") == "error" for e in events)
