"""Built-in rule catalogue: each rule fires on the defect and stays quiet on the fix."""
from __future__ import annotations

import pytest

from core.layout import GOLDEN_DIR
from rules.builtin import BUILTIN_RULES
from rules.registry import evaluate_rules

RULES = {r.id: r for r in BUILTIN_RULES}

CASES = [
    # (rule id, fires on, quiet on)
    ("CS-SVA-003",
     "assert property (@(posedge clk) a |-> b) else $error(\"x\");",
     "a_ab: assert property (@(posedge clk) a |-> b) else $error(\"x\");"),
    ("CS-SVA-004",
     "a_l: assert property (@(posedge clk) req |-> ##[1:$] ack) else $error(\"x\");",
     "a_l: assert property (@(posedge clk) req |-> ##[1:8] ack) else $error(\"x\");"),
    ("CS-SVA-004",
     "a_r: assert property (@(posedge clk) req |-> ack[->1:$]) else $error(\"x\");",
     "c_r: cover property (@(posedge clk) req ##[1:$] ack);"),
    ("CS-SVA-005",
     "c_h: cover property (@(posedge clk) req |-> ack);",
     "c_h: cover property (@(posedge clk) req ##1 ack);"),
    ("CS-SVA-006",
     "a_n: assert property (@(posedge clk) a |-> b);",
     "a_n: assert property (@(posedge clk) a |-> b) else $error(\"a without b\");"),
    ("CS-FCOV-001",
     "covergroup cg_x; cp: coverpoint v { bins b[] = {[0:3]}; } endgroup\ncg_x cg = new;",
     "covergroup cg_x @(posedge clk); cp: coverpoint v { bins b[] = {[0:3]}; } endgroup\ncg_x cg = new;"),
    ("CS-FCOV-001",
     "covergroup cg_x; cp: coverpoint v { bins b[] = {[0:3]}; } endgroup",
     "covergroup cg_x; cp: coverpoint v { bins b[] = {[0:3]}; } endgroup\ninitial cg_x_i.sample();"),
    ("CS-FCOV-002",
     "class c; covergroup cg_v @(posedge clk); coverpoint v { bins b = {0}; } endgroup endclass",
     "class c; covergroup cg_v @(posedge clk); coverpoint v { bins b = {0}; } endgroup\n"
     "function new(); cg_v = new; endfunction endclass"),
    ("CS-FCOV-003",
     "covergroup cg_a @(posedge clk); coverpoint addr; endgroup",
     "covergroup cg_a @(posedge clk); coverpoint addr { bins lo = {[0:15]}; } endgroup"),
    ("CS-TB-005",
     "class my_drv extends uvm_driver #(tx);\n function new(string name, uvm_component parent); endfunction\nendclass",
     "class my_drv extends uvm_driver #(tx);\n function new(string name, uvm_component parent);\n"
     "  super.new(name, parent);\n endfunction\nendclass"),
    ("CS-TB-006", "initial begin #0 go = 1; end", "initial begin #10 go = 1; end"),
    ("CS-TB-007", "initial x = $random;", "initial x = $urandom; // was $random"),
    ("CS-RTL-004",
     "case (s) // synopsys full_case\n 0: y = a;\n endcase",
     "unique case (s)\n 0: y = a;\n default: y = '0;\n endcase"),
    ("CS-RTL-005", "always_ff @(posedge clk) $display(\"q=%0d\", q);", "always_ff @(posedge clk) q <= d;"),
    ("CS-RTL-006", "module m; real gain; endmodule", "module m; logic [15:0] gain; // real gain in TB\nendmodule"),
    ("CS-RTL-007", "module m; initial q = 0; endmodule", "module m; // no initial in RTL\nendmodule"),
]


def _ids(sv: str, target: str):
    return {f["rule_id"] for f in evaluate_rules(sv, target=target)}


@pytest.mark.parametrize("rule_id,bad,good", CASES, ids=[f"{c[0]}-{i}" for i, c in enumerate(CASES)])
def test_rule_fires_on_defect_and_not_on_fix(rule_id, bad, good):
    target = RULES[rule_id].target
    assert rule_id in _ids(bad, target)
    assert rule_id not in _ids(good, target)


def test_findings_carry_a_line_number():
    hits = [f for f in evaluate_rules("module m;\n\nreal g;\nendmodule", target="rtl") if f["rule_id"] == "CS-RTL-006"]
    assert hits and hits[0]["line"] == 3


def test_every_rule_can_be_disabled(monkeypatch):
    bad = "assert property (@(posedge clk) a |-> b);"
    assert "CS-SVA-003" in _ids(bad, "sva")
    monkeypatch.setenv("CHIPSUTRA_RULES_OFF", "CS-SVA-003")
    assert "CS-SVA-003" not in _ids(bad, "sva")


def test_rule_ids_are_unique_and_prefixed():
    ids = [r.id for r in BUILTIN_RULES]
    assert len(ids) == len(set(ids))
    assert all(i.startswith("CS-") for i in ids)


def test_large_input_stays_linear():
    import time

    blob = ("assert property (" * 4000) + ("covergroup g;" * 4000)
    t0 = time.perf_counter()
    for target in ("sva", "fcov", "rtl", "tb"):
        evaluate_rules(blob, target=target)
    assert time.perf_counter() - t0 < 5


@pytest.mark.parametrize("path", sorted(GOLDEN_DIR.glob("*_tb.sv")), ids=lambda p: p.name)
def test_golden_testbenches_have_no_error_findings(path):
    errors = [f for f in evaluate_rules(path.read_text(encoding="utf-8"), target="tb") if f["severity"] == "error"]
    assert not errors, errors
