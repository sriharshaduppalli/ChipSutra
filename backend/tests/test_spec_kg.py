"""Tests for deterministic Spec-KG builder and blocking WIDTHTRUNC lint gate."""
from rtlgen.gates import _BLOCKING_WARNINGS
from spec_kg import build_spec_kg, spec_kg_prompt_block, spec_kg_summary


def test_spec_kg_links_reads_writes_and_flags_multi_req_driver():
    ir = {
        "ports": [
            {"name": "a", "direction": "input", "width": "8"},
            {"name": "b", "direction": "input", "width": "8"},
            {"name": "y", "direction": "output", "width": "8"},
            {"name": "sat", "direction": "output", "width": "1"},
        ],
        "clocks": [],
        "resets": [],
        "requirements": [
            {"id": "REQ-1", "text": "When a + b <= 255, y equals a + b and sat is 0."},
            {"id": "REQ-2", "text": "When a + b > 255, y is 255 and sat is 1."},
        ],
    }
    kg = build_spec_kg(ir, "Combinational saturating adder", module_name="sat_add")
    rels = {(e["src"], e["rel"], e["dst"]) for e in kg["edges"]}
    assert ("req:REQ-1", "reads", "port:a") in rels
    assert ("req:REQ-1", "writes", "port:y") in rels
    assert ("req:REQ-2", "writes", "port:sat") in rels

    codes = {d["code"] for d in kg["diagnostics"]}
    assert "multi_req_driver" in codes

    prompt = spec_kg_prompt_block(kg)
    assert "`y` <- REQ-1, REQ-2" in prompt
    assert "`sat` <- REQ-1, REQ-2" in prompt

    summary = spec_kg_summary(kg)
    assert summary["node_count"] == len(kg["nodes"])
    assert summary["edge_count"] == len(kg["edges"])


def test_spec_kg_detects_reset_conflict_and_undriven_output():
    ir = {
        "ports": [
            {"name": "clk", "direction": "input", "width": "1"},
            {"name": "rst_n", "direction": "input", "width": "1"},
            {"name": "q", "direction": "output", "width": "8"},
            {"name": "unused_out", "direction": "output", "width": "1"},
        ],
        "clocks": ["clk"],
        "resets": ["rst_n"],
        "requirements": [
            {"id": "REQ-1", "text": "On posedge clk, q increments by 1."},
        ],
    }
    kg = build_spec_kg(
        ir,
        "Active-low rst_n and active-high reset. Combinational note.",
        module_name="cnt",
    )
    codes = {d["code"] for d in kg["diagnostics"]}
    assert "undriven_output" in codes
    assert "reset_polarity_conflict" in codes
    assert "comb_with_clock" in codes


def test_widthtrunc_is_blocking_in_spec2rtl_lint_gate():
    assert "WIDTHTRUNC" in _BLOCKING_WARNINGS
