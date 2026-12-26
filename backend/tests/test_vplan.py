"""Tests for deterministic, oracle-isolated vPlan builder (backend/vplan.py)."""
from __future__ import annotations

import json
from pathlib import Path

from dv.contract import contract_from_spec
from hsir import build_hsir
from vplan import build_vplan, update_vplan_status, vplan_prompt_block, vplan_to_markdown, vplan_trace_header

_SCHEMA_PATH = Path(__file__).resolve().parents[2] / "schemas" / "vplan.schema.json"

FIFO_SPEC = """# fifo_sync: 8-bit synchronous FIFO
Ports:
- clk: input, 1-bit clock
- rst_n: input, 1-bit active-low synchronous reset
- wr_en: input, 1-bit
- rd_en: input, 1-bit
- din: input, 8-bit
- dout: output, 8-bit
- full: output, 1-bit
- empty: output, 1-bit
Requirements:
1. After reset, empty is 1 and full is 0.
2. When wr_en and !full, store din and advance write pointer.
"""


def test_build_vplan_matches_schema_keys_and_honesty_invariants():
    schema = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    c = contract_from_spec(FIFO_SPEC)
    h = build_hsir(FIFO_SPEC, contract=c).to_dict()
    vp = build_vplan(c, h, invariants=[{"id": "INV-1", "description": "FIFO never overflows"}])

    assert [k for k in schema["required"] if k not in vp] == []
    assert [k for k in vp if k not in schema["properties"]] == []
    assert vp["is_tool_of_record"] is False
    assert vp["oracle_isolated"] is True
    assert vp["design_family"] == "D05"
    assert vp["summary"]["completion_pct"] == 0.0
    assert vp["summary"]["blocked_by_gap"] >= 1
    kinds = {i["kind"] for i in vp["items"]}
    assert {"reset", "requirement", "invariant", "spec_gap"}.issubset(kinds)


def test_update_vplan_status_reflects_real_evidence_only():
    c = contract_from_spec(FIFO_SPEC)
    h = build_hsir(FIFO_SPEC, contract=c).to_dict()
    vp0 = build_vplan(c, h, invariants=[{"id": "INV-1", "description": "FIFO never overflows"}])

    vp1 = update_vplan_status(
        vp0,
        sim={"sim_pass": True},
        mutation={"total": 4, "kill_rate": 1.0},
        formal={"status": "pass"},
        quality_tier="Q5",
    )
    assert vp1["is_tool_of_record"] is False
    by_kind = {}
    for it in vp1["items"]:
        by_kind.setdefault(it["kind"], []).append(it["status"])
    assert "killed" in by_kind["requirement"]
    assert "proved" in by_kind["invariant"]
    # Spec gaps stay blocked even when sim/formal pass!
    assert all(s == "blocked_by_gap" for s in by_kind["spec_gap"])
    assert 0.0 < vp1["summary"]["completion_pct"] < 100.0


def test_vplan_to_markdown_exports_table_and_honesty_note():
    c = contract_from_spec(FIFO_SPEC)
    h = build_hsir(FIFO_SPEC, contract=c).to_dict()
    md = vplan_to_markdown(build_vplan(c, h))
    assert "# Verification Plan — `fifo_sync`" in md
    assert "Tool of Record:** `false`" in md
    assert "| `VP-RST-001` |" in md
    assert "## Next Actions" in md


def test_vplan_prompt_block_and_trace_header():
    c = contract_from_spec(FIFO_SPEC)
    h = build_hsir(FIFO_SPEC, contract=c).to_dict()
    vp = build_vplan(c, h, invariants=[{"id": "INV-1", "description": "FIFO never overflows"}])
    pb = vplan_prompt_block(vp)
    assert "VPLAN STRATEGY:" in pb
    assert "// Covers: <ID>" in pb
    assert "VP-REQ-001" in pb
    assert "BLOCKED BY SPEC GAP/AMBIGUITY" in pb
    hdr = vplan_trace_header(vp)
    assert hdr.startswith("// vPlan v0.1 (fifo_sync)")
    assert "// Covers: VP-RST-001" in hdr
    assert "// Covers: VP-REQ-001" in hdr
    assert "// Blocked: VP-GAP-001" in hdr
    assert "tool_of_record=false" in hdr
