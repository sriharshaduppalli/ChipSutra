"""Exhaustive enumeration and RTL-vs-RTL equivalence engines."""
from __future__ import annotations

import pytest

import equiv_check
import exhaustive_tb
from dv_verify import verilator_bin
from equiv_check import (
    compare_interfaces,
    module_names,
    parse_yosys_sat_log,
    rename_modules,
    render_lockstep_harness,
    run_equivalence,
    yosys_miter_script,
)
from exhaustive_tb import (
    exhaustive_applicability,
    render_exhaustive_tb,
    run_exhaustive,
    with_timescale,
)
from rtl_ports import extract_modules

ALU4 = """module alu4 (
  input  wire [3:0] a,
  input  wire [3:0] b,
  input  wire [1:0] op,
  output reg  [3:0] y
);
  always @* begin
    case (op)
      2'b00: y = a + b;
      2'b01: y = a - b;
      2'b10: y = a & b;
      default: y = a | b;
    endcase
  end
endmodule
"""
ALU4_BUG = ALU4.replace("y = a & b", "y = a ^ b")

COUNTER = """module counter_en (
  input  wire       clk,
  input  wire       rst_n,
  input  wire       en,
  output reg  [3:0] count
);
  always @(posedge clk or negedge rst_n)
    if (!rst_n) count <= 4'd0;
    else if (en) count <= count + 4'd1;
endmodule
"""
COUNTER_BUG = COUNTER.replace("count + 4'd1", "count + 4'd2")

WIDE = """module wide_xor (
  input  wire [15:0] a,
  input  wire [15:0] b,
  output wire [15:0] y
);
  assign y = a ^ b;
endmodule
"""

def _mod(rtl):
    return extract_modules(rtl)[0]


# ---- exhaustive_tb ----

def test_exhaustive_applicability_rules():
    ok = exhaustive_applicability(_mod(ALU4), rtl_text=ALU4)
    assert ok["applicable"] and ok["input_bits"] == 10 and ok["vectors"] == 1024
    seq = exhaustive_applicability(_mod(COUNTER), rtl_text=COUNTER)
    assert not seq["applicable"] and "sequential" in seq["reason"]
    wide = exhaustive_applicability(_mod(WIDE), rtl_text=WIDE)
    assert not wide["applicable"] and "32 input bits" in wide["reason"]
    assert exhaustive_applicability(_mod(WIDE), rtl_text=WIDE, max_bits=999)["max_bits"] == exhaustive_tb.HARD_MAX_BITS


def test_render_exhaustive_tb_checkers():
    mod = _mod(ALU4)
    x_only = render_exhaustive_tb(mod)
    assert "module alu4_exh_tb;" in x_only
    assert "64'd1024" in x_only and "{a, b, op} = vec;" in x_only
    assert "(x_check_only)" in x_only
    assert "mismatch" not in x_only.lower()

    ref = render_exhaustive_tb(mod, reference_top="alu4__ref")
    assert "alu4__ref u_ref" in ref and "ref_y" in ref and "(reference_rtl)" in ref

    fill = {
        "predict_fn": ["function void predict(logic [3:0] a, logic [3:0] b, logic [1:0] op);",
                       "  expected = a + b;", "endfunction"],
        "check_fn": ["function bit check(logic [3:0] y);", "  return y === expected;", "endfunction"],
    }
    model = render_exhaustive_tb(mod, scoreboard_fill=fill)
    assert "class alu4_exh_sb;" in model and "sb.predict(a, b, op);" in model and "(model_predictor)" in model

    with pytest.raises(ValueError):
        render_exhaustive_tb(_mod(COUNTER))


def test_with_timescale_only_adds_when_missing():
    out = with_timescale([("a.sv", "module a; endmodule"), ("b.sv", "`timescale 1ns/1ps\nmodule b; endmodule")])
    assert out[0][1].startswith("`timescale 1ns / 1ps")
    assert out[1][1].count("`timescale") == 1


def test_run_exhaustive_not_applicable_and_skipped(monkeypatch):
    seq = run_exhaustive([("c.sv", COUNTER)], _mod(COUNTER))
    assert seq["status"] == "not_applicable" and seq["is_proof"] is False
    monkeypatch.setattr(exhaustive_tb, "verilator_bin", lambda: None)
    skipped = run_exhaustive([("alu4.sv", ALU4)], _mod(ALU4))
    assert skipped["status"] == "skipped" and skipped["ok"] is None and skipped["is_proof"] is False


@pytest.mark.serial
@pytest.mark.verilator
@pytest.mark.skipif(not verilator_bin(), reason="verilator not installed")
def test_run_exhaustive_x_check_is_not_a_proof():
    res = run_exhaustive([("alu4.sv", ALU4)], _mod(ALU4))
    assert res["status"] == "pass"
    assert res["checker"] == "x_check_only"
    assert res["complete_input_space"] is True
    assert res["is_proof"] is False


# ---- equiv_check (pure) ----

def test_rename_modules_renames_declarations_and_instances():
    src = [("top.sv", "module top(input a, output y); leaf u(.a(a), .y(y)); endmodule\nmodule leaf(input a, output y); assign y = a; endmodule")]
    out, mapping = rename_modules(src)
    assert mapping == {"top": "top__rev", "leaf": "leaf__rev"}
    assert out[0][0] == "top__rev.sv"
    assert module_names(out[0][1]) == ["top__rev", "leaf__rev"]
    assert "leaf__rev u(" in out[0][1]


def test_compare_interfaces_reports_every_difference():
    narrow = ALU4.replace("output reg  [3:0] y", "output reg  [2:0] y").replace("input  wire [1:0] op,", "input  wire [1:0] op, input wire extra,")
    res = compare_interfaces(_mod(ALU4), _mod(narrow))
    assert not res["ok"]
    joined = " ".join(res["issues"])
    assert "width 4 vs 3" in joined and "`extra` only in revised" in joined


def test_interface_mismatch_short_circuits_without_tools():
    narrow = ALU4.replace("output reg  [3:0] y", "output reg  [2:0] y")
    res = run_equivalence([("g.sv", ALU4)], [("r.sv", narrow)])
    assert res["status"] == "interface_mismatch"
    assert res["is_proof"] is False and res["is_tool_of_record"] is False


def test_missing_top_and_empty_inputs_are_errors():
    assert run_equivalence([], [("r.sv", ALU4)])["status"] == "error"
    assert run_equivalence([("g.sv", ALU4)], [("r.sv", ALU4)], top="nope")["status"] == "error"


def test_no_engine_is_skipped_not_claimed(monkeypatch):
    monkeypatch.setattr(equiv_check, "select_equiv_engine", lambda: ("none", None))
    res = run_equivalence([("g.sv", ALU4)], [("r.sv", ALU4)])
    assert res["status"] == "skipped" and res["ok"] is None and res["is_proof"] is False


def test_yosys_miter_script_shapes():
    comb = yosys_miter_script("alu4", ["gold/alu4.sv"], ["gate/alu4.sv"], sequential=False)
    assert "miter -equiv -flatten -make_outputs -ignore_gold_x gold gate miter" in comb
    assert "sat -verify -prove trigger 0 -show-ports miter" in comb
    assert "-tempinduct" not in comb
    seq = yosys_miter_script("c", ["g.sv"], ["r.sv"], sequential=True, depth=12)
    assert "-tempinduct -set-init-zero -maxsteps 12" in seq


def test_parse_yosys_sat_log():
    assert parse_yosys_sat_log("SAT proof finished - no model found: SUCCESS!", sequential=False)["status"] == "equivalent"
    assert parse_yosys_sat_log("SAT proof finished - model found: FAIL!", sequential=False)["status"] == "not_equivalent"
    assert parse_yosys_sat_log("Induction step proven: SUCCESS!", sequential=True) == {"status": "equivalent", "is_proof": True}
    assert parse_yosys_sat_log("Base case for induction step 3 FAILED", sequential=True)["status"] == "not_equivalent"
    bounded = parse_yosys_sat_log("Reached maximum number of time steps -> proof failed.", sequential=True)
    assert bounded["status"] == "no_divergence_found" and bounded["is_proof"] is False
    assert parse_yosys_sat_log("ERROR: syntax", sequential=False)["status"] == "error"


def test_lockstep_harness_structure():
    sv = render_lockstep_harness(_mod(COUNTER), rev_top="counter_en__rev", cycles=40, seed=7)
    assert "counter_en u_gold" in sv and "counter_en__rev u_rev" in sv
    assert "void'($urandom(7));" in sv
    assert "always #5 clk = ~clk;" in sv
    assert sv.count("repeat (20) begin") == 2, "two halves around a mid-run reset"
    assert "cmp_en = 1'b0;" in sv
    assert "mismatch" not in sv.lower()


# ---- equiv_check (Verilator) ----

@pytest.mark.serial
@pytest.mark.verilator
@pytest.mark.skipif(not verilator_bin(), reason="verilator not installed")
def test_equivalence_combinational_exhaustive_proof_and_counterexample():
    same = run_equivalence([("g.sv", ALU4)], [("r.sv", ALU4)], engine="verilator")
    assert same["status"] == "equivalent"
    assert same["engine"] == "verilator_exhaustive" and same["is_proof"] is True
    assert same["is_tool_of_record"] is False

    bug = run_equivalence([("g.sv", ALU4)], [("r.sv", ALU4_BUG)], engine="verilator")
    assert bug["status"] == "not_equivalent" and bug["is_proof"] is False
    assert bug["counterexample"] and "dut=" in bug["counterexample"][0]


@pytest.mark.serial
@pytest.mark.verilator
@pytest.mark.skipif(not verilator_bin(), reason="verilator not installed")
def test_equivalence_sequential_lockstep_is_evidence_not_proof():
    same = run_equivalence([("g.sv", COUNTER)], [("r.sv", COUNTER)], engine="verilator", seeds=(1,))
    assert same["status"] == "no_divergence_found"
    assert same["is_proof"] is False and "not a proof" in same["note"]

    bug = run_equivalence([("g.sv", COUNTER)], [("r.sv", COUNTER_BUG)], engine="verilator", seeds=(1,))
    assert bug["status"] == "not_equivalent"
    assert any("divergence" in c for c in bug["counterexample"])
