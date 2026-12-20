"""Tests for 1-Click Auto-Verify pipeline, ChipSutra-VLSI Sign-Off Analyst,
and per-DUT newest-record signoff resolution.
"""
from __future__ import annotations

import asyncio
import os
from datetime import date
from pathlib import Path

import pytest

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "chipsutra_test")

import server  # noqa: E402
from dv_verify import verilator_bin  # noqa: E402
from signoff_autopilot import (  # noqa: E402
    analyze_signoff_with_llm,
    build_signoff_analysis,
    run_auto_verify_pipeline,
)
from signoff_evidence import aggregate_project_verdict, build_record, sign_record  # noqa: E402

DUTS = Path(__file__).resolve().parents[1] / "scripts" / "eval_suite" / "duts"
TODAY = date(2026, 12, 20)


def _sample_record(*, dut: str = "counter_en", sim_pass: bool = True, signed: bool = False):
    rec = build_record(
        project_id="p1",
        generation_id="g_new",
        dut_name=dut,
        profile="readiness",
        claim_label="golden",
        simulator={"engine": "verilator", "version": "5.032"},
        compile_ok=True,
        sim_pass=sim_pass,
        seeds=[1, 7],
        mutation={"kill_rate": 1.0, "total": 5, "killed": 5, "survived": 0},
        coverage={"overall": 96.0, "source": "coverage.dat"},
        formal={"status": "pass", "prover": "verilator_sva"},
        today=TODAY,
    )
    return sign_record(rec, signed_by="dv-lead@chipsutra.io", signing_secret="test-secret") if signed else rec


def test_build_signoff_analysis_marks_ready_to_sign():
    rec = _sample_record(sim_pass=True, signed=False)
    verdict = aggregate_project_verdict([rec])
    ana = build_signoff_analysis(verdict, [rec])
    assert ana["ready_to_sign"] is True
    assert ana["already_signed"] is False
    assert ana["confidence_score"] >= 85
    assert ana["next_actions"][0]["id"] == "sign_record"


def test_build_signoff_analysis_recognizes_signed_ed25519_record():
    rec = _sample_record(sim_pass=True, signed=True)
    verdict = aggregate_project_verdict([rec])
    ana = build_signoff_analysis(verdict, [rec])
    assert ana["already_signed"] is True
    assert ana["ready_to_sign"] is False
    assert ana["crypto_verified"] is True


def test_analyze_signoff_with_llm_attaches_executive_review():
    rec = _sample_record(sim_pass=True, signed=False)
    verdict = aggregate_project_verdict([rec])

    async def fake_llm(prompt: str) -> str:
        assert "counter_en" in prompt
        assert "g_formal" in prompt
        return "1. **Verdict Summary**: Ready for internal block readiness sign-off."

    ana = asyncio.run(
        analyze_signoff_with_llm(
            verdict, [rec], llm_complete=fake_llm, model_name="chipsutra-vlsi:7b"
        )
    )
    assert ana["llm_model"] == "chipsutra-vlsi:7b"
    assert "Ready for internal block readiness sign-off" in ana["llm_review"]


def test_project_signoff_supersedes_older_failed_record_for_same_dut(monkeypatch):
    newer_good = _sample_record(dut="counter_en", sim_pass=True, signed=False)
    older_bad = _sample_record(dut="counter_en", sim_pass=False, signed=False)

    class _Cur:
        def __init__(self, docs):
            self._d = docs

        def sort(self, *_a, **_k):
            return self

        async def to_list(self, n):
            return self._d[:n]

    class _Coll:
        def __init__(self, docs):
            self._d = docs

        def find(self, *_a, **_k):
            return _Cur(self._d)

    class _FakeDB:
        generations = _Coll(
            [
                {"id": "g_new", "project_id": "p1", "module": "testbench", "learning": {"signoff_record": newer_good}},
                {"id": "g_old", "project_id": "p1", "module": "testbench", "learning": {"signoff_record": older_bad}},
            ]
        )
        coverage_runs = _Coll([])
        cdc_runs = _Coll([])
        formal_runs = _Coll([])
        simulations = _Coll([])
        synth_runs = _Coll([])
        sta_runs = _Coll([])

    async def _req(*_a, **_k):
        return {"id": "p1", "user_id": "u1"}

    monkeypatch.setattr(server, "db", _FakeDB())
    monkeypatch.setattr(server, "require_project", _req)

    out = asyncio.run(server.project_signoff("p1", user={"id": "u1", "email": "dv@x.com"}))
    assert out["design_count"] == 1
    assert out["status"] == "CONDITIONAL_PASS"
    assert out["analysis"]["ready_to_sign"] is True
    assert out["records"][0]["generation_id"] == "g_new"


@pytest.mark.serial
@pytest.mark.verilator
@pytest.mark.skipif(not verilator_bin(), reason="verilator not installed")
def test_auto_verify_pipeline_end_to_end_and_ed25519_sign():
    rtl = (DUTS / "counter_en.sv").read_text(encoding="utf-8")

    async def _run():
        final = None
        async for ev in run_auto_verify_pipeline(
            project_id="p_auto",
            generation_id="g_auto",
            rtl_sources=[("counter_en.sv", rtl)],
            use_llm=False,
        ):
            if ev.get("type") == "pipeline_result":
                final = ev
        return final

    res = asyncio.run(_run())
    assert res is not None
    rec = res["signoff_record"]
    assert rec["decision"]["status"] in ("CONDITIONAL_PASS", "PASS")
    assert res["analysis"]["ready_to_sign"] is True

    signed = sign_record(rec, signed_by="sriharsha", signing_secret="unit-test-key")
    ana_after = build_signoff_analysis(aggregate_project_verdict([signed]), [signed])
    assert ana_after["already_signed"] is True
    assert ana_after["crypto_verified"] is True
