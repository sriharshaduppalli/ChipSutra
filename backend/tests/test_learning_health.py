"""Learning loops must report reality, not configuration.

The prior bug: /learning/status reported every loop as "live" purely because
CHIPSUTRA_LEARNING_LOOPS was not "0", while the store held zero rows and the
append path swallowed write errors. A learning system that dies silently is
worse than one that is honestly switched off.
"""
import json
from pathlib import Path

import learning_loop
from core.layout import shown_path
from learning_loop import (
    learning_dir,
    learning_health,
    learning_status,
    record_experience,
    record_feedback,
)


def _iso(tmp_path, monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_LEARNING_DIR", str(tmp_path / "learning"))


# ---------------- health surface ----------------
def test_health_reports_empty_store_honestly(tmp_path, monkeypatch):
    _iso(tmp_path, monkeypatch)
    h = learning_health()
    assert h["writable"] is True
    assert h["rows"] == {"experience": 0, "failfix": 0, "feedback": 0}
    assert h["has_data"] is False


def test_health_counts_rows_after_write(tmp_path, monkeypatch):
    _iso(tmp_path, monkeypatch)
    record_experience(generation_id="g1", dut_name="dut", final_sv="module tb; endmodule")
    record_feedback(generation_id="g1", rating=1)
    h = learning_health()
    assert h["rows"]["experience"] == 1
    assert h["rows"]["feedback"] == 1
    assert h["has_data"] is True


def test_unwritable_dir_is_reported_not_swallowed(tmp_path, monkeypatch):
    # Point the store at a path whose parent is a *file*: mkdir must fail.
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    monkeypatch.setenv("CHIPSUTRA_LEARNING_DIR", str(blocker / "learning"))

    before = learning_loop._WRITE_ERRORS
    wrote = record_experience(generation_id="g1", dut_name="dut", final_sv="x")
    assert wrote is None, "write must fail on an unwritable path"
    assert learning_loop._WRITE_ERRORS > before, "failure must be counted, not hidden"
    assert learning_loop._LAST_WRITE_ERROR, "failure reason must be retained"

    h = learning_health()
    assert h["writable"] is False
    assert h["write_failures"] > 0


# ---------------- loops reflect data, not env ----------------
def test_status_reports_zero_rows_before_use(tmp_path, monkeypatch):
    _iso(tmp_path, monkeypatch)
    st = learning_status()
    assert st["experiences"] == 0
    assert st["proven_benches"] == 0
    assert st["finetune"]["ready"] is False


def test_unproven_bench_is_not_counted_as_proven(tmp_path, monkeypatch):
    _iso(tmp_path, monkeypatch)
    record_experience(
        generation_id="g1",
        dut_name="dut",
        final_sv="module tb; endmodule",
        claim={"label": "unproven"},
        learning={"sim_pass": True},
    )
    st = learning_status()
    assert st["experiences"] == 1
    assert st["proven_benches"] == 0, "an unproven bench must never feed exemplars"


def test_vip_required_bench_is_not_proven(tmp_path, monkeypatch):
    _iso(tmp_path, monkeypatch)
    record_experience(
        generation_id="g1",
        dut_name="dut",
        final_sv="module tb; endmodule",
        claim={"label": "golden", "vip_required": True},
        learning={"sim_pass": True},
    )
    assert learning_status()["proven_benches"] == 0


def test_golden_passing_bench_counts_as_proven(tmp_path, monkeypatch):
    _iso(tmp_path, monkeypatch)
    record_experience(
        generation_id="g1",
        dut_name="dut",
        final_sv="module tb; endmodule",
        claim={"label": "golden"},
        learning={"sim_pass": True, "lint_ok": True},
    )
    st = learning_status()
    assert st["proven_benches"] == 1


def test_finetune_not_ready_on_a_handful_of_rows(tmp_path, monkeypatch):
    _iso(tmp_path, monkeypatch)
    for i in range(5):
        record_experience(generation_id=f"g{i}", dut_name="dut", final_sv=f"module tb{i}; endmodule")
    st = learning_status()
    assert st["finetune"]["ready"] is False
    assert "Collecting" in st["finetune"]["note"]


def test_status_dir_is_the_configured_dir(tmp_path, monkeypatch):
    _iso(tmp_path, monkeypatch)
    assert learning_status()["dir"] == shown_path(learning_dir())
