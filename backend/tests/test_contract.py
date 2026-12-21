"""Verification contract: schema, extraction from spec and RTL, merge findings."""
import json
import time

import pytest

from core.claims import INDEPENDENT_CHECKERS, PASSING_CLAIM_LABELS, checker_is_independent, default_checker_source
from dv.contract import (
    CONTRACT_VERSION,
    Contract,
    contract_from_rtl,
    contract_from_spec,
    merge_contracts,
    validate_contract_dict,
)
from dv.contract.schema import Design, Finding, Port, Reset, Requirement, VerificationItem, line_ref, text_digest
from tests.test_spec_trace import SPEC, _uart_rtl

ADDER_SPEC = """Adder specification
Ports:
- a[7:0] (8-bit input operand)
- b[7:0] (8-bit input operand)
- sum[8:0] (9-bit output)
REQ-1: sum shall equal a + b.
"""

ADDER_RTL = """module adder (
  input  logic [7:0] a,
  input  logic [7:0] b,
  output logic [8:0] sum
);
  assign sum = a + b;
endmodule
"""


# ---------------- schema ----------------
def test_round_trip_through_json():
    c = contract_from_spec(SPEC)
    again = Contract.from_dict(json.loads(json.dumps(c.to_dict())))
    assert again == c
    assert again.validate() == []
    assert again.version == CONTRACT_VERSION


def test_validate_reports_structural_problems():
    c = Contract(
        origin="nowhere",
        design=Design(name="1bad", kind="quantum"),
        ports=[
            Port(name="a", direction="input"),
            Port(name="A", direction="sideways"),
            Port(name="bad name", direction="input", bits=0),
        ],
        resets=[Reset(name="rst", active="medium", style="maybe")],
        requirements=[Requirement(id="REQ-1", kind="vibes", text="x"), Requirement(id="REQ-1", kind="functional", text="y")],
        verification_items=[VerificationItem(id="VER-1", text="t", covers=["REQ-9"])],
        findings=[Finding("ports", "unsure", "")],
    )
    problems = "\n".join(c.validate())
    for needle in (
        "origin 'nowhere'",
        "design.kind 'quantum'",
        "design.name '1bad'",
        "port 'A' is declared twice",
        "direction 'sideways'",
        "port 'bad name' is not an identifier",
        "bits must be a positive integer",
        "reset 'rst' is not a port",
        "active 'medium'",
        "style 'maybe'",
        "requirement ids are not unique",
        "kind 'vibes'",
        "covers unknown id 'REQ-9'",
        "status 'unsure'",
    ):
        assert needle in problems, needle


@pytest.mark.parametrize(
    "bad",
    [None, [], "contract", {}, {"origin": "spec", "ports": [{"direction": "input"}]}, {"origin": "spec", "design": {"nope": 1}}],
)
def test_validate_contract_dict_rejects_malformed_input(bad):
    problems = validate_contract_dict(bad)
    assert problems and problems[0].startswith("malformed contract")


def test_validate_contract_dict_accepts_a_real_contract():
    assert validate_contract_dict(contract_from_rtl(ADDER_RTL).to_dict()) == []


def test_text_digest_ignores_line_endings_and_line_ref_matches_words():
    assert text_digest("a\r\nb\n") == text_digest("a\nb")
    lines = ["  input clk_div,", "  input clk,"]
    assert line_ref(lines, "clk", "rtl") == "rtl:L2"
    assert line_ref(lines, "missing", "rtl") == "rtl"
    assert line_ref(lines, "", "spec") == "spec"


# ---------------- from spec ----------------
def test_contract_from_uart_spec():
    c = contract_from_spec(SPEC)
    assert c.origin == "spec" and c.validate() == []
    assert {p.name: (p.direction, p.bits) for p in c.ports}["tx_data"] == ("input", 8)
    assert [k.name for k in c.clocks] == ["clk"] and c.clocks[0].freq_hz == 50_000_000
    assert (c.resets[0].name, c.resets[0].active, c.resets[0].style) == ("rst_n", "low", "sync")
    assert c.timing.clks_per_bit == 434 and c.timing.clks_per_bit_source == "stated"
    assert len(c.verification_items) == 5
    assert {n.kind for n in c.non_functional} == {"power", "area"}
    assert all(n.verifiable_in_sim is False for n in c.non_functional)
    assert all(p.src.startswith("spec:L") for p in c.ports)
    assert c.ambiguities == []
    assert len(c.provenance["spec_sha256"]) == 64


def test_spec_ambiguities_are_raised_not_guessed():
    mixed = SPEC.replace("synchronous active-low reset", "synchronous active-low reset (asynchronous assert)")
    amb = contract_from_spec(mixed).ambiguities
    assert any(a.blocking and "both synchronous and asynchronous" in a.question for a in amb)

    unstated = SPEC.replace("synchronous active-low reset", "reset")
    amb = contract_from_spec(unstated).ambiguities
    style = next(a for a in amb if "synchronous or asynchronous" in a.question)
    assert style.blocking is False and style.default == "sync"

    clockless = "Ports:\n- a (input)\n- y (output)\nThe output updates every clock cycle.\n"
    amb = contract_from_spec(clockless).ambiguities
    assert any("lists no clock port" in a.question for a in amb)


def test_spec_without_ports_is_still_a_contract():
    c = contract_from_spec("The block shall be low power.")
    assert c.ports == [] and c.validate() == []


# ---------------- from RTL ----------------
def test_contract_from_rtl_reads_structure_not_behaviour():
    c = contract_from_rtl(_uart_rtl(clks=434), file_name="uart_tx.sv")
    assert c.origin == "rtl" and c.validate() == []
    assert c.design.name == "uart_tx" and c.design.protocol == "uart"
    assert c.resets[0].style == "sync"
    assert c.timing.clks_per_bit == 434 and c.timing.clks_per_bit_source == "RTL parameter CLKS_PER_BIT"
    assert c.ports[0].src.startswith("rtl:uart_tx.sv:L")
    assert c.requirements == [] and c.behaviour == [] and c.checks == []

    assert contract_from_rtl(_uart_rtl(async_reset=True)).resets[0].style == "async"


def test_contract_from_rtl_combinational_and_top_selection():
    c = contract_from_rtl(ADDER_RTL)
    assert c.design.kind == "combinational" and c.clocks == [] and c.resets == []
    two = "module helper(input logic x, output logic y); assign y = x; endmodule\n" + ADDER_RTL
    assert contract_from_rtl(two, top="adder").design.name == "adder"
    assert contract_from_rtl(two).design.name == "helper"
    assert contract_from_rtl("// no module here") is None


# ---------------- merge ----------------
def _checks(spec_text, rtl):
    m = merge_contracts(contract_from_spec(spec_text), contract_from_rtl(rtl))
    assert m.origin == "merged" and m.validate() == []
    return {f.check: f for f in m.findings}, m


def test_merge_matching_uart():
    found, m = _checks(SPEC, _uart_rtl(clks=434))
    assert {k: f.status for k, f in found.items()} == {"ports": "match", "reset_style": "match", "bit_period": "match"}
    assert m.design.name == "uart_tx"
    assert len(m.requirements) == 4 and len(m.verification_items) == 5
    assert m.clocks[0].freq_hz == 50_000_000
    assert {"spec_sha256", "rtl_sha256"} <= set(m.provenance)


def test_merge_reports_reset_and_bit_period_mismatch():
    found, _ = _checks(SPEC, _uart_rtl(clks=8, async_reset=True))
    assert found["reset_style"].status == "mismatch"
    assert found["bit_period"].status == "mismatch"
    assert "434" in found["bit_period"].detail and "8" in found["bit_period"].detail


def test_merge_port_conflicts():
    narrow = ADDER_RTL.replace("output logic [8:0] sum", "output logic [7:0] sum")
    found, _ = _checks(ADDER_SPEC, narrow)
    assert found["ports"].status == "mismatch" and "`sum` is 9 bit(s) in the spec but 8" in found["ports"].detail

    flipped = ADDER_RTL.replace("input  logic [7:0] b", "output logic [7:0] b")
    found, _ = _checks(ADDER_SPEC, flipped)
    assert found["ports"].status == "mismatch" and "`b` is input in the spec but output" in found["ports"].detail

    missing = ADDER_RTL.replace("input  logic [7:0] b,\n", "")
    found, _ = _checks(ADDER_SPEC, missing.replace("a + b", "a"))
    assert found["ports"].status == "mismatch" and "missing in the RTL: `b`" in found["ports"].detail

    found, _ = _checks(ADDER_SPEC, ADDER_RTL)
    assert found["ports"].status == "match"


def test_merge_unbound_when_names_do_not_line_up():
    other = "module adder(input logic [7:0] x, input logic [7:0] z, output logic [8:0] s); assign s = x + z; endmodule\n"
    found, _ = _checks(ADDER_SPEC, other)
    assert found["ports"].status == "unbound"


def test_merge_with_one_side_missing():
    rtl = contract_from_rtl(ADDER_RTL)
    spec = contract_from_spec(ADDER_SPEC)
    assert merge_contracts(None, rtl) is rtl
    assert merge_contracts(spec, None) is spec
    assert merge_contracts(None, None) is None


# ---------------- claim vocabulary ----------------
def test_claim_vocabulary():
    assert PASSING_CLAIM_LABELS == ("golden", "promoted", "proven")
    assert default_checker_source("golden") == "golden_class"
    assert default_checker_source("unproven") == "x_check_only"
    assert checker_is_independent("spec_derived") and checker_is_independent("reference_rtl")
    assert not checker_is_independent("model_from_rtl")
    assert not checker_is_independent("spec_model_unvalidated")
    assert "x_check_only" not in INDEPENDENT_CHECKERS


# ---------------- robustness ----------------
def test_hostile_inputs_are_linear():
    blobs = [
        "- " + "A" * 20000,
        "- en (" + "(" * 20000,
        "\t" * 20000 + "bits",
        "input " * 5000,
        "REQ-" * 5000,
    ]
    for blob in blobs:
        t0 = time.perf_counter()
        contract_from_spec(blob)
        contract_from_rtl("module m(" + blob + ");endmodule")
        assert time.perf_counter() - t0 < 2.0, blob[:20]
