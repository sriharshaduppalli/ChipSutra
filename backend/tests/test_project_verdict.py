"""Project verdict: one answer from the per-design evidence records.

The prior state: `/projects/{pid}/signoff` returned only the soft readiness board
(tiles + 0-100 score that could never fail), while the hash-stamped records held
the real gates. A customer asking "can I sign this?" got two answers.

Rules pinned here:
  - records are authoritative; the board is supporting evidence
  - the worst record decides (never PASS while any design is FAIL)
  - an unsigned PASS degrades to CONDITIONAL_PASS
"""
from datetime import date

from signoff_evidence import aggregate_project_verdict, build_record

TODAY = date(2026, 12, 13)


def _rec(name="dut", *, sim_pass=True, coverage=90.0, profile="readiness",
         claim="golden", signed=False, engine="verilator"):
    r = build_record(
        dut_name=name,
        profile=profile,
        claim_label=claim,
        simulator={"engine": engine, "version": "5.032"},
        compile_ok=True,
        sim_pass=sim_pass,
        mutation={"kill_rate": 1.0, "total": 6},
        coverage={"overall": coverage, "source": "coverage.dat"} if coverage is not None else None,
        formal={"status": "pass"},
        today=TODAY,
    )
    if signed:
        r["signature"] = {"signed_by": "lead@x.com", "signed_at": "2026-12-13T00:00:00Z"}
    return r


def _commercial(name="dut", *, signed=True):
    """A record that can actually reach PASS: commercial sim + all gates green."""
    return _rec(name, profile="signoff", signed=signed, engine="vcs")


# ---------------- no evidence ----------------
def test_no_records_is_no_evidence_not_pass():
    v = aggregate_project_verdict([])
    assert v["status"] == "NO_EVIDENCE"
    assert v["designs"] == []
    assert any("no hash-stamped" in b.lower() for b in v["blockers"])


def test_records_without_gates_are_ignored():
    v = aggregate_project_verdict([{"design": {"dut": "x"}}])
    assert v["status"] == "NO_EVIDENCE"


# ---------------- single design ----------------
def test_single_passing_signed_record_is_pass():
    """A true PASS needs a commercial simulator of record plus a signature."""
    v = aggregate_project_verdict([_commercial(signed=True)])
    assert v["status"] == "PASS"
    assert v["design_count"] == 1


def test_verilator_record_is_conditional_not_pass():
    """Verilator cannot be a tool of record, so readiness evidence never PASSes."""
    v = aggregate_project_verdict([_rec(signed=True)])
    assert v["status"] == "CONDITIONAL_PASS"


def test_unsigned_pass_degrades_to_conditional():
    """No human has accepted it, so it cannot be a clean PASS."""
    v = aggregate_project_verdict([_rec(signed=False)])
    assert v["status"] == "CONDITIONAL_PASS"
    assert v["unsigned"] == ["dut"]


def test_failing_record_is_fail():
    v = aggregate_project_verdict([_rec(sim_pass=False, signed=True)])
    assert v["status"] == "FAIL"
    assert v["failing"] == ["dut"]


def test_unproven_claim_fails_the_record():
    v = aggregate_project_verdict([_rec(claim="unproven", signed=True)])
    assert v["status"] == "FAIL"


# ---------------- multiple designs ----------------
def test_worst_record_decides():
    good = _rec("good", signed=True)
    bad = _rec("bad", sim_pass=False, signed=True)
    v = aggregate_project_verdict([good, bad])
    assert v["status"] == "FAIL"
    assert v["failing"] == ["bad"]
    assert any("bad:" in b for b in v["blockers"])


def test_all_good_but_one_unsigned_is_conditional():
    v = aggregate_project_verdict([
        _commercial("a", signed=True),
        _rec("b", signed=False),
    ])
    assert v["status"] == "CONDITIONAL_PASS"
    assert v["unsigned"] == ["b"]


def test_design_names_are_listed():
    v = aggregate_project_verdict([
        _commercial("alpha", signed=True),
        _commercial("beta", signed=True),
    ])
    assert {d["design"] for d in v["designs"]} == {"alpha", "beta"}


def test_per_design_row_carries_the_evidence():
    r = _rec("counter_en", signed=True)
    v = aggregate_project_verdict([r])
    row = v["designs"][0]
    assert row["record_id"] == r["record_id"]
    assert row["coverage"] == 90.0
    assert row["simulator"] == "verilator"
    assert row["signed_by"] == "lead@x.com"


# ---------------- board relationship ----------------
def test_board_is_attached_as_supporting_evidence():
    v = aggregate_project_verdict([_rec(signed=True)], board={"score": 88, "tiles": []})
    assert v["board"]["score"] == 88
    assert "supporting evidence" in v["meaning"]


def test_verdict_never_claims_vendor_signoff():
    v = aggregate_project_verdict([_commercial(signed=True)])
    assert "not a vendor tapeout certificate" in v["meaning"]


# ---------------- tool of record ----------------
def test_readiness_profile_is_never_a_clean_vendor_pass():
    """Verilator evidence is internal acceptance only, whatever the gates say."""
    v = aggregate_project_verdict([_rec(profile="readiness", signed=True)])
    assert v["designs"][0]["tool_of_record"] is False
