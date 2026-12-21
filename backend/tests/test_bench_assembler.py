"""Oracle layer and bench assembler (M3a).

The Verilator tests are the M3 gate: the assembled benches pass on the eval
designs, and they kill every mutant the legacy goldens kill. Legacy kills are
pinned because the legacy goldens are byte-identical (render snapshots), so
their results cannot drift.
"""
import re
from pathlib import Path

import pytest

from dv.bench import assemble, assemble_bench, render_bench
from dv.interfaces import bind_interfaces
from dv.oracle import Model, NamedTest, render_model, render_scoreboard, select_oracle
from dv_mutation import mutation_test
from dv_verify import verify_sv_sources, verify_testbench, verilator_bin
from rtl_ports import extract_modules
from spec_trace import bench_tests, parse_test_results, trace_items
from tb_skeleton import render_class_sv_tb
from tb_uvm_lint import lint_uvm_tb

DUTS = Path(__file__).resolve().parents[1] / "scripts" / "eval_suite" / "duts"
FAMILIES = {"counter_en": "counter", "sync_fifo8": "fifo", "uart_tx": "uart_tx"}

# Mutants each legacy golden kills (dv_mutation, every applicable operator).
LEGACY_KILLS = {
    "counter_en": {"off_by_one", "minus_for_plus", "drop_reset", "invert_nba", "bump_decimal"},
    "sync_fifo8": {"off_by_one", "minus_for_plus", "eq_to_neq", "and_to_or", "drop_reset", "invert_nba"},
    "uart_tx": {"off_by_one", "minus_for_plus", "eq_to_neq", "drop_reset", "invert_nba"},
}
UART_PERIOD = 4  # the eval uart_tx divider; a user supplies it through the spec, contract or knob


def needs_verilator(f):
    return pytest.mark.verilator(pytest.mark.skipif(not verilator_bin(), reason="verilator not on PATH")(f))


def _dut(stem: str, rtl: str = ""):
    rtl = rtl or (DUTS / f"{stem}.sv").read_text(encoding="utf-8")
    return rtl, extract_modules(rtl)[0]


def _plan(stem: str, rtl: str = "", clks_per_bit=None):
    _, mod = _dut(stem, rtl)
    return assemble(mod, imap=bind_interfaces(mod, clks_per_bit=clks_per_bit))


def _log(res: dict) -> str:
    return res.get("sim_log") or res.get("log") or ""


# --- oracle selection ----------------------------------------------------------


@pytest.mark.parametrize("stem,family", sorted(FAMILIES.items()))
def test_golden_model_selected_for_family(stem, family):
    _, mod = _dut(stem)
    m = select_oracle(mod)
    assert m.family == family and m.checker_source == "golden_class" and m.independent


@pytest.mark.parametrize("stem", ["alu4", "apb_regs", "axi_lite_slave", "axis_sink", "spi_slave", "edge_detect"])
def test_no_golden_model_outside_the_m3_families(stem):
    _, mod = _dut(stem)
    assert select_oracle(mod) is None
    assert assemble_bench(mod) is None


def test_counter_with_an_input_the_model_ignores_is_declined():
    _, mod = _dut("counter_en", "module c(input clk, input rst_n, input enable, input load, output reg [3:0] count); endmodule")
    assert select_oracle(mod) is None


def test_counter_without_reset_is_declined():
    _, mod = _dut("counter_en", "module c(input clk, input enable, output reg [3:0] count); endmodule")
    assert select_oracle(mod) is None


def test_fifo_with_an_extra_input_is_declined():
    _, mod = _dut(
        "sync_fifo8",
        "module f(input clk, input rst_n, input wr_en, input [7:0] wr_data, input rd_en, input clear,"
        " output [7:0] rd_data, output full, output empty); endmodule",
    )
    assert select_oracle(mod) is None


def test_fifo_model_reads_depth_and_ignores_rd_data_when_empty():
    m = select_oracle(_dut("sync_fifo8")[1])
    assert "int unsigned depth = 8;" in m.members
    when = {c.field: c.when for c in m.compare}
    assert when == {"empty": "", "full": "", "count": "", "rd_data": "e.empty == 1'b0"}


def test_uart_without_reset_drops_the_reset_test():
    rtl = (
        "module u #(parameter CLKS_PER_BIT = 4)\n"
        "  (input clk, input [7:0] din, input start, output reg tx, output reg busy);\nendmodule"
    )
    plan = _plan("uart_tx", rtl)
    names = [t.name for t in plan.tests]
    assert "reset_mid_frame" not in names and "calibrate_bit_period" not in names
    assert names[0] == "idle_line"


def test_uart_with_unknown_period_calibrates_first():
    plan = _plan("uart_tx")
    assert plan.tests[0].name == "calibrate_bit_period"
    assert any("calibration frame" in n for n in plan.model.notes)


def test_model_validation():
    base = dict(
        family="x", summary="s", in_binding="pins", out_binding="pins", compare=(), members=(),
        reset_body=(), on_input_body=(),
    )
    with pytest.raises(ValueError):
        Model(checker_source="vibes", **base)
    t = NamedTest("a", "t", (), ())
    with pytest.raises(ValueError):
        Model(checker_source="golden_class", tests=(t, t), **base)
    assert not Model(checker_source="model_from_rtl", **base).independent


# --- rendering -----------------------------------------------------------------


@pytest.mark.parametrize("stem", sorted(FAMILIES))
def test_rendering_is_deterministic_and_shares_model_text(stem):
    plan = _plan(stem)
    sv, uvm = render_bench(plan, "sv"), render_bench(plan, "uvm")
    assert sv == render_bench(_plan(stem), "sv")
    model = render_model(plan.model, plan.dut)
    board = render_scoreboard(plan.model, plan.dut)
    assert model in sv and model in uvm
    assert board in sv and board in uvm
    for t in plan.tests:
        body = "\n".join("    " + ln for ln in t.body)
        assert body in sv and body in uvm


@pytest.mark.parametrize("stem", sorted(FAMILIES))
@pytest.mark.parametrize("methodology", ["sv", "uvm"])
def test_top_module_is_the_first_module(stem, methodology):
    tb = render_bench(_plan(stem), methodology)
    assert re.search(r"\bmodule\s+([A-Za-z_]\w*)", tb).group(1) == f"{stem}_tb"


@pytest.mark.parametrize("stem", sorted(FAMILIES))
def test_bench_is_honest_about_what_it_is(stem):
    plan = _plan(stem)
    sv = render_bench(plan, "sv")
    assert "golden_class, independent" in sv and "Simulation evidence, not a proof." in sv
    assert "simulation, not a proof" in sv
    assert "mismatch" not in sv.lower()
    assert "FAIL: no transaction was checked against the model" in sv
    assert [e["id"] for e in bench_tests(sv)] == [t.name for t in plan.tests]


@pytest.mark.parametrize("stem", sorted(FAMILIES))
def test_uvm_bench_passes_uvm_lint(stem):
    plan = _plan(stem)
    uvm = render_bench(plan, "uvm")
    ok, issues = lint_uvm_tb(uvm, port_specs=plan.module["ports"])
    assert ok and issues == [], issues
    assert "mailbox" not in uvm and '$display("PASS' not in uvm
    assert "extends uvm_scoreboard" in uvm and "uvm_analysis_imp" in uvm


def test_methodology_is_checked():
    with pytest.raises(ValueError):
        render_bench(_plan("counter_en"), "ovm")


@pytest.mark.parametrize(
    "stem,items",
    [
        (
            "counter_en",
            [
                ("V1", "count increments by one on every cycle with enable high and wraps to 0"),
                ("V2", "count holds while enable is low"),
                ("V3", "count is 0 after reset"),
            ],
        ),
        (
            "sync_fifo8",
            [
                ("V1", "writes when full are ignored"),
                ("V2", "reads return data in FIFO order and reads when empty are ignored"),
                ("V3", "a simultaneous read and write in the same cycle"),
            ],
        ),
    ],
)
def test_spec_trace_maps_items_beyond_uart(stem, items):
    plan = _plan(stem)
    sv = render_bench(plan, "sv")
    log = "\n".join(f"TEST {t.name} PASS" for t in plan.tests)
    trace = trace_items(
        [{"id": i, "text": text} for i, text in items],
        bench_tests(sv, plan.trace_tags()),
        parse_test_results(log),
    )
    assert trace["status"] == "all_tested", trace["items"]


# --- Verilator: the assembled benches run and match the legacy kill scores ------


@needs_verilator
@pytest.mark.parametrize("stem", sorted(FAMILIES))
def test_assembled_bench_passes_on_eval_dut(stem):
    rtl, mod = _dut(stem)
    plan = _plan(stem)
    res = verify_sv_sources([(f"{stem}.sv", rtl), ("tb.sv", render_bench(plan))], top_module=f"{stem}_tb", mode="run")
    log = _log(res)
    assert res["ok"], log[-3000:]
    results = parse_test_results(log)
    assert results == {t.name: "pass" for t in plan.tests}
    assert f"COVERAGE {len(plan.model.covers)}/{len(plan.model.covers)}" in log
    assert "PROTOCOL VIOLATION" not in log


@needs_verilator
def test_uart_bench_with_known_period_runs_the_framing_rules():
    rtl, _ = _dut("uart_tx")
    plan = _plan("uart_tx", clks_per_bit=UART_PERIOD)
    tb = render_bench(plan)
    assert "uart_tx_tx_line_protocol_checker" in tb and '"U2"' in tb
    res = verify_sv_sources([("uart_tx.sv", rtl), ("tb.sv", tb)], top_module="uart_tx_tb", mode="run")
    log = _log(res)
    assert res["ok"], log[-3000:]
    assert "bit period measured" not in log


def _kills(stem: str, tb: str) -> set:
    rtl, _ = _dut(stem)
    r = mutation_test(rtl, tb, rtl_name=f"{stem}.sv", tb_name=f"{stem}_tb.sv", max_mutants=20)
    assert r.get("baseline_pass"), r.get("baseline")
    return {m["mutant"] for m in r["mutants"] if m["status"] == "killed"}


@needs_verilator
@pytest.mark.parametrize("stem", sorted(FAMILIES))
def test_assembled_bench_kills_every_mutant_the_legacy_golden_kills(stem):
    plan = _plan(stem, clks_per_bit=UART_PERIOD if stem == "uart_tx" else None)
    kills = _kills(stem, render_bench(plan))
    assert LEGACY_KILLS[stem] <= kills, LEGACY_KILLS[stem] - kills


@needs_verilator
def test_legacy_uart_golden_rejects_a_correct_one_clock_per_bit_transmitter():
    """Why the unknown-period comparison leaves out eq_to_neq: that mutant is a
    well-formed transmitter at one clock per bit. The legacy golden kills it
    only through a check that also fails a correct design at that period."""
    rtl, _ = _dut("uart_tx")
    good = rtl.replace("localparam int DIV = 4;", "localparam int DIV = 1;")
    assert good != rtl
    _, mod = _dut("uart_tx", good)
    legacy = verify_testbench([("uart_tx.sv", good)], render_class_sv_tb(mod, cycles=32, seed=1), tb_name="uart_tx_tb.sv", mode="run")
    assert legacy["ok"] is False and "start bit longer than one bit period" in _log(legacy)
    ours = verify_testbench([("uart_tx.sv", good)], assemble_bench(mod), tb_name="uart_tx_tb.sv", mode="run")
    assert ours["ok"], _log(ours)[-2000:]
