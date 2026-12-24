"""Tests for deterministic verified block RTL templates (Phase 2)."""
from dv.contract import contract_from_spec
from rtlgen import check_rtl, match_block_rtl_template

SAT_ADD_SPEC = """# sat_add: 8-bit saturating adder

Ports:
- a: input, 8-bit
- b: input, 8-bit
- y: output, 8-bit
- sat: output, 1-bit

Requirements:
1. When a + b <= 255, y equals a + b and sat is 0.
2. When a + b > 255, y is 255 (8'hFF) and sat is 1.
3. Combinational: y and sat update immediately with a and b.
"""

COUNTER_SPEC = """# counter_en: 4-bit enabled synchronous counter

Ports:
- clk: input, 1-bit clock
- rst_n: input, 1-bit active-low synchronous reset
- enable: input, 1-bit
- count: output, 4-bit

Requirements:
1. count is 0 after reset (rst_n == 0).
2. On each rising edge of clk when enable == 1, count increments by 1 and wraps from 15 to 0.
3. When enable == 0, count holds its current value.
"""

MUX2_SPEC = """# mux2: 8-bit 2:1 multiplexer

Ports:
- a: input, 8-bit
- b: input, 8-bit
- sel: input, 1-bit
- y: output, 8-bit

Requirements:
1. Combinational 2:1 mux: when sel is 0 output a, when sel is 1 output b.
"""


def test_sat_add_template_is_combinational_and_exact():
    c = contract_from_spec(SAT_ADD_SPEC)
    hit = match_block_rtl_template(c)
    assert hit is not None and hit["template"] == "sat_add"
    sv = hit["rtl"]
    assert "always_comb" in sv
    assert "always_ff" not in sv and "posedge" not in sv
    assert "logic [8:0] sum_ext;" in sv
    assert "8'hFF" in sv
    res = check_rtl(sv, c, lint_fn=lambda a, b: {"ok": True, "errors": [], "warnings": []}, synth_fn=lambda a, b: {"skipped": True, "reason": "no yosys"})
    assert res["gates"][0]["status"] == "pass"
    assert res["gates"][1]["status"] == "pass"


def test_counter_en_template_uses_nonblocking_only():
    c = contract_from_spec(COUNTER_SPEC)
    hit = match_block_rtl_template(c)
    assert hit is not None and hit["template"] == "counter_en"
    sv = hit["rtl"]
    assert "always_ff @(posedge clk)" in sv
    assert "negedge rst_n" not in sv
    assert "<=" in sv
    assert "4'd1" in sv


def test_mux2_template_is_combinational():
    c = contract_from_spec(MUX2_SPEC)
    hit = match_block_rtl_template(c)
    assert hit is not None and hit["template"] == "mux2"
    sv = hit["rtl"]
    assert "always_comb" in sv and "always_ff" not in sv
    assert "sel ? b : a" in sv


def test_ambiguous_spec_returns_none():
    unknown = """# arbiter: 4-way round-robin arbiter
Ports:
- clk: input, 1-bit clock
- rst_n: input, 1-bit active-low synchronous reset
- req: input, 4-bit
- gnt: output, 4-bit
Requirements:
1. Grant one requester in round-robin order.
"""
    assert match_block_rtl_template(contract_from_spec(unknown)) is None


def test_shift_reg_and_adder_templates():
    sr_spec = """# shift_reg8: 8-bit serial shift register
Ports:
- clk: input, 1-bit clock
- rst_n: input, 1-bit active-low synchronous reset
- enable: input, 1-bit
- din: input, 1-bit
- q: output, 8-bit
Requirements:
1. Shift register: on rising clk when enable == 1, shift in din at LSB.
"""
    sr = match_block_rtl_template(contract_from_spec(sr_spec))
    assert sr is not None and sr["template"] == "shift_reg"
    assert "{q[6:0], din}" in sr["rtl"]

    add_spec = """# adder8: 8-bit combinational adder
Ports:
- a: input, 8-bit
- b: input, 8-bit
- sum: output, 8-bit
- cout: output, 1-bit
Requirements:
1. Combinational 8-bit adder: sum and cout equal a + b.
"""
    ad = match_block_rtl_template(contract_from_spec(add_spec))
    assert ad is not None and ad["template"] == "adder"
    assert "always_comb" in ad["rtl"] and "posedge" not in ad["rtl"]
    assert "{cout, sum} = {1'b0, a} + {1'b0, b};" in ad["rtl"]
