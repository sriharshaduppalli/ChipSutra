"""Tests for upgraded Auto Formal SVA generation, direction-aware contracts,
zero-trust LLM SVA enrichment, and bounded Verilator `--assert` execution.
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest

from dv_verify import verilator_bin
from formal_props import build_auto_formal
from formal_verify import enrich_sva_with_llm, run_formal_verification
from rtl_ports import extract_modules
from signoff_evidence import build_gates
from sva_lint import lint_sva, score_sva

DUTS = Path(__file__).resolve().parents[1] / "scripts" / "eval_suite" / "duts"


def test_sva_header_uses_ansi_comma_separated_ports():
    rtl = (DUTS / "counter_en.sv").read_text(encoding="utf-8")
    pack = build_auto_formal(rtl_text=rtl)
    sva = pack["sva"]
    m = re.search(r"module\s+counter_en_sva\s*\((.*?)\);", sva, re.S)
    assert m is not None, sva
    hdr = m.group(1)
    assert ";" not in hdr, f"illegal semicolon inside ANSI port header:\n{hdr}"
    assert "input logic clk," in hdr
    assert "bind counter_en counter_en_sva u_chipsutra_sva" in sva


def test_apb_slave_does_not_false_match_penable_as_counter_en():
    rtl = (DUTS / "apb_regs.sv").read_text(encoding="utf-8")
    pack = build_auto_formal(rtl_text=rtl)
    names = {p["name"] for p in pack["properties"]}
    assert "p_hold_when_disabled" not in names
    assert "p_apb_idle_prdata_stable" in names
    assert "a_apb_setup_to_access" in names


def test_axi_lite_slave_separates_slave_asserts_from_master_assumes():
    rtl = (DUTS / "axi_lite_slave.sv").read_text(encoding="utf-8")
    pack = build_auto_formal(rtl_text=rtl)
    by_name = {p["name"]: p["kind"] for p in pack["properties"]}
    assert by_name["p_axi_bvalid_held"] == "assert"
    assert by_name["p_axi_rvalid_held"] == "assert"
    assert by_name["a_axi_awvalid_held"] == "assume"
    assert by_name["a_axi_wvalid_held"] == "assume"
    assert by_name["a_axi_arvalid_held"] == "assume"
    assert "`ifdef FORMAL" in pack["sva"]


def test_all_clocked_eval_duts_score_100_on_sva_lint():
    for f in sorted(DUTS.glob("*.sv")):
        rtl = f.read_text(encoding="utf-8")
        mod = extract_modules(rtl)[0]
        ports = [p["name"] for p in mod["ports"]]
        pack = build_auto_formal(rtl_text=rtl)
        if not pack["has_clocked_props"]:
            continue
        ok, issues = lint_sva(pack["sva"], required_ports=ports)
        sc = score_sva(pack["sva"], required_ports=ports)
        assert ok and issues == [], f"{f.name}: {issues}"
        assert sc["score"] == 100


def test_llm_sva_enrichment_rejects_tautology_and_invented_ports():
    rtl = (DUTS / "counter_en.sv").read_text(encoding="utf-8")

    async def bad_tautology(_prompt: str) -> str:
        return (
            "```systemverilog\n"
            "module counter_en_sva(input logic clk, input logic rst_n);\n"
            "  property p_bad; @(posedge clk) disable iff (!rst_n) rst_n |-> 1'b1; endproperty\n"
            '  a_bad: assert property (p_bad) else $error("SVA p_bad failed");\n'
            "endmodule\n"
            "bind counter_en counter_en_sva u_s (.clk(clk), .rst_n(rst_n));\n"
            "```"
        )

    pack = asyncio.run(enrich_sva_with_llm(rtl_text=rtl, llm_complete=bad_tautology))
    assert pack["llm_enriched"] is False
    assert "sva_tautology" in (pack.get("llm_fallback_reason") or "")
    assert "p_hold_when_disabled" in pack["sva"]


def test_llm_sva_enrichment_accepts_valid_sva():
    rtl = (DUTS / "counter_en.sv").read_text(encoding="utf-8")

    async def good_sva(_prompt: str) -> str:
        return (
            "```systemverilog\n"
            "module counter_en_sva(\n"
            "  input logic clk,\n"
            "  input logic rst_n,\n"
            "  input logic enable,\n"
            "  input logic [7:0] count\n"
            ");\n"
            "  property p_hold;\n"
            "    @(posedge clk) disable iff (!rst_n) (!enable && !$changed(enable)) |=> ($stable(count) || enable);\n"
            "  endproperty\n"
            '  a_hold: assert property (p_hold) else $error("SVA p_hold failed");\n'
            "  c_wrap: cover property (@(posedge clk) disable iff (!rst_n) (count == 8'hFF));\n"
            "endmodule\n"
            "bind counter_en counter_en_sva u_chipsutra_sva (.clk(clk), .rst_n(rst_n), .enable(enable), .count(count));\n"
            "```"
        )

    pack = asyncio.run(enrich_sva_with_llm(rtl_text=rtl, llm_complete=good_sva))
    assert pack["llm_enriched"] is True
    assert "c_wrap" in pack["sva"]


def test_signoff_gate_honesty_for_verilator_sva():
    g_ready = {
        g["id"]: g
        for g in build_gates(
            profile="readiness",
            compile_ok=True,
            sim_pass=True,
            claim_label="golden",
            formal={"status": "pass", "prover": "verilator_sva"},
        )
    }["g_formal"]
    assert g_ready["status"] == "pass"
    assert "bounded dynamic SVA" in g_ready["detail"]

    g_tapeout = {
        g["id"]: g
        for g in build_gates(
            profile="signoff",
            compile_ok=True,
            sim_pass=True,
            claim_label="golden",
            simulator={"engine": "vcs"},
            mutation={"kill_rate": 1.0, "total": 5},
            coverage={"overall": 95.0},
            formal={"status": "pass", "prover": "verilator_sva"},
        )
    }["g_formal"]
    assert g_tapeout["status"] == "fail"
    assert "not an SMT/commercial formal proof" in g_tapeout["detail"]


@pytest.mark.serial
@pytest.mark.verilator
@pytest.mark.skipif(not verilator_bin(), reason="verilator not installed")
def test_run_formal_verification_passes_clean_and_catches_mutant():
    rtl = (DUTS / "counter_en.sv").read_text(encoding="utf-8")
    clean = run_formal_verification([("counter_en.sv", rtl)], seeds=(1,))
    assert clean["ok"] is True
    assert clean["signoff_formal"]["status"] == "pass"

    buggy = rtl.replace("else if (enable)", "else")
    fail_res = run_formal_verification([("counter_en.sv", buggy)], seeds=(1,))
    assert fail_res["ok"] is False
    assert "p_hold_when_disabled" in (fail_res.get("failed_properties") or [])
    assert fail_res.get("cex_debug") is not None
