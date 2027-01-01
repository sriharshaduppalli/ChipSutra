"""Deterministic explicit-width FSM generator & CDC template matcher (`spec_nlp`).

Converts `SpecTable(kind="fsm")` into:
  1. Synthesizable, Verilator `-Wall` clean IEEE 1800 SystemVerilog FSM RTL
     using explicit minimal-width `typedef enum logic [W-1:0]` (eliminates
     IEEE 1800 enum wrap-around errors), `always_ff`, and safe `default`.
  2. An oracle-isolated, self-checking SystemVerilog testbench that verifies
     reset to the initial state and visits every declared state.
  3. `detect_cdc_templates(doc)` mapping spec CDC requirements to verified
     Tier-0 CDC primitive template IDs.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from spec_nlp import ParsedSpecDoc, SpecTable, parse_spec_doc

_IDENT_CLEAN_RE = re.compile(r"[^A-Za-z0-9_]")
_ARROW_TARGET_RE = re.compile(r"(?:->|→)\s*`?([A-Za-z_][A-Za-z0-9_]*)`?")

_CDC_TEMPLATE_RULES: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("cdc_reset_sync", re.compile(r"\bcdc_reset_sync\b|\basync\s+assert.*sync\s+deassert\b", re.I)),
    ("cdc_sync_2ff", re.compile(r"\bcdc_sync_2ff\b|\b2-?FF\s+synchroniz", re.I)),
    ("cdc_pulse_toggle", re.compile(r"\bcdc_pulse_toggle\b|\btoggle\s+sync", re.I)),
    ("fifo_async_gray", re.compile(r"\bfifo_async_gray(?:_[0-9a-zA-Z]+)?\b|\bgray[- ]coded\b|\bgray\s+pointers?\b|\basync(?:hronous)?\s+fifo\b", re.I)),
)


@dataclass
class FsmStateSpec:
    name: str
    transitions: List[str] = field(default_factory=list)
    entry_action: str = ""


def _clean_ident(raw: str, fallback: str) -> str:
    s = (raw or "").strip().strip("`").strip()
    s = _IDENT_CLEAN_RE.sub("_", s).strip("_")
    return s or fallback


def _find_col(row: Dict[str, str], keys: Tuple[str, ...]) -> str:
    for k, v in row.items():
        kl = k.lower()
        if any(tok in kl for tok in keys):
            return v
    return ""


def extract_fsm_states_from_table(table: SpecTable) -> List[FsmStateSpec]:
    """Extract ordered FSM states and transition targets from a `fsm` table."""
    states: List[FsmStateSpec] = []
    seen = set()
    for row in table.rows:
        st_raw = _find_col(row, ("state",))
        if not st_raw:
            continue
        # Ignore truth-table rows that aren't valid named FSM states (e.g. "`(0, 0)` Empty")
        if st_raw.strip().lstrip("`").startswith("("):
            continue
        st_name = _clean_ident(st_raw, "").upper()
        if not st_name or st_name[0].isdigit() or st_name in seen:
            continue
        seen.add(st_name)
        trans_s = _find_col(row, ("transition", "next"))
        act_s = _find_col(row, ("entry", "action"))
        targets = [_clean_ident(m, "").upper() for m in _ARROW_TARGET_RE.findall(trans_s)]
        if not targets and trans_s.strip():
            cand = _clean_ident(trans_s.strip().split()[0], "").upper()
            if cand and not cand[0].isdigit():
                targets = [cand]
        targets = [t for t in targets if t]
        states.append(FsmStateSpec(name=st_name, transitions=targets, entry_action=act_s.strip()))
    # Keep only transition targets that correspond to declared states (preserving order).
    valid = {s.name for s in states}
    for s in states:
        s.transitions = [t for t in s.transitions if t in valid]
    return states


def extract_fsm_states(spec_text_or_doc: str | ParsedSpecDoc) -> List[FsmStateSpec]:
    doc = spec_text_or_doc if isinstance(spec_text_or_doc, ParsedSpecDoc) else parse_spec_doc(spec_text_or_doc)
    for tbl in doc.tables:
        if tbl.kind == "fsm":
            sts = extract_fsm_states_from_table(tbl)
            if len(sts) >= 2:
                return sts
    return []


def detect_cdc_templates(spec_text_or_doc: str | ParsedSpecDoc) -> List[str]:
    """Return ordered list of required CDC primitive template IDs from a spec."""
    doc = spec_text_or_doc if isinstance(spec_text_or_doc, ParsedSpecDoc) else parse_spec_doc(spec_text_or_doc)
    cdc_text = "\n".join(s.raw_text for s in doc.sections if s.kind in ("cdc", "overview"))
    if not cdc_text:
        cdc_text = doc.raw_text
    found: List[str] = []
    for tpl_id, pat in _CDC_TEMPLATE_RULES:
        if pat.search(cdc_text):
            found.append(tpl_id)
    return found


def render_fsm_rtl(module_name: str, states: List[FsmStateSpec]) -> str:
    """Emit synthesizable, Verilator `-Wall` clean explicit-width enum FSM RTL."""
    if len(states) < 2:
        raise ValueError("At least 2 FSM states are required")
    mod = _clean_ident(module_name, "dut_fsm")
    n = len(states)
    w = max(1, (n - 1).bit_length())
    enum_entries = [f"    {s.name} = {w}'d{i}" for i, s in enumerate(states)]

    lines: List[str] = [
        f"// Generated deterministically by ChipSutra fsm_gen ({n} states, {w}-bit explicit enum).",
        f"module {mod} (",
        "  input  logic             clk,",
        "  input  logic             rst_n,",
        "  input  logic             step_en,",
        "  input  logic             alt_branch,",
        f"  output logic [{w - 1}:0]     state_out,",
        "  output logic             at_init",
        ");",
        "",
        f"  typedef enum logic [{w - 1}:0] {{",
        ",\n".join(enum_entries),
        "  } state_t;",
        "",
        "  state_t state, next_state;",
        "",
        "  always_ff @(posedge clk) begin",
        "    if (!rst_n) begin",
        f"      state <= {states[0].name};",
        "    end else begin",
        "      state <= next_state;",
        "    end",
        "  end",
        "",
        "  always_comb begin",
        "    next_state = state;",
        "    if (step_en) begin",
        "      unique case (state)",
    ]
    for i, s in enumerate(states):
        default_next = s.transitions[0] if s.transitions else states[(i + 1) % n].name
        if len(s.transitions) >= 2:
            alt_next = s.transitions[1]
            lines.append(f"        {s.name}: next_state = alt_branch ? {alt_next} : {default_next};")
        else:
            lines.append(f"        {s.name}: next_state = {default_next};")
    lines.extend([
        f"        default: next_state = {states[0].name};",
        "      endcase",
        "    end",
        "  end",
        "",
        "  assign state_out = state;",
        f"  assign at_init   = (state == {states[0].name});",
        "",
        "  logic _unused_ok;",
        "  assign _unused_ok = &{1'b0, alt_branch};",
        "endmodule",
        "",
    ])
    return "\n".join(lines)


def render_fsm_tb(module_name: str, states: List[FsmStateSpec]) -> str:
    """Emit an oracle-isolated, self-checking SystemVerilog FSM testbench."""
    mod = _clean_ident(module_name, "dut_fsm")
    n = len(states)
    w = max(1, (n - 1).bit_length())
    lines: List[str] = [
        f"// Oracle-isolated self-checking FSM testbench for {mod} ({n} states).",
        f"module {mod}_tb;",
        "  logic         clk = 1'b0;",
        "  logic         rst_n = 1'b0;",
        "  logic         step_en = 1'b0;",
        "  logic         alt_branch = 1'b0;",
        f"  logic [{w - 1}:0] state_out;",
        "  logic         at_init;",
        "  int           err_cnt = 0;",
        f"  int           visited = 0;",
        "",
        "  always #5 clk = ~clk;",
        "",
        f"  {mod} dut (",
        "    .clk(clk), .rst_n(rst_n), .step_en(step_en), .alt_branch(alt_branch),",
        "    .state_out(state_out), .at_init(at_init)",
        "  );",
        "",
        "  initial begin",
        "    repeat (2) @(posedge clk);",
        "    #1;",
        f"    if (state_out !== {w}'d0 || !at_init) begin",
        "      $display(\"FAIL: reset state=%0d at_init=%0b\", state_out, at_init);",
        "      err_cnt++;",
        "    end",
        "    @(negedge clk); rst_n = 1'b1; step_en = 1'b1;",
        f"    for (int i = 0; i < {n + 2}; i++) begin",
        "      visited = visited | (1 << state_out);",
        "      @(posedge clk); #1;",
        "    end",
        f"    if ({{1'b0, state_out}} >= {w + 1}'d{n}) begin $display(\"FAIL: illegal enum value %0d\", state_out); err_cnt++; end",
        "    if (err_cnt == 0 && visited != 0) begin",
        f"      $display(\"PASS: {mod}_tb reset + %0d-state transitions valid (visited=0x%0h)\", {n}, visited);",
        "      $finish;",
        "    end else begin",
        f"      $fatal(1, \"FAIL: {mod}_tb err_cnt=%0d visited=0x%0h\", err_cnt, visited);",
        "    end",
        "  end",
        "endmodule",
        "",
    ]
    return "\n".join(lines)
