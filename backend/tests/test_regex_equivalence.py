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
from core.sv_patterns import CIRCULAR_GOLDEN, SCOREBOARD_CLASS, initial_prologue, iter_blocks
from spec_ir import _PORT_KV

RUNS = 4000
WS = (" ", "\n", "\t")


def _old_prologue(s):
    m = re.search(r"initial\s+begin([\s\S]*?)\n\s*for\s*\(", s, re.I)
    return (m.start(1), m.end(1)) if m else None


def _bodies(s, opener, closer):
    return [s[o.end() : c.start()] for o, c in iter_blocks(s, opener, closer)]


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
        lambda s: cl._swap_ender(s, cl._TASK_OPEN, cl._ENDFUNCTION, "endtask"),
        ("task", "endtask", "function", "endfunction", "x", "_") + WS,
    ),
    "swap_function_ender": (
        lambda s: re.sub(
            r"(function\b(?!\s+void\s+connect)[\s\S]*?)\bendtask\b",
            lambda m: m.group(1) + "endfunction",
            s,
            flags=re.I,
        ),
        lambda s: cl._swap_ender(s, cl._FUNCTION_OPEN, cl._ENDTASK, "endfunction"),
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
    "build_phase_blocks": (
        lambda s: re.findall(
            r"function\s+void\s+build_phase\s*\([^()]*\)\s*;([\s\S]*?)\bendfunction\b", s, re.I
        ),
        lambda s: _bodies(s, ul._BUILD_PHASE_OPEN, ul._ENDFUNCTION),
        ("function", "void", "build_phase", "(", ")", ";", "endfunction", "x") + WS,
    ),
    "write_blocks": (
        lambda s: re.findall(
            r"function\s+(?:void\s+)?write\s*\([^()]*\)\s*;([\s\S]*?)endfunction", s, re.I
        ),
        lambda s: _bodies(s, ul._WRITE_OPEN, ul._ENDFUNCTION_ANY),
        ("function", "void", "write", "(", ")", ";", "endfunction", "_", "x") + WS,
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
    "build_phase_blocks": "function void build_phase(x); a.connect(b); endfunction",
    "write_blocks": "function write(t x); #1; endfunction",
    "braces_to_endfunction": "function new(x) { a } function void f() { b }",
    "rst_settle_repair": "rst_n = 1;\n \n  for (",
    "scoreboard_class": "class my_scoreboard;\n endclass",
    "circular_golden": "expected = rd_data_q + 1",
    "diff_header": "diff --git a/x.sv b/x.sv",
    "test_instance_sub": "\n  a_test t(x);",
    "port_kv": "\n- clk: input, [7:0]",
    "dut_inst": "m #(x) dut (",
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
    if isinstance(want, list):
        return any(want)
    return want not in (None, False, s)


@pytest.mark.parametrize("name", sorted(CASES))
def test_rewrite_matches_reference(name):
    old, new, tokens = CASES[name]
    hits = 0
    for s in samples(name, tokens):
        want = old(s)
        assert new(s) == want, f"{name} differs on {s!r}"
        hits += _matched(want, s)
    assert hits >= RUNS // 50, f"{name}: only {hits} samples exercised a match"
