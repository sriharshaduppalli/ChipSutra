"""Tests for honest claim downgrade when simulation fails."""
from bench_claim import public_claim


def test_golden_claim_downgrades_when_sim_fails():
    out = public_claim({"label": "golden", "reason": "matched"}, sim_pass=False)
    assert out["label"] == "unproven"
    assert out["downgraded_from"] == "golden"
    assert out["sim_pass"] is False
    assert "simulation did not pass" in out["note"].lower()


def test_golden_claim_preserved_when_sim_passes_or_skipped():
    out_pass = public_claim({"label": "golden", "reason": "matched"}, sim_pass=True)
    assert out_pass["label"] == "golden"
    assert "downgraded_from" not in out_pass

    out_skip = public_claim({"label": "golden", "reason": "matched"}, sim_pass=None)
    assert out_skip["label"] == "golden"
    assert "downgraded_from" not in out_skip
