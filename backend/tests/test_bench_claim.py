"""Claim labels for RTL and spec intake: golden, unproven, first module, refuse."""
from pathlib import Path

import pytest

from bench_claim import admit_tb_source, dut_stub_sv, module_from_spec, public_claim, spec_dut_name
from rtl_ports import extract_modules

SUITE = Path(__file__).resolve().parents[1] / "scripts" / "eval_suite"
NEG = SUITE / "negatives"
DUTS = SUITE / "duts"
STYLES = SUITE / "styles"
SPECS = SUITE / "specs"


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


# ---- RTL -------------------------------------------------------------------
def test_counter_is_golden():
    claim = admit_tb_source(_read(DUTS / "counter_en.sv"))
    assert claim["action"] == "bench"
    assert claim["label"] == "golden"
    assert claim["source"] == "rtl"
    assert claim["benched_module"] == "counter_en"
    assert claim["first_module_only"] is False
    assert claim["module"]["ports"]


def test_unknown_box_is_unproven():
    claim = admit_tb_source(_read(NEG / "unknown_box.sv"))
    assert claim["label"] == "unproven"
    assert claim["benched_module"] == "unknown_box"
    assert "not functional proof" in claim["note"] or "PASS only shows" in claim["note"]


def test_two_modules_names_the_first():
    claim = admit_tb_source(_read(NEG / "two_mods.sv"))
    assert claim["benched_module"] == "alpha"
    assert claim["module_count"] == 2
    assert claim["first_module_only"] is True


def test_axi4_burst_is_never_golden_and_flags_user_vip():
    claim = admit_tb_source(_read(STYLES / "axi4_burst_stub.sv"))
    assert claim["action"] == "bench"
    assert claim["label"] == "unproven"
    assert claim["vip_required"] is True
    assert "VIP" in claim["note"]


@pytest.mark.parametrize(
    "fname,label",
    [
        ("legacy_1995_counter.v", "golden"),
        ("sync_rst_counter_2001.v", "golden"),
        ("typedef_ports.sv", "unproven"),
        ("multi_clock_sync.sv", "unproven"),
        ("inout_pad.sv", "unproven"),
    ],
)
def test_rtl_styles_are_admitted(fname, label):
    claim = admit_tb_source(_read(STYLES / fname))
    assert claim["action"] == "bench", claim
    assert claim["label"] == label


def test_typedef_ports_get_their_width():
    mod = extract_modules(_read(STYLES / "typedef_ports.sv"))[0]
    by = {p["name"]: p for p in mod["ports"]}
    assert by["a"]["bits"] == 8
    assert by["acc"]["bits"] == 16
    assert by["acc"]["direction"] == "output"


# ---- refusals with a reason ------------------------------------------------
@pytest.mark.parametrize(
    "fname,reason",
    [
        ("no_ports.txt", "no_port_list"),
        ("spec_no_ports.md", "no_port_list"),
        ("vhdl_entity.vhd", "vhdl_not_supported"),
        ("interface_port.sv", "interface_ports_unsupported"),
        ("unpacked_port.sv", "unsupported_port_type"),
    ],
)
def test_refusals_carry_a_reason(fname, reason):
    claim = admit_tb_source(_read(NEG / fname))
    assert claim["action"] == "refuse"
    assert claim["label"] == "refuse"
    assert claim["reason"] == reason
    assert claim["note"]


# ---- specifications --------------------------------------------------------
def test_spec_bullets_become_golden_counter():
    claim = admit_tb_source(_read(SPECS / "counter_bullets.md"))
    assert claim["action"] == "bench"
    assert claim["source"] == "spec"
    assert claim["benched_module"] == "ev_counter"
    assert claim["label"] == "golden"
    names = [p["name"] for p in claim["module"]["ports"]]
    assert names == ["clk", "rst_n", "en", "count"]
    assert claim["module"]["ports"][-1]["bits"] == 8
    assert "port stub" in claim["note"]


def test_spec_markdown_table_ports():
    claim = admit_tb_source(_read(SPECS / "mux_table.md"))
    assert claim["source"] == "spec"
    assert claim["benched_module"] == "byte_mux"
    by = {p["name"]: p for p in claim["module"]["ports"]}
    assert by["sel"]["bits"] == 1 and by["a"]["bits"] == 8 and by["y"]["direction"] == "output"
    assert claim["label"] == "golden"


def test_spec_key_value_ports_do_not_pick_up_prose():
    claim = admit_tb_source(_read(SPECS / "parity_kv.txt"))
    names = [p["name"] for p in claim["module"]["ports"]]
    assert names == ["clk", "rst_n", "data", "parity"], names
    assert claim["benched_module"] == "par_gen"


def test_spec_prose_unknown_is_unproven():
    claim = admit_tb_source(_read(SPECS / "prose_unknown.md"))
    assert claim["source"] == "spec"
    assert claim["label"] == "unproven"
    assert claim["benched_module"] == "hash_mix"


def test_spec_needs_both_directions():
    assert module_from_spec("input clk\ninput a\n") is None
    assert module_from_spec("output y\n") is None


def test_spec_dut_name_fallback():
    assert spec_dut_name("Module: foo_bar") == "foo_bar"
    assert spec_dut_name("# `acc_top` specification") == "acc_top"
    assert spec_dut_name("The module shall count.") == "dut"
    assert spec_dut_name("# counter_en: 4-bit enabled counter\n\nPorts:") == "counter_en"
    assert spec_dut_name("## `sat_add` - 8-bit saturating adder") == "sat_add"
    assert spec_dut_name("Spec: parity_gen, an 8-bit even parity generator.") == "parity_gen"
    assert spec_dut_name("Specification: The block shall count.") == "dut"
    assert spec_dut_name("# Overview: summary of the counter") == "dut"


def test_dut_stub_compiles_shape():
    mod = module_from_spec(_read(SPECS / "counter_bullets.md"))
    sv = dut_stub_sv(mod)
    assert sv.startswith("// ChipSutra port stub for `ev_counter`")
    assert "module ev_counter (" in sv
    assert "output wire [7:0] count" in sv
    assert "assign count = '0;" in sv
    assert sv.rstrip().endswith("endmodule")


# ---- public claim ----------------------------------------------------------
def test_public_claim_drops_module_and_explains_unproven_pass():
    claim = admit_tb_source(_read(NEG / "unknown_box.sv"))
    pub = public_claim(claim, sim_pass=True)
    assert "module" not in pub
    assert pub["sim_pass"] is True
    assert pub["label"] == "unproven"
    assert "not independently derived" in pub["note"]
