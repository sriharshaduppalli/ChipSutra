"""Deterministic Verification Plan (vPlan) builder for ChipSutra.

Pure stdlib, 0 LLM tokens, strictly oracle-isolated:
- ``build_vplan()`` consumes only spec-derived ``Contract``, ``HSIR``, and ``invariants``.
  It NEVER accepts or inspects generated RTL.
- ``update_vplan_status()`` updates requirement statuses strictly from real EDA tool
  evidence (simulation, formal, mutation). Unrun or gap-blocked items stay honest
  (``planned`` / ``blocked_by_gap``).
- ``is_tool_of_record`` is always ``False``.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict, List, Optional

_HIGH_RISK_FAMILIES = {"D06", "D07", "D08", "D09", "D10", "D11", "D12", "D13", "D18", "D20"}
_FORMAL_FAMILIES = {"D02", "D03", "D05", "D06", "D07", "D08", "D09", "D10"}
_VERIFIED_STATUSES = {"passed", "proved", "killed"}


def _infer_methods(text: str, *, kind: str, formal_recommended: bool) -> List[str]:
    if kind == "spec_gap":
        return ["spec_clarification"]
    if kind == "ambiguity":
        return ["spec_clarification"]
    low = (text or "").lower()
    methods: List[str] = ["sim"]
    if any(k in low for k in ("always", "never", "must", "only", "after reset", "overflow", "underflow", "full", "empty", "valid", "ready", "handshake")):
        methods.append("sva")
    if formal_recommended and any(k in low for k in ("reset", "overflow", "underflow", "full", "empty", "fsm", "state", "mutex", "deadlock", "cdc", "wrap", "clamp", "saturat")):
        methods.append("formal")
    if kind == "invariant" and "sva" not in methods:
        methods.append("sva")
    return methods


def _compute_summary(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    total = len(items)
    passed = sum(1 for i in items if i["status"] in _VERIFIED_STATUSES)
    failed = sum(1 for i in items if i["status"] == "failed")
    blocked = sum(1 for i in items if i["status"] == "blocked_by_gap")
    unverified = total - passed - failed - blocked
    pct = round((passed / total) * 100.0, 1) if total else 0.0
    return {
        "total_items": total,
        "closed": passed,
        "passed": passed,
        "failed": failed,
        "blocked_by_gap": blocked,
        "unverified": max(unverified, 0),
        "completion_pct": pct,
    }


def _compute_next_actions(
    items: List[Dict[str, Any]],
    strategy: Dict[str, Any],
    *,
    sim: Optional[Dict[str, Any]] = None,
    mutation: Optional[Dict[str, Any]] = None,
    formal: Optional[Dict[str, Any]] = None,
    quality_tier: str = "Q0",
) -> List[str]:
    actions: List[str] = []
    ambs = [i for i in items if i["kind"] == "ambiguity" and i["status"] == "blocked_by_gap"]
    if ambs:
        actions.append(f"Resolve {len(ambs)} blocking ambiguity item(s) ({', '.join(i['id'] for i in ambs[:3])}) before trusting width/interface checks.")
    gaps = [i for i in items if i["kind"] == "spec_gap" and i["status"] == "blocked_by_gap"]
    if gaps:
        actions.append(f"Clarify {len(gaps)} spec gap(s) ({', '.join(i['id'] for i in gaps[:3])}) to eliminate corner-case risk.")
    if sim is None or sim.get("sim_pass") is None:
        actions.append("Run simulation with an independent spec2tb oracle to verify directed and boundary cases.")
    elif sim.get("sim_pass") is False:
        actions.append("Triage failing simulation checks (seed/waveform/cone) before advancing coverage.")
    else:
        if strategy.get("mutation_recommended") and not mutation:
            actions.append("Run mutation testing to confirm the testbench kills injected DUT bugs.")
        if strategy.get("formal_recommended") and not formal:
            actions.append("Run formal checks (SBY/Z3) on reset, boundary, and invariant properties.")
    if not actions and quality_tier in ("Q0", "Q1", "Q2"):
        actions.append(f"Add simulation, mutation, or formal evidence to move beyond {quality_tier}.")
    return actions


def build_vplan(
    contract: Any,
    hsir: Optional[Dict[str, Any]] = None,
    invariants: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Build a deterministic, oracle-isolated Verification Plan from spec artifacts only."""
    h = hsir or {}
    design_name = getattr(getattr(contract, "design", None), "name", "") or h.get("design_name") or "dut"
    fam = (h.get("design_family") or {}).get("id") or "D00"
    lvl = (h.get("hierarchy_level") or {}).get("id") or "L1"
    clocks = getattr(contract, "clocks", None) or []
    resets = getattr(contract, "resets", None) or []
    reqs = getattr(contract, "requirements", None) or []
    ambs = getattr(contract, "ambiguities", None) or []
    gaps = h.get("spec_gaps") or []

    rationale: List[str] = []
    if len(clocks) > 1:
        rationale.append("multi_clock_cdc")
    if fam in _HIGH_RISK_FAMILIES:
        rationale.append(f"high_risk_family:{fam}")
    if fam == "D05":
        rationale.append("memory_fifo_boundaries")
    if gaps:
        rationale.append(f"spec_gaps:{len(gaps)}")
    if ambs:
        rationale.append(f"ambiguities:{len(ambs)}")
    if not clocks and not resets:
        rationale.append("combinational_exhaustive_or_random")

    risk_level = "high" if (len(clocks) > 1 or fam in _HIGH_RISK_FAMILIES or len(ambs) >= 2) else (
        "medium" if (gaps or ambs or clocks) else "low"
    )
    formal_rec = bool(fam in _FORMAL_FAMILIES or len(clocks) > 1 or bool(invariants))
    mutation_rec = bool(risk_level in ("medium", "high") or len(reqs) >= 2)
    tb_style = "directed" if (not clocks and len(reqs) <= 2) else (
        "directed+constrained_random+sva" if risk_level == "high" else "directed+constrained_random"
    )

    strategy: Dict[str, Any] = {
        "tb_style": tb_style,
        "formal_recommended": formal_rec,
        "mutation_recommended": mutation_rec,
        "risk_level": risk_level,
        "rationale": rationale,
    }

    items: List[Dict[str, Any]] = []

    # 1) Baseline reset check (for sequential designs)
    if resets:
        r0 = resets[0]
        rname = getattr(r0, "name", "rst")
        rstyle = getattr(r0, "style", "sync")
        ractive = getattr(r0, "active", "low")
        items.append({
            "id": "VP-RST-001",
            "source": "contract.resets",
            "kind": "reset",
            "priority": "P0",
            "description": f"Verify {rstyle} active-{ractive} reset `{rname}` clears outputs/state cleanly with no X/Z.",
            "methods": ["sim", "sva", "formal"] if formal_rec else ["sim", "sva"],
            "status": "planned",
            "blocked_by": [],
            "evidence": {},
        })

    # 2) Trace each extracted requirement
    blocking_ids = [
        str(getattr(a, "id", "") or f"AMB-{idx + 1}")
        for idx, a in enumerate(ambs)
        if getattr(a, "blocking", False)
    ]
    for idx, req in enumerate(reqs, 1):
        rid = str(getattr(req, "id", "") or f"REQ-{idx:03d}")
        text = str(getattr(req, "text", "") or "").strip()
        if not text:
            continue
        is_blocked = bool(blocking_ids and any(k in text.lower() for k in ("width", "n-bit", "size", "depth")))
        items.append({
            "id": f"VP-REQ-{idx:03d}",
            "source": f"contract.requirements:{rid}",
            "kind": "requirement",
            "priority": "P0" if idx <= 3 else "P1",
            "description": text,
            "methods": _infer_methods(text, kind="requirement", formal_recommended=formal_rec),
            "status": "blocked_by_gap" if is_blocked else "planned",
            "blocked_by": list(blocking_ids) if is_blocked else [],
            "evidence": {},
        })

    # 3) Spec-derived invariants (SVA / formal targets)
    for idx, inv in enumerate(invariants or [], 1):
        desc = str(inv.get("description") or inv.get("summary") or inv.get("id") or f"Invariant {idx}").strip()
        items.append({
            "id": f"VP-INV-{idx:03d}",
            "source": f"spec_kg.invariants:{inv.get('id') or idx}",
            "kind": "invariant",
            "priority": "P0",
            "description": desc,
            "methods": _infer_methods(desc, kind="invariant", formal_recommended=formal_rec),
            "status": "planned",
            "blocked_by": [],
            "evidence": {},
        })

    # 4) Explicit blocking ambiguities
    for idx, amb in enumerate(ambs, 1):
        aid = str(getattr(amb, "id", "") or f"AMB-{idx}")
        q = str(getattr(amb, "question", "") or "Specification ambiguity needs clarification.").strip()
        is_blocking = bool(getattr(amb, "blocking", False))
        items.append({
            "id": f"VP-AMB-{idx:03d}",
            "source": f"contract.ambiguities:{aid}",
            "kind": "ambiguity",
            "priority": "P0" if is_blocking else "P1",
            "description": f"{aid}: {q}",
            "methods": ["spec_clarification"],
            "status": "blocked_by_gap" if is_blocking else "planned",
            "blocked_by": [aid] if is_blocking else [],
            "evidence": {},
        })

    # 5) Explicit HSIR spec gaps
    for idx, gap in enumerate(gaps, 1):
        gid = str(gap.get("id") or f"GAP-{idx}")
        q = str(gap.get("question") or gap.get("detail") or "Unspecified corner-case behavior.").strip()
        items.append({
            "id": f"VP-GAP-{idx:03d}",
            "source": f"hsir.spec_gaps:{gid}",
            "kind": "spec_gap",
            "priority": "P1",
            "description": f"{gid}: {q}",
            "methods": ["spec_clarification"],
            "status": "blocked_by_gap",
            "blocked_by": [gid],
            "evidence": {},
        })

    return {
        "version": "0.1",
        "design": design_name,
        "design_family": fam,
        "hierarchy_level": lvl,
        "is_tool_of_record": False,
        "oracle_isolated": True,
        "strategy": strategy,
        "summary": _compute_summary(items),
        "items": items,
        "next_actions": _compute_next_actions(items, strategy),
    }


def update_vplan_status(
    vplan: Dict[str, Any],
    *,
    sim: Optional[Dict[str, Any]] = None,
    mutation: Optional[Dict[str, Any]] = None,
    formal: Optional[Dict[str, Any]] = None,
    quality_tier: str = "Q0",
) -> Dict[str, Any]:
    """Update vPlan item statuses strictly from real tool evidence (never fabricated)."""
    out = deepcopy(vplan)
    items = out.get("items") or []
    sim_pass = sim.get("sim_pass") if isinstance(sim, dict) else None
    formal_status = str((formal or {}).get("status") or "").lower()
    mut_rate = (mutation or {}).get("kill_rate")
    mut_total = (mutation or {}).get("total") or 0

    for item in items:
        if item["kind"] in ("ambiguity", "spec_gap") or item["status"] == "blocked_by_gap":
            continue
        ev: Dict[str, Any] = dict(item.get("evidence") or {})
        if sim_pass is True:
            ev["sim"] = "pass"
            item["status"] = "passed"
        elif sim_pass is False:
            ev["sim"] = "fail"
            item["status"] = "failed"
        if item["kind"] == "invariant" and formal_status == "pass":
            ev["formal"] = "pass"
            item["status"] = "proved"
        elif item["kind"] == "invariant" and formal_status == "fail":
            ev["formal"] = "fail"
            item["status"] = "failed"
        if mut_total > 0 and isinstance(mut_rate, (int, float)):
            ev["mutation_kill_rate"] = mut_rate
            if mut_rate >= 0.8 and item["status"] == "passed":
                item["status"] = "killed"
        item["evidence"] = ev

    out["summary"] = _compute_summary(items)
    out["next_actions"] = _compute_next_actions(
        items,
        out.get("strategy") or {},
        sim=sim,
        mutation=mutation,
        formal=formal,
        quality_tier=quality_tier,
    )
    out["is_tool_of_record"] = False
    return out


def vplan_prompt_block(vplan: Optional[Dict[str, Any]], *, max_items: int = 12) -> str:
    """Compact prompt block for steering oracle-isolated spec2tb/SVA generation."""
    if not vplan or not vplan.get("items"):
        return ""
    st = vplan.get("strategy") or {}
    lines = [
        f"VPLAN STRATEGY: tb_style={st.get('tb_style', 'directed')}, risk={st.get('risk_level', 'low')}, "
        f"formal={st.get('formal_recommended', False)}, mutation={st.get('mutation_recommended', False)}",
        "Tag each test/assertion with `// Covers: <ID>` for these spec-only items:",
    ]
    open_items = [i for i in vplan["items"] if i.get("kind") in ("reset", "requirement", "invariant")]
    for it in open_items[:max_items]:
        methods = ",".join(it.get("methods") or [])
        lines.append(f"- {it['id']} [{methods}]: {it['description']}")
    blocked = [i for i in vplan["items"] if i.get("status") == "blocked_by_gap"]
    if blocked:
        lines.append("BLOCKED BY SPEC GAP/AMBIGUITY (do not assume; flag or guard):")
        for it in blocked[:6]:
            lines.append(f"- {it['id']}: {it['description']}")
    return "\n".join(lines)


def vplan_trace_header(vplan: Optional[Dict[str, Any]], *, max_items: int = 16) -> str:
    """Render a SystemVerilog comment header mapping spec2tb back to vPlan IDs."""
    if not vplan or not vplan.get("items"):
        return ""
    st = vplan.get("strategy") or {}
    lines = [
        f"// vPlan v{vplan.get('version', '0.1')} ({vplan.get('design', 'dut')}) | "
        f"strategy={st.get('tb_style', 'directed')} | risk={st.get('risk_level', 'low')} | "
        "tool_of_record=false",
    ]
    for it in (vplan.get("items") or [])[:max_items]:
        if it.get("kind") in ("reset", "requirement", "invariant"):
            lines.append(f"// Covers: {it['id']} ({','.join(it.get('methods') or [])})")
        elif it.get("status") == "blocked_by_gap":
            lines.append(f"// Blocked: {it['id']}")
    return "\n".join(lines) + "\n"


def vplan_to_markdown(vplan: Dict[str, Any]) -> str:
    """Export a vPlan as a review-ready Markdown traceability matrix."""
    s = vplan.get("summary") or {}
    st = vplan.get("strategy") or {}
    lines = [
        f"# Verification Plan — `{vplan.get('design', 'dut')}`",
        "",
        f"- **Design Family / Level:** `{vplan.get('design_family', 'D00')}` / `{vplan.get('hierarchy_level', 'L1')}`",
        f"- **TB Strategy:** `{st.get('tb_style', 'directed')}` | **Risk:** `{st.get('risk_level', 'low')}` | **Formal:** `{st.get('formal_recommended', False)}` | **Mutation:** `{st.get('mutation_recommended', False)}`",
        f"- **Completion:** `{s.get('completion_pct', 0.0)}%` ({s.get('passed', 0)}/{s.get('total_items', 0)} verified, {s.get('blocked_by_gap', 0)} blocked, {s.get('failed', 0)} failed)",
        "- **Tool of Record:** `false` (OSS EDA honesty gate)",
        "",
        "| ID | Kind | Priority | Status | Methods | Description |",
        "|---|---|---|---|---|---|",
    ]
    for it in vplan.get("items") or []:
        methods = ", ".join(it.get("methods") or [])
        desc = str(it.get("description") or "").replace("|", "\\|").replace("\n", " ")
        lines.append(f"| `{it['id']}` | `{it['kind']}` | `{it['priority']}` | `{it['status']}` | `{methods}` | {desc} |")
    nxt = vplan.get("next_actions") or []
    if nxt:
        lines.extend(["", "## Next Actions"])
        lines.extend(f"- {a}" for a in nxt)
    return "\n".join(lines) + "\n"
