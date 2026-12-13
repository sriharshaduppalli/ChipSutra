"""Scaffold-fill: the model supplies the checker, the emitter supplies the structure.

Architecture rationale, measured 12 Dec 2026:
  - Whole-file generation: 2,118 chars cut mid-scoreboard (700 tok) / 3,439 chars
    cut at env.build (1500 tok) inside an overfull 4096 window. Never compiled.
  - Scaffold-fill: ~256 chars of output, 12.7s, compiles, and kills 4/4 mutants.

The tests below pin the two things that matter most:
  1. Structure is always emitted, so a bad model reply can only cost the checker.
  2. A reply that cannot be trusted is REJECTED, never silently used.
"""
import pytest

from tb_model_fill import (
    ScoreboardFillError,
    build_fill_prompt,
    parse_fill,
    scoreboard_from_reply,
)
from tb_skeleton import classify_ports, render_class_sv_tb

DUT = {
    "name": "unknown_box",
    "ports": [
        {"name": "clk", "direction": "input", "width": ""},
        {"name": "rst_n", "direction": "input", "width": ""},
        {"name": "a", "direction": "input", "width": "[7:0]"},
        {"name": "b", "direction": "input", "width": "[7:0]"},
        {"name": "y", "direction": "output", "width": "[7:0]"},
    ],
}

GOOD = """function void predict(logic [7:0] a, logic [7:0] b);
    expected = a ^ b;
  endfunction

  function bit check(logic [7:0] y);
    return (y === expected);
  endfunction"""


# ---------------- prompt construction ----------------
def test_prompt_excludes_clock_and_reset_from_predict():
    """clk/rst_n are driver concerns; including them desyncs the call site."""
    p = build_fill_prompt(module=DUT, rtl="module unknown_box; endmodule")
    sig = [ln for ln in p.splitlines() if "function void predict(" in ln][0]
    assert "a" in sig and "b" in sig
    assert "clk" not in sig and "rst_n" not in sig, f"clk/rst leaked into predict: {sig}"


def test_prompt_uses_typed_arguments():
    """An untyped signature is invalid SV and would not compile."""
    p = build_fill_prompt(module=DUT, rtl="")
    sig = [ln for ln in p.splitlines() if "function void predict(" in ln][0]
    assert "logic" in sig, f"predict args must be typed: {sig}"


def test_prompt_is_small_enough_for_the_window():
    """The whole point: this must stay far below the 4096-token budget."""
    p = build_fill_prompt(module=DUT, rtl="x" * 4000)
    assert len(p) < 4000, f"fill prompt grew to {len(p)} chars — it will overflow"


def test_prompt_includes_dut_source_when_given():
    p = build_fill_prompt(module=DUT, rtl="always @(posedge clk) y <= a ^ b;")
    assert "a ^ b" in p


def test_prompt_without_rtl_has_no_source_block():
    p = build_fill_prompt(module=DUT, rtl="")
    assert "DUT source" not in p


# ---------------- acceptance ----------------
def test_good_reply_parses():
    out = scoreboard_from_reply(GOOD, out_name="y")
    assert out["source"] == "model"
    assert any("a ^ b" in ln for ln in out["predict_fn"])
    assert any("expected" in ln for ln in out["check_fn"])


def test_class_wrapped_reply_is_accepted():
    """Models often wrap the functions in a class; that is fine."""
    wrapped = "```systemverilog\nclass sb;\n" + GOOD + "\nendclass\n```"
    out = scoreboard_from_reply(wrapped, out_name="y")
    assert any("a ^ b" in ln for ln in out["predict_fn"])


def test_parsed_lines_are_indented_for_insertion():
    out = parse_fill(GOOD, out_name="y")
    for ln in out["predict"]:
        if ln.strip():
            assert ln.startswith("    "), f"line not indented: {ln!r}"


# ---------------- rejection (the safety property) ----------------
@pytest.mark.parametrize(
    "label,text",
    [
        ("tautology", """function void predict(logic [7:0] a, logic [7:0] b);
    expected = a ^ b;
  endfunction
  function bit check(logic [7:0] y);
    return (y === y);
  endfunction"""),
        ("no_predict", "function bit check(logic [7:0] y); return (y === expected); endfunction"),
        ("empty_predict", """function void predict(logic [7:0] a, logic [7:0] b);
  endfunction
  function bit check(logic [7:0] y);
    return (y === expected);
  endfunction"""),
        ("empty_check", """function void predict(logic [7:0] a, logic [7:0] b);
    expected = a ^ b;
  endfunction
  function bit check(logic [7:0] y);
  endfunction"""),
        ("no_expected", """function void predict(logic [7:0] a, logic [7:0] b);
    $display("hi");
  endfunction
  function bit check(logic [7:0] y);
    return (y === 0);
  endfunction"""),
        ("no_return", """function void predict(logic [7:0] a, logic [7:0] b);
    expected = a ^ b;
  endfunction
  function bit check(logic [7:0] y);
    $display("checking");
  endfunction"""),
        ("reaches_into_env", """function void predict(logic [7:0] a, logic [7:0] b);
    expected = a ^ b; vif.y = expected;
  endfunction
  function bit check(logic [7:0] y);
    return (y === expected);
  endfunction"""),
        ("prose", "Sure! Here is the scoreboard you asked for."),
        ("empty", ""),
    ],
)
def test_untrustworthy_replies_are_rejected(label, text):
    with pytest.raises(ScoreboardFillError):
        parse_fill(text, out_name="y")


# ---------------- integration with the emitter ----------------
def test_fill_replaces_only_the_checker():
    fill = scoreboard_from_reply(GOOD, out_name="y")
    sv = render_class_sv_tb(DUT, cycles=8, seed=1, scoreboard_fill=fill)
    # The model's logic is present…
    assert "expected = a ^ b;" in sv
    assert "return (y === expected);" in sv
    # …and the whole structure is still emitted.
    for needle in ("interface unknown_box_if", "class unknown_box_generator",
                   "class unknown_box_driver", "class unknown_box_monitor",
                   "class unknown_box_scoreboard", "class unknown_box_env",
                   "class unknown_box_test", "module unknown_box_tb"):
        assert needle in sv, f"structure lost: {needle}"


def test_emitter_without_fill_still_uses_x_check():
    sv = render_class_sv_tb(DUT, cycles=8, seed=1)
    assert "$isunknown" in sv
    assert "a ^ b" not in sv, "the emitter must not invent a DUT function"


def test_fill_is_ignored_for_known_golden_models():
    """A golden predictor is already exact; a model fill must not override it."""
    counter = {
        "name": "counter_en",
        "ports": [
            {"name": "clk", "direction": "input", "width": ""},
            {"name": "rst_n", "direction": "input", "width": ""},
            {"name": "enable", "direction": "input", "width": ""},
            {"name": "count", "direction": "output", "width": "[3:0]"},
        ],
    }
    fill = scoreboard_from_reply(GOOD, out_name="count")
    plain = render_class_sv_tb(counter, cycles=8, seed=1)
    withfill = render_class_sv_tb(counter, cycles=8, seed=1, scoreboard_fill=fill)
    assert plain == withfill, "a golden model must not accept a model fill"


def test_ports_classification_excludes_clock_reset():
    roles = classify_ports(DUT["ports"])
    names = [p["name"] for p in roles["inputs"]]
    assert "clk" not in names and "rst_n" not in names
    assert "a" in names and "b" in names
