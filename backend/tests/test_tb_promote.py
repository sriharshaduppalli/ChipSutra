"""Promote loop: a bench joins Band A only after it kills a mutant."""
from rtl_ports import extract_modules
from tb_promote import (
    apply_promoted,
    find_promoted,
    port_signature,
    try_promote,
    try_render_promoted,
)
from tb_skeleton import module_has_known_golden, render_class_sv_tb

UNKNOWN = """
module unknown_box (
  input  wire       clk,
  input  wire       rst_n,
  input  wire [7:0] a,
  input  wire [7:0] b,
  output reg  [7:0] y
);
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) y <= 8'h0;
    else        y <= a ^ b;
  end
endmodule
"""

COUNTER = """
module counter_en (
  input wire clk,
  input wire rst_n,
  input wire en,
  output reg [7:0] count
);
endmodule
"""

XOR_CHECKER = """
`timescale 1ns/1ps
module unknown_box_tb;
  logic clk, rst_n;
  logic [7:0] a, b, y;
  unknown_box dut(.clk(clk), .rst_n(rst_n), .a(a), .b(b), .y(y));
  initial clk = 0;
  always #5 clk = ~clk;
  initial begin
    rst_n = 0; a = 0; b = 0;
    repeat (2) @(posedge clk);
    rst_n = 1;
    @(posedge clk);
    a = 8'hA5; b = 8'h5A; @(posedge clk);
    if (y !== (8'hA5 ^ 8'h5A)) begin $display("FAIL"); $finish; end
    a = 8'hFF; b = 8'h0F; @(posedge clk);
    if (y !== (8'hFF ^ 8'h0F)) begin $display("FAIL"); $finish; end
    $display("PASS");
    $finish;
  end
endmodule
"""


def test_already_golden_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_LEARNING_DIR", str(tmp_path))
    out = try_promote(rtl=COUNTER, tb_sv="// stub")
    assert out["ok"] is False
    assert out["reason"] == "already_golden"


def test_empty_tb_and_no_ports(tmp_path, monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_LEARNING_DIR", str(tmp_path))
    assert try_promote(rtl=UNKNOWN, tb_sv="")["reason"] == "empty_tb"
    assert try_promote(rtl="// nothing", tb_sv="module tb; endmodule")["reason"] == "no_port_list"


def test_mutant_survived_is_not_promoted(tmp_path, monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_LEARNING_DIR", str(tmp_path))
    n = {"i": 0}

    def fake_verify(*_a, **_k):
        n["i"] += 1
        return {"ok": True, "reason": "ok", "sim_pass": True}

    monkeypatch.setattr("dv_verify.verify_testbench", fake_verify)
    monkeypatch.setattr("dv_mutation.verify_testbench", fake_verify)
    monkeypatch.setattr(
        "dv_mutation.generate_mutants",
        lambda rtl: [("xor_to_or", rtl.replace("^", "|"))],
    )
    out = try_promote(rtl=UNKNOWN, tb_sv="// scenario stub\nmodule tb; endmodule")
    assert out["ok"] is False
    assert out["reason"] == "mutant_survived"
    assert find_promoted(extract_modules(UNKNOWN)[0]) is None


def test_mutant_kill_saves_and_rerenders(tmp_path, monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_LEARNING_DIR", str(tmp_path))
    n = {"i": 0}

    def fake_verify(*_a, **_k):
        n["i"] += 1
        if n["i"] == 1:
            return {"ok": True, "reason": "ok", "sim_pass": True}
        return {"ok": False, "reason": "sim_failed", "sim_pass": False}

    monkeypatch.setattr("dv_verify.verify_testbench", fake_verify)
    monkeypatch.setattr("dv_mutation.verify_testbench", fake_verify)
    monkeypatch.setattr(
        "dv_mutation.generate_mutants",
        lambda rtl: [("xor_to_or", rtl.replace("^", "|"))],
    )
    out = try_promote(
        rtl=UNKNOWN,
        tb_sv=XOR_CHECKER,
        generation_id="g1",
        note="xor scoreboard",
    )
    assert out["ok"] is True
    assert out["reason"] == "promoted"
    assert out["mutant"] == "xor_to_or"
    mod = extract_modules(UNKNOWN)[0]
    row = find_promoted(mod)
    assert row and row["mutant_killed"]
    assert port_signature(mod) == row["port_sig"]
    sv = try_render_promoted(mod)
    assert sv and "unknown_box dut" in sv
    other = extract_modules(UNKNOWN.replace("unknown_box", "xor8"))[0]
    rewritten = apply_promoted(other, row)
    assert "xor8 dut" in rewritten
    assert not module_has_known_golden(mod)


def test_builtin_golden_wins_over_promoted(tmp_path, monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_LEARNING_DIR", str(tmp_path))
    counter = extract_modules(COUNTER)[0]
    assert module_has_known_golden(counter)
    assert find_promoted(counter) is None
    sv = render_class_sv_tb(counter, cycles=8, seed=1)
    assert "expected = expected + 1" in sv or "expected + 1'b1" in sv
