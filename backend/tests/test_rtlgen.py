"""spec2rtl S1: contract shell, header restore, RTL gates and the bounded repair loop."""
import asyncio
import time

import pytest

from dv.contract import contract_from_spec
from dv_verify import verilator_bin
from rtlgen import check_rtl, refine_rtl, repair_prompt, restore_header, rtl_header, shell_prompt_block, spec2rtl_repair_rounds
from rtlgen.gates import parse_verilator_log, parse_yosys_log, rtl_summary
from rtlgen.shell import header_span
from tests.test_spec_trace import SPEC, _uart_rtl

needs_verilator = pytest.mark.skipif(not verilator_bin(), reason="verilator not on PATH")

UART = contract_from_spec(SPEC)  # 434 clocks per bit, synchronous active-low reset, no module name

ADDER_SPEC = """Module: adder
Ports:
- a[7:0] (8-bit input operand)
- b[7:0] (8-bit input operand)
- sum[8:0] (9-bit output)
REQ-1: sum shall equal a + b.
"""
ADDER = contract_from_spec(ADDER_SPEC)
ADDER_RTL = """module adder (
  input  logic [7:0] a,
  input  logic [7:0] b,
  output logic [8:0] sum
);
  assign sum = a + b;
endmodule
"""

LINT_CLEAN = {"skipped": False, "ok": True, "log": "", "errors": []}
NO_TOOL = {"skipped": True, "ok": None, "log": ""}


def _lint(log="", ok=True):
    return lambda rtl, top: {"skipped": False, "ok": ok, "log": log, "errors": []}


def _check(rtl, spec, lint=None, synth=None):
    return check_rtl(rtl, spec, lint_fn=lint or (lambda r, t: LINT_CLEAN), synth_fn=synth or (lambda r, t: NO_TOOL))


# ---------------- shell ----------------
def test_header_comes_from_the_contract():
    head = rtl_header(UART)
    assert head.startswith("module dut #(\n  parameter int CLKS_PER_BIT = 434\n) (")
    for line in ("input  logic       clk,", "input  logic [7:0] tx_data,", "output logic       tx_busy"):
        assert line in head
    assert head.endswith("\n);")
    assert rtl_header(ADDER).startswith("module adder (\n")


def test_prompt_block_states_what_the_spec_fixes():
    block = shell_prompt_block(UART)
    assert rtl_header(UART) in block
    assert "synchronous, active-low: always_ff @(posedge clk) if (!rst_n)" in block
    assert "CLKS_PER_BIT (= 434)" in block
    assert "replace `dut` with a short descriptive name" in block
    assert "REQ-1" in block and "no latches" in block
    assert "descriptive name" not in shell_prompt_block(ADDER)
    async_spec = contract_from_spec(SPEC.replace("synchronous active-low reset", "asynchronous active-low reset"))
    assert "always_ff @(posedge clk or negedge rst_n)" in shell_prompt_block(async_spec)
    assert shell_prompt_block(contract_from_spec("The block shall be fast.")) == ""


def test_header_span_handles_parameters_and_comments():
    text = "// top\nmodule m #(parameter int W = 8 /* ( */) ( // ports (a)\n  input logic [W-1:0] a,\n  output logic y\n);\nendmodule\n"
    start, end, name, params, ports = header_span(text)
    assert name == "m" and params.startswith("#(") and "W = 8" in params
    assert "input logic" in ports and text[end - 1] == ";"
    assert header_span("module m (input a") is None
    assert header_span("no module here") is None
    t0 = time.perf_counter()
    assert header_span("module m (" + "(" * 50000) is None
    assert time.perf_counter() - t0 < 1.0


def test_restore_header_fixes_drift_and_leaves_matches_alone():
    drifted = ADDER_RTL.replace("output logic [8:0] sum", "output logic [7:0] total")
    fixed, changed = restore_header(drifted, ADDER)
    assert changed and "output logic [8:0] sum" in fixed and "total" not in fixed.split(");")[0]
    assert fixed.rstrip().endswith("endmodule")
    assert restore_header(ADDER_RTL, ADDER) == (ADDER_RTL, False)
    non_ansi = "module adder(a, b, sum);\n  input [7:0] a; input [7:0] b; output [7:0] sum;\n  assign sum = a + b;\nendmodule\n"
    assert restore_header(non_ansi, ADDER) == (non_ansi, False)
    assert restore_header(ADDER_RTL, None) == (ADDER_RTL, False)


def test_restore_header_keeps_model_name_and_parameters_when_spec_has_none():
    rtl = "module uart_tx #(parameter int N = 4) (input logic clk, input logic rst_n, output logic tx_out);\nendmodule\n"
    fixed, changed = restore_header(rtl, UART)
    assert changed
    assert fixed.startswith("module uart_tx #(parameter int N = 4) (\n")
    assert "input  logic [7:0] tx_data," in fixed


# ---------------- log parsers ----------------
def test_verilator_log_classification():
    log = "\n".join([
        "%Warning-LATCH: m.sv:3:3: Latch inferred for signal 'm.q' (not all control paths assign)",
        "%Warning-MULTIDRIVEN: m.sv:4:3: Signal has multiple driving blocks with different clocking: 'm.r'",
        "%Warning-UNDRIVEN: m.sv:1:20: Signal is not driven: 'y'",
        "%Warning-UNDRIVEN: m.sv:2:9: Signal is not driven: 'internal'",
        "%Warning-WIDTHEXPAND: m.sv:5:9: Operator ASSIGN expects 9 bits",
        "%Error: m.sv:6:1: syntax error, unexpected endmodule",
        "%Error: Exiting due to 1 error(s)",
    ])
    out = parse_verilator_log(log, ["y"])
    assert out["errors"] == ["%Error: m.sv:6:1: syntax error, unexpected endmodule"]
    assert len(out["blocking"]) == 3
    assert any(b.startswith("output never driven") for b in out["blocking"])
    assert any("internal" in w for w in out["warnings"]) and any("WIDTHEXPAND" in w for w in out["warnings"])


def test_yosys_log_classification():
    log = "ERROR: Module `foo' referenced in module `top' is not part of the design.\nLatch inferred for signal `\\top.\\q' from process `\\top.$proc$top.sv:3$1'"
    out = parse_yosys_log(log)
    assert len(out["errors"]) == 1 and len(out["latches"]) == 1


# ---------------- gates and labels ----------------
def test_clean_rtl_is_draft_and_synthesis_not_run_is_reported():
    res = _check(ADDER_RTL, ADDER)
    assert res["label"] == "draft" and res["ok"]
    gates = {g["id"]: g["status"] for g in res["gates"]}
    assert gates == {"parse": "pass", "contract": "pass", "lint": "pass", "synth": "not_run", "rules": "pass", "substance": "pass"}


def test_interface_drift_fails_the_contract_gate():
    res = _check(ADDER_RTL.replace("output logic [8:0] sum", "output logic [7:0] sum"), ADDER)
    assert res["label"] == "failing"
    assert any("`sum` is 9 bit(s) in the spec but 8" in i for i in res["issues"])


def test_missing_tools_and_missing_module():
    assert check_rtl(ADDER_RTL, ADDER, lint_fn=lambda r, t: NO_TOOL, synth_fn=lambda r, t: NO_TOOL)["label"] == "unchecked"
    res = _check("just prose, no module", ADDER)
    assert res["label"] == "failing" and res["gates"][0]["id"] == "parse"


def test_no_spec_ports_means_contract_not_applicable():
    res = _check(ADDER_RTL, contract_from_spec("Make an adder."))
    assert {g["id"]: g["status"] for g in res["gates"]}["contract"] == "not_applicable"
    assert res["label"] == "draft"
    assert _check(ADDER_RTL, None)["label"] == "draft"


def test_lint_and_synth_failures_block():
    latch = _lint("%Warning-LATCH: adder.sv:3:3: Latch inferred for signal 'adder.q'")
    assert _check(ADDER_RTL, ADDER, lint=latch)["label"] == "failing"
    err = _lint("%Error: adder.sv:2:1: syntax error\n%Error: Exiting due to 1 error(s)", ok=False)
    assert _check(ADDER_RTL, ADDER, lint=err)["issues"] == ["%Error: adder.sv:2:1: syntax error"]
    syn = lambda r, t: {"skipped": False, "ok": True, "log": "Latch inferred for signal `\\adder.\\q'"}
    res = _check(ADDER_RTL, ADDER, synth=syn)
    assert res["label"] == "failing" and {g["id"]: g["status"] for g in res["gates"]}["synth"] == "fail"


def test_rule_findings_warn_without_blocking():
    rtl = ADDER_RTL.replace("assign sum = a + b;", "initial sum = 0;\n  assign #1 sum = a + b;")
    res = _check(rtl, ADDER)
    rules = next(g for g in res["gates"] if g["id"] == "rules")
    assert rules["status"] == "fail" and rules["blocking"] is False
    assert "fpga_initial_in_rtl" in rules["detail"] and "rtl_delay" in rules["detail"]
    assert res["label"] == "draft"


def test_blocking_ambiguity_caps_the_label():
    mixed = contract_from_spec(SPEC.replace("synchronous active-low reset", "synchronous active-low reset (asynchronous assert)"))
    res = _check(_uart_rtl(clks=434), mixed)
    assert res["label"] == "exploratory" and res["blocking_ambiguities"]


def test_summary_is_never_signoff():
    s = rtl_summary(_check(ADDER_RTL, ADDER), rounds=1, header_restored=True)
    assert s["is_signoff"] is False and s["repair_rounds"] == 1 and s["header_restored"] is True
    assert [g["id"] for g in s["gates"]] == ["parse", "contract", "lint", "synth", "rules", "substance"]


@needs_verilator
def test_real_verilator_gates():
    assert check_rtl(_uart_rtl(clks=434), UART, synth_fn=lambda r, t: NO_TOOL)["label"] == "draft"
    broken = ADDER_RTL.replace("assign sum = a + b;", "logic q;\n  always_comb begin if (a[0]) q = b[0]; end\n  assign sum = {8'b0, q};")
    res = check_rtl(broken, ADDER, synth_fn=lambda r, t: NO_TOOL)
    assert res["label"] == "failing" and any("latch inferred" in i for i in res["issues"])
    undriven = ADDER_RTL.replace("assign sum = a + b;", "")
    res = check_rtl(undriven, ADDER, synth_fn=lambda r, t: NO_TOOL)
    assert any(i.startswith("output never driven") for i in res["issues"])
    syntax = ADDER_RTL.replace("assign sum = a + b;", "assign sum = a +;")
    assert check_rtl(syntax, ADDER, synth_fn=lambda r, t: NO_TOOL)["label"] == "failing"


# ---------------- repair loop ----------------
def _run(gen):
    async def go():
        return [ev async for ev in gen]
    return asyncio.run(go())


def _fake_check(rtl, spec):
    return _check(rtl, spec)


BAD = ADDER_RTL.replace("output logic [8:0] sum", "output logic [7:0] sum").replace("module adder (", "module adder(\n")


def test_repair_prompt_carries_evidence_and_header():
    res = _check(BAD, ADDER)
    p = repair_prompt(BAD, res, ADDER)
    assert rtl_header(ADDER, name="adder") in p and "9 bit(s) in the spec" in p and "```systemverilog" in p


def test_refine_repairs_and_keeps_the_best_attempt():
    calls = []

    async def complete(prompt):
        calls.append(prompt)
        return "```systemverilog\n" + ADDER_RTL + "```"

    non_ansi_bad = "module adder(a, b, sum);\n  input [7:0] a; input [7:0] b; output [7:0] sum;\n  assign sum = a + b;\nendmodule\n"
    evs = _run(refine_rtl(non_ansi_bad, spec=ADDER, complete=complete, max_rounds=2, check=_fake_check))
    result = evs[-1]
    assert result["type"] == "result" and result["rounds"] == 1 and len(calls) == 1
    assert result["result"]["label"] == "draft" and result["rtl"].strip() == ADDER_RTL.strip()


def test_refine_never_replaces_a_better_attempt():
    async def worse(prompt):
        return "nothing useful"

    non_ansi_bad = "module adder(a, b, sum);\n  input [7:0] a; input [7:0] b; output [7:0] sum;\n  assign sum = a + b;\nendmodule\n"
    evs = _run(refine_rtl(non_ansi_bad, spec=ADDER, complete=worse, max_rounds=2, check=_fake_check))
    assert evs[-1]["rtl"] == non_ansi_bad and evs[-1]["rounds"] == 2
    assert all(e.get("kept_previous") for e in evs if e["type"] == "round" and e["round"] > 0)


def test_refine_restores_header_without_a_model_call():
    async def boom(prompt):
        raise AssertionError("should not be called")

    evs = _run(refine_rtl(BAD, spec=ADDER, complete=boom, max_rounds=2, check=_fake_check))
    assert evs[0]["header_restored"] is True and evs[-1]["result"]["label"] == "draft" and evs[-1]["rounds"] == 0


def test_refine_stops_on_model_error_cancel_and_missing_tools():
    non_ansi_bad = "module adder(a, b, sum);\n  input [7:0] a; input [7:0] b; output [7:0] sum;\n  assign sum = a + b;\nendmodule\n"

    async def fail(prompt):
        raise TimeoutError()

    evs = _run(refine_rtl(non_ansi_bad, spec=ADDER, complete=fail, max_rounds=3, check=_fake_check))
    assert any(e["type"] == "error" and e["error"] == "TimeoutError" for e in evs)
    assert evs[-1]["rtl"] == non_ansi_bad

    async def yes():
        return True

    evs = _run(refine_rtl(non_ansi_bad, spec=ADDER, complete=fail, max_rounds=3, check=_fake_check, cancelled=yes))
    assert evs[-1]["rounds"] == 0

    no_tools = lambda r, s: check_rtl(r, s, lint_fn=lambda a, b: NO_TOOL, synth_fn=lambda a, b: NO_TOOL)
    evs = _run(refine_rtl(ADDER_RTL, spec=ADDER, complete=fail, max_rounds=3, check=no_tools))
    assert evs[-1]["result"]["label"] == "unchecked" and evs[-1]["rounds"] == 0


@pytest.mark.parametrize("raw,want", [("", 2), ("0", 0), ("3", 3), ("99", 4), ("-1", 0), ("x", 2)])
def test_repair_rounds_env(monkeypatch, raw, want):
    monkeypatch.setenv("CHIPSUTRA_SPEC2RTL_REPAIRS", raw)
    assert spec2rtl_repair_rounds() == want


def test_repair_prompt_emits_targeted_hints():
    p_seq = repair_prompt("module c; endmodule", {
        "top": "c",
        "issues": ["%Error-BLKANDNBLK: counter_en.sv:5:22: 'count'"],
    })
    assert "ONE always_ff block only using <=" in p_seq

    p_w = repair_prompt("module s; endmodule", {
        "top": "s",
        "issues": ["%Warning-WIDTHTRUNC: sat_add.sv:14:12: expects 1 bits"],
    })
    assert "1'b0/1'b1" in p_w

    p_clean = repair_prompt("module x; endmodule", {"top": "x", "issues": ["syntax error"]})
    assert "Fix strategy:" not in p_clean


def test_refine_early_exits_on_repeated_blocking_error_signature():
    calls = {"n": 0}

    def stagnant_check(rtl, spec):
        return {
            "ok": False,
            "label": "failing",
            "top": "c",
            "gates": [{"id": "lint", "blocking": True, "status": "fail", "detail": "blk"}],
            "issues": ["%Error-BLKANDNBLK: c.sv:5:22: 'count'"],
        }

    async def complete(prompt):
        calls["n"] += 1
        return "module c; endmodule"

    evs = _run(refine_rtl("module c; endmodule", spec=None, complete=complete, max_rounds=4, check=stagnant_check))
    assert calls["n"] == 1
    assert evs[-1]["rounds"] == 1
    assert any(e.get("early_exit") is True for e in evs)


def test_auto_strip_tb_clock_gen_removes_non_synth_clock():
    from rtlgen.loop import auto_strip_tb_clock_gen

    rtl = "module dut(input logic clk, output logic q);\n  always #5 clk = ~clk;\n  assign q = 1'b0;\nendmodule\n"
    cleaned, removed = auto_strip_tb_clock_gen(rtl)
    assert removed == ["always #5 clk = ~clk;"]
    assert "always #5" not in cleaned
    assert "assign q = 1'b0;" in cleaned


def test_check_rtl_substance_flags_todo_nba_in_comb_and_tied_stubs():
    from rtlgen.gates import check_rtl_substance

    mac_bad = """module chipsutra_mac(input wire clk, input wire rst_n, output reg [31:0] d);
      always_comb begin
        // TODO Implement the MAC logic here
        d <= 32'b0;
      end
    endmodule"""
    notes = check_rtl_substance(mac_bad)
    assert "todo_placeholder" in notes
    assert "nba_in_always_comb" in notes

    stub = """module dut(output logic a, output logic b, output logic c);
      assign a = 1'b0;
      assign b = 1'b0;
      assign c = 1'b0;
    endmodule"""
    ports = [{"name": "a", "direction": "output"}, {"name": "b", "direction": "output"}, {"name": "c", "direction": "output"}]
    assert "stub_tied_outputs" in check_rtl_substance(stub, ports)

    good = """module ok(input logic clk, input logic rst_n, input logic en, output logic [3:0] q);
      always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) q <= 4'd0;
        else if (en) q <= q + 4'd1;
      end
    endmodule"""
    assert check_rtl_substance(good, [{"name": "q", "direction": "output"}]) == []
