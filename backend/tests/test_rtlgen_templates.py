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


def test_priority_enc_template_lsb_and_msb():
    lsb_spec = """# prio_enc8: 8-bit priority encoder
Ports:
- req: input, 8-bit
- idx: output, 3-bit
- valid: output, 1-bit
Requirements:
1. Combinational priority encoder: lowest set bit wins.
"""
    lsb = match_block_rtl_template(contract_from_spec(lsb_spec))
    assert lsb is not None and lsb["template"] == "priority_enc"
    assert "for (int i = 7; i >= 0; i--)" in lsb["rtl"]
    assert "always_ff" not in lsb["rtl"]

    msb_spec = """# prio_enc8_msb: 8-bit MSB priority encoder
Ports:
- req: input, 8-bit
- idx: output, 3-bit
- valid: output, 1-bit
Requirements:
1. Combinational priority encoder: highest (MSB) set bit wins.
"""
    msb = match_block_rtl_template(contract_from_spec(msb_spec))
    assert msb is not None and msb["template"] == "priority_enc"
    assert "for (int i = 0; i < 8; i++)" in msb["rtl"]


def test_debouncer_template():
    spec = """# btn_debounce: button debouncer
Ports:
- clk: input, 1-bit clock
- rst_n: input, 1-bit active-low synchronous reset
- din: input, 1-bit
- dout: output, 1-bit
Requirements:
1. Debounce din for 32 cycles with a 2-FF synchronizer.
"""
    hit = match_block_rtl_template(contract_from_spec(spec))
    assert hit is not None and hit["template"] == "debouncer"
    assert "DEBOUNCE_MAX = 5'd31" in hit["rtl"]
    assert "sync_0 <= din;" in hit["rtl"]
    assert "always_ff @(posedge clk)" in hit["rtl"]


def test_pipeline_reg_template_plain_and_enabled():
    plain_spec = """# pipe_reg16: 16-bit pipeline register
Ports:
- clk: input, 1-bit clock
- rst: input, 1-bit active-high synchronous reset
- d: input, 16-bit
- q: output, 16-bit
Requirements:
1. Single pipeline register stage capturing d on rising clk.
"""
    plain = match_block_rtl_template(contract_from_spec(plain_spec))
    assert plain is not None and plain["template"] == "pipeline_reg"
    assert "if (rst) begin" in plain["rtl"]
    assert "q <= d;" in plain["rtl"]

    en_spec = """# pipe_reg8_en: 8-bit enabled pipeline register
Ports:
- clk: input, 1-bit clock
- rst_n: input, 1-bit active-low asynchronous reset
- en: input, 1-bit
- d: input, 8-bit
- q: output, 8-bit
Requirements:
1. Register stage capturing d when en is high.
"""
    en = match_block_rtl_template(contract_from_spec(en_spec))
    assert en is not None and en["template"] == "pipeline_reg"
    assert "always_ff @(posedge clk or negedge rst_n)" in en["rtl"]
    assert "end else if (en) begin" in en["rtl"]


def test_gray_counter_template():
    spec = """# gray_cnt4: 4-bit gray counter
Ports:
- clk: input, 1-bit clock
- rst_n: input, 1-bit active-low synchronous reset
- en: input, 1-bit
- gray: output, 4-bit
- bin: output, 4-bit
Requirements:
1. Gray code counter incrementing when en is high.
"""
    hit = match_block_rtl_template(contract_from_spec(spec))
    assert hit is not None and hit["template"] == "gray_counter"
    assert "bin_n ^ (bin_n >> 1)" in hit["rtl"]
    assert "assign bin = bin_q;" in hit["rtl"]


def test_regfile_template():
    spec = """# regfile8x16: 8x16 1W1R register file
Ports:
- clk: input, 1-bit clock
- rst_n: input, 1-bit active-low synchronous reset
- we: input, 1-bit
- waddr: input, 3-bit
- wdata: input, 16-bit
- raddr: input, 3-bit
- rdata: output, 16-bit
Requirements:
1. Register file with synchronous write and combinational read.
"""
    hit = match_block_rtl_template(contract_from_spec(spec))
    assert hit is not None and hit["template"] == "regfile"
    assert "localparam int DEPTH = 8;" in hit["rtl"]
    assert "assign rdata = mem[raddr];" in hit["rtl"]
    assert "mem[waddr] <= wdata;" in hit["rtl"]
