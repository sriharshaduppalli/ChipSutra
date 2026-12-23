"""Tests for honest claim downgrade when simulation fails."""
from bench_claim import public_claim
from dv_verify import verify_status_for_learning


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


def test_verify_status_keeps_sim_log_tail_only_on_failure():
    long_log = "\n".join(f"line {i}: {'x' * 120}" for i in range(25)) + "\nFAIL: mismatch on sda_out\n"
    fail = verify_status_for_learning({"ok": True, "sim_pass": False, "sim_log": long_log})
    assert fail["sim_pass"] is False
    assert "sim_log_tail" in fail
    assert "FAIL: mismatch on sda_out" in fail["sim_log_tail"]
    assert len(fail["sim_log_tail"]) <= 1200
    assert len(fail["sim_log_tail"].splitlines()) <= 12

    passed = verify_status_for_learning({"ok": True, "sim_pass": True, "sim_log": "PASS"})
    assert "sim_log_tail" not in passed
