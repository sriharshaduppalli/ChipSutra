"""Week 4 — staged unknown-DUT benches: drop a scenario and the gate fails."""
from pathlib import Path

from rtl_ports import extract_modules
from tb_skeleton import module_has_known_golden, render_class_sv_tb
from tb_staged import (
    assert_driver_covers_scenarios,
    checker_is_independent,
    plan_scenarios,
    scenarios_missing,
)

NEG = Path(__file__).resolve().parents[1] / "scripts" / "eval_suite" / "negatives"
DUTS = Path(__file__).resolve().parents[1] / "scripts" / "eval_suite" / "duts"

UNKNOWN = (NEG / "unknown_box.sv").read_text(encoding="utf-8")
COUNTER = (DUTS / "counter_en.sv").read_text(encoding="utf-8")

WEIRD = """
module weird_block (
  input wire clk,
  input wire rst_n,
  input wire [3:0] foo,
  output wire [3:0] bar
);
endmodule
"""

WEIRD_EN = """
module weird_en (
  input wire clk,
  input wire rst_n,
  input wire enable,
  input wire [3:0] foo,
  output wire [3:0] bar,
  output wire [3:0] baz
);
endmodule
"""

COMBO = """
module combo_box (
  input wire [3:0] a,
  input wire [3:0] b,
  output wire [3:0] y
);
endmodule
"""


def test_unknown_box_plan_and_tags():
    mod = extract_modules(UNKNOWN)[0]
    planned = {s["id"] for s in plan_scenarios(mod)}
    assert planned == {"reset_hold", "idle_after_reset", "random_stim", "mid_reset", "output_not_x"}
    sv = render_class_sv_tb(mod, cycles=8, seed=1)
    gate = assert_driver_covers_scenarios(sv, mod)
    assert gate["ok"], gate
    assert "mid_reset" in sv
    assert checker_is_independent(sv)


def test_drop_scenario_fails_gate():
    mod = extract_modules(UNKNOWN)[0]
    sv = render_class_sv_tb(mod, cycles=8, seed=1)
    dropped = sv.replace("// scenario: mid_reset\n", "")
    missing = scenarios_missing(dropped, module=mod)
    assert "mid_reset" in missing
    assert not assert_driver_covers_scenarios(dropped, mod)["ok"]


def test_copied_dut_pin_is_not_independent():
    assert not checker_is_independent("  expected = y;\n")
    assert not checker_is_independent("    expected <= vif.count;")
    assert checker_is_independent("  expected = expected + 1'b1;")


def test_enable_held_low_is_planned_and_tagged():
    mod = extract_modules(WEIRD_EN)[0]
    assert any(s["id"] == "enable_held_low" for s in plan_scenarios(mod))
    sv = render_class_sv_tb(mod, cycles=8, seed=1)
    assert "// scenario: enable_held_low" in sv
    assert assert_driver_covers_scenarios(sv, mod)["ok"]


def test_combo_unproven_has_walk_and_zero():
    mod = extract_modules(COMBO)[0]
    planned = {s["id"] for s in plan_scenarios(mod)}
    assert {"all_zero", "random_stim", "walk_ones", "output_not_x"} <= planned
    sv = render_class_sv_tb(mod, cycles=8, seed=1)
    assert assert_driver_covers_scenarios(sv, mod)["ok"]


def test_counter_golden_is_not_stamped():
    mod = extract_modules(COUNTER)[0]
    assert module_has_known_golden(mod)
    sv = render_class_sv_tb(mod, cycles=8, seed=1)
    assert "ChipSutra staged unproven bench" not in sv
    assert assert_driver_covers_scenarios(sv, mod)["missing"]  # tags are only on unproven


def test_weird_block_still_unproven_xcheck():
    mod = extract_modules(WEIRD)[0]
    sv = render_class_sv_tb(mod, cycles=8, seed=1)
    assert "$isunknown" in sv
    assert "function bit check(); return 1;" not in sv
    assert assert_driver_covers_scenarios(sv, mod)["ok"]
