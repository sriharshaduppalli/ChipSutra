"""Production routing to the assembled bench (M3b): Generate and Auto-Verify
use it for designs a golden model covers, and keep the legacy path otherwise."""
import asyncio
from pathlib import Path

import pytest

from dv.bench import ENGINE, ROUTE_ENV, route_bench
from dv_verify import verilator_bin
from kg_rating import auto_score_testbench
from rtl_ports import extract_modules
from tb_class_lint import lint_class_sv_tb, score_class_sv_competitive, task_returns_value
from tb_lint import _declared_idents
from tb_semantic import lint_semantic_golden
from tb_uvm_lint import lint_uvm_tb

DUTS = Path(__file__).resolve().parents[1] / "scripts" / "eval_suite" / "duts"
FAMILIES = {"counter_en": "counter", "sync_fifo8": "fifo", "uart_tx": "uart_tx"}

COUNTER_SPEC = """Spec Sheet: 4-bit enabled counter

- Functionality: count increments by one on each clock while enable is high and wraps to 0 after 15; it holds its value while enable is low.
- I/O Ports:
  - clk (1-bit clock)
  - rst_n (1-bit active-low asynchronous reset; count is 0 after reset)
  - enable (1-bit count enable)
  - count[3:0] (4-bit count output)
- Verification: verify the reset value, counting while enable is high with wrap to 0, and holding while enable is low.
"""


def needs_verilator(f):
    return pytest.mark.verilator(pytest.mark.skipif(not verilator_bin(), reason="verilator not on PATH")(f))


def _rtl(stem: str) -> str:
    return (DUTS / f"{stem}.sv").read_text(encoding="utf-8")


def _mod(stem: str) -> dict:
    return extract_modules(_rtl(stem))[0]


# --- routing decisions ------------------------------------------------------------


@pytest.mark.parametrize("stem,family", sorted(FAMILIES.items()))
@pytest.mark.parametrize("methodology", ["sv", "uvm"])
def test_golden_families_route_to_the_assembler(stem, family, methodology):
    r = route_bench(_mod(stem), methodology)
    assert r is not None and r.methodology == methodology
    s = r.summary()
    assert s["engine"] == ENGINE and s["family"] == family and s["independent"] is True
    assert s["tests"] and s["coverage_points"]
    assert ("uvm_test" in r.tb) == (methodology == "uvm")
    assert "golden model (golden_class, independent)" in r.message()


@pytest.mark.parametrize("stem", ["alu4", "apb_regs", "axi_lite_slave", "axis_sink", "edge_detect"])
def test_other_designs_keep_the_legacy_path(stem):
    assert route_bench(_mod(stem), "sv") is None


def test_route_off_switch(monkeypatch):
    monkeypatch.setenv(ROUTE_ENV, "0")
    assert route_bench(_mod("counter_en"), "sv") is None
    monkeypatch.setenv(ROUTE_ENV, "true")
    assert route_bench(_mod("counter_en"), "sv") is not None


def test_unsupported_methodology_keeps_the_legacy_path():
    assert route_bench(_mod("counter_en"), "ovm") is None


def test_assembly_failure_keeps_the_legacy_path(monkeypatch):
    import dv.bench.route as route

    def boom(*_a, **_k):
        raise RuntimeError("assembler bug")

    monkeypatch.setattr(route, "assemble", boom)
    assert route_bench(_mod("counter_en"), "sv") is None


def test_uart_period_comes_from_the_spec_timing():
    mod = _mod("uart_tx")
    assert "calibrate_bit_period" in route_bench(mod, "sv").summary()["tests"]
    mod["spec_timing"] = {"clks_per_bit": 4}
    assert "calibrate_bit_period" not in route_bench(mod, "sv").summary()["tests"]


# --- quality gates the routed benches meet ---------------------------------------------


@pytest.mark.parametrize("stem", sorted(FAMILIES))
def test_routed_pure_sv_bench_meets_the_class_lint_bar(stem):
    mod = _mod(stem)
    ports = mod["ports"]
    kw = dict(
        required_ports=[p["name"] for p in ports],
        dut_outputs=[p["name"] for p in ports if p["direction"] == "output"],
        port_specs=ports,
    )
    tb = route_bench(mod, "sv").tb
    ok, issues = lint_class_sv_tb(tb, dut_name=stem, **kw)
    assert ok, issues
    assert set(issues) <= {"missing_functional_coverage"}, issues
    sc = score_class_sv_competitive(tb, **kw)
    assert sc["score"] == 100 and sc["premium_bar"], sc
    assert f"class {stem}_generator;" in tb and f'$dumpfile("{stem}_tb.vcd");' in tb
    assert auto_score_testbench(tb, ENGINE, ok, issues)["auto_score"] >= 88


@pytest.mark.parametrize("stem", sorted(FAMILIES))
def test_routed_uvm_bench_passes_uvm_lint_without_a_generator(stem):
    tb = route_bench(_mod(stem), "uvm").tb
    ok, issues = lint_uvm_tb(tb)
    assert ok and not issues, issues
    assert "_generator" not in tb


def test_task_return_rule_flags_only_value_returns():
    assert task_returns_value("task t();\n  return 1;\nendtask")
    assert task_returns_value("task automatic t(); return x; endtask")
    assert not task_returns_value("task t();\n  if (a) return;\nendtask")
    assert not task_returns_value("task t();\nendtask\nfunction int f();\n  return 1;\nendfunction")
    assert not task_returns_value("extern task t();\nfunction int f();\n  return 1;\nendfunction")


def test_declaration_with_initializer_is_a_declaration():
    names = _declared_idents("module tb;\n  logic clk = 1'b0;\n  logic [3:0] q = '0;\n  assign y = a == b;\nendmodule")
    assert {"clk", "q"} <= names and "y" not in names


def test_model_reset_with_field_compare_counts_as_post_reset_check():
    base = "rst_n = 1'b0;\n#10;\nrst_n = 1'b1;\n// count\n"
    assert "semantic_missing_post_reset_check" in lint_semantic_golden(base, protocol="counter")
    sb = "class c_scoreboard;\n  function void check(t got);\n    if (got.count !== e.count) fail();\n  endfunction\nendclass\n"
    with_model = base + "sb.model.reset();\n" + sb
    assert "semantic_missing_post_reset_check" not in lint_semantic_golden(with_model, protocol="counter")
    assert "semantic_missing_post_reset_check" in lint_semantic_golden(base + "sb.model.reset();\n", protocol="counter")


# --- Auto-Verify end to end ------------------------------------------------------------


def _auto_verify(rtl_name: str, rtl: str, spec: str = ""):
    from signoff_autopilot import run_auto_verify_pipeline

    async def run():
        final, logs = None, []
        async for ev in run_auto_verify_pipeline(
            project_id="p", generation_id="g", rtl_sources=[(rtl_name, rtl)], spec_text=spec,
            seeds=[1, 2], cycles=32, use_llm=False, strategy_profile="standard",
        ):
            if ev.get("type") == "pipeline_result":
                final = ev
            elif ev.get("type") == "log":
                logs.append(ev.get("line") or "")
        return final, logs

    return asyncio.run(run())


@needs_verilator
@pytest.mark.parametrize("stem,family", sorted(FAMILIES.items()))
def test_auto_verify_runs_the_assembled_bench(stem, family, monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_MUTATION", "0")
    res, logs = _auto_verify(f"{stem}.sv", _rtl(stem))
    assert res["tb_engine"] == ENGINE
    assert res["strategy_results"]["assembled_bench"]["family"] == family
    assert res["learning"]["sim_pass"] is True
    assert res["learning"]["claim"]["label"] == "golden"
    assert res["learning"]["claim"]["checker_source"] == "golden_class"
    assert f"{stem}_tb" in res["tb_sv"] and "ChipSutra assembled Pure SV layered bench" in res["tb_sv"]
    assert any(ln.startswith("[assembler] Assembled Pure SV bench") for ln in logs)


@needs_verilator
def test_auto_verify_legacy_path_when_the_route_is_off(monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_MUTATION", "0")
    monkeypatch.setenv(ROUTE_ENV, "0")
    res, _ = _auto_verify("counter_en.sv", _rtl("counter_en"))
    assert res["tb_engine"] == "golden_class_sv"
    assert "assembled_bench" not in res["strategy_results"]


@needs_verilator
def test_auto_verify_traces_a_counter_spec_to_assembled_tests(monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_MUTATION", "0")
    res, _ = _auto_verify("counter_en.sv", _rtl("counter_en"), COUNTER_SPEC)
    st = res["strategy_results"]["spec_trace"]
    assert st["status"] == "all_tested", st
    items = st["trace"]["items"]
    assert len(items) >= 3 and all(r["status"] == "tested_pass" for r in items), items


@needs_verilator
def test_auto_verify_holds_a_failing_assembled_bench(monkeypatch):
    """A DUT bug fails the independent model; the bench is not edited or swapped."""
    monkeypatch.setenv("CHIPSUTRA_MUTATION", "0")
    buggy = _rtl("counter_en").replace("count <= count + 4'd1;", "count <= count + 4'd2;")
    res, _ = _auto_verify("counter_en.sv", buggy)
    assert res["learning"]["sim_pass"] is False
    assert res["learning"].get("golden_fail_held") is True
    assert not res["learning"].get("skeleton_fallback")
    assert "ChipSutra assembled Pure SV layered bench" in res["tb_sv"]
