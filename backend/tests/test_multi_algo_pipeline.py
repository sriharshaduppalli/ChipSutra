"""Best-of-N selection, formal modes, strategy gate and the multi-algorithm pipeline."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "chipsutra_test")

import best_of_n  # noqa: E402
import dv_verify  # noqa: E402
import formal_verify  # noqa: E402
from best_of_n import candidate_temperature, clamp_n, select_best_testbench  # noqa: E402
from dv_verify import verilator_bin  # noqa: E402
from formal_verify import instrument_cover_monitors, run_formal_modes  # noqa: E402
from signoff_autopilot import GATE_METADATA, reseed_tb, run_auto_verify_pipeline  # noqa: E402
from signoff_evidence import build_gates, build_record, compact_strategies, verify_record  # noqa: E402

DUTS = Path(__file__).resolve().parents[1] / "scripts" / "eval_suite" / "duts"

MIXER = """module mixer4 (
  input  wire [3:0] a,
  input  wire [3:0] b,
  output wire [3:0] y
);
  assign y = (a ^ b) + 4'd3;
endmodule
"""

GOOD_FILL = """function void predict(logic [3:0] a, logic [3:0] b);
  expected = (a ^ b) + 4'd3;
endfunction
function bit check(logic [3:0] y);
  return (y === expected);
endfunction
"""
WRONG_FILL = GOOD_FILL.replace("(a ^ b) + 4'd3", "(a & b) + 4'd3")


def _collect(gen):
    async def _run():
        events = []
        async for ev in gen:
            events.append(ev)
        return events

    return asyncio.run(_run())


# ---- best_of_n ----

def test_temperature_schedule_and_clamp():
    assert candidate_temperature(0) == 0.08
    assert candidate_temperature(2) == 0.38
    assert clamp_n(99) == best_of_n.MAX_CANDIDATES
    assert clamp_n(-3) == 0 and clamp_n("x") == 0


def _patch_judge(monkeypatch, verdicts):
    monkeypatch.setattr(best_of_n, "verilator_bin", lambda: "verilator")

    def _judge(tb_sv, **_kw):
        return dict(verdicts[tb_sv])

    monkeypatch.setattr(best_of_n, "_judge", _judge)


def test_best_of_n_simulator_decides_not_score(monkeypatch):
    _patch_judge(monkeypatch, {
        "BASE": {"sim_pass": True, "mutant_killed": False},
        "PRETTY_BUT_FAILS": {"sim_pass": False, "mutant_killed": False},
        "KILLS": {"sim_pass": True, "mutant_killed": True, "mutant": "op_swap"},
    })
    benches = ["PRETTY_BUT_FAILS", "KILLS"]

    async def draft(i):
        return benches[i]

    scores = {"BASE": 60, "PRETTY_BUT_FAILS": 100, "KILLS": 70}
    res = asyncio.run(select_best_testbench(
        n=2, rtl_sources=[("d.sv", "")], tb_name="d_tb.sv", baseline_tb="BASE",
        draft=draft, score=scores.__getitem__,
    ))
    assert res["selected_by"] == "simulator_verdict_and_mutant_kill"
    assert res["winner"]["label"] == "candidate_2"
    assert res["improved_on_baseline"] is True
    assert all("tb_sv" not in c for c in res["candidates"])


def test_best_of_n_baseline_wins_ties_and_survives_draft_errors(monkeypatch):
    _patch_judge(monkeypatch, {
        "BASE": {"sim_pass": True, "mutant_killed": True},
        "SAME": {"sim_pass": True, "mutant_killed": True},
    })

    async def draft(i):
        if i == 0:
            raise RuntimeError("model timeout")
        if i == 1:
            return None
        return "SAME"

    res = asyncio.run(select_best_testbench(
        n=3, rtl_sources=[("d.sv", "")], tb_name="d_tb.sv", baseline_tb="BASE",
        draft=draft, score=lambda _s: 50,
    ))
    assert res["winner"]["origin"] == "deterministic"
    assert res["improved_on_baseline"] is False
    errs = [c for c in res["candidates"] if c.get("error")]
    assert len(errs) == 2


def test_best_of_n_oracle_less_baseline_only_falls_back(monkeypatch):
    judged = []
    verdicts = {
        "PASS_NO_KILL": {"sim_pass": True, "mutant_killed": False},
        "PASS_KILL": {"sim_pass": True, "mutant_killed": True},
    }
    monkeypatch.setattr(best_of_n, "verilator_bin", lambda: "verilator")

    def _judge(tb_sv, **_kw):
        judged.append(tb_sv)
        return dict(verdicts[tb_sv])

    monkeypatch.setattr(best_of_n, "_judge", _judge)

    async def run(benches):
        async def draft(i):
            return benches[i]

        return await select_best_testbench(
            n=len(benches), rtl_sources=[("d.sv", "")], tb_name="d_tb.sv", baseline_tb="XCHECK",
            draft=draft, score=lambda _s: 50, baseline_can_win=False,
        )

    won = asyncio.run(run(["PASS_NO_KILL", "PASS_KILL"]))
    assert won["winner"]["label"] == "candidate_2"
    assert "XCHECK" not in judged, "the oracle-less baseline is never simulated"
    assert won["candidates"][0]["judged"] is False

    fallback = asyncio.run(run(["PASS_NO_KILL"]))
    assert fallback["winner"]["origin"] == "deterministic"
    assert fallback["improved_on_baseline"] is False


def test_best_of_n_without_simulator_keeps_baseline(monkeypatch):
    monkeypatch.setattr(best_of_n, "verilator_bin", lambda: None)

    async def draft(_i):
        return "CAND"

    res = asyncio.run(select_best_testbench(
        n=2, rtl_sources=[("d.sv", "")], tb_name="d_tb.sv", baseline_tb="BASE",
        draft=draft, score=lambda s: 100 if s == "CAND" else 1,
    ))
    assert res["selected_by"] == "structure_score_only"
    assert res["winner"]["tb_sv"] == "BASE"


# ---- formal modes / cover reachability ----

SVA = """module counter_en_sva(input logic clk, input logic rst_n, input logic en, input logic [3:0] count);
  a_hold: assert property (@(posedge clk) disable iff (!rst_n) !en |=> $stable(count));
  c_en: cover property (@(posedge clk) disable iff (!rst_n) en);
  c_wrap: cover property (@(posedge clk) disable iff (!rst_n) (count == 4'hF) && en);
  c_seq: cover property (@(posedge clk) en ##1 !en);
endmodule
"""


def test_instrument_cover_monitors_only_single_cycle_covers():
    out, names = instrument_cover_monitors(SVA)
    assert names == ["c_en", "c_wrap"]
    assert "always @(posedge clk) if (!(!rst_n) && (en)) _chipsutra_cov_c_en <= _chipsutra_cov_c_en + 1;" in out
    assert 'final $display("COVER_HIT c_wrap %0d", _chipsutra_cov_c_wrap);' in out
    assert "_chipsutra_cov_c_seq" not in out
    assert out.index("ChipSutra cover-reachability") < out.rindex("endmodule")
    assert instrument_cover_monitors("module x; endmodule") == ("module x; endmodule", [])


def test_run_formal_modes_without_sby_runs_once_and_labels_bounded(monkeypatch):
    calls = []

    def fake(rtl_sources, *, mode="bmc", **_kw):
        calls.append(mode)
        return {"ok": True, "status": "pass", "engine": "verilator_sva", "proof_kind": "bounded_sim",
                "is_unbounded_proof": False, "cover_summary": {"reached": 1, "total": 2, "unreached": ["c_wrap"]}}

    monkeypatch.setattr(formal_verify, "select_formal_engine", lambda: ("verilator_sva", "verilator"))
    monkeypatch.setattr(formal_verify, "run_formal_verification", fake)
    res = run_formal_modes([("d.sv", "")], modes=["bmc", "prove", "cover", "bogus"])
    assert calls == ["prove"]
    assert res["modes_requested"] == ["bmc", "prove", "cover"]
    assert "Not a proof" in res["mode_results"]["prove"]["note"]
    assert res["mode_results"]["bmc"]["note"] is None
    assert res["cover_summary"]["unreached"] == ["c_wrap"]


def test_run_formal_modes_with_sby_prefers_unbounded_proof(monkeypatch):
    def fake(rtl_sources, *, mode="bmc", **_kw):
        return {"ok": True, "status": "pass", "engine": "sby", "proof_kind": f"smt_{mode}",
                "is_unbounded_proof": mode == "prove", "requested_mode": mode}

    monkeypatch.setattr(formal_verify, "select_formal_engine", lambda: ("sby", "sby"))
    monkeypatch.setattr(formal_verify, "run_formal_verification", fake)
    res = run_formal_modes([("d.sv", "")], modes=["cover", "bmc", "prove"])
    assert res["requested_mode"] == "prove" and res["is_unbounded_proof"] is True
    only_cover = run_formal_modes([("d.sv", "")], modes=["cover", "bmc"])
    assert only_cover["requested_mode"] == "bmc", "a cover run is never the primary result"


# ---- strategy gate ----

def test_strategy_gate_only_when_strategies_ran_and_blocks_on_findings():
    base = dict(compile_ok=True, sim_pass=True, claim_label="golden")
    assert all(g["id"] != "g_strategies" for g in build_gates(**base))

    ok = build_gates(**base, strategies=[{"id": "exhaustive", "status": "pass", "engine": "verilator", "proof": True}])
    g = next(g for g in ok if g["id"] == "g_strategies")
    assert g["required"] and g["status"] == "pass" and "exhaustive: pass" in g["detail"]

    bad = build_gates(**base, strategies=[
        {"id": "constrained_random", "status": "fail", "blocking": True, "detail": "seed 13 fails"},
        {"id": "coverage_closure", "status": "below_target", "blocking": False},
    ])
    g = next(g for g in bad if g["id"] == "g_strategies")
    assert g["status"] == "fail" and g["detail"].startswith("BLOCKING")
    assert "g_strategies" in GATE_METADATA


def test_record_hash_covers_strategies_and_stays_stable_without_them():
    common = dict(project_id="p", generation_id="g", dut_name="d", claim_label="golden",
                  compile_ok=True, sim_pass=True, created_at="2026-12-20T00:00:00+00:00")
    plain = build_record(**common)
    assert "strategies" not in plain["runs"]
    finding = [{"id": "equivalence", "status": "not_equivalent", "blocking": True, "engine": "verilator_exhaustive",
                "extra": "dropped"}]
    rec = build_record(**common, strategies=finding)
    assert rec["runs"]["strategies"] == compact_strategies(finding)
    assert "extra" not in rec["runs"]["strategies"][0]
    assert rec["decision"]["status"] == "FAIL"
    assert verify_record(rec)["ok"] is True
    tampered = dict(rec, runs=dict(rec["runs"], strategies=[]))
    assert verify_record(tampered)["ok"] is False


# ---- dv_verify coverage perturbation ----

def test_coverage_perturbed_run_falls_back_to_uninstrumented_verdict(monkeypatch):
    calls = []

    def fake_once(sources, *, coverage, **_kw):
        calls.append(coverage)
        if coverage:
            return {"ok": False, "sim_pass": False, "reason": "sim_failed", "coverage": {"overall": 40.0}}
        return {"ok": True, "sim_pass": True, "reason": "pass"}

    monkeypatch.setattr(dv_verify, "_verify_sv_sources_once", fake_once)
    res = dv_verify.verify_sv_sources([("a.sv", "x")], mode="run", coverage=True)
    assert calls == [True, False]
    assert res["ok"] is True and res["coverage"] is None and res["coverage_perturbed"] is True
    assert dv_verify.verify_status_for_learning(res)["coverage_perturbed"] is True


def test_coverage_run_real_failure_is_not_masked(monkeypatch):
    def fake_once(sources, *, coverage, **_kw):
        return {"ok": False, "sim_pass": False, "reason": "sim_failed", "coverage": {"overall": 40.0} if coverage else None}

    monkeypatch.setattr(dv_verify, "_verify_sv_sources_once", fake_once)
    res = dv_verify.verify_sv_sources([("a.sv", "x")], mode="run", coverage=True)
    assert res["ok"] is False and res["coverage"] == {"overall": 40.0}
    assert "coverage_perturbed" not in res


def test_combo_bench_wires_model_predictor_into_scoreboard():
    from rtl_ports import extract_modules
    from tb_model_fill import scoreboard_from_reply
    from tb_skeleton import render_class_sv_tb

    mod = extract_modules(MIXER)[0]
    x_only = render_class_sv_tb(mod, cycles=16, seed=1)
    assert "unproven combo" in x_only and "predict(" not in x_only

    filled = render_class_sv_tb(mod, cycles=16, seed=1, scoreboard_fill=scoreboard_from_reply(GOOD_FILL, out_name="y"))
    assert "model-predictor combo" in filled
    assert "function bit check_out(logic [3:0] y);" in filled
    assert "predict(a, b);" in filled and "check(t.a, t.b, p.y)" in filled
    assert "expected = (a ^ b) + 4'd3;" in filled


def test_reseed_tb():
    tb = "initial begin\n  void'($urandom(1));\nend\n"
    assert "void'($urandom(13));" in reseed_tb(tb, 13)
    assert reseed_tb("initial begin end", 3) is None


# ---- API ----

class _Cur:
    def __init__(self, docs):
        self._d = docs

    def sort(self, *_a, **_k):
        return self

    async def to_list(self, n):
        return self._d[:n]


class _Files:
    def __init__(self, docs):
        self._d = docs

    def find(self, query, *_a, **_k):
        ids = (query.get("id") or {}).get("$in")
        docs = [d for d in self._d if ids is None or d["id"] in ids]
        if ids is None and query.get("kind"):
            docs = [d for d in docs if d.get("kind") == query["kind"]]
        return _Cur(docs)


class _Runs:
    def __init__(self):
        self.inserted = []

    async def insert_one(self, doc):
        self.inserted.append(doc)
        doc["_id"] = "oid"


def _fake_server(monkeypatch, files):
    import server

    class _DB:
        pass

    db = _DB()
    db.files = _Files(files)
    db.equiv_runs = _Runs()

    async def _req(*_a, **_k):
        return {"id": "p1"}

    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server, "require_project", _req)
    monkeypatch.setattr(server, "_get_file_text", lambda f: f["text"])
    return server, db


def test_plan_endpoint_recommends_and_validates(monkeypatch):
    from fastapi import HTTPException

    gold = (DUTS / "alu4.sv").read_text(encoding="utf-8")
    server, _db = _fake_server(monkeypatch, [
        {"id": "f1", "kind": "rtl", "original_filename": "alu4.sv", "text": gold},
        {"id": "f2", "kind": "rtl", "original_filename": "alu4_ref.sv", "text": gold},
    ])
    user = {"id": "u1"}
    plan = asyncio.run(server.project_verify_plan("p1", server.VerifyPlanIn(rtl_file_ids=["f1"]), user=user))
    assert plan["profile"] == "formal_proof" and plan["traits"]["combinational"] is True
    assert "exhaustive" in [r["id"] for r in plan["strategies"]]

    eco = asyncio.run(server.project_verify_plan(
        "p1", server.VerifyPlanIn(rtl_file_ids=["f1"], reference_file_ids=["f2"]), user=user))
    assert eco["profile"] == "equivalence_eco"

    with pytest.raises(HTTPException) as bad_profile:
        asyncio.run(server.project_verify_plan("p1", server.VerifyPlanIn(strategy_profile="yolo"), user=user))
    assert bad_profile.value.status_code == 400
    with pytest.raises(HTTPException) as bad_sid:
        asyncio.run(server.project_verify_plan(
            "p1", server.VerifyPlanIn(enable_strategies=["format_c_drive"]), user=user))
    assert "format_c_drive" in bad_sid.value.detail


def test_equivalence_endpoint_rejects_same_file_and_persists(monkeypatch):
    from fastapi import HTTPException

    import equiv_check

    gold = (DUTS / "alu4.sv").read_text(encoding="utf-8")
    server, db = _fake_server(monkeypatch, [
        {"id": "f1", "kind": "rtl", "original_filename": "alu4.sv", "text": gold},
        {"id": "f2", "kind": "rtl", "original_filename": "alu4_ref.sv", "text": gold},
    ])
    user = {"id": "u1"}
    with pytest.raises(HTTPException):
        asyncio.run(server.project_equivalence("p1", server.EquivalenceIn(rtl_file_ids=["f1"]), user=user))
    with pytest.raises(HTTPException):
        asyncio.run(server.project_equivalence(
            "p1", server.EquivalenceIn(rtl_file_ids=["f1"], reference_file_ids=["f1"]), user=user))

    monkeypatch.setattr(equiv_check, "select_equiv_engine", lambda: ("none", None))
    out = asyncio.run(server.project_equivalence(
        "p1", server.EquivalenceIn(rtl_file_ids=["f1"], reference_file_ids=["f2"]), user=user))
    assert out["status"] == "skipped" and out["is_tool_of_record"] is False
    assert "_id" not in out
    assert db.equiv_runs.inserted[0]["reference_file_ids"] == ["f2"]


# ---- end-to-end (Verilator) ----

@pytest.mark.serial
@pytest.mark.verilator
@pytest.mark.skipif(not verilator_bin(), reason="verilator not installed")
def test_pipeline_best_of_n_promotes_and_exhaustive_proves_custom_dut():
    replies = {0: WRONG_FILL, 1: GOOD_FILL}
    temps = []

    async def candidate(prompt, temperature):
        temps.append(temperature)
        assert "mixer4" in prompt
        return replies[len(temps) - 1]

    events = _collect(run_auto_verify_pipeline(
        project_id="p", generation_id="g",
        rtl_sources=[("mixer4.sv", MIXER)],
        strategy_profile="bug_hunt",
        disable_strategies=["mutation", "constrained_random", "llm_signoff_review"],
        knob_overrides={"best_of_n": 2, "seeds": [1]},
        llm_candidate_complete=candidate,
    ))
    res = next(e for e in events if e["type"] == "pipeline_result")
    assert temps == [candidate_temperature(0), candidate_temperature(1)]
    bon = res["strategy_results"]["best_of_n"]
    assert bon["winner"] == "candidate_2"
    rows = {c["label"]: c for c in bon["candidates"]}
    assert rows["candidate_1"]["sim_pass"] is False
    assert rows["candidate_2"]["sim_pass"] is True and rows["candidate_2"]["mutant_killed"] is True

    assert res["learning"]["claim"]["label"] == "promoted"
    exh = res["strategy_results"]["exhaustive"]
    assert exh["checker"] == "model_predictor" and exh["is_proof"] is True
    rec = res["signoff_record"]
    strat = {s["id"]: s for s in rec["runs"]["strategies"]}
    assert strat["exhaustive"]["proof"] is True
    assert next(g for g in rec["gates"] if g["id"] == "g_strategies")["status"] == "pass"
    assert any(e.get("stage") == "plan" and e.get("status") == "done" for e in events)


@pytest.mark.serial
@pytest.mark.verilator
@pytest.mark.skipif(not verilator_bin(), reason="verilator not installed")
def test_pipeline_eco_blocks_signoff_on_non_equivalent_revision():
    gold = (DUTS / "alu4.sv").read_text(encoding="utf-8")
    revised = gold.replace("y = a & b", "y = a ^ b")
    events = _collect(run_auto_verify_pipeline(
        project_id="p", generation_id="g",
        rtl_sources=[("alu4.sv", revised)],
        reference_sources=[("alu4_ref.sv", gold)],
        strategy_profile="auto",
        use_llm=False,
    ))
    res = next(e for e in events if e["type"] == "pipeline_result")
    assert res["plan"]["profile"] == "equivalence_eco"
    eq = res["strategy_results"]["equivalence"]
    assert eq["status"] == "not_equivalent" and eq["counterexample"]
    rec = res["signoff_record"]
    assert rec["decision"]["status"] == "FAIL"
    gate = next(g for g in rec["gates"] if g["id"] == "g_strategies")
    assert gate["status"] == "fail" and gate["detail"].startswith("BLOCKING")
    assert res["analysis"]["ready_to_sign"] is False
