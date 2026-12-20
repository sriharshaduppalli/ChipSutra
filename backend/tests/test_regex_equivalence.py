"""Linear-time rewrites behave exactly like the regexes they replaced.

Each case runs the original pattern (kept here as the reference) and the new
code on random strings drawn from the tokens that matter to that pattern.
"""
from __future__ import annotations

import random
import re
import zlib

import pytest

import ci_review
import rtl_ports
import sva_lint
import tb_architecture
import tb_class_lint as cl
import tb_lint
import tb_semantic
import tb_uvm_lint as ul
from core.numbers import _SV_LIT
from core.sv import sub_block_comments
from core.sv_patterns import CIRCULAR_GOLDEN, SCOREBOARD_CLASS, first_gap_before, initial_prologue
from spec_ir import _PORT_KV

RUNS = 4000
WS = (" ", "\n", "\t")
BLOCK_TOKENS = ("x", "_", ";", "(", ")") + WS


def _old_prologue(s):
    m = re.search(r"initial\s+begin([\s\S]*?)\n\s*for\s*\(", s, re.I)
    return (m.start(1), m.end(1)) if m else None


def _block_case(block, opener, closer, *words):
    """`Block` spans, bodies and `sub` against the `opener([\\s\\S]*?)closer` regex."""
    rx = re.compile(rf"(?:{opener})([\s\S]*?)(?:{closer})", block.opener.flags)
    return (
        lambda s: ([m.span() for m in rx.finditer(s)], rx.findall(s), rx.sub("<B>", s)),
        lambda s: (
            [(m.start(), m.end()) for m in block.finditer(s)],
            block.bodies(s),
            block.sub("<B>", s),
        ),
        words + words + BLOCK_TOKENS,
    )


def _old_header(line):
    m = re.search(r"^diff --git a/(.+) b/(.+)$", line, re.M)
    return m.group(2) if m else None


CASES = {
    "blank_strings": (
        lambda s: re.sub(r'"([^"\\]|\\.)*"', '""', s),
        tb_lint._blank_strings,
        ('"', '"', "\\", '\\"', "a", " ", "\n"),
    ),
    "initial_prologue": (
        _old_prologue,
        initial_prologue,
        ("initial", "begin", "for", "FOR", "(", "rst_n", "=", ";", "x") + WS + WS,
    ),
    "block_comments": (
        lambda s: re.sub(r"/\*.*?\*/", "<c>", s, flags=re.S),
        lambda s: sub_block_comments(s, lambda c: "<c>"),
        ("/*", "*/", "/", "*", "a", "\n"),
    ),
    "clean_port_list": (
        lambda s: re.sub(r"//.*?$", " ", re.sub(r"/\*.*?\*/", " ", s, flags=re.S), flags=re.M),
        rtl_ports._clean_port_list,
        ("/*", "*/", "//", "/", "*", "a", "\n"),
    ),
    "swap_task_ender": (
        lambda s: re.sub(
            r"(task\b[\s\S]*?)\bendfunction\b", lambda m: m.group(1) + "endtask", s, flags=re.I
        ),
        lambda s: cl._swap_ender(s, cl._TASK_ENDFUNCTION, "endtask"),
        ("task", "endtask", "function", "endfunction", "x", "_") + WS,
    ),
    "swap_function_ender": (
        lambda s: re.sub(
            r"(function\b(?!\s+void\s+connect)[\s\S]*?)\bendtask\b",
            lambda m: m.group(1) + "endfunction",
            s,
            flags=re.I,
        ),
        lambda s: cl._swap_ender(s, cl._FUNCTION_ENDTASK, "endfunction"),
        ("task", "endtask", "function", "endfunction", " void connect", "x") + WS,
    ),
    "diff_header": (
        lambda s: [_old_header(ln) for ln in s.splitlines()],
        lambda s: [ci_review._header_new_path(ln) for ln in s.splitlines()],
        ("diff --git a/", "diff --git a/", " b/", " b/", "a", "x.sv", " ", "/", "\n"),
    ),
    "scoreboard_class": (
        lambda s: re.findall(r"\bclass\s+\w*scoreboard\w*\b[\s\S]*?\bendclass\b", s, re.I),
        SCOREBOARD_CLASS.findall,
        ("class", "class", "scoreboard", "Scoreboard", "my", "_", "x", ";", "endclass") + WS,
    ),
    "circular_golden": (
        lambda s: bool(
            re.search(
                r"\b(?:exp|expected|exp_count|golden)\w*\s*<?=\s*"
                r"(?!(?:exp|expected|golden))\w*(?:count|q|data_out|rd_data)\w*\s*\+\s*",
                s,
                re.I,
            )
        ),
        lambda s: bool(CIRCULAR_GOLDEN.search(s)),
        ("exp", "expected", "golden", "_", "count", "q", "rd_data", " ", "=", "<", "+", "x"),
    ),
    "expected_count_arith": (
        lambda s: bool(
            re.search(r"\bexpected\w*count\w*\s*=\s*expected\w*count\w*\s*[-+]", s, re.I)
        ),
        lambda s: bool(tb_semantic._EXPECTED_COUNT_ARITH.search(s)),
        ("expected", "expected", "count", "_", "x", " ", "=", "+", "-"),
    ),
    "predict_fn": (
        lambda s: re.findall(
            r"function\s+(?:void\s+|automatic\s+)*\w*\s*predict\s*\(([^()]*)\)", s, re.I
        ),
        tb_semantic._PREDICT_FN.findall,
        ("function", "void", "automatic", "bit", "predict", "my_", "(", ")", "x", " ", " "),
    ),
    "mailbox": (
        lambda s: re.findall(r"\bmailbox\s*(?:#\s*\([^)]+\))?\s+(\w+)", s, re.I),
        tb_architecture._MAILBOX.findall,
        ("mailbox", "#", "(", ")", "x", "m") + WS + WS,
    ),
    "dut_inst": (
        lambda s: re.findall(
            r"\b(\w+)\s*(?:#\s*\([^;]*\))?\s+(dut|u_dut|i_dut)\s*[\(\n]", s, re.I
        ),
        tb_architecture._DUT_INST.findall,
        ("x", "m", "#", "(", ")", ";", "dut", "u_dut") + WS + WS,
    ),
    "module_hdr": (
        lambda s: re.findall(
            r"\bmodule\s+(\w+)\s*(?:#\s*\(([^;]*?)\))?\s*\((.*?)\);", s, re.I | re.S
        ),
        lambda s: [(n, p or "", b) for n, p, b, _end in rtl_ports._module_headers(s)],
        ("module", "module", "m", "#", "(", ")", ");", ";", "a", ",") + WS,
    ),
    "tautology": (
        lambda s: bool(re.search(r"\|[=-]>\s*\(?\s*1(?:'b1)?\s*\)?", s, re.I)),
        lambda s: bool(sva_lint._TAUTOLOGY.search(s)),
        ("|->", "|=>", " ", "(", ")", "1", "1'b1", "0", "a"),
    ),
    "sv_literal": (
        lambda s: (m := re.match(
            r"^(?:\d+\s*')?\s*([sS]?)\s*([hHdDbBoO])\s*([0-9a-fA-F_xXzZ]+)$", s
        )) and m.group(2, 3),
        lambda s: (m := _SV_LIT.match(s)) and m.group(2, 3),
        ("8", "'", " ", "s", "h", "d", "b", "FF", "1", "x", "o"),
    ),
    "port_kv": (
        lambda s: re.findall(
            r"(?im)^\s*(?:[-*]\s+)?([A-Za-z_]\w*)\s*[:—-]\s*(input|output|inout|clock|reset)\b"
            r"(?:\s*,?\s*(\[[^\]]+\]|\d+\s*-?\s*bit))?",
            s,
        ),
        _PORT_KV.findall,
        ("\n", "\n", " ", "- ", "clk", ":", "-", "input", "clock", ",", "[7:0]", "8", "bit"),
    ),
    "block_build_phase": _block_case(
        ul._BUILD_PHASE,
        r"function\s+void\s+build_phase\s*\([^()]*\)\s*;",
        r"\bendfunction\b",
        "function void build_phase(",
        "endfunction",
    ),
    "block_write": _block_case(
        ul._WRITE,
        r"function\s+(?:void\s+)?write\s*\([^()]*\)\s*;",
        r"endfunction",
        "function write(",
        "function void write(",
        "endfunction",
    ),
    "block_void_write": _block_case(
        ul._VOID_WRITE,
        r"function\s+void\s+write\s*\([^()]*\)\s*;",
        r"\bendfunction\b",
        "function void write(",
        "endfunction",
    ),
    "block_interface": _block_case(
        ul._INTERFACE, r"\binterface\s+\w+\b", r"\bendinterface\b", "interface i", "endinterface"
    ),
    "block_modport": _block_case(ul._MODPORT, r"\bmodport\b", r";", "modport", "amodport"),
    "block_clocking": _block_case(
        ul._CLOCKING, r"\bclocking\b", r"\bendclocking\b", "clocking", "endclocking"
    ),
    "block_monitor_class": _block_case(
        ul._MONITOR_CLASS,
        r"\bclass\s+\w{0,64}?monitor\w{0,64}\s+extends\s+uvm_monitor\b",
        r"\bendclass\b",
        "class my_monitor extends uvm_monitor",
        "class monitor extends uvm_monitor",
        "endclass",
    ),
    "block_env_class": _block_case(
        ul._ENV_CLASS,
        r"\bclass\s+\w+\s+extends\s+uvm_env\b",
        r"\bendclass\b",
        "class e extends uvm_env",
        "endclass",
    ),
    "block_run_phase_fork": _block_case(
        ul._RUN_PHASE_FORK, r"task\s+run_phase", r"\bfork\b", "task run_phase", "fork", "xfork"
    ),
    "block_module": _block_case(ul._MODULE, r"\bmodule\b", r"\bendmodule\b", "module", "endmodule"),
    "block_class": _block_case(cl._CLASS_BLOCK, r"\bclass\b", r"\bendclass\b", "class", "endclass"),
    "block_sb_class_decl": _block_case(
        cl._SB_CLASS_DECL,
        r"class\s+\w{0,64}?scoreboard\w{0,64}\s*;",
        r"\bendclass\b",
        "class scoreboard",
        "class my_scoreboard",
        "endclass",
    ),
    "block_check_endtask": _block_case(
        cl._CHECK_ENDTASK, r"function\s+bit\s+check\b", r"\bendtask\b", "function bit check", "endtask"
    ),
    "block_dut_conn": _block_case(cl._DUT_CONN, r"\bdut\s*\(", r"\)\s*;", "dut(", "dut (", ");"),
    "block_code_fence": _block_case(
        tb_lint._CODE_FENCE, r"```(?:systemverilog|verilog|sv)?", r"```", "```", "```sv", "`"
    ),
    "block_c_new": _block_case(
        cl._C_NEW, r"function\s+(?:new)\s*\((?:[^()]*)\)\s*\{", r"\}", "function new(", "{", "}"
    ),
    "braces_to_endfunction": (
        lambda s: re.sub(
            r"function\s+void\s+(\w+)\s*\(([^()]*)\)\s*\{([\s\S]*?)\}",
            r"function void \1(\2);\n\3\nendfunction",
            re.sub(
                r"function\s+(new)\s*\(([^()]*)\)\s*\{([\s\S]*?)\}",
                r"function \1(\2);\n\3\nendfunction",
                s,
                flags=re.I,
            ),
            flags=re.I,
        ),
        cl._braces_to_endfunction,
        ("function", "void", "new", "f", "(", ")", "{", "}", "x") + WS,
    ),
    "first_gap_before": (
        lambda s: (m.start() if (m := re.search(r"\n(\s*)(?:function|task)\b", s)) else -1),
        lambda s: first_gap_before(s, cl._FUNCTION_OR_TASK),
        ("function", "task", "endfunction", "x", "\n", "\n") + WS,
    ),
    "param_assign": (
        lambda s: re.findall(
            r"parameter\s+(?:(?:int|integer|logic|bit|longint)\s+)?"
            r"(?:\[\s*[^\]]+\s*\]\s+)?(\w+)\s*=\s*(\d+)",
            s,
            re.I,
        ),
        rtl_ports._PARAM_ASSIGN.findall,
        ("parameter", "int", "[", "]", "7:0", "W", "=", "8", " ", " "),
    ),
    "clog2_width": (
        lambda s: [
            (m.groups() if (m := re.match(p, s, re.I)) else None)
            for p in (
                r"\[\s*\$clog2\s*\(\s*(\w+)\s*([+-]\s*\d+)?\s*\)\s*-\s*1\s*:\s*0\s*\]",
                r"\[\s*\$clog2\s*\(\s*(\w+)\s*([+-]\s*\d+)?\s*\)\s*:\s*0\s*\]",
            )
        ],
        lambda s: [
            (m.groups() if (m := re.match(p, s, re.I)) else None)
            for p in (
                r"\[\s*\$clog2\s*\(\s*(\w+)(?:\s*([+-]\s*\d+))?\s*\)\s*-\s*1\s*:\s*0\s*\]",
                r"\[\s*\$clog2\s*\(\s*(\w+)(?:\s*([+-]\s*\d+))?\s*\)\s*:\s*0\s*\]",
            )
        ],
        ("[", "$clog2", "(", ")", "D", "+", "-", "1", ":", "0", "]", " ", " "),
    ),
    "rst_settle_repair": (
        lambda s: re.sub(
            r"(rst_n\s*=\s*(?:1'b1|1)\s*;\s*\n)(\s*for\s*\()", r"\1<S>\2", s, count=1, flags=re.I
        ),
        lambda s: re.sub(
            r"(rst_n\s*=\s*(?:1'b1|1)\s*;(?:[^\S\n]*\n)+)([^\S\n]*for\s*\()",
            r"\1<S>\2",
            s,
            count=1,
            flags=re.I,
        ),
        ("rst_n", "=", "1", ";", "for", "(", "x") + WS + WS,
    ),
    "test_instance_sub": (
        lambda s: re.sub(
            r"^(\s*)(\w+_test)\s+(\w+)\s*\(\s*(\w+)\s*\)\s*;", r"\1\2 \3;", s, flags=re.M
        ),
        lambda s: re.sub(
            r"^([^\S\n]*)(\w+_test)\s+(\w+)\s*\(\s*(\w+)\s*\)\s*;", r"\1\2 \3;", s, flags=re.M
        ),
        ("a", "_test", "t", "(", ")", ";", "x") + WS + WS,
    ),
}


SEEDS = {
    "initial_prologue": "initial begin\n  rst_n = 0;\n\n  for (i = 0;",
    "expected_count_arith": "expected_count = expected_count + 1",
    "module_hdr": "module m #(W = 8) (input a, output b);",
    "predict_fn": "function automatic void bit predict(x)",
    "braces_to_endfunction": "function new(x) { a } function void f() { b }",
    "block_build_phase": "function void build_phase(x); a; endfunction",
    "block_write": "function write(t x); #1; endfunction",
    "block_void_write": "function void write(t x); a; endfunction",
    "block_c_new": "function new(x) { a }",
    "first_gap_before": "class c;\n \n  function",
    "param_assign": "parameter int [7:0] W = 8",
    "clog2_width": "[$clog2(D + 1) - 1:0]",
    "rst_settle_repair": "rst_n = 1;\n \n  for (",
    "scoreboard_class": "class my_scoreboard;\n endclass",
    "circular_golden": "expected = rd_data_q + 1",
    "diff_header": "diff --git a/x.sv b/x.sv",
    "test_instance_sub": "\n  a_test t(x);",
    "port_kv": "\n- clk: input, [7:0]",
    "dut_inst": "m #(x) dut (",
}

# Inputs outside a rewrite's documented bound (see CHANGELOG "Security").
OUT_OF_BOUND = {
    "param_assign": re.compile(r"\[[^\]]*\[").search,
}


def samples(name: str, tokens):
    """Random token strings, half of them small random edits of a matching seed."""
    rnd = random.Random(zlib.crc32(name.encode()))
    seed = SEEDS.get(name)
    for _ in range(RUNS):
        if seed and rnd.random() < 0.5:
            s = seed
            for _ in range(rnd.randint(0, 3)):
                i = rnd.randint(0, len(s))
                j = min(len(s), i + rnd.randint(0, 2))
                s = s[:i] + rnd.choice(tokens + ("",)) + s[j:]
            yield s
        else:
            yield "".join(rnd.choice(tokens) for _ in range(rnd.randint(0, 20)))


def _matched(want, s) -> bool:
    if isinstance(want, tuple):
        return bool(want[0])
    if type(want) is int:
        return want >= 0
    if isinstance(want, list):
        return any(want)
    return want not in (None, False, s)


@pytest.mark.parametrize("name", sorted(CASES))
def test_rewrite_matches_reference(name):
    old, new, tokens = CASES[name]
    out_of_bound = OUT_OF_BOUND.get(name, lambda s: False)
    hits = 0
    for s in samples(name, tokens):
        if out_of_bound(s):
            continue
        want = old(s)
        assert new(s) == want, f"{name} differs on {s!r}"
        hits += _matched(want, s)
    assert hits >= RUNS // 50, f"{name}: only {hits} samples exercised a match"
