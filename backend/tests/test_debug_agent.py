"""Simulator-verified bug localization and repair."""
from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest

import debug_agent
from debug_agent import (
    build_repair_prompt,
    build_statements,
    cone_of_influence,
    failing_outputs,
    line_candidates,
    parse_fixes,
    repair_design,
    repair_view,
)
from dv_verify import verilator_bin
from rtl_ports import extract_modules
from tb_skeleton import render_class_sv_tb

DUTS = Path(__file__).resolve().parents[1] / "scripts" / "eval_suite" / "duts"
COUNTER = (DUTS / "counter_en.sv").read_text(encoding="utf-8")
PWM = (DUTS / "pwm8.sv").read_text(encoding="utf-8")
FIFO = (DUTS / "sync_fifo8.sv").read_text(encoding="utf-8")

DEEP = """module deep (
  input  wire       clk,
  input  wire       rst_n,
  input  wire [3:0] a,
  input  wire [3:0] b,
  input  wire       sel,
  output reg  [3:0] q,
  output reg  [3:0] spare
);
  reg [3:0] t;
  wire [3:0] s;
  assign s = a & b;
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin q <= 4'd0; t <= 4'd0; spare <= 4'd0; end
    else begin
      t <= s + 4'd1; // stage one
      if (sel) q <= t;
      spare <= a ^ b;
    end
  end
endmodule
"""


def _tb(rtl: str, cycles: int = 48) -> str:
    return render_class_sv_tb(extract_modules(rtl)[0], cycles=cycles, seed=1)


# ---- slicing ----

def test_statements_capture_control_context_and_skip_comments():
    stmts = build_statements(DEEP, "deep")
    by_line = {(s["line"], s["kind"]): s for s in stmts}
    q = next(s for s in stmts if s["lhs"] == "q" and s["line"] == 17)
    assert "t" in q["deps"] and "sel" in q["deps"] and "rst_n" in q["deps"]
    assert "stage" not in next(s for s in stmts if s["lhs"] == "t" and s["line"] == 16)["deps"]
    assert any(k[1] == "cond" for k in by_line)
    assert next(s for s in stmts if s["lhs"] == "s")["deps"] == ["a", "b"]


def test_cone_of_influence_is_backward_and_ranked_by_depth():
    stmts = build_statements(DEEP, "deep")
    cone = cone_of_influence(stmts, ["q"])
    lines = {ln for ln in cone}
    assert {17, 16, 12} <= lines  # q <= t, t <= s + 1, assign s
    assert 18 not in lines  # `spare <= a ^ b` cannot affect q
    assert cone[17]["depth"] == 0 and cone[16]["depth"] == 1 and cone[12]["depth"] == 2


def test_cone_handles_cycles_and_unknown_targets():
    stmts = build_statements(COUNTER, "counter_en")
    assert cone_of_influence(stmts, ["nope"]) == {}
    assert cone_of_influence(stmts, ["count"])  # count <= count + 1 feeds itself; must terminate


def test_failing_outputs_prefers_named_signals():
    log = "info: ok\nERROR: y differs from model (expected 3)\n%Error: tb.sv:9"
    assert failing_outputs(log, ["y", "z"]) == ["y"]
    assert failing_outputs("nothing useful", ["y", "z"]) == ["y", "z"]


# ---- operator repairs ----

def test_line_candidates_cover_inverse_operators_and_skip_ranges():
    ops = dict(line_candidates("    count <= count + 4'd2;"))
    assert ops["plus_to_minus"] == "    count <= count - 4'd2;"
    assert ops["literal_minus1"] == "    count <= count + 4'd1;"
    gt = dict(line_candidates("    pwm <= (cnt > duty);"))
    assert gt["gt_to_lt"] == "    pwm <= (cnt < duty);"
    # ranges are never edited
    assert not [n for n, _ in line_candidates("    wire [WIDTH-1:0] x = a;") if n == "minus_to_plus"]
    assert line_candidates("    $display(\"a+b\");") == []
    assert line_candidates("    x <= y; /* a + b */") == []


def test_line_candidates_keep_trailing_comment_untouched():
    out = dict(line_candidates("    t <= s + 4'd1; // a + b"))
    assert out["plus_to_minus"] == "    t <= s - 4'd1; // a + b"


# ---- model reply gate ----

def test_parse_fixes_enforces_slice_and_safety():
    reply = (
        "FIX 9: else if (enable) count <= count + 4'd1;\n"
        "FIX 3: assign x = 1;\n"
        "FIX 9: $display(\"hi\");\n"
        "fix 12 : q <= t;\n"
        "FIX 9: first_a(); second();\n"
        "garbage"
    )
    got = parse_fixes(reply, allowed=[9, 12])
    assert got[0][0] == 9 and got[0][1].strip() == "else if (enable) count <= count + 4'd1;"
    assert all(n in (9, 12) for n, _ in got) and len(got) == 2
    assert all("$display" not in t for _, t in got)
    assert parse_fixes("FIX x: y", [1]) == []
    assert parse_fixes("", [1]) == []


def test_repair_prompt_lists_only_slice_and_feedback():
    p = build_repair_prompt(
        dut="deep", slice_lines=[(19, "      if (sel) q <= t;")], log="ERROR boom", outputs=["q"],
        rtl_failing=["q"], feedback="the edit does not compile",
    )
    assert "  19:       if (sel) q <= t;" in p and "ERROR boom" in p
    assert "PREVIOUS ATTEMPT REJECTED: the edit does not compile" in p and "spare" not in p


# ---- repair flow (simulator mocked) ----

def _fake_run_factory(good_line: str, *, fail_seed: int = 0, calls=None):
    """Bench passes iff the patched RTL contains `good_line`; optionally fails one seed."""

    def _run(sources, tb, _name, _t):
        text = sources[0][1]
        if calls is not None:
            calls.append(tb)
        ok = good_line in text
        if ok and fail_seed and f"({fail_seed})" in tb:
            ok = False
        return {"ok": ok, "compiled": True, "log": "ERROR: count differs" if not ok else "PASS", "raw": {}}

    return _run


def _patch_env(monkeypatch, good_line, **kw):
    monkeypatch.setattr(debug_agent, "verilator_bin", lambda: "verilator")
    monkeypatch.setattr(debug_agent, "_run", _fake_run_factory(good_line, **kw))
    monkeypatch.setattr(debug_agent, "mutation_worker_count", lambda *_a, **_k: 1)


TB_SEEDED = "module t; initial begin void'($urandom(1)); end endmodule"
BUGGY_COUNTER = COUNTER.replace("count + 4'd1", "count + 4'd2")


def test_repair_finds_operator_fix_and_reports_diff(monkeypatch):
    _patch_env(monkeypatch, "count + 4'd1;")
    res = asyncio.run(repair_design([("counter_en.sv", BUGGY_COUNTER)], TB_SEEDED, seeds=(1, 7)))
    assert res["status"] == "repaired" and res["is_proof"] is False
    assert res["chosen"]["op"] == "literal_minus1" and res["chosen"]["line"] == 9
    assert res["chosen"]["seeds_passed"] == [1, 7]
    assert "count + 4'd1" in res["patched_rtl"] and "count + 4'd2" not in res["patched_rtl"]
    assert "-    else if (enable) count <= count + 4'd2;" in res["chosen"]["diff"]
    assert "patched_rtl" not in repair_view(res) and "not proven correct" in res["note"]
    assert res["failing"]["signals"] == ["count"] and res["slice_size"] == 2


def test_repair_not_failing_and_compile_error(monkeypatch):
    monkeypatch.setattr(debug_agent, "verilator_bin", lambda: "verilator")
    monkeypatch.setattr(debug_agent, "_run", lambda *a: {"ok": True, "compiled": True, "log": "PASS", "raw": {}})
    assert asyncio.run(repair_design([("c.sv", COUNTER)], TB_SEEDED))["status"] == "not_failing"
    monkeypatch.setattr(debug_agent, "_run", lambda *a: {"ok": False, "compiled": False, "log": "%Error", "raw": {}})
    out = asyncio.run(repair_design([("c.sv", COUNTER)], TB_SEEDED))
    assert out["status"] == "error" and "do not compile" in out["reason"]
    assert asyncio.run(repair_design([("c.sv", "")], TB_SEEDED))["status"] == "error"
    monkeypatch.setattr(debug_agent, "verilator_bin", lambda: None)
    assert asyncio.run(repair_design([("c.sv", COUNTER)], TB_SEEDED))["status"] == "skipped"


def test_partial_repair_names_the_failing_seed_and_applies_nothing(monkeypatch):
    _patch_env(monkeypatch, "count + 4'd1;", fail_seed=7)
    res = asyncio.run(repair_design([("c.sv", BUGGY_COUNTER)], TB_SEEDED, seeds=(1, 7)))
    assert res["status"] == "partial_repair" and "patched_rtl" not in res
    assert res["partial"][0]["failed_seed"] == 7 and "Nothing is applied" in res["reason"]


def test_no_repair_when_nothing_fixes(monkeypatch):
    _patch_env(monkeypatch, "never matches")
    res = asyncio.run(repair_design([("c.sv", BUGGY_COUNTER)], TB_SEEDED, seeds=(1,)))
    assert res["status"] == "no_repair" and res["candidates_tried"] >= 3 and "patched_rtl" not in res


def test_llm_edit_is_verified_not_trusted(monkeypatch):
    _patch_env(monkeypatch, "count + 4'd1;")
    buggy = COUNTER.replace("count + 4'd1", "count + 4'd9")  # no single operator edit repairs this
    prompts = []

    async def llm(p):
        prompts.append(p)
        if len(prompts) == 1:
            return "FIX 9: else if (enable) count <= count + 4'd3;"
        return "FIX 9: else if (enable) count <= count + 4'd1;"

    res = asyncio.run(repair_design([("c.sv", buggy)], TB_SEEDED, seeds=(1,), llm_complete=llm))
    assert res["status"] == "repaired" and res["llm_used"] is True
    assert res["chosen"]["source"] == "llm" and len(prompts) == 2
    assert "PREVIOUS ATTEMPT REJECTED: the bench still fails" in prompts[1]
    assert res["rejected"][-1]["op"] == "llm"


def test_llm_is_not_called_when_operators_suffice(monkeypatch):
    _patch_env(monkeypatch, "count + 4'd1;")

    async def llm(_p):
        raise AssertionError("model must not run when a deterministic repair exists")

    res = asyncio.run(repair_design([("c.sv", BUGGY_COUNTER)], TB_SEEDED, seeds=(1,), llm_complete=llm))
    assert res["status"] == "repaired" and res["llm_used"] is False


# ---- API ----

def test_repair_endpoint_saves_a_copy_never_overwrites(monkeypatch):
    from fastapi import HTTPException

    from tests.test_multi_algo_pipeline import _Runs, _fake_server

    srv, db = _fake_server(monkeypatch, [
        {"id": "r1", "kind": "rtl", "original_filename": "counter_en.sv", "text": BUGGY_COUNTER},
        {"id": "t1", "kind": "tb", "original_filename": "counter_en_tb.sv", "text": TB_SEEDED},
    ])
    db.repair_runs = _Runs()
    saved = {}

    async def fake_repair(rtl, tb, **kw):
        saved["tb"], saved["kw"] = tb, kw
        return {"status": "repaired", "ambiguous": False, "patched_file": "counter_en.sv", "top_module": "counter_en",
                "patched_rtl": COUNTER, "chosen": {"line": 9}, "is_proof": False, "note": "n"}

    async def fake_persist(**kw):
        saved["persist"] = kw
        return {"id": "new1"}

    monkeypatch.setattr(srv, "repair_design", fake_repair)
    monkeypatch.setattr(srv, "_persist_project_text_file", fake_persist)
    user = {"id": "u1"}
    out = asyncio.run(srv.project_debug_repair(
        "p1", srv.RepairIn(rtl_file_ids=["r1"], seeds=list(range(20)), max_candidates=999, apply=True), user=user))
    assert saved["tb"] == TB_SEEDED and saved["kw"]["tb_name"] == "counter_en_tb.sv"
    assert len(saved["kw"]["seeds"]) == 6 and saved["kw"]["max_candidates"] == 120
    assert saved["persist"]["filename"] == "counter_en_repaired.sv" and saved["persist"]["kind"] == "artifact"
    assert out["applied"] is True and out["repaired_file_id"] == "new1"
    assert "patched_rtl" not in out and "patched_rtl" not in db.repair_runs.inserted[0]

    out2 = asyncio.run(srv.project_debug_repair("p1", srv.RepairIn(rtl_file_ids=["r1"]), user=user))
    assert out2["applied"] is False

    db.files._d = [d for d in db.files._d if d["kind"] != "tb"]
    with pytest.raises(HTTPException):
        asyncio.run(srv.project_debug_repair("p1", srv.RepairIn(rtl_file_ids=["r1"]), user=user))


# ---- end-to-end (Verilator) ----

pytestmark_v = [
    pytest.mark.serial,
    pytest.mark.verilator,
    pytest.mark.skipif(not verilator_bin(), reason="verilator not installed"),
]


def _vl(fn):
    for m in pytestmark_v:
        fn = m(fn)
    return fn


@_vl
def test_e2e_counter_off_by_one_restored_exactly():
    res = asyncio.run(repair_design(
        [("counter_en.sv", BUGGY_COUNTER)], _tb(COUNTER), tb_name="tb.sv", seeds=(1, 7), workers=2))
    assert res["status"] == "repaired" and res["patched_rtl"] == COUNTER
    assert res["failing"]["signals"] == ["count"] and res["chosen"]["seeds_passed"] == [1, 7]


@_vl
def test_e2e_passing_design_is_not_touched():
    res = asyncio.run(repair_design([("counter_en.sv", COUNTER)], _tb(COUNTER), tb_name="tb.sv"))
    assert res["status"] == "not_failing" and "patched_rtl" not in res


@_vl
def test_e2e_model_draft_fixes_what_operators_cannot():
    buggy = COUNTER.replace("count + 4'd1", "count + 4'd9")

    async def llm(_p):
        return "FIX 9: else if (enable) count <= count + 4'd1;"

    t = time.time()
    res = asyncio.run(repair_design(
        [("counter_en.sv", buggy)], _tb(COUNTER), tb_name="tb.sv", seeds=(1,), llm_complete=llm, workers=2))
    assert res["status"] == "repaired" and res["chosen"]["source"] == "llm" and res["patched_rtl"] == COUNTER
    assert time.time() - t < 300
