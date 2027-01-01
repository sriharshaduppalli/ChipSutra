"""Structured-JSON LLM gap-fill extractor for `SpecIR`.

Design principles (referencing Cirbuild-Spec2RTL & mini-spec2rtl-agent):
  - Deterministic facts always win (tables, opcodes, registers, FSMs stay locked).
  - LLM runs *only* on `unmapped_items` / prose-heavy behavioral sections.
  - Output is strictly validated with Pydantic v2 (`SpecIRPatch`), with bounded
    retries feeding exact validation errors back to the model.
  - Clean offline/no-LLM degradation: returns the deterministic `SpecIR` unchanged
    with explicit diagnostic metadata.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field, ValidationError

from rtlgen.spec_ir import (
    BehavioralRule,
    BlockNode,
    CommandSpec,
    ConnectionEdge,
    PortSpec,
    SpecIR,
    TimingConstraint,
)

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)

LLMCallFn = Callable[[str], str]


class SpecIRPatch(BaseModel):
    """Schema-validated subset patch emitted by the LLM gap-fill extractor."""

    ports: List[PortSpec] = Field(default_factory=list)
    commands: List[CommandSpec] = Field(default_factory=list)
    timing_constraints: List[TimingConstraint] = Field(default_factory=list)
    behavioral_rules: List[BehavioralRule] = Field(default_factory=list)
    blocks: List[BlockNode] = Field(default_factory=list)
    connections: List[ConnectionEdge] = Field(default_factory=list)


def _extract_json_payload(raw: str) -> str:
    txt = (raw or "").strip()
    m = _JSON_FENCE_RE.search(txt)
    if m:
        return m.group(1).strip()
    start = txt.find("{")
    end = txt.rfind("}")
    if start != -1 and end > start:
        return txt[start : end + 1]
    return txt


def _build_gap_fill_prompt(
    ir: SpecIR,
    *,
    last_error: str = "",
) -> str:
    unmapped_lines = [
        f"### [{u.section_id or 'UNM'}] {u.title} (kind={u.kind})\n{u.excerpt}"
        for u in ir.unmapped_items
    ]
    existing_ports = [p.name for p in ir.ports]
    existing_cmds = [c.name for c in ir.commands]
    schema_hint = json.dumps(
        {
            "ports": [{"name": "sig_name", "direction": "input|output|inout", "width": 1, "active_low": False, "description": ""}],
            "commands": [{"name": "CMD", "opcode": 0, "opcode_width": 8, "direction": "read|write|read_write|mode|cmd", "description": ""}],
            "timing_constraints": [{"symbol": "TSET", "value": 30, "unit": "ns", "kind": "min", "condition": ""}],
            "behavioral_rules": [{"id": "LLM-001", "source_section": "", "trigger": "", "condition": "", "action": "", "obligation": "must", "quote": ""}],
            "blocks": [{"id": "blk_name", "kind": "custom_op", "is_top_module": False, "implementation_mode": "custom_llm", "description": ""}],
            "connections": [{"src_block": "a", "dst_block": "b", "label": "", "is_cdc": False}],
        },
        indent=2,
    )
    err_block = f"\nPREVIOUS JSON VALIDATION ERROR (fix this strictly):\n{last_error}\n" if last_error else ""
    return (
        "You are a hardware specification parser. Extract ONLY missing structured items from the unclaimed "
        "specification sections below as a single valid JSON object matching the schema. Do NOT repeat "
        "already-extracted items and do NOT output any prose outside the JSON.\n\n"
        f"MODULE: {ir.module_name}\n"
        f"ALREADY EXTRACTED PORTS: {existing_ports}\n"
        f"ALREADY EXTRACTED COMMANDS: {existing_cmds}\n"
        f"{err_block}\n"
        f"REQUIRED JSON SCHEMA:\n```json\n{schema_hint}\n```\n\n"
        "UNCLAIMED SECTIONS:\n"
        + "\n\n".join(unmapped_lines)
    )


def _merge_patch(ir: SpecIR, patch: SpecIRPatch) -> Tuple[SpecIR, Dict[str, int]]:
    """Merge validated LLM patch into `SpecIR`; deterministic entries always win."""
    merged = ir.model_copy(deep=True)
    added = {"ports": 0, "commands": 0, "timing_constraints": 0, "behavioral_rules": 0, "blocks": 0, "connections": 0}

    port_names = {p.name.lower() for p in merged.ports}
    for p in patch.ports:
        if p.name.lower() not in port_names:
            p.source = "llm_gap_fill"
            merged.ports.append(p)
            port_names.add(p.name.lower())
            added["ports"] += 1

    cmd_names = {c.name.upper() for c in merged.commands}
    for c in patch.commands:
        if c.name.upper() not in cmd_names:
            merged.commands.append(c)
            cmd_names.add(c.name.upper())
            added["commands"] += 1

    timing_keys = {(t.symbol.upper(), t.unit.lower(), t.kind) for t in merged.timing_constraints}
    for t in patch.timing_constraints:
        k = (t.symbol.upper(), t.unit.lower(), t.kind)
        if k not in timing_keys:
            merged.timing_constraints.append(t)
            timing_keys.add(k)
            added["timing_constraints"] += 1

    rule_quotes = {r.quote.strip().lower()[:80] for r in merged.behavioral_rules if r.quote.strip()}
    for r in patch.behavioral_rules:
        key = (r.quote or r.action).strip().lower()[:80]
        if key and key not in rule_quotes:
            r.source = "llm_gap_fill"
            if not r.id:
                r.id = f"LLM-{len(merged.behavioral_rules) + 1:03d}"
            merged.behavioral_rules.append(r)
            rule_quotes.add(key)
            added["behavioral_rules"] += 1

    blk_ids = {b.id.lower() for b in merged.blocks}
    for b in patch.blocks:
        if b.id.lower() not in blk_ids:
            merged.blocks.append(b)
            blk_ids.add(b.id.lower())
            added["blocks"] += 1

    edge_keys = {(e.src_block.lower(), e.dst_block.lower(), e.label.lower()) for e in merged.connections}
    for e in patch.connections:
        ek = (e.src_block.lower(), e.dst_block.lower(), e.label.lower())
        if ek not in edge_keys:
            merged.connections.append(e)
            edge_keys.add(ek)
            added["connections"] += 1

    return merged, added


def enrich_spec_ir_with_llm(
    ir: SpecIR,
    llm_call: Optional[LLMCallFn] = None,
    *,
    max_retries: int = 2,
) -> Tuple[SpecIR, Dict[str, Any]]:
    """Run schema-validated LLM gap-fill on `ir.unmapped_items`.

    Returns `(enriched_ir, report)`. Gracefully no-ops when `llm_call` is None
    or when there are no unmapped sections.
    """
    if not ir.unmapped_items:
        return ir, {"status": "skipped_no_unmapped", "attempts": 0, "added": {}}
    if llm_call is None:
        return ir, {"status": "skipped_offline", "attempts": 0, "added": {}, "unmapped_count": len(ir.unmapped_items)}

    last_err = ""
    for attempt in range(1, max(1, max_retries + 1) + 1):
        prompt = _build_gap_fill_prompt(ir, last_error=last_err)
        try:
            raw = llm_call(prompt)
            payload = _extract_json_payload(raw)
            patch = SpecIRPatch.model_validate_json(payload)
        except (ValidationError, ValueError, RuntimeError) as exc:
            last_err = str(exc)
            continue

        merged, added = _merge_patch(ir, patch)
        return merged, {
            "status": "ok",
            "attempts": attempt,
            "added": added,
            "unmapped_count": len(merged.unmapped_items),
        }

    return ir, {
        "status": "validation_failed",
        "attempts": max_retries + 1,
        "error": last_err[:400],
        "added": {},
        "unmapped_count": len(ir.unmapped_items),
    }
