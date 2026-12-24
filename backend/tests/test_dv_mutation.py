"""Mutation operators prefer functionally visible faults."""
from dv_mutation import (
    _mut_and_to_or,
    generate_mutants,
    mutation_test,
    mutation_worker_count,
)


def test_and_to_or_prefers_access_not_setup():
    rtl = """
module apb_regs;
  wire setup  = PSEL && !PENABLE;
  wire access = PSEL && PENABLE;
  always @(posedge PCLK) begin
    if (access) regs[PADDR[3:2]] <= PWDATA;
  end
endmodule
"""
    out = _mut_and_to_or(rtl)
    assert out is not None
    assert "access = PSEL || PENABLE" in out or "access = PSEL|| PENABLE" in out.replace(" ", "")
    assert "setup  = PSEL && !PENABLE" in out


def test_and_to_or_prefers_wr_hs():
    rtl = """
module axi;
  wire wr_start = s_axi_awvalid && s_axi_wvalid && !s_axi_bvalid;
  wire wr_hs    = s_axi_awready && s_axi_awvalid && s_axi_wready && s_axi_wvalid;
endmodule
"""
    out = _mut_and_to_or(rtl)
    assert out is not None
    wr_hs_rhs = out.split("wr_hs")[1].split(";")[0]
    assert "||" in wr_hs_rhs
    assert wr_hs_rhs.rstrip().endswith("s_axi_wvalid") or "wvalid" in wr_hs_rhs


def test_indexed_assign_and_nba_invert_apply():
    gray = "module g; assign bin[3] = gray[3]; endmodule"
    assert any(n == "stuck_output" for n, _ in generate_mutants(gray))
    ff = "module s; always @(posedge clk) meta <= d; endmodule"
    mutated = dict(generate_mutants(ff))
    assert "meta <= ~d" in mutated["invert_nba"]
    rtl = """
module prio_enc4 (
  input wire [3:0] req,
  output reg [1:0] grant
);
  always @* begin
    casez (req)
      4'b1???: grant = 2'd3;
      default: grant = 2'd0;
    endcase
  end
endmodule
"""
    names = {n for n, _ in generate_mutants(rtl)}
    assert "bump_decimal" in names


def test_generate_mutants_applies():
    rtl = "module t; wire a = b && c; always @(posedge clk) if (!rst_n) q<=0; else q<=q+1'b1; endmodule"
    names = {n for n, _ in generate_mutants(rtl)}
    assert "and_to_or" in names
    assert "drop_reset" in names
    assert "off_by_one" in names


def test_mutation_worker_count_caps():
    assert mutation_worker_count(0) == 1
    assert mutation_worker_count(1) == 1
    assert mutation_worker_count(6, requested=1) == 1
    assert mutation_worker_count(6, requested=8) == 4
    assert mutation_worker_count(3, requested=4) == 3


def test_parallel_mutation_preserves_order_and_counts(monkeypatch):
    rtl = (
        "module t; wire a = b && c; "
        "always @(posedge clk) if (!rst_n) q<=0; else q<=q+1'b1; "
        "endmodule"
    )
    tb = "module tb; endmodule"
    n = {"i": 0}

    def fake_verify(sources, tb_sv, **kwargs):
        n["i"] += 1
        if n["i"] == 1:
            return {"ok": True}
        return {"ok": False, "reason": "sim_fail"}

    monkeypatch.setattr("dv_mutation.verify_testbench", fake_verify)
    monkeypatch.setattr("dv_mutation.verilator_bin", lambda: "verilator")
    r = mutation_test(rtl, tb, workers=4)
    assert r["baseline_pass"] is True
    assert r["workers"] > 1
    assert r["killed"] == r["total"]
    assert r["survived"] == 0
    names = [m["mutant"] for m in r["mutants"]]
    assert names == [nm for nm, _ in generate_mutants(rtl)[:6]]
    assert all(m["status"] == "killed" for m in r["mutants"])


def test_mutation_kills_uart_baud_period_shift(monkeypatch):
    rtl = "module u(input clk); always @(posedge clk) if (a == b) c <= c + 1; endmodule"
    tb = "module tb; endmodule"
    logs = [
        {"ok": True, "sim_log": "[10] mon: bit period measured from the start bit: 4 clocks\n"},
        {"ok": True, "sim_log": "[10] mon: bit period measured from the start bit: 1 clocks\n"},
        {"ok": True, "sim_log": "[10] mon: bit period measured from the start bit: 4 clocks\n"},
    ]
    idx = {"i": 0}

    def fake_verify(sources, tb_sv, **kwargs):
        out = logs[min(idx["i"], len(logs) - 1)]
        idx["i"] += 1
        return out

    monkeypatch.setattr("dv_mutation.verify_testbench", fake_verify)
    monkeypatch.setattr("dv_mutation.verilator_bin", lambda: "verilator")
    r = mutation_test(rtl, tb, max_mutants=2, workers=1)
    assert r["baseline_pass"] is True
    assert r["mutants"][0]["status"] == "killed"
    assert r["mutants"][0]["detail"] == "bit_period_changed: 4 -> 1"
    assert r["mutants"][1]["status"] == "survived"
