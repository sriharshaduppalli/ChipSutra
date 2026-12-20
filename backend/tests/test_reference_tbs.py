"""Golden and premium reference testbenches must target a shipped DUT and pass against it."""
import shutil
import sys
from pathlib import Path

import pytest

from core.layout import EVAL_SUITE_DIR, GOLDEN_DIR
from dv_verify import sim_log_verdict

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from export_lora_dataset import _instantiated_rtl, _rtl_by_module  # noqa: E402

REFERENCE_TBS = sorted(GOLDEN_DIR.glob("*_tb.sv")) + sorted((EVAL_SUITE_DIR / "premium_refs").glob("*_tb.sv"))
REF_IDS = [f"{p.parent.name}/{p.name}" for p in REFERENCE_TBS]


@pytest.mark.parametrize(
    "log, verdict",
    [
        ("PASS: counter_tb", True),
        ("TEST PASSED", True),
        ("TEST PASSED\nTEST FAILED: 1 errors", False),
        ("PASS: a\nFAIL: 2", False),
        ("PASS\n%Error: x.sv:3: oops", False),
        ("PASS\n[10] SB mismatch", False),
        ("PASSING", False),
        ("", False),
    ],
)
def test_sim_log_verdict(log, verdict):
    assert sim_log_verdict(log) is verdict


def test_reference_tbs_exist():
    assert len(REFERENCE_TBS) >= 25


@pytest.mark.parametrize("tb", REFERENCE_TBS, ids=REF_IDS)
def test_reference_tb_instantiates_shipped_dut(tb):
    assert _instantiated_rtl(tb.read_text(encoding="utf-8"), _rtl_by_module()), (
        f"{tb.name} does not instantiate any DUT in knowledge/golden or eval_suite/duts"
    )


def test_axi_prompt_golden_passes_class_lint_and_semantics():
    from rtl_ports import extract_modules
    from tb_class_lint import lint_class_sv_tb
    from tb_semantic import lint_semantic_golden

    rtl = (EVAL_SUITE_DIR / "duts" / "axi_lite_slave.sv").read_text(encoding="utf-8")
    gold = (GOLDEN_DIR / "axi_lite_class_sv_tb.sv").read_text(encoding="utf-8")
    specs = extract_modules(rtl)[0]["ports"]
    ok, issues = lint_class_sv_tb(
        gold, dut_name="axi_lite_slave", required_ports=[p["name"] for p in specs],
        protocol="axi_lite", port_specs=specs,
    )
    assert ok, issues
    assert lint_semantic_golden(gold, protocol="axi_lite") == []


def test_golden_readme_describes_every_file():
    readme = (GOLDEN_DIR / "README.md").read_text(encoding="utf-8")
    missing = [p.name for p in sorted(GOLDEN_DIR.glob("*.sv")) if f"`{p.name}`" not in readme]
    assert missing == []


@pytest.mark.serial
@pytest.mark.verilator
@pytest.mark.skipif(not shutil.which("verilator"), reason="verilator not installed")
@pytest.mark.parametrize("tb", REFERENCE_TBS, ids=REF_IDS)
def test_reference_tb_passes_against_its_dut(tb):
    import re

    from dv_verify import verify_testbench

    text = tb.read_text(encoding="utf-8")
    rtl = _instantiated_rtl(text, _rtl_by_module())
    assert rtl
    dut_name = re.search(r"^\s*module\s+(\w+)", rtl, re.M).group(1) + ".sv"
    r = verify_testbench([(dut_name, rtl)], text, tb_name=tb.name, mode="run", timeout_s=120.0)
    assert r.get("ok"), (r.get("reason"), (r.get("sim_log") or "")[-600:], r.get("errors"))
