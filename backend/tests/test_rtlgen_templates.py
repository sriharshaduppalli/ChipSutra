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


def test_axis_reg_template():
    spec = """# axis_reg: 1-stage AXI-Stream registered slice
Ports:
- clk: input, 1-bit clock
- rst_n: input, 1-bit active-low asynchronous reset
- s_tvalid: input, 1-bit
- s_tready: output, 1-bit
- s_tdata: input, 8-bit
- m_tvalid: output, 1-bit
- m_tready: input, 1-bit
- m_tdata: output, 8-bit
Requirements:
1. Full backpressure ready/valid slice with no data loss.
"""
    hit = match_block_rtl_template(contract_from_spec(spec), spec_text=spec)
    assert hit is not None and hit["template"] == "axis_reg"
    assert "assign s_tready = !m_tvalid || m_tready;" in hit["rtl"]
    assert "m_tdata <= s_tdata;" in hit["rtl"]


def test_apb_slave_template():
    spec = """# apb_csr: APB3 CSR slave
Ports:
- pclk: input, 1-bit clock
- presetn: input, 1-bit active-low asynchronous reset
- psel: input, 1-bit
- penable: input, 1-bit
- pwrite: input, 1-bit
- paddr: input, 4-bit
- pwdata: input, 32-bit
- prdata: output, 32-bit
- pready: output, 1-bit
- pslverr: output, 1-bit
Requirements:
1. Two 32-bit RW registers at offset 0x0 and 0x4. Always ready, pslverr on invalid offset.
"""
    hit = match_block_rtl_template(contract_from_spec(spec), spec_text=spec)
    assert hit is not None and hit["template"] == "apb_slave"
    assert "logic [31:0] csr_q [0:1];" in hit["rtl"]
    assert "assign pready = 1'b1;" in hit["rtl"]
    assert "assign pslverr = apb_access && !addr_valid;" in hit["rtl"]


def test_axi_lite_slave_template():
    spec = """# axi4_lite_reg: AXI4-Lite single register slave
Ports:
- clk: input, 1-bit clock
- rst_n: input, 1-bit active-low asynchronous reset
- awaddr: input, 4-bit
- awvalid: input, 1-bit
- awready: output, 1-bit
- wdata: input, 32-bit
- wstrb: input, 4-bit
- wvalid: input, 1-bit
- wready: output, 1-bit
- bresp: output, 2-bit
- bvalid: output, 1-bit
- bready: input, 1-bit
- araddr: input, 4-bit
- arvalid: input, 1-bit
- arready: output, 1-bit
- rdata: output, 32-bit
- rresp: output, 2-bit
- rvalid: output, 1-bit
- rready: input, 1-bit
Requirements:
1. Single 32-bit RW register at offset 0x0 with byte write strobes and OKAY/SLVERR response.
"""
    hit = match_block_rtl_template(contract_from_spec(spec), spec_text=spec)
    assert hit is not None and hit["template"] == "axi_lite_slave"
    assert "logic [31:0] csr_q;" in hit["rtl"]
    assert "wstrb[0]" in hit["rtl"] and "wstrb[3]" in hit["rtl"]
    assert "bresp <= 2'b00;" in hit["rtl"]


def test_spi_master_template():
    spec = """# spi_top: Mode 0 SPI master
Ports:
- clk: input, 1-bit clock
- rst_n: input, 1-bit active-low asynchronous reset
- start: input, 1-bit
- tx_data: input, 8-bit
- miso: input, 1-bit
- sclk: output, 1-bit
- mosi: output, 1-bit
- cs_n: output, 1-bit
- rx_data: output, 8-bit
- done: output, 1-bit
- busy: output, 1-bit
Requirements:
1. Mode 0 SPI master (CPOL=0, CPHA=0), MSB first, clk/2 divider.
"""
    hit = match_block_rtl_template(contract_from_spec(spec), spec_text=spec)
    assert hit is not None and hit["template"] == "spi_master"
    assert "typedef enum logic [1:0] {IDLE, TRANSFER, FINISH} state_t;" in hit["rtl"]
    assert "assign mosi = tx_shift_q[7];" in hit["rtl"]

