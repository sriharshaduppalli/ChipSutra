"""Lightweight deterministic Specification Knowledge Graph (Spec-KG).

Pure Python (no external graph DB, zero runtime cost, < 5ms). Turns a parsed
`spec_ir` dict + raw spec text into typed nodes & edges so ChipSutra can:
  1. Catch structural issues BEFORE calling the LLM (undriven outputs,
     multi-driven outputs, reset polarity conflicts, combinational-vs-clock
     contradictions).
  2. Feed a compact 1-hop subgraph summary into `spec2rtl` prompts to reduce
     prompt-evaluation latency (TTFT) on CPU.
  3. Record JSON-safe traceability (`learning["spec_kg"]`) linking every
     requirement back to the ports it reads/writes and the clock/reset gating it.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Set

_COMB_RE = re.compile(
    r"\b(combinational(?!\s+(?:glitch|glitches|path|paths|delay|delays|loop|loops|logic)\b)|combinatorial|purely\s+comb(?:inational)?|no\s+clock|clockless|unclocked)\b",
    re.I,
)
_POS_EDGE_RE = re.compile(r"\b(posedge|rising\s+edge)\b", re.I)
_ACTIVE_LOW_RE = re.compile(r"\b(active[\s_-]*low|rst_n|reset_n|aresetn)\b", re.I)
_ACTIVE_HIGH_RE = re.compile(r"\b(active[\s_-]*high)\b", re.I)
_WRITE_VERBS_RE = re.compile(
    r"\b(drive[sn]?|set[s]?|clear[s]?|assert[s]?|deassert[s]?|output[s]?|assign[s]?|equals?|is|becomes?|latches?|updates?|increments?|decrements?|holds?|remains?)\b",
    re.I,
)


def _ident_re(name: str) -> re.Pattern[str]:
    return re.compile(rf"\b{re.escape(name)}\b")


def build_spec_kg(
    spec_ir: Optional[Dict[str, Any]],
    raw_text: str = "",
    *,
    module_name: str = "dut",
) -> Dict[str, Any]:
    """Build a deterministic Spec-KG dict from `spec_ir` and raw spec text."""
    ir = spec_ir or {}
    text = raw_text or ""
    ports = list(ir.get("ports") or [])
    clocks = [str(c) for c in (ir.get("clocks") or []) if str(c).strip()]
    resets = [str(r) for r in (ir.get("resets") or []) if str(r).strip()]
    reqs = list(ir.get("requirements") or [])

    mod_id = f"module:{module_name}"
    nodes: List[Dict[str, Any]] = [{"id": mod_id, "kind": "module", "name": module_name}]
    edges: List[Dict[str, Any]] = []

    input_names: Set[str] = set()
    output_names: Set[str] = set()
    port_patterns: Dict[str, re.Pattern[str]] = {}

    for p in ports:
        pname = str(p.get("name") or "").strip()
        if not pname:
            continue
        pdir = str(p.get("direction") or "input").lower()
        width = p.get("width") or "1"
        pid = f"port:{pname}"
        nodes.append({"id": pid, "kind": "port", "name": pname, "direction": pdir, "width": width})
        edges.append({"src": pid, "dst": mod_id, "rel": "belongs_to"})
        port_patterns[pname] = _ident_re(pname)
        if pdir in ("output", "inout"):
            output_names.add(pname)
        if pdir in ("input", "inout"):
            input_names.add(pname)

    for c in clocks:
        cid = f"clock:{c}"
        nodes.append({"id": cid, "kind": "clock", "name": c})
        edges.append({"src": cid, "dst": mod_id, "rel": "clocks"})

    for r in resets:
        rid = f"reset:{r}"
        nodes.append({"id": rid, "kind": "reset", "name": r})
        edges.append({"src": rid, "dst": mod_id, "rel": "resets"})

    output_writers: Dict[str, List[str]] = {name: [] for name in sorted(output_names)}
    for idx, req in enumerate(reqs, start=1):
        if isinstance(req, dict):
            req_id_raw = str(req.get("id") or f"REQ-{idx}")
            req_text = str(req.get("text") or req.get("description") or "").strip()
            req_line = req.get("line")
        else:
            req_id_raw = f"REQ-{idx}"
            req_text = str(req).strip()
            req_line = None

        nid = f"req:{req_id_raw}"
        node: Dict[str, Any] = {"id": nid, "kind": "requirement", "name": req_id_raw, "text": req_text}
        if req_line is not None:
            node["line"] = req_line
        nodes.append(node)

        has_write_verb = bool(_WRITE_VERBS_RE.search(req_text))
        for pname, pat in port_patterns.items():
            if not pat.search(req_text):
                continue
            pid = f"port:{pname}"
            if pname in output_names and has_write_verb:
                edges.append({"src": nid, "dst": pid, "rel": "writes"})
                output_writers[pname].append(req_id_raw)
            elif pname in input_names:
                edges.append({"src": nid, "dst": pid, "rel": "reads"})

        for c in clocks:
            if _ident_re(c).search(req_text) or _POS_EDGE_RE.search(req_text):
                edges.append({"src": nid, "dst": f"clock:{c}", "rel": "gated_by"})
        for r in resets:
            if _ident_re(r).search(req_text):
                edges.append({"src": nid, "dst": f"reset:{r}", "rel": "gated_by"})

    diagnostics: List[Dict[str, str]] = []
    if reqs:
        for out_name, writers in output_writers.items():
            if not writers:
                diagnostics.append({
                    "code": "undriven_output",
                    "severity": "warning",
                    "target": out_name,
                    "detail": f"Output `{out_name}` is not explicitly written by any extracted requirement.",
                })
            elif len(writers) > 1:
                diagnostics.append({
                    "code": "multi_req_driver",
                    "severity": "info",
                    "target": out_name,
                    "detail": f"Output `{out_name}` is written by {len(writers)} requirements ({', '.join(writers)}); combine in a single always_comb/always_ff block.",
                })

    if _ACTIVE_LOW_RE.search(text) and _ACTIVE_HIGH_RE.search(text):
        diagnostics.append({
            "code": "reset_polarity_conflict",
            "severity": "warning",
            "target": "reset",
            "detail": "Spec mentions both active-low and active-high reset polarity.",
        })

    if _COMB_RE.search(text) and (clocks or _POS_EDGE_RE.search(text)):
        diagnostics.append({
            "code": "comb_with_clock",
            "severity": "warning",
            "target": "clock",
            "detail": "Spec describes combinational behavior while also referencing a clock/edge.",
        })

    return {
        "module": module_name,
        "nodes": nodes,
        "edges": edges,
        "diagnostics": diagnostics,
    }


def spec_kg_prompt_block(kg: Optional[Dict[str, Any]], *, max_chars: int = 900) -> str:
    """Compact graph summary for `spec2rtl` prompts (keeps TTFT low on CPU)."""
    if not kg:
        return ""
    diags = kg.get("diagnostics") or []
    writes = [e for e in (kg.get("edges") or []) if e.get("rel") == "writes"]
    if not writes and not diags:
        return ""
    lines = ["Spec graph summary (single-driver discipline):"]
    by_out: Dict[str, List[str]] = {}
    for e in writes:
        out_p = str(e.get("dst") or "").removeprefix("port:")
        req_n = str(e.get("src") or "").removeprefix("req:")
        by_out.setdefault(out_p, []).append(req_n)
    for out_p, rlist in sorted(by_out.items()):
        lines.append(f"- `{out_p}` <- {', '.join(rlist)}")
    for d in diags[:4]:
        lines.append(f"- [{d['code']}] {d['detail']}")
    out = "\n".join(lines)
    return out[:max_chars]


def spec_kg_summary(kg: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """JSON-safe summary stored inside `learning["spec_kg"]`."""
    if not kg:
        return {}
    return {
        "node_count": len(kg.get("nodes") or []),
        "edge_count": len(kg.get("edges") or []),
        "diagnostics": (kg.get("diagnostics") or [])[:8],
    }
