"""Dry-run the 4-DUT model lane (no Ollama)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import eval_model_lane as lane  # noqa: E402


def test_lane_has_four_named_duts():
    names = [s for s, _ in lane.LANE]
    assert names == ["counter_en", "sync_fifo8", "unknown_box", "axi_lite_slave"]
    for _, path in lane.LANE:
        assert Path(path).is_file()


def test_plan_cases_slim_only_unproven():
    by = {}
    for stem, path in lane.LANE:
        by[stem] = lane.plan_case(stem, path)
    assert by["unknown_box"]["slim"] is True
    assert by["unknown_box"]["label"] == "unproven"
    assert "scenario:" in by["unknown_box"]["system"]
    assert by["counter_en"]["slim"] is False
    assert by["sync_fifo8"]["slim"] is False
    assert by["axi_lite_slave"]["slim"] is False
    assert by["unknown_box"]["system_chars"] < by["axi_lite_slave"]["system_chars"]
