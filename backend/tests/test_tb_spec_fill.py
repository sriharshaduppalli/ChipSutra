"""Spec-derived checkers: a scoreboard written from requirements, not from RTL.

This is the piece that makes "any specification as input" meaningful. The
checker is independent of the implementation, so it can catch a spec deviation —
which a checker read off the RTL never can.
"""
import pytest

from tb_spec_fill import (
    build_spec_fill_prompt,
    detect_spec_invariants,
    parse_spec_fill,
    render_spec_invariant_sva,
    spec_checker_claim,
)
from tb_model_fill import ScoreboardFillError

MODULE = {
    "name": "hash_mix",
    "ports": [
        {"name": "clk", "direction": "input", "width": ""},
        {"name": "rst_n", "direction": "input", "width": ""},
        {"name": "key", "direction": "input", "width": "[31:0]"},
        {"name": "salt", "direction": "input", "width": "[31:0]"},
        {"name": "digest", "direction": "output", "width": "[31:0]"},
    ],
}

REQS = [
    {"id": "REQ-1", "kind": "functional", "text": "digest is key mixed with salt"},
    {"id": "REQ-2", "kind": "safety", "text": "digest shall not be X after reset"},
]


# ---------------- prompt: must NOT leak the RTL ----------------
def test_prompt_contains_no_rtl_source():
    """Independence is the whole point: showing RTL would let the model copy it."""
    p = build_spec_fill_prompt(module=MODULE, requirements=REQS, protocol="generic")
    assert "DUT source" not in p
    # Real SV constructs that only appear in implementation code.
    for sv_construct in ("always @", "endmodule", "assign digest", "posedge clk)"):
        assert sv_construct not in p, f"prompt leaked RTL construct {sv_construct!r}"


def test_prompt_lists_requirements_verbatim():
    p = build_spec_fill_prompt(module=MODULE, requirements=REQS)
    assert "REQ-1" in p and "digest is key mixed with salt" in p
    assert "REQ-2" in p


def test_prompt_excludes_clock_and_reset_from_predict():
    p = build_spec_fill_prompt(module=MODULE, requirements=REQS)
    sig = [ln for ln in p.splitlines() if "function void predict(" in ln][0]
    assert "key" in sig and "salt" in sig
    assert "clk" not in sig and "rst_n" not in sig


def test_prompt_with_no_requirements_still_forms():
    p = build_spec_fill_prompt(module=MODULE, requirements=[])
    assert "no numbered requirements" in p


# ---------------- parse + requirement mapping ----------------
GOOD = """function void predict(logic [31:0] key, logic [31:0] salt);
    // REQ-1: mix key with salt
    expected = key ^ salt;
  endfunction

  function bit check(logic [31:0] digest);
    return (digest === expected);
  endfunction"""


def test_parse_maps_mentioned_requirement():
    out = parse_spec_fill(GOOD, out_name="digest", requirements=REQS)
    assert out["source"] == "spec_derived"
    assert out["requirements_mapped"] == ["REQ-1"]
    assert "REQ-2" in out["requirements_unmapped"]
    assert out["coverage_ratio"] == pytest.approx(0.5)


def test_parse_reports_all_unmapped_when_none_mentioned():
    text = """function void predict(logic [31:0] key, logic [31:0] salt);
    expected = key ^ salt;
  endfunction
  function bit check(logic [31:0] digest);
    return (digest === expected);
  endfunction"""
    out = parse_spec_fill(text, out_name="digest", requirements=REQS)
    assert out["requirements_mapped"] == []
    assert set(out["requirements_unmapped"]) == {"REQ-1", "REQ-2"}


# ---------------- rejection ----------------
@pytest.mark.parametrize(
    "label,text",
    [
        ("tautology", """function void predict(logic [31:0] key, logic [31:0] salt);
    expected = key ^ salt;
  endfunction
  function bit check(logic [31:0] digest);
    return (digest === digest);
  endfunction"""),
        ("no_check", "function void predict(logic [31:0] k); expected = k; endfunction"),
        ("no_expected", """function void predict(logic [31:0] key, logic [31:0] salt);
    $display("hi");
  endfunction
  function bit check(logic [31:0] digest);
    return (digest === 0);
  endfunction"""),
        ("reaches_into_dut", """function void predict(logic [31:0] key, logic [31:0] salt);
    expected = key ^ salt; vif.digest = expected;
  endfunction
  function bit check(logic [31:0] digest);
    return (digest === expected);
  endfunction"""),
        ("prose", "Here is the checker you requested."),
    ],
)
def test_untrustworthy_spec_checkers_are_rejected(label, text):
    with pytest.raises(ScoreboardFillError):
        parse_spec_fill(text, out_name="digest", requirements=REQS)


# ---------------- claim honesty ----------------
def test_claim_is_golden_when_half_the_requirements_are_encoded():
    out = parse_spec_fill(GOOD, out_name="digest", requirements=REQS)
    claim = spec_checker_claim(out)
    assert claim["label"] == "golden"
    assert claim["checker_source"] == "spec_derived"
    assert "REQ-2" in claim["note"], "unmapped requirements must be stated, not hidden"


def test_claim_is_unproven_when_few_requirements_encoded():
    reqs = [{"id": f"REQ-{i}", "kind": "functional", "text": f"requirement {i}"} for i in range(1, 6)]
    out = parse_spec_fill(GOOD, out_name="digest", requirements=reqs)
    claim = spec_checker_claim(out)
    assert claim["label"] == "unproven"
    assert "1/5" in claim["note"]


def test_claim_is_unproven_with_no_requirements():
    out = parse_spec_fill(GOOD, out_name="digest", requirements=[])
    claim = spec_checker_claim(out)
    assert claim["label"] == "unproven"
    assert claim["checker_source"] == "x_check_only"


def test_claim_is_unproven_when_nothing_mapped():
    out = parse_spec_fill(GOOD, out_name="digest", requirements=[REQS[1]])
    claim = spec_checker_claim(out)
    assert claim["label"] == "unproven"
    assert claim["checker_source"] == "x_check_only"
    assert "encodes none" in claim["note"]


def test_spec_derived_is_independent_of_implementation():
    """The distinction that matters: spec-derived can catch spec bugs."""
    from bench_claim import checker_is_independent

    assert checker_is_independent("spec_derived") is True
    assert checker_is_independent("golden_class") is True
    assert checker_is_independent("model_from_rtl") is False
    assert checker_is_independent("x_check_only") is False


# ---- hallucination guards (both caught against live models) ----------------
#
# 7B wrote a predict() carrying only `// REQ-1` comments, never assigning
# `expected` — it compiled and passed vacuously. 3B wrote `expected = key ^ salt`
# for a spec that explicitly says the mixing function is proprietary.

OPAQUE_SPEC = (
    "The `hash_mix` block takes input [31:0] key and input [31:0] salt. "
    "The mixing function is proprietary and is not described here. "
    "REQ-1: digest shall be stable for one full cycle."
)


def test_opaque_spec_is_detected():
    from tb_spec_fill import function_is_opaque

    assert function_is_opaque([], OPAQUE_SPEC) is True


def test_stated_spec_is_not_opaque():
    from tb_spec_fill import function_is_opaque

    assert function_is_opaque(
        [{"id": "REQ-1", "text": "y equals a plus b"}], "y = a + b"
    ) is False


def test_invented_checker_for_opaque_spec_is_refused():
    """A model must not be allowed to guess a withheld function."""
    invented = """function void predict(logic [31:0] key, logic [31:0] salt);
    // REQ-1
    expected = key ^ salt;
  endfunction
  function bit check(logic [31:0] digest);
    return (digest === expected);
  endfunction"""
    with pytest.raises(ScoreboardFillError) as exc:
        parse_spec_fill(
            invented, out_name="digest",
            requirements=[{"id": "REQ-1", "kind": "functional", "text": "stable"}],
            spec_text=OPAQUE_SPEC,
        )
    assert "invented" in str(exc.value) or "proprietary" in str(exc.value)


def test_comment_only_predict_is_refused():
    """A // REQ-n label without an assignment checks nothing."""
    vacuous = """function void predict(logic [31:0] key, logic [31:0] salt);
    // REQ-1: digest shall be stable
    // we cannot predict the digest
  endfunction
  function bit check(logic [31:0] digest);
    return (digest === expected);
  endfunction"""
    with pytest.raises(ScoreboardFillError) as exc:
        parse_spec_fill(
            vacuous, out_name="digest",
            requirements=[{"id": "REQ-1", "kind": "functional", "text": "stable"}],
            spec_text="REQ-1: digest shall be stable",
        )
    # Either the "touches expected" or the "assigns expected" guard may fire;
    # both mean the reply cannot check anything. Assert refusal, not wording.
    msg = str(exc.value)
    assert "expected" in msg


# ---------------- deterministic invariant templates ----------------
def test_detect_onehot_fsm_traffic_light_and_sva():
    fsm = {
        "name": "traffic_light_fsm",
        "ports": [
            {"name": "clk", "direction": "input", "width": ""},
            {"name": "rst_n", "direction": "input", "width": ""},
            {"name": "red", "direction": "output", "width": ""},
            {"name": "yellow", "direction": "output", "width": ""},
            {"name": "green", "direction": "output", "width": ""},
        ],
    }
    reqs = [{"id": "REQ-1", "kind": "safety", "text": "Only one light may be active at a time."}]
    invs = detect_spec_invariants(fsm, reqs)
    assert len(invs) == 1
    assert invs[0]["kind"] == "onehot"
    assert invs[0]["expr"] == "$onehot({red, yellow, green})"

    sva = render_spec_invariant_sva(fsm, reqs)
    assert len(sva) == 1
    assert "disable iff (!rst_n)" in sva[0]
    assert "$onehot({red, yellow, green})" in sva[0]

    prompt = build_spec_fill_prompt(module=fsm, requirements=reqs)
    assert "$onehot({red, yellow, green})" in prompt


def test_detect_crc8_stream_and_sva():
    crc = {
        "name": "crc8_stream",
        "ports": [
            {"name": "clk", "direction": "input", "width": ""},
            {"name": "rst_n", "direction": "input", "width": ""},
            {"name": "data_in", "direction": "input", "width": "[7:0]"},
            {"name": "data_valid", "direction": "input", "width": ""},
            {"name": "crc_out", "direction": "output", "width": "[7:0]"},
            {"name": "crc_valid", "direction": "output", "width": ""},
        ],
    }
    reqs = [{"id": "REQ-1", "kind": "functional", "text": "Compute CRC-8 with poly 0x07."}]
    invs = detect_spec_invariants(crc, reqs)
    assert len(invs) == 1
    assert invs[0]["kind"] == "crc8"
    assert invs[0]["poly"] == "0x07"
    assert invs[0]["data_signal"] == "crc_out"
    assert invs[0]["valid_signal"] == "crc_valid"

    sva = render_spec_invariant_sva(crc, reqs)
    assert len(sva) == 1
    assert "crc_valid |-> !$isunknown(crc_out)" in sva[0]

    prompt = build_spec_fill_prompt(module=crc, requirements=reqs)
    assert "CRC8 (poly 0x07)" in prompt


def test_combinational_module_emits_no_clocked_sva():
    comb = {
        "name": "crc8_comb",
        "ports": [
            {"name": "data_in", "direction": "input", "width": "[7:0]"},
            {"name": "crc_out", "direction": "output", "width": "[7:0]"},
        ],
    }
    reqs = [{"id": "REQ-1", "kind": "functional", "text": "Combinational CRC-8."}]
    assert render_spec_invariant_sva(comb, reqs) == []
