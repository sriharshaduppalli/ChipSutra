"""Learning loops: experience capture, fail→fix pairs, exemplar memory, export, cycle."""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import learning_loop as ll  # noqa: E402
import exemplar_memory as em  # noqa: E402
from closed_loop import run_closed_loop  # noqa: E402


COUNTER_PORTS = [
    {"name": "clk", "direction": "input", "bits": 1},
    {"name": "rst_n", "direction": "input", "bits": 1},
    {"name": "en", "direction": "input", "bits": 1},
    {"name": "count", "direction": "output", "bits": 8},
]

GOOD_TB = """
`timescale 1ns/1ps
class counter_scoreboard;
  int expected;
  function void check(bit en, int count);
    if (en) expected++;
    if (count !== expected) $error("mismatch");
  endfunction
endclass
class counter_driver;
  virtual counter_if vif;
endclass
module tb; initial begin $display("PASS"); $finish; end endmodule
"""


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_LEARNING_DIR", str(tmp_path / "learning"))
    return tmp_path / "learning"


def _exp(gid, *, sim_pass=True, label="golden", proto="counter", raw="", final=GOOD_TB, **learn):
    learning = {"sim_pass": sim_pass, "lint_ok": True, "repair_rounds": 0}
    learning.update(learn)
    return ll.record_experience(
        generation_id=gid,
        dut_name="counter8",
        ports=COUNTER_PORTS,
        protocol=proto,
        methodology="sv",
        claim={"label": label, "source": "rtl", "dut_stub_sv": "SHOULD_BE_DROPPED"},
        raw_draft=raw,
        final_sv=final,
        learning=learning,
    )


# ---- capture -----------------------------------------------------------------
def test_record_experience_writes_compact_row(store):
    p = _exp("g1", raw="module tb; endmodule")
    assert p == store / "experience.jsonl"
    rows = list(ll.iter_jsonl(p))
    assert len(rows) == 1
    r = rows[0]
    assert r["ports"] == ["i:clk:1", "i:rst_n:1", "i:en:1", "o:count:8"]
    assert "dut_stub_sv" not in r["claim"]
    assert r["raw_draft"].startswith("module tb")
    assert r["sim_pass"] is True


def test_raw_draft_dropped_when_identical_to_final(store):
    _exp("g1", raw=GOOD_TB)
    assert list(ll.iter_jsonl(ll.experience_path()))[0]["raw_draft"] == ""


def test_failfix_pair_skips_noop_and_blank(store):
    assert ll.record_failfix_pair(stage="compile_repair", before_sv="a", after_sv="a ") is None
    assert ll.record_failfix_pair(stage="compile_repair", before_sv="", after_sv="x") is None
    assert ll.record_failfix_pair(
        generation_id="g1", stage="compile_repair", before_sv="module a; endmodule",
        after_sv="module a; wire x; endmodule", errors=["%Error: x undeclared"], fixed_by="model", verified=True,
    ) == store / "failfix_pairs.jsonl"
    row = list(ll.iter_jsonl(ll.failfix_pairs_path()))[0]
    assert row["fixed_by"] == "model" and row["verified"] is True
    assert row["errors"] == ["%Error: x undeclared"]


def test_feedback_latest_wins(store):
    ll.record_feedback(generation_id="g1", rating=-1)
    ll.record_feedback(generation_id="g1", rating=1, note="fixed it", has_correction=True)
    fb = ll.feedback_by_generation()
    assert fb["g1"]["rating"] == 1 and fb["g1"]["has_correction"] is True


def test_capture_never_raises_on_unwritable_dir(monkeypatch, tmp_path):
    blocker = tmp_path / "file_not_dir"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv("CHIPSUTRA_LEARNING_DIR", str(blocker / "sub"))
    assert ll.record_experience(generation_id="g", final_sv="m") is None
    assert ll.record_feedback(generation_id="g", rating=1) is None


# ---- status ------------------------------------------------------------------
def test_status_counts_and_readiness(store):
    _exp("g1", raw="module tb; endmodule")            # proven + preference pair
    _exp("g2", sim_pass=False, label="unproven")       # neither
    ll.record_feedback(generation_id="g2", rating=1)   # engineer vouched
    ll.record_failfix_pair(generation_id="g2", stage="human", before_sv="a b", after_sv="a c", fixed_by="human")
    st = ll.learning_status()
    assert st["experiences"] == 2
    assert st["proven_benches"] == 1
    assert st["rated_up"] == 1
    assert st["preference_pairs"] == 1
    assert st["failfix_human"] == 1
    assert st["finetune"]["ready"] is False
    assert st["finetune"]["pairs"] == 2
    assert "Exemplar memory is live" in st["finetune"]["note"]


def test_status_on_empty_store(store):
    st = ll.learning_status()
    assert st["experiences"] == 0 and st["finetune"]["ready"] is False


# ---- exemplar memory ---------------------------------------------------------
def test_exemplar_prefers_proven_same_protocol(store):
    _exp("bad", sim_pass=False, label="unproven")
    _exp("good")
    ex = em.find_exemplars(protocol="counter", ports=COUNTER_PORTS)
    assert [e["generation_id"] for e in ex] == ["good"]
    assert "counter_scoreboard" in ex[0]["excerpt"]
    assert "module tb" not in ex[0]["excerpt"]  # excerpt = scoreboard/driver, not the whole bench


def test_exemplar_rejects_thumbs_down_vip_and_fallback(store):
    _exp("down")
    ll.record_feedback(generation_id="down", rating=-1)
    _exp("fallback", skeleton_fallback=True)
    ll.record_experience(
        generation_id="vip", dut_name="axi", ports=COUNTER_PORTS, protocol="counter",
        claim={"label": "golden", "vip_required": True}, final_sv=GOOD_TB,
        learning={"sim_pass": True},
    )
    assert em.find_exemplars(protocol="counter", ports=COUNTER_PORTS) == []


def test_exemplar_unproven_needs_human_vouch(store):
    _exp("u", sim_pass=True, label="unproven")
    assert em.find_exemplars(protocol="counter", ports=COUNTER_PORTS) == []
    ll.record_feedback(generation_id="u", rating=1)
    assert [e["generation_id"] for e in em.find_exemplars(protocol="counter", ports=COUNTER_PORTS)] == ["u"]


def test_exemplar_excludes_current_generation_and_other_methodology(store):
    _exp("g1")
    assert em.find_exemplars(protocol="counter", ports=COUNTER_PORTS, exclude_generation_id="g1") == []
    assert em.find_exemplars(protocol="counter", ports=COUNTER_PORTS, methodology="uvm") == []


def test_exemplar_cross_protocol_needs_port_overlap(store):
    _exp("g1", proto="generic")
    assert em.find_exemplars(protocol="counter", ports=COUNTER_PORTS)  # same ports → ok
    other = [{"name": "a", "direction": "input", "bits": 1}, {"name": "y", "direction": "output", "bits": 1}]
    assert em.find_exemplars(protocol="counter", ports=other) == []


def test_prompt_block_includes_exemplar_and_anti_patterns(store):
    _exp("g1", kill_rate=0.8)
    for _ in range(2):
        ll.record_failfix_pair(
            generation_id="x", protocol="counter", stage="sim_repair", before_sv="a b", after_sv="a c",
            category="scoreboard_mismatch", errors=["FAIL expected 3 got 2"],
        )
    blk = em.exemplar_prompt_block(protocol="counter", ports=COUNTER_PORTS)
    assert "Learned from this workspace" in blk["text"]
    assert "mutant kill rate 0.8" in blk["text"]
    assert "scoreboard_mismatch (seen 2x)" in blk["text"]
    assert blk["used"]["generation_id"] == "g1"
    assert blk["anti_patterns"] and "expected 3 got 2" in blk["anti_patterns"][0]


def test_prompt_block_empty_when_nothing_learned(store):
    blk = em.exemplar_prompt_block(protocol="counter", ports=COUNTER_PORTS)
    assert blk == {"text": "", "used": None, "anti_patterns": []}


# ---- closed loop emits before→after pairs -------------------------------------
def test_closed_loop_collects_repair_pairs(monkeypatch, tmp_path):
    monkeypatch.setenv("CHIPSUTRA_SIM_GATE", "true")
    monkeypatch.setenv("CHIPSUTRA_MUTATION", "false")
    monkeypatch.setenv("CHIPSUTRA_REPAIR_ROUNDS", "2")
    monkeypatch.setenv("CHIPSUTRA_FAILFIX_JSONL", str(tmp_path / "failfix.jsonl"))

    def fake_verify(sources, tb, **kwargs):
        if "PASS_ME" in (tb or ""):
            return {"ok": True, "skipped": False}
        return {"ok": False, "skipped": False, "errors": ["mismatch"], "sim_log": "FAIL scoreboard"}

    loop = asyncio.run(
        run_closed_loop(
            tb_sv="module tb; endmodule",
            rtl_sources=[("dut.sv", "module dut; endmodule")],
            tb_name="tb.sv",
            protocol="counter",
            mechanical_repair=lambda tb: tb + "\n// PASS_ME\n",
            verify_fn=fake_verify,
        )
    )
    assert loop.learning["sim_pass"] is True
    assert len(loop.repair_pairs) == 1
    pr = loop.repair_pairs[0]
    assert pr["stage"] == "sim_repair" and pr["fixed_by"] == "mechanical" and pr["verified"] is True
    assert "PASS_ME" in pr["after_sv"] and "PASS_ME" not in pr["before_sv"]
    assert "mismatch" in pr["errors"]


def test_closed_loop_no_pairs_when_first_run_passes(monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_SIM_GATE", "true")
    monkeypatch.setenv("CHIPSUTRA_MUTATION", "false")
    loop = asyncio.run(
        run_closed_loop(
            tb_sv="module tb; endmodule",
            rtl_sources=[("dut.sv", "module dut; endmodule")],
            tb_name="tb.sv",
            verify_fn=lambda s, t, **k: {"ok": True, "skipped": False},
        )
    )
    assert loop.repair_pairs == []


# ---- export + cycle -----------------------------------------------------------
def test_export_experience_rows(store, tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from export_lora_dataset import write_experience

    _exp("g1", raw="module tb; endmodule")
    _exp("g2", sim_pass=False, label="unproven")   # excluded from SFT (unproven, no vouch)
    ll.record_failfix_pair(generation_id="g1", protocol="counter", stage="compile_repair",
                           before_sv="a b", after_sv="a c", errors=["%Error"], verified=True)
    ll.record_failfix_pair(generation_id="g1", protocol="counter", stage="compile_repair",
                           before_sv="x y", after_sv="x z", verified=False)  # unverified → skipped
    meta = write_experience(tmp_path / "lora", min_pairs=2)
    assert meta["sft"] == 1 and meta["repair"] == 1 and meta["pref"] == 1
    assert meta["ready"] is True
    sft = [json.loads(l) for l in (tmp_path / "lora" / "chipsutra_exp_sft.jsonl").read_text(encoding="utf-8").splitlines()]
    assert sft[0]["messages"][2]["content"].lstrip().startswith("`timescale")
    assert "counter8" in sft[0]["messages"][1]["content"]
    pref = json.loads((tmp_path / "lora" / "chipsutra_pref.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert set(pref) >= {"prompt", "chosen", "rejected"}
    assert (tmp_path / "lora" / "experience_meta.json").is_file()
    # The meta file and the model card are committed, so they must not carry local paths.
    assert meta["dir"] == "lora" and meta["files"]["sft"] == "chipsutra_exp_sft.jsonl"
    meta_text = (tmp_path / "lora" / "experience_meta.json").read_text(encoding="utf-8")
    assert tmp_path.as_posix() not in meta_text.replace("\\\\", "/"), "absolute path in committed meta"


def test_learning_cycle_writes_model_card(store, tmp_path, monkeypatch):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import learning_cycle as lc

    monkeypatch.setattr(lc, "LEARN_DIR", tmp_path / "model")
    _exp("g1", raw="module tb; endmodule", kill_rate=1.0)
    monkeypatch.setattr(sys, "argv", ["learning_cycle.py", "--messages", "--out", str(tmp_path / "lora")])
    assert lc.main() == 0
    card = (tmp_path / "model" / "MODEL_CARD.md").read_text(encoding="utf-8")
    assert "Exemplar memory" in card and "1 proven benches" in card
    assert "QLoRA fine-tune | collecting" in card
    assert "- Files: `lora`" in card and str(tmp_path) not in card
    msgs = (tmp_path / "model" / "MESSAGES_candidate.txt").read_text(encoding="utf-8")
    assert 'MESSAGE user """' in msgs and "counter_scoreboard" in msgs


def test_shown_path_never_exposes_an_absolute_path(tmp_path):
    from core.layout import REPO_DIR, shown_path

    assert shown_path(REPO_DIR / "models" / "chipsutra-vlsi" / "learning" / "f.jsonl") == "models/chipsutra-vlsi/learning/f.jsonl"
    assert shown_path(tmp_path / "out" / "f.jsonl") == "f.jsonl"


def test_learning_status_and_health_do_not_expose_server_paths(store):
    st, health = ll.learning_status(), ll.learning_health()
    for value in (st["dir"], health["dir"]):
        assert not Path(value).is_absolute() and ":" not in value, value
