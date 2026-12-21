"""Datasheet spec extraction, UART TX 8N1 golden, spec traceability, golden-fail hold."""
import asyncio
import time

import pytest

from closed_loop import run_closed_loop
from dv_verify import verilator_bin, verify_testbench
from formal_props import build_auto_formal
from rtl_ports import extract_modules
from spec_ir import extract_spec_ir, spec_ir_prompt_block
from spec_trace import (
    bench_tests,
    bit_period_check,
    parse_test_results,
    property_entries,
    reset_style_check,
    summarize,
    trace_items,
)
from tb_dut_goldens import UART_PERIOD_PARAMS, UART_TX_TEST_TAGS, detect_uart_model, uart_bit_period
from tb_skeleton import classify_ports, module_has_known_golden, render_class_sv_tb

SPEC = """Spec Sheet: 8N1 UART Transmitter (TX)

- Functionality: Serialize an 8-bit byte onto one TX line using 8N1 framing (start 0, 8 data bits LSB-first, stop 1); assert tx_busy during transmission and ignore tx_start until the frame finishes.
- I/O Ports:
  - clk (1-bit, active-high system clock, e.g., 50 MHz)
  - rst_n (1-bit, synchronous active-low reset; resets tx_out high/idle)
  - tx_data[7:0] (8-bit parallel data input, sampled when tx_start = 1 and tx_busy = 0)
  - tx_start (1-bit transmit trigger pulse)
  - tx_out (1-bit serial output, idles high 1'b1)
  - tx_busy (1-bit status flag, 1 during active frame transmission)
- Timing: System clock 50 MHz; 115,200 bps baud rate (434 clock cycles per bit); all outputs registered.
- Power & Process: 1.0 V / 65 nm; clock-gate the shift register to keep dynamic power < 0.3 mW.
- Area & Verification: ~250-400 gate equivalents; verify idle line state, back-to-back byte transfers, 0x00 and 0xFF bit patterns, mid-frame tx_start rejection, and reset mid-transmission.
"""


def _uart_rtl(*, clks: int = 8, msb_first: bool = False, async_reset: bool = False) -> str:
    sens = "posedge clk or negedge rst_n" if async_reset else "posedge clk"
    bit_out = "shreg[7]" if msb_first else "shreg[0]"
    shift = "{shreg[6:0], 1'b0}" if msb_first else "{1'b0, shreg[7:1]}"
    return f"""module uart_tx #(parameter int CLKS_PER_BIT = {clks}) (
  input  logic       clk,
  input  logic       rst_n,
  input  logic [7:0] tx_data,
  input  logic       tx_start,
  output logic       tx_out,
  output logic       tx_busy
);
  localparam int CW = $clog2(CLKS_PER_BIT);
  logic [CW-1:0] baud_cnt;
  logic [3:0]    bit_idx;
  logic [7:0]    shreg;
  logic          baud_tick;
  assign baud_tick = tx_busy && (baud_cnt == CW'(CLKS_PER_BIT - 1));
  always_ff @({sens}) begin
    if (!rst_n) begin
      tx_out <= 1'b1; tx_busy <= 1'b0; baud_cnt <= '0; bit_idx <= '0; shreg <= '0;
    end else if (!tx_busy) begin
      baud_cnt <= '0;
      if (tx_start) begin
        tx_busy <= 1'b1; tx_out <= 1'b0; bit_idx <= '0; shreg <= tx_data;
      end
    end else begin
      baud_cnt <= baud_tick ? '0 : baud_cnt + 1'b1;
      if (baud_tick) begin
        if (bit_idx == 4'd9) tx_busy <= 1'b0;
        else begin
          bit_idx <= bit_idx + 1'b1;
          tx_out <= (bit_idx == 4'd8) ? 1'b1 : {bit_out};
          if (bit_idx < 4'd8) shreg <= {shift};
        end
      end
    end
  end
endmodule
"""


# ---- Spec IR: datasheet layout -------------------------------------------

def test_datasheet_ports_directions_and_widths():
    ir = extract_spec_ir(SPEC)
    ports = {p["name"]: (p["direction"], p["width"]) for p in ir["ports"]}
    assert ports["tx_data"] == ("input", "[7:0]")
    assert ports["tx_start"][0] == "input"
    assert ports["tx_out"][0] == "output"
    assert ports["tx_busy"][0] == "output"
    assert ports["clk"][0] == "input" and ports["rst_n"][0] == "input"


def test_datasheet_description_words_are_not_ports():
    ir = extract_spec_ir("- a[7:0] (8-bit input operand)\n- b[7:0] (8-bit input operand)\n- sum[8:0] (9-bit output)\n")
    assert [(p["name"], p["direction"], p["width"]) for p in ir["ports"]] == [
        ("a", "input", "[7:0]"), ("b", "input", "[7:0]"), ("sum", "output", "[8:0]"),
    ]
    # Prose outside parentheses still declares a port; an article without a width does not.
    assert [p["name"] for p in extract_spec_ir("input enable, output count[7:0]")["ports"]] == ["enable", "count"]
    assert extract_spec_ir("- a (input)")["ports"] == []
    t0 = time.perf_counter()
    extract_spec_ir("(" + " input x" * 20000)
    assert time.perf_counter() - t0 < 2.0


def test_datasheet_bullet_scanner_edge_cases():
    from spec_ir import _datasheet_ports

    text = "\n".join([
        "- `tx_data`[7:0]` (data input)",
        "  3) irq (interrupt output)",
        "* tx_out   (serial output)",
        "-tx_bad (no blank after the bullet)",
        "- busy[] (empty width is not a width)",
        "- wide[" + "9" * 50 + "] (width too long)",
        "- long (" + "x" * 300 + ")",
        "12. en (enable (active high) input)",
        "- noparen 1-bit input",
    ])
    assert list(_datasheet_ports(text)) == [
        ("tx_data", "[7:0]", "data input"),
        ("irq", "", "interrupt output"),
        ("tx_out", "", "serial output"),
        ("en", "", "enable (active high"),
    ]
    attack = ("- " + "A" * 20000 + "\n") * 20 + "- " + "A" * 200000
    t0 = time.perf_counter()
    assert list(_datasheet_ports(attack)) == []
    assert time.perf_counter() - t0 < 0.5


def test_datasheet_requirements_items_timing_reset():
    ir = extract_spec_ir(SPEC)
    kinds = [r["kind"] for r in ir["requirements"]]
    assert kinds == ["functional", "timing", "power", "area"]
    assert [v["text"] for v in ir["verification_items"]] == [
        "idle line state",
        "back-to-back byte transfers",
        "0x00 and 0xFF bit patterns",
        "mid-frame tx_start rejection",
        "reset mid-transmission",
    ]
    assert ir["timing"]["clks_per_bit"] == 434
    assert ir["timing"]["clks_per_bit_source"] == "stated"
    assert ir["timing"]["clk_hz"] == 50_000_000 and ir["timing"]["baud"] == 115_200
    assert ir["reset_style"] == {"kind": "sync", "active": "low"}
    block = spec_ir_prompt_block(ir)
    assert "434 clocks per bit" in block and "synchronous" in block and "VER-5" in block


def test_timing_derived_and_inconsistent():
    t = extract_spec_ir("Clock 100 MHz, 9600 baud UART.")["timing"]
    assert t["clks_per_bit"] == 10417 and t["clks_per_bit_source"] == "derived"
    t2 = extract_spec_ir("Clock 50 MHz, 115200 baud, 500 clock cycles per bit.")["timing"]
    assert t2["clks_per_bit"] == 500 and "disagrees" in t2["note"]


def test_vague_bullet_is_not_a_port_and_mixed_reset():
    ir = extract_spec_ir("- widget (something vague)\nReset is asynchronously asserted and synchronously released.")
    assert "widget" not in {p["name"] for p in ir["ports"]}
    assert ir["reset_style"]["kind"] == "mixed"


# ---- traceability --------------------------------------------------------

def test_parse_and_trace_statuses():
    log = "TEST idle_line PASS\nTEST back_to_back FAIL (2 error(s))\n"
    res = parse_test_results(log)
    assert res == {"idle_line": "pass", "back_to_back": "fail"}
    tb = 'begin_test("idle_line"); begin_test("back_to_back"); begin_test("reset_mid_frame");'
    entries = bench_tests(tb, UART_TX_TEST_TAGS) + property_entries(
        [{"name": "p_uart_idle_mark", "kind": "assert"}, {"name": "a_env", "kind": "assume"}]
    )
    items = [
        {"id": "VER-1", "text": "idle line state"},
        {"id": "VER-2", "text": "back-to-back byte transfers"},
        {"id": "VER-3", "text": "reset mid-transmission"},
        {"id": "VER-4", "text": "parity error injection"},
    ]
    tr = trace_items(items, entries, res)
    st = {r["id"]: r["status"] for r in tr["items"]}
    assert st == {"VER-1": "tested_pass", "VER-2": "tested_fail", "VER-3": "tested_not_run", "VER-4": "untraced"}
    assert "p_uart_idle_mark" in tr["items"][0]["properties"]
    assert tr["status"] == "fail"
    assert "a_env" not in {e["id"] for e in entries}
    only_sva = trace_items([{"id": "V", "text": "idle"}], property_entries([{"name": "p_uart_idle_mark"}]), {})
    assert only_sva["items"][0]["status"] == "assertion_only" and only_sva["status"] == "gaps"
    assert trace_items([], entries, res)["status"] == "not_applicable"
    assert "1/4 spec verification items" in summarize(tr, [])


def test_reset_style_and_bit_period_checks():
    sync, asyn = _uart_rtl(), _uart_rtl(async_reset=True)
    assert reset_style_check({"kind": "sync"}, sync, "rst_n")["status"] == "match"
    mm = reset_style_check({"kind": "sync"}, asyn, "rst_n")
    assert mm["status"] == "mismatch" and "asynchronous" in mm["detail"]
    assert reset_style_check({"kind": "async"}, sync, "rst_n")["status"] == "mismatch"
    assert reset_style_check({"kind": "mixed"}, sync, "rst_n") is None
    assert reset_style_check({"kind": "sync"}, "assign y = a;", "rst_n") is None
    params = extract_modules(sync)[0]["parameters"]
    assert bit_period_check({"clks_per_bit": 8}, params, UART_PERIOD_PARAMS)["status"] == "match"
    assert bit_period_check({"clks_per_bit": 434}, params, UART_PERIOD_PARAMS)["status"] == "mismatch"
    assert bit_period_check({}, params, UART_PERIOD_PARAMS) is None


# ---- UART TX golden ------------------------------------------------------

def test_uart_roles_by_alias_and_width_guard():
    mod = extract_modules(_uart_rtl())[0]
    model = detect_uart_model(classify_ports(mod["ports"]))
    assert model and model["tx"]["name"] == "tx_out" and model["busy"]["name"] == "tx_busy"
    assert module_has_known_golden(mod)
    narrow = extract_modules(
        "module u(input clk, input rst_n, input [6:0] tx_data, input tx_start, output tx_out); endmodule"
    )[0]
    assert detect_uart_model(classify_ports(narrow["ports"])) is None


def test_uart_bit_period_resolution_order():
    mod = extract_modules(_uart_rtl(clks=8))[0]
    assert uart_bit_period(mod) == (8, "RTL parameter CLKS_PER_BIT")
    mod["spec_timing"] = {"clks_per_bit": 16}
    assert uart_bit_period(mod) == (16, "specification")
    mod["_dv_knobs"] = {"uart_clks_per_bit": 4}
    assert uart_bit_period(mod) == (4, "user knob")
    bare = extract_modules("module u(input clk, input rst_n, input [7:0] din, input start, output tx); endmodule")[0]
    assert uart_bit_period(bare)[0] == 0


def test_uart_bench_declares_spec_tests():
    mod = extract_modules(_uart_rtl())[0]
    sv = render_class_sv_tb(mod, cycles=32, seed=1)
    for name in UART_TX_TEST_TAGS:
        assert f'begin_test("{name}")' in sv, name
    assert "Bit period: 8 clocks (RTL parameter CLKS_PER_BIT)" in sv
    no_busy = extract_modules("module u(input clk, input rst_n, input [7:0] din, input start, output tx); endmodule")[0]
    sv2 = render_class_sv_tb(no_busy, cycles=32, seed=1)
    assert 'begin_test("calibrate_bit_period")' in sv2
    assert "start_while_busy_ignored" not in sv2


def test_uart_formal_contracts_bind_tx_out():
    pack = build_auto_formal(rtl_text=_uart_rtl(), dut="uart_tx")
    names = {p["name"] for p in pack.get("properties") or []}
    assert {"p_uart_rst_idle", "p_uart_idle_mark"} <= names


# ---- closed loop: a golden FAIL is not "repaired" ------------------------

def test_golden_fail_is_held_not_repaired(monkeypatch, tmp_path):
    monkeypatch.setenv("CHIPSUTRA_SIM_GATE", "true")
    monkeypatch.setenv("CHIPSUTRA_MUTATION", "0")
    monkeypatch.setenv("CHIPSUTRA_FAILFIX_JSONL", str(tmp_path / "failfix.jsonl"))
    calls = {"repair": 0}

    def verify(sources, tb, **kwargs):
        if "PATCHED" in tb:
            return {"ok": True, "skipped": False, "sim_pass": True}
        return {"ok": False, "skipped": False, "reason": "sim_failed", "sim_pass": False, "sim_log": "FAIL: decoded 0x00"}

    def mech(tb):
        calls["repair"] += 1
        return tb + "\n// PATCHED\n"

    golden = "module tb; initial $display(\"x\"); endmodule"
    loop = asyncio.run(run_closed_loop(
        tb_sv="// stamped header\n" + golden, rtl_sources=[("dut.sv", "module dut; endmodule")], tb_name="tb.sv",
        dut_name="dut", skeleton_sv=golden, mechanical_repair=mech, verify_fn=verify, claim_label="golden",
        project_id="p", generation_id="g",
    ))
    assert calls["repair"] == 0
    assert loop.learning["sim_pass"] is False and loop.learning["golden_fail_held"] is True
    assert not loop.learning.get("skeleton_fallback")
    gates = {g["id"]: g["status"] for g in loop.learning["signoff_record"]["gates"]}
    assert gates["g_compile"] == "pass" and gates["g_sim"] == "fail"


def test_unproven_fail_still_repairs(monkeypatch, tmp_path):
    monkeypatch.setenv("CHIPSUTRA_SIM_GATE", "true")
    monkeypatch.setenv("CHIPSUTRA_MUTATION", "0")
    monkeypatch.setenv("CHIPSUTRA_FAILFIX_JSONL", str(tmp_path / "failfix.jsonl"))

    def verify(sources, tb, **kwargs):
        if "PATCHED" in tb:
            return {"ok": True, "skipped": False, "sim_pass": True}
        return {"ok": False, "skipped": False, "reason": "sim_failed", "sim_log": "FAIL"}

    loop = asyncio.run(run_closed_loop(
        tb_sv="module tb; endmodule", rtl_sources=[("dut.sv", "module dut; endmodule")], tb_name="tb.sv",
        mechanical_repair=lambda tb: tb + "\n// PATCHED\n", verify_fn=verify, claim_label="unproven",
    ))
    assert loop.learning["sim_pass"] is True


# ---- Verilator end-to-end ------------------------------------------------

needs_verilator = pytest.mark.skipif(not verilator_bin(), reason="verilator not on PATH")


def _sim(rtl: str, mod_patch=None):
    mod = extract_modules(rtl)[0]
    if mod_patch:
        mod.update(mod_patch)
    tb = render_class_sv_tb(mod, cycles=32, seed=1)
    return verify_testbench([("uart_tx.sv", rtl)], tb, tb_name="uart_tx_tb.sv", mode="run", timeout_s=120)


@needs_verilator
def test_e2e_golden_passes_correct_and_catches_msb_first():
    ok = _sim(_uart_rtl())
    assert ok["ok"], ok.get("sim_log", "")[-1500:]
    res = parse_test_results(ok["sim_log"])
    assert res and all(v == "pass" for v in res.values())
    assert set(res) == set(UART_TX_TEST_TAGS) - {"calibrate_bit_period"}
    bad = _sim(_uart_rtl(msb_first=True))
    assert not bad["ok"] and "decoded 0x" in bad["sim_log"]


@needs_verilator
def test_e2e_golden_catches_wrong_baud_against_spec():
    r = _sim(_uart_rtl(clks=8), {"spec_timing": {"clks_per_bit": 10}})
    assert not r["ok"]
    assert "bit period" in r["sim_log"]


@needs_verilator
def test_e2e_calibrated_period_without_parameter():
    rtl = _uart_rtl(clks=6).replace("#(parameter int CLKS_PER_BIT = 6) ", "").replace(
        "localparam int CW", "localparam int CLKS_PER_BIT = 6;\n  localparam int CW"
    )
    r = _sim(rtl)
    assert r["ok"], r.get("sim_log", "")[-1500:]
    assert "bit period measured from start bit: 6 clocks" in r["sim_log"]


@needs_verilator
def test_e2e_pipeline_spec_trace(monkeypatch):
    from signoff_autopilot import run_auto_verify_pipeline

    monkeypatch.setenv("CHIPSUTRA_MUTATION", "0")
    spec = SPEC.replace("(434 clock cycles per bit)", "(8 clock cycles per bit)")

    async def run(rtl):
        final = None
        async for ev in run_auto_verify_pipeline(
            project_id="p", generation_id="g", rtl_sources=[("uart_tx.sv", rtl)], spec_text=spec,
            seeds=[1], cycles=32, use_llm=False, strategy_profile="standard",
        ):
            if ev.get("type") == "pipeline_result":
                final = ev
        return final

    good = asyncio.run(run(_uart_rtl()))
    st = good["strategy_results"]["spec_trace"]
    assert st["status"] == "all_tested", st
    assert all(r["status"] == "tested_pass" for r in st["trace"]["items"])
    assert {c["check"]: c["status"] for c in st["checks"]} == {
        "ports": "match", "reset_style": "match", "bit_period": "match",
    }
    contract = good["strategy_results"]["contract"]
    assert contract["origin"] == "merged" and contract["design"]["name"] == "uart_tx"
    assert contract["findings"] == st["checks"]
    assert good["learning"]["claim"]["label"] == "golden"

    bad = asyncio.run(run(_uart_rtl(msb_first=True, async_reset=True)))
    sb = bad["strategy_results"]["spec_trace"]
    assert sb["status"] == "fail"
    assert any(r["status"] == "tested_fail" for r in sb["trace"]["items"])
    assert {c["check"]: c["status"] for c in sb["checks"]}["reset_style"] == "mismatch"
    finding = next(f for f in bad["findings"] if f["id"] == "spec_trace")
    assert finding["blocking"] is True and finding["proof"] is False
    assert bad["learning"].get("golden_fail_held") is True
