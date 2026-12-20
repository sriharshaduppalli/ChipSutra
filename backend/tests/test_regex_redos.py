"""Linters and parsers stay linear-time on adversarial input.

They run on user-supplied SV, specs, prompts and diffs. Each attack is the
(prefix, pump) shape reported by CodeQL py/redos + py/polynomial-redos; a
super-linear regex turns ~20 kB of it into seconds (or, for nested
quantifiers, forever).
"""
from __future__ import annotations

import time

import pytest

import ci_review
import dv_user_config
import fcov_lint
import rtl_ports
import spec_ir
import spec_trace
import sva_lint
import tb_architecture
import tb_class_lint as cl
import tb_lint
import tb_semantic
import tb_uvm_lint
from core.numbers import as_int

SIZE = 20_000
BUDGET_S = 1.5

ATTACKS = [
    ("rst_n=1;\n", "\n"),
    ("rst_n=1;\n", "\n "),
    ("", "\n"),
    ("", " "),
    ("", "  "),
    ("", "\t"),
    ("", "scoreboard"),
    ("class scoreboard", "scoreboard"),
    ("", "monitor"),
    ("", "count"),
    ("", "q"),
    ("", "0"),
    ("", "A"),
    ("function void write(", "function void write("),
    ("function void build_phase(", "function void build_phase("),
    ("function write(", "function write("),
    ("seq_item_port.connect(", "seq_item_port.connect("),
    ("function ", "  "),
    ("initial begin", "initial begina"),
    ("initial begin\n", "\n"),
    ("wait(", "wait("),
    ("assert(txn.randomize())", "assert(txn.randomize())"),
    (".0(", ".0("),
    ('"', '\\"'),
    ("constraint 0{{", " "),
    ("function void 0(", "function void 0(("),
    ("function new(", "function new(("),
    ("```", " "),
    ("function 0(", "function 0("),
    ("int 0=", " "),
    ("int A;", " "),
    ("for(", "for("),
    ("|->", " "),
    ("//", "//"),
    ("/*", "a/*"),
    ("covergroup 0(", "covergroup 0("),
    ("diff --git a/a b/", "a b/a"),
    # Unclosed openers repeated: lazy `open[\s\S]*?close` rescans to EOF from each.
    ("", "function f "),
    ("", "task t "),
    ("", "class c "),
    ("", "module m "),
    ("", "interface i "),
    ("", "initial begin "),
    ("", "/* "),
    ("", "module m ("),
    ("", "module m #("),
    ("module m #(", ") ("),
    ("", "function new() { "),
    ("", "function void f() { "),
    ("", "function void build_phase(); "),
    ("", "function write(); "),
    ("module m #(parameter [", " "),
    ("module m #(", "parameter [ "),
    ("module m (input [$clog2(0", " "),
    ("class my_scoreboard; expected = 1;\n", "\n "),
    # Datasheet-style spec bullets, section labels, verify lists, timing numbers.
    ("- tx_data", " "),
    ("- tx_data[7:0]", " "),
    ("", "- a ("),
    ("- " + "A" * 64, "A"),
    ("- en (8", "\t"),
    ("- Power", " &"),
    ("- Timing", " \t"),
    ("verify", " "),
    ("verify a", ", "),
    ("", "1 MHz "),
    ("", "434 clock "),
    ("", "TEST a "),
    ("", "begin_test( "),
    ("always @(", "posedge "),
]

# Guards that make the lint/repair passes reach their regexes.
PREAMBLES = (
    "",
    "module tb; interface x_if; endinterface\n"
    "logic [3:0] q[$]; logic wr_en, rd_en, rst_n; int errors;\n"
    "covergroup cg; endgroup\n",
    "import uvm_pkg::*;\nclass e extends uvm_env; endclass\nmodule top;\n",
)

PORTS = [{"name": "a", "direction": "input", "width": ""}]

TARGETS = {
    "lint_class_sv_tb": lambda s: cl.lint_class_sv_tb(s, port_specs=PORTS),
    "repair_class_sv_tb": lambda s: cl.repair_class_sv_tb(s, port_specs=PORTS),
    "repair_layered_sv_syntax": cl.repair_layered_sv_syntax,
    "hoist_initial_decls": cl.hoist_initial_decls,
    "inject_fifo_size_clamps": cl.inject_fifo_size_clamps,
    "inject_mid_test_reset": lambda s: cl.inject_mid_test_reset(s, ["q"]),
    "strip_fifo_x_post_reset_rd_data": cl.strip_fifo_x_post_reset_rd_data,
    "strip_combo_invented_reset": lambda s: cl.strip_combo_invented_reset(s, PORTS, ["a"]),
    "inject_scoreboard_expected": lambda s: cl.inject_scoreboard_expected(s, PORTS),
    "fix_active_low_reset": cl.fix_active_low_reset,
    "layered_syntax_broken": cl._layered_syntax_broken,
    "active_low_reset_stuck": cl._active_low_reset_stuck,
    "lint_uvm_tb": tb_uvm_lint.lint_uvm_tb,
    "repair_uvm_tb": tb_uvm_lint.repair_uvm_tb,
    "lint_semantic_fifo": lambda s: tb_semantic.lint_semantic_golden(s, "fifo"),
    "lint_semantic_axi": lambda s: tb_semantic.lint_semantic_golden(s, "axi"),
    "lint_semantic_apb": lambda s: tb_semantic.lint_semantic_golden(s, "apb"),
    "lint_testbench": tb_lint.lint_testbench,
    "extract_sv": tb_lint.extract_sv,
    "procedural_assigns": tb_lint._procedural_assigns,
    "analyze_tb_architecture": tb_architecture.analyze_tb_architecture,
    "lint_sva": sva_lint.lint_sva,
    "extract_spec_ir": spec_ir.extract_spec_ir,
    "parse_test_results": spec_trace.parse_test_results,
    "bench_tests": spec_trace.bench_tests,
    "reset_style_check": lambda s: spec_trace.reset_style_check({"kind": "sync"}, s, "rst_n"),
    "extract_modules": rtl_ports.extract_modules,
    "clean_port_list": rtl_ports._clean_port_list,
    "as_int": as_int,
    "repair_fcov": fcov_lint.repair_fcov,
    "knobs_from_prompt": dv_user_config._knobs_from_prompt,
    "parse_csr_list": dv_user_config._parse_csr_list,
    "parse_memory_map": dv_user_config._parse_memory_map,
    "list_changed_hdl": ci_review.list_changed_hdl,
    "reconstruct_added": ci_review.reconstruct_added,
}


def attack_inputs():
    for prefix, pump in ATTACKS:
        body = prefix + pump * ((SIZE - len(prefix)) // len(pump))
        for pre in PREAMBLES:
            yield pre + body


@pytest.mark.parametrize("name", sorted(TARGETS))
def test_linear_time_on_adversarial_input(name):
    fn = TARGETS[name]
    slow = []
    for text in attack_inputs():
        t0 = time.perf_counter()
        fn(text)
        dt = time.perf_counter() - t0
        if dt > BUDGET_S:
            slow.append((dt, text[:40]))
    assert not slow, f"{name} super-linear on: {slow[:3]}"
