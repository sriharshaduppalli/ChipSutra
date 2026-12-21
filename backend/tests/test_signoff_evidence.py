"""Sign-off evidence records: hashing, gates, waivers, verdicts."""
from datetime import date

from signoff_evidence import (
    apply_waivers,
    artifact_entry,
    artifacts_digest,
    build_gates,
    build_record,
    is_commercial_simulator,
    record_markdown,
    rehash_with_content,
    restate_waivers,
    sha256_text,
    sign_record,
    verify_record,
    waiver_state,
)

TODAY = date(2026, 11, 15)


def _rtl():
    return "module dut(input wire clk, output reg q); always @(posedge clk) q <= ~q; endmodule\n"


def _tb():
    return "module dut_tb; logic clk = 0; always #5 clk = ~clk; endmodule\n"


def _full(**over):
    kw = dict(
        project_id="p1",
        dut_name="dut",
        level="block",
        profile="signoff",
        protocol="counter",
        claim_label="golden",
        artifacts={
            "rtl": [artifact_entry("dut.sv", _rtl())],
            "tb": [artifact_entry("dut_tb.sv", _tb())],
        },
        simulator={"engine": "vcs", "version": "V-2023.12", "commercial": True},
        tool_versions={"vcs": "V-2023.12"},
        compile_ok=True,
        sim_pass=True,
        seeds=[1, 2, 3],
        mutation={"kill_rate": 1.0, "killed": 6, "survived": 0, "total": 6, "baseline_pass": True},
        coverage={"overall": 88.0, "source": "ucis"},
        formal={"status": "pass", "prover": "vc-formal"},
        today=TODAY,
    )
    kw.update(over)
    return build_record(**kw)


# ---------------- record integrity ----------------
def test_record_id_is_content_hash():
    r = _full()
    assert r["record_id"].startswith("sha256:")
    v = verify_record(r)
    assert v["record_id"] == v["recomputed_id"]
    # A PASS that no human has accepted is reported, not silently blessed.
    assert v["ok"] is False
    assert any("unsigned" in p for p in v["problems"])


def test_tampering_is_detected():
    r = _full()
    r["runs"]["sim"]["pass"] = False
    v = verify_record(r)
    assert v["ok"] is False
    assert any("hash mismatch" in p for p in v["problems"])


def test_artifact_tampering_is_detected():
    r = _full()
    r["artifacts"]["tb"][0]["sha256"] = sha256_text("a different bench")
    v = verify_record(r)
    assert v["ok"] is False
    assert any("artifact digest" in p for p in v["problems"])


def test_artifact_digest_order_independent():
    a = {"rtl": [artifact_entry("dut.sv", _rtl())], "tb": [artifact_entry("tb.sv", _tb())]}
    b = {"tb": [artifact_entry("tb.sv", _tb())], "rtl": [artifact_entry("dut.sv", _rtl())]}
    assert artifacts_digest(a) == artifacts_digest(b)


def test_rehash_detects_content_change():
    r = _full()
    ok = rehash_with_content(r, {"dut.sv": _rtl(), "dut_tb.sv": _tb()})
    assert ok["ok"] is True and ok["checked"] == 2
    bad = rehash_with_content(r, {"dut.sv": _rtl().replace("~q", "q")})
    assert bad["ok"] is False
    assert bad["mismatches"][0]["path"] == "dut.sv"


# ---------------- decision honesty ----------------
def test_full_signoff_record_passes_but_is_unsigned():
    r = _full()
    assert r["decision"]["status"] == "PASS"
    v = verify_record(r)
    assert any("unsigned" in p for p in v["problems"])


def test_signed_pass_record_verifies():
    r = sign_record(_full(), signed_by="lead@example.com", signed_at="2026-11-15T00:00:00Z")
    assert verify_record(r)["ok"] is True


def test_signing_after_stamp_invalidates_record():
    r = _full()
    r["signature"] = {"signed_by": "lead@example.com", "signed_at": "2026-11-15T00:00:00Z"}
    v = verify_record(r)
    assert v["ok"] is False
    assert any("hash mismatch" in p for p in v["problems"])


def test_verilator_readiness_is_conditional_not_signoff():
    r = build_record(
        dut_name="dut",
        level="block",
        profile="readiness",
        claim_label="golden",
        artifacts={"rtl": [artifact_entry("dut.sv", _rtl())]},
        simulator={"engine": "verilator", "version": "5.032"},
        compile_ok=True,
        sim_pass=True,
        seeds=[1],
        today=TODAY,
    )
    dec = r["decision"]
    assert dec["status"] == "CONDITIONAL_PASS"
    assert r["simulator"]["is_tool_of_record"] is False
    assert "not_vendor" not in dec["status"].lower()
    assert any("g_coverage" in c for c in dec["conditions"])


def test_verilator_cannot_be_signoff():
    r = build_record(
        dut_name="dut",
        level="block",
        profile="signoff",
        claim_label="golden",
        simulator={"engine": "verilator", "version": "5.032"},
        compile_ok=True,
        sim_pass=True,
        mutation={"kill_rate": 1.0, "total": 6},
        coverage={"overall": 90.0},
        formal={"status": "pass"},
        today=TODAY,
    )
    assert r["decision"]["status"] == "FAIL"
    assert any("g_tool_of_record" in b for b in r["decision"]["blockers"])


def test_unproven_claim_blocks_even_with_green_sims():
    r = build_record(
        dut_name="dut",
        profile="readiness",
        claim_label="unproven",
        simulator={"engine": "verilator"},
        compile_ok=True,
        sim_pass=True,
        seeds=[1],
        today=TODAY,
    )
    assert r["decision"]["status"] == "FAIL"
    assert any("g_claim" in b for b in r["decision"]["blockers"])


def test_no_evidence_is_fail_not_flattering():
    r = build_record(dut_name="dut", profile="readiness", today=TODAY)
    assert r["decision"]["status"] == "FAIL"
    blockers = " ".join(r["decision"]["blockers"])
    assert "g_compile" in blockers and "g_sim" in blockers


def test_signoff_profile_requires_coverage_and_formal():
    r = build_record(
        dut_name="dut",
        profile="signoff",
        claim_label="golden",
        simulator={"engine": "questa"},
        compile_ok=True,
        sim_pass=True,
        mutation={"kill_rate": 1.0, "total": 6},
        today=TODAY,
    )
    assert r["decision"]["status"] == "FAIL"
    blockers = " ".join(r["decision"]["blockers"])
    assert "g_coverage" in blockers and "g_formal" in blockers


def test_low_mutation_kill_rate_fails_signoff():
    r = build_record(
        dut_name="dut",
        profile="signoff",
        claim_label="golden",
        simulator={"engine": "xcelium"},
        compile_ok=True,
        sim_pass=True,
        mutation={"kill_rate": 0.4, "total": 6, "survived": 3},
        coverage={"overall": 90.0},
        formal={"status": "pass"},
        today=TODAY,
    )
    assert r["decision"]["status"] == "FAIL"
    assert any("g_mutation" in b for b in r["decision"]["blockers"])


def test_too_few_mutants_is_not_a_mutation_run():
    r = build_record(
        dut_name="dut",
        profile="readiness",
        claim_label="golden",
        simulator={"engine": "verilator"},
        compile_ok=True,
        sim_pass=True,
        mutation={"kill_rate": 1.0, "total": 1},
        today=TODAY,
    )
    g = {x["id"]: x for x in r["gates"]}["g_mutation"]
    assert g["status"] == "fail"


# ---------------- waivers ----------------
def test_waiver_absent_owner_is_inert():
    w = {"gate": "g_coverage", "owner": "", "reason": "known hole", "expires": "2027-01-01"}
    s = waiver_state(w, today=TODAY)
    assert s["valid"] is False
    assert "no owner" in s["problems"]


def test_expired_waiver_is_inert():
    w = {"gate": "g_coverage", "owner": "dv@x.com", "reason": "late IP", "expires": "2026-01-01"}
    s = waiver_state(w, today=TODAY)
    assert s["valid"] is False
    assert any("expired" in p for p in s["problems"])


def test_valid_waiver_downgrades_blocker_to_condition():
    gates = build_gates(profile="signoff", compile_ok=True, sim_pass=True, claim_label="golden",
                        simulator={"engine": "vcs"}, mutation={"kill_rate": 1.0, "total": 6},
                        formal={"status": "pass"})
    waiver = {"id": "W-1", "gate": "g_coverage", "owner": "dv-lead@x.com",
              "reason": "coverage model lands after IP drop", "expires": "2027-03-31"}
    gates2, states = apply_waivers(gates, [waiver], today=TODAY)
    cov = {g["id"]: g for g in gates2}["g_coverage"]
    assert cov["status"] == "waived"
    assert states[0]["valid"] is True
    from signoff_evidence import decide
    dec = decide(gates2, profile="signoff")
    assert dec["status"] == "CONDITIONAL_PASS"
    assert any("waived" in c for c in dec["conditions"])


def test_expired_waiver_leaves_blocker():
    gates = build_gates(profile="signoff", compile_ok=True, sim_pass=True, claim_label="golden",
                        simulator={"engine": "vcs"}, mutation={"kill_rate": 1.0, "total": 6})
    waiver = {"id": "W-2", "gate": "g_coverage", "owner": "dv@x.com",
              "reason": "old", "expires": "2025-12-31"}
    gates2, states = apply_waivers(gates, [waiver], today=TODAY)
    assert {g["id"]: g for g in gates2}["g_coverage"]["status"] == "fail"
    assert states[0]["valid"] is False


def test_waiver_does_not_fix_a_pass():
    gates = [{"id": "g_sim", "required": True, "status": "pass", "detail": "ok"}]
    gates2, _ = apply_waivers(gates, [{"id": "W", "gate": "g_sim", "owner": "a", "reason": "b", "expires": "2027-01-01"}], today=TODAY)
    assert gates2[0]["status"] == "pass"


# ---------------- design level ----------------
def test_higher_levels_require_coverage():
    b = {g["id"]: g for g in build_gates(profile="readiness", level="block")}
    assert b["g_coverage"]["required"] is False
    s = {g["id"]: g for g in build_gates(profile="readiness", level="subsystem")}
    assert s["g_coverage"]["required"] is True
    assert s["g_formal"]["required"] is True


# ---------------- checker independence ----------------
def test_independent_checker_gate_by_source():
    def gate(**kw):
        return {g["id"]: g for g in build_gates(compile_ok=True, sim_pass=True, **kw)}["g_independent_checker"]

    assert gate(profile="readiness", claim_label="golden")["required"] is False
    assert gate(profile="readiness", claim_label="golden")["status"] == "pass"
    for src in ("golden_class", "reference_rtl", "spec_derived", "spec_model_validated", "confirmed_intent"):
        g = gate(profile="signoff", claim_label="promoted", checker_source=src)
        assert g["required"] is True and g["status"] == "pass", src
    for src in ("model_from_rtl", "spec_model_unvalidated", "x_check_only"):
        g = gate(profile="signoff", claim_label="promoted", checker_source=src)
        assert g["status"] == "fail" and "not independent" in g["detail"], src
    # A promoted claim with no recorded source is not silently treated as independent.
    assert gate(profile="signoff", claim_label="promoted")["status"] == "missing"


def test_promoted_from_rtl_blocks_signoff_not_readiness():
    r = _full(claim_label="promoted", checker_source="model_from_rtl")
    assert r["design"]["checker_source"] == "model_from_rtl"
    assert any("g_independent_checker" in b for b in r["decision"]["blockers"])
    assert r["decision"]["status"] == "FAIL"
    ready = _full(profile="readiness", claim_label="promoted", checker_source="model_from_rtl")
    assert not any("g_independent_checker" in b for b in ready["decision"]["blockers"])
    spec = _full(claim_label="promoted", checker_source="spec_derived")
    assert not any("g_independent_checker" in b for b in spec["decision"]["blockers"])


def test_commercial_simulator_detection():
    assert is_commercial_simulator("VCS") is True
    assert is_commercial_simulator("questa-sim") is True
    assert is_commercial_simulator("verilator") is False
    assert is_commercial_simulator("") is False


# ---------------- restating a verdict ----------------
def test_restate_waiver_moves_fail_to_conditional():
    r = build_record(
        dut_name="dut",
        profile="signoff",
        claim_label="golden",
        simulator={"engine": "vcs"},
        compile_ok=True,
        sim_pass=True,
        mutation={"kill_rate": 1.0, "total": 6},
        formal={"status": "pass"},
        today=TODAY,
    )
    assert r["decision"]["status"] == "FAIL"
    r2 = restate_waivers(
        r,
        waivers=[{"id": "W-1", "gate": "g_coverage", "owner": "lead@x.com",
                  "reason": "coverage model lands with IP 2.0", "expires": "2027-03-31"}],
        today=TODAY,
    )
    assert r2["decision"]["status"] == "CONDITIONAL_PASS"
    assert r2["record_id"] != r["record_id"]
    assert verify_record(r2)["record_id"] == verify_record(r2)["recomputed_id"]


def test_restate_voids_prior_signature():
    r = sign_record(_full(), signed_by="lead@example.com", signed_at="2026-11-15T00:00:00Z")
    r2 = restate_waivers(r, waivers=[], today=TODAY)
    assert r2["signature"]["signed_by"] is None
    assert r2["signature"]["note"].startswith("void")


def test_restate_removing_waiver_restores_blocker():
    r = build_record(
        dut_name="dut",
        profile="signoff",
        claim_label="golden",
        simulator={"engine": "vcs"},
        compile_ok=True,
        sim_pass=True,
        mutation={"kill_rate": 1.0, "total": 6},
        formal={"status": "pass"},
        waivers=[{"id": "W-1", "gate": "g_coverage", "owner": "a@x.com",
                  "reason": "temp", "expires": "2027-03-31"}],
        today=TODAY,
    )
    assert r["decision"]["status"] == "CONDITIONAL_PASS"
    r2 = restate_waivers(r, waivers=[], today=TODAY)
    assert r2["decision"]["status"] == "FAIL"
    cov = {g["id"]: g for g in r2["gates"]}["g_coverage"]
    assert cov["status"] == "fail"
    assert "[waived by" not in cov["detail"]


# ---------------- report ----------------
def test_markdown_report_states_decision_and_seeds():
    md = record_markdown(_full())
    assert "Sign-off evidence — dut" in md
    assert r"**PASS**" in md
    assert "1, 2, 3" in md
    assert "dut.sv" in md
    assert "not a vendor tapeout certificate" in md
