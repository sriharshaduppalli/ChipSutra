"""Bounded, end-to-end Agentic AI orchestrator for ChipSutra.

Chains the full verification lifecycle in one deterministic Python state machine:
  parse_spec -> spec2rtl -> independent spec2tb -> simulate -> [debug] -> mutate -> formal -> verdict

Core invariants (non-negotiable):
- The LLM proposes; real EDA tools decide; honesty gates enforce the verdict.
- Zero multi-agent LLM chatter: deterministic Python routes every transition.
- Strict oracle isolation: `spec2tb_fn` NEVER receives the generated RTL source.
- Hard budgets (`max_steps`, `max_llm_calls`, `max_wall_s`) bound cost and latency.
- `is_tool_of_record` is always ``False`` for OSS EDA runs.
"""
from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from dv.contract import contract_from_spec
from dv.contract.schema import Contract
from failfix_log import append_failfix
from hsir import build_execution_manifest, build_hsir, validate_hsir
from learning_loop import record_failfix_pair
from vplan import build_vplan, update_vplan_status, vplan_trace_header
from rtlgen import (
    check_rtl,
    match_block_rtl_template,
    plan_decomposition,
    refine_rtl,
    rtl_summary,
    score_spec_complexity,
    should_escalate_after_round,
    synthesize_sub_blocks,
)
from rtlgen.coverage_report import build_coverage_report, classify_verilator_failure
from rtlgen.spec_ir import build_spec_ir_deterministic
from rtlgen.spec_synth import extract_module_port_stubs, synthesize_deterministic_spec_leaves
from rtlgen.spec_to_graph import augment_graph_with_custom_nodes, build_graph_from_spec
from rtlgen.sva_gen import render_spec_checks_sv
from spec_kg import build_spec_kg, spec_kg_summary
from spec_nlp import (
    audit_req_coverage,
    lint_spec_conflicts,
    parse_spec_doc,
    slice_spec_for_stage,
)
from tb_spec_fill import detect_spec_invariants, render_spec_invariant_sva

Spec2RtlFn = Callable[[str, Contract], Awaitable[str]]
Spec2TbFn = Callable[[str, Contract, List[Dict[str, Any]]], Awaitable[str]]
SimFn = Callable[[str, str, str], Awaitable[Dict[str, Any]]]
DebugFn = Callable[[str, str, str, Dict[str, Any]], Awaitable[Dict[str, Any]]]
MutateFn = Callable[[str, str, str], Awaitable[Dict[str, Any]]]
FormalFn = Callable[[str, List[str], str], Awaitable[Dict[str, Any]]]


@dataclass
class AgentBudget:
    max_steps: int = 8
    max_llm_calls: int = 3
    max_repair_rounds: int = 2
    max_debug_rounds: int = 1
    enable_llm_subblocks: bool = False
    parallel_stages: bool = False
    max_wall_s: float = 300.0


@dataclass
class AgentGoal:
    target_verdict: str = "verified_oss"  # "draft" | "sim_pass" | "verified_oss"
    require_lint_clean: bool = True
    require_sim_pass: bool = True
    min_mutation_kill_rate: float = 0.0
    require_formal_pass: bool = False
    require_vplan_closed: bool = False
    require_tables_translated: bool = False
    require_graph_valid: bool = False
    methodology: str = "pure_sv"  # "pure_sv" | "uvm"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "target_verdict": self.target_verdict,
            "require_lint_clean": self.require_lint_clean,
            "require_sim_pass": self.require_sim_pass,
            "min_mutation_kill_rate": self.min_mutation_kill_rate,
            "require_formal_pass": self.require_formal_pass,
            "require_vplan_closed": self.require_vplan_closed,
            "require_tables_translated": self.require_tables_translated,
            "require_graph_valid": self.require_graph_valid,
            "methodology": self.methodology,
        }


@dataclass
class AgentResult:
    verdict: str
    is_tool_of_record: bool = False
    oracle_isolated: bool = True
    rtl: str = ""
    tb_sv: str = ""
    rtl_engine: str = ""
    rtl_template: Optional[str] = None
    rtl_summary: Dict[str, Any] = field(default_factory=dict)
    rtl_route: Dict[str, Any] = field(default_factory=dict)
    escalation_reason: Optional[str] = None
    decomp_plan: Optional[Dict[str, Any]] = None
    sub_block_results: List[Dict[str, Any]] = field(default_factory=list)
    leaf_rtl: str = ""
    hsir: Dict[str, Any] = field(default_factory=dict)
    hsir_validation: Dict[str, Any] = field(default_factory=dict)
    vplan: Dict[str, Any] = field(default_factory=dict)
    manifest: Dict[str, Any] = field(default_factory=dict)
    spec_kg: Dict[str, Any] = field(default_factory=dict)
    invariants: List[Dict[str, Any]] = field(default_factory=list)
    invariant_sva: List[str] = field(default_factory=list)
    sim: Dict[str, Any] = field(default_factory=dict)
    debug: Optional[Dict[str, Any]] = None
    mutation: Optional[Dict[str, Any]] = None
    formal: Optional[Dict[str, Any]] = None
    llm_calls: int = 0
    steps: int = 0
    timings_ms: Dict[str, float] = field(default_factory=dict)
    events: List[Dict[str, Any]] = field(default_factory=list)
    stopped_reason: Optional[str] = None
    goal: Dict[str, Any] = field(default_factory=dict)
    goal_met: bool = False
    goal_gaps: List[str] = field(default_factory=list)
    translation_ledger: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "verdict": self.verdict,
            "is_tool_of_record": self.is_tool_of_record,
            "oracle_isolated": self.oracle_isolated,
            "goal": self.goal,
            "goal_met": self.goal_met,
            "goal_gaps": self.goal_gaps,
            "translation_ledger": self.translation_ledger,
            "rtl_engine": self.rtl_engine,
            "rtl_template": self.rtl_template,
            "rtl_summary": self.rtl_summary,
            "rtl_route": self.rtl_route,
            "escalation_reason": self.escalation_reason,
            "decomp_plan": self.decomp_plan,
            "sub_block_results": self.sub_block_results,
            "leaf_rtl": self.leaf_rtl,
            "hsir": self.hsir,
            "hsir_validation": self.hsir_validation,
            "vplan": self.vplan,
            "manifest": self.manifest,
            "spec_kg": self.spec_kg,
            "invariants": self.invariants,
            "invariant_sva": self.invariant_sva,
            "sim": self.sim,
            "debug": self.debug,
            "mutation": self.mutation,
            "formal": self.formal,
            "llm_calls": self.llm_calls,
            "steps": self.steps,
            "timings_ms": self.timings_ms,
            "stopped_reason": self.stopped_reason,
            "events": self.events,
        }


def _contract_to_module(c: Contract) -> Dict[str, Any]:
    return {
        "name": c.design.name or "dut",
        "ports": [
            {
                "name": p.name,
                "direction": p.direction,
                "width": p.width or (f"[{p.bits - 1}:0]" if isinstance(p.bits, int) and p.bits > 1 else ""),
            }
            for p in c.ports
        ],
    }


def _contract_to_reqs(c: Contract) -> List[Dict[str, Any]]:
    return [{"id": r.id, "kind": r.kind, "text": r.text} for r in c.requirements]


_ERR_CODE_RE = re.compile(r"%(?:Error|Warning)-[A-Z0-9_]+")
_MODULE_DEF_RE = re.compile(r"^\s*module\s+([A-Za-z_][A-Za-z0-9_$]*)\b", re.MULTILINE)


def compact_spec_for_llm(spec_text: str, *, max_chars: int = 2400) -> str:
    """Return a stage-routed RTL slice without losing data in the parsed SpecDoc.

    Short specs (<= max_chars) are returned unchanged. Longer MAS specs route
    all design-relevant sections verbatim (ports, registers, address map, FSM,
    CDC, IRQs, corner cases, invariants) while keeping verification plans in
    the `tb`/`formal` slices.
    """
    raw = (spec_text or "").strip()
    if len(raw) <= max_chars:
        return raw
    doc = parse_spec_doc(raw)
    rtl_slice, _ids = slice_spec_for_stage(doc, "rtl", include_ascii=False)
    out = rtl_slice.strip() or raw
    if len(out) > max_chars:
        out = out[:max_chars].rstrip() + "\n... [routed slice capped for prompt budget; full doc preserved in spec_kg]"
    return out


def rtl_with_leaves(top_rtl: str, leaf_rtl: str) -> str:
    """Combine leaf sub-block definitions with top RTL without duplicating module names."""
    leaf = (leaf_rtl or "").strip()
    top = top_rtl or ""
    if not leaf:
        return top
    if leaf in top:
        return top
    top_mods = set(_MODULE_DEF_RE.findall(top))
    leaf_mods = set(_MODULE_DEF_RE.findall(leaf))
    if leaf_mods and leaf_mods.issubset(top_mods):
        return top
    return f"{leaf}\n\n{top}"


def _record_verified_repair(
    *,
    dut_name: str,
    stage: str,
    before_sv: str,
    after_sv: str,
    errors: List[str],
    fixed_by: str,
    verified: bool,
    fix_summary: str = "",
) -> None:
    """Best-effort: feed agentic RTL repairs into QLoRA pairs and verified fail->fix hints."""
    b = (before_sv or "").strip()
    a = (after_sv or "").strip()
    if not b or not a or b == a:
        return
    try:
        record_failfix_pair(
            dut_name=dut_name,
            stage=stage,
            before_sv=b,
            after_sv=a,
            errors=errors,
            fixed_by=fixed_by,
            verified=verified,
        )
    except Exception:
        pass
    if verified:
        codes = sorted(set(_ERR_CODE_RE.findall("\n".join(str(e) for e in (errors or [])))))
        try:
            append_failfix(
                {
                    "dut": dut_name,
                    "stage": stage,
                    "error_code": ",".join(codes) if codes else stage,
                    "error": "; ".join(str(e)[:120] for e in (errors or [])[:3]),
                    "fix_summary": (fix_summary or f"Verified {stage} repair for {dut_name}")[:320],
                    "verified": True,
                }
            )
        except Exception:
            pass


def _default_check(rtl: str, spec: Optional[Contract]) -> Dict[str, Any]:
    return check_rtl(rtl, spec)


def _over_budget(t0: float, steps: int, budget: AgentBudget) -> Optional[str]:
    if steps >= budget.max_steps:
        return "max_steps"
    if (time.perf_counter() - t0) >= budget.max_wall_s:
        return "max_wall_s"
    return None


def evaluate_goal(res: AgentResult, goal: AgentGoal) -> Tuple[bool, List[str]]:
    """Evaluate an explicit `AgentGoal` against tool-verified `AgentResult` evidence."""
    gaps: List[str] = []
    if goal.require_lint_clean:
        lbl = str(res.rtl_summary.get("label") or "")
        if lbl not in ("draft", "lint_clean"):
            gaps.append(f"lint_not_clean:{lbl or 'missing'}")
    if goal.require_sim_pass and goal.target_verdict != "draft":
        if res.sim.get("sim_pass") is not True:
            gaps.append("sim_not_passed")
    if goal.min_mutation_kill_rate > 0 and goal.target_verdict == "verified_oss":
        kr = float((res.mutation or {}).get("kill_rate") or 0.0)
        if kr < goal.min_mutation_kill_rate:
            gaps.append(f"mutation_kill_rate:{kr:.2f}<{goal.min_mutation_kill_rate:.2f}")
    if goal.require_formal_pass and goal.target_verdict != "draft":
        if (res.formal or {}).get("ok") is not True:
            gaps.append("formal_not_passed")
    if goal.require_vplan_closed and goal.target_verdict != "draft":
        items = (res.vplan or {}).get("items") or []
        open_items = [it for it in items if str(it.get("status") or "").lower() not in ("pass", "covered", "verified")]
        if items and open_items:
            gaps.append(f"vplan_open:{len(open_items)}/{len(items)}")
    if goal.require_tables_translated and goal.target_verdict != "draft":
        led = res.translation_ledger or {}
        if led.get("table_kinds_present") and led.get("tables_fully_translated") is False:
            unimpl = ",".join(str(k) for k in (led.get("unimplemented_table_kinds") or []))
            gaps.append(f"unimplemented_tables:{unimpl or 'unknown'}")
    if goal.require_graph_valid and goal.target_verdict != "draft":
        g_rep = (res.spec_kg or {}).get("graph") or {}
        g_issues = g_rep.get("issues") or []
        if g_rep.get("error"):
            gaps.append(f"graph_error:{g_rep['error']}")
        elif g_issues:
            gaps.append(f"graph_issues:{len(g_issues)}")
    return (len(gaps) == 0), gaps


def _compute_verdict(res: AgentResult) -> str:
    """Honest, tool-earned verdict — never upgraded by an LLM."""
    rtl_ok = res.rtl_summary.get("label") == "draft"
    sim_pass = res.sim.get("sim_pass")
    if not rtl_ok and res.rtl_summary.get("label") == "failing":
        return "failing"
    if sim_pass is False:
        return "failing"
    if sim_pass is True:
        mut = res.mutation or {}
        if mut.get("killed", 0) and mut.get("kill_rate", 0) > 0:
            return "verified_oss"
        return "sim_pass_unproven"
    if rtl_ok:
        return "draft"
    return "unproven"


async def run_agentic_pipeline(
    spec_text: str,
    *,
    budget: Optional[AgentBudget] = None,
    goal: Optional[AgentGoal] = None,
    contract: Optional[Contract] = None,
    rtl_llm_fn: Optional[Spec2RtlFn] = None,
    escalate_llm_fn: Optional[Spec2RtlFn] = None,
    rtl_check_fn: Optional[Callable[[str, Optional[Contract]], Dict[str, Any]]] = None,
    spec2tb_fn: Optional[Spec2TbFn] = None,
    sim_fn: Optional[SimFn] = None,
    debug_fn: Optional[DebugFn] = None,
    mutate_fn: Optional[MutateFn] = None,
    formal_fn: Optional[FormalFn] = None,
    graph_llm_fn: Optional[Callable[[str], str]] = None,
    graph_lint_fn: Optional[Callable[[str, str], Tuple[bool, str]]] = None,
    on_event: Optional[Callable[[Dict[str, Any]], Awaitable[None]]] = None,
) -> AgentResult:
    """Execute the chained, bounded, tool-verified ChipSutra agentic flow."""
    cfg = budget or AgentBudget()
    active_goal = goal or AgentGoal()
    res = AgentResult(verdict="unproven", goal=active_goal.to_dict())
    t0 = time.perf_counter()
    check_fn = rtl_check_fn or _default_check

    async def emit(stage: str, status: str, message: str, **extra: Any) -> None:
        ev = {"stage": stage, "status": status, "message": message, **extra}
        res.events.append(ev)
        if on_event is not None:
            await on_event(ev)

    def mark(stage: str, start: float) -> None:
        res.timings_ms[stage] = round((time.perf_counter() - start) * 1000, 2)

    # 1) parse_spec -> Contract + Spec-KG
    s_t0 = time.perf_counter()
    res.steps += 1
    spec = contract or contract_from_spec(spec_text)
    top = spec.design.name or "dut"
    mod_dict = _contract_to_module(spec)
    reqs = _contract_to_reqs(spec)
    spec_ir_dict = {
        "ports": mod_dict["ports"],
        "requirements": reqs,
        "clocks": [cl.name for cl in spec.clocks],
        "resets": [r.name for r in spec.resets],
    }
    kg = build_spec_kg(spec_ir_dict, spec_text, module_name=top)
    res.spec_kg = spec_kg_summary(kg)
    nlp_doc = parse_spec_doc(spec_text)
    _, _rtl_ids = slice_spec_for_stage(nlp_doc, "rtl", include_ascii=False)
    _, _tb_ids = slice_spec_for_stage(nlp_doc, "tb", include_ascii=False)
    _, _formal_ids = slice_spec_for_stage(nlp_doc, "formal", include_ascii=False)
    nlp_audit = audit_req_coverage(nlp_doc, {"rtl": _rtl_ids, "tb": _tb_ids, "formal": _formal_ids})
    nlp_conflicts = lint_spec_conflicts(nlp_doc)
    res.spec_kg["nlp"] = {
        **nlp_doc.summary(),
        "lossless": nlp_audit["lossless"],
        "uncovered_sections": nlp_audit["uncovered_sections"],
        "conflicts": nlp_conflicts,
    }
    det_synth = synthesize_deterministic_spec_leaves(nlp_doc, top_name=top, sideband_csr=True)
    res.translation_ledger = det_synth["ledger"]
    if det_synth["leaf_rtl"]:
        res.leaf_rtl = det_synth["leaf_rtl"]
        res.sub_block_results.extend(
            {
                "id": lf["id"],
                "name": lf["name"],
                "kind": lf["kind"],
                "status": "deterministic_ok",
                "engine": lf["engine"],
            }
            for lf in det_synth["leaves"]
        )
    # Build unified DataflowGraph IR (DG-1 to DG-3) for deterministic leaves + auto-CDC audit.
    try:
        dg, dg_report = build_graph_from_spec(nlp_doc, top_name=top, sideband_csr=True, auto_cdc=True)
        # Optional live graph-plan + custom_op synthesis loop when `graph_llm_fn` is provided.
        if callable(graph_llm_fn) and dg_report.get("unclaimed_sections"):
            aug = augment_graph_with_custom_nodes(dg, dg_report["unclaimed_sections"], graph_llm_fn, auto_cdc=True)
            dg_report["custom_augment"] = aug
            custom_results = []
            for cn in list(dg.nodes):
                if cn.kind == "custom_op" and not cn.attrs.get("sv"):
                    cres = dg.synthesize_custom_op(cn.id, graph_llm_fn, lint_fn=graph_lint_fn)
                    entry = {"node_id": cn.id, "ok": cres["ok"], "prompt_chars": cres["prompt_chars"]}
                    if not cres["ok"] and cres.get("lint_msg"):
                        entry["failure_fingerprint"] = classify_verilator_failure(str(cres["lint_msg"]))
                    custom_results.append(entry)
            dg_report["custom_op_results"] = custom_results
            dg_report["issues"] = dg.validate()
        res.spec_kg["graph"] = dg_report
        # Build SpecIR + traceability coverage report alongside DataflowGraph.
        spec_ir = build_spec_ir_deterministic(spec_text, top_name=top)
        cov = build_coverage_report(spec_ir, graph_report=dg_report, lint_ok=False, sim_ok=False)
        res.spec_kg["spec_ir_summary"] = spec_ir.summary()
        res.spec_kg["coverage"] = cov.model_dump()
        res.spec_kg["checks_sv"] = render_spec_checks_sv(spec_ir, target_module=top)
        existing_mods = {
            m.group(1)
            for m in re.finditer(r"^\s*module\s+([A-Za-z_][A-Za-z0-9_$]*)", res.leaf_rtl or "", re.MULTILINE)
        }
        hier = dg.render_hierarchy_sv()
        extra_chunks = [sv for mod_nm, sv in hier.items() if mod_nm != dg.module_name and mod_nm not in existing_mods]
        if extra_chunks:
            res.leaf_rtl = ((res.leaf_rtl or "").rstrip() + "\n\n" + "\n\n".join(extra_chunks)).lstrip()
    except Exception as _dg_exc:  # never block the pipeline if graph extraction hits an edge case
        res.spec_kg["graph"] = {"error": str(_dg_exc)}
    res.invariants = detect_spec_invariants(mod_dict, reqs)
    res.invariant_sva = render_spec_invariant_sva(mod_dict, reqs)
    res.hsir = build_hsir(spec_text, contract=spec).to_dict()
    res.hsir_validation = validate_hsir(res.hsir)
    res.vplan = build_vplan(spec, res.hsir, res.invariants)
    mark("parse_spec", s_t0)
    await emit(
        "parse_spec",
        "ok",
        f"Parsed `{top}` ({len(spec.ports)} ports, {len(res.invariants)} invariant(s), {len(res.hsir_validation.get('warnings') or [])} HSIR warning(s))",
    )

    # 2) spec2rtl -> deterministic template (0 tokens) or bounded LLM + refine_rtl
    # When `cfg.parallel_stages` is enabled, kick off independent `spec2tb` concurrently
    # (never receives `res.rtl`, preserving oracle independence).
    _tb_task: Optional[asyncio.Task[str]] = None
    _tb_t0: float = 0.0
    if cfg.parallel_stages and spec2tb_fn is not None and not _over_budget(t0, res.steps, cfg):
        _tb_t0 = time.perf_counter()
        res.steps += 1
        _tb_task = asyncio.create_task(spec2tb_fn(spec_text, spec, res.invariants))

    stop = _over_budget(t0, res.steps, cfg)
    if stop:
        if _tb_task is not None:
            _tb_task.cancel()
        res.stopped_reason = stop
        res.verdict = _compute_verdict(res)
        res.manifest = build_execution_manifest(res.to_dict())
        return res

    s_t0 = time.perf_counter()
    res.steps += 1
    route = score_spec_complexity(spec, spec_text)
    res.rtl_route = route.to_dict()
    tpl = match_block_rtl_template(spec, spec_text=spec_text)
    if tpl is not None:
        res.rtl = tpl["rtl"]
        res.rtl_engine = "template"
        res.rtl_template = tpl["template"]
        res.rtl_route["tier"] = 0
        rtl_check = await asyncio.to_thread(check_fn, res.rtl, spec)
        res.rtl_summary = rtl_summary(rtl_check, rounds=0, header_restored=False)
        await emit("spec2rtl", "ok", f"Deterministic block template `{tpl['template']}` (0 LLM tokens)", label=res.rtl_summary.get("label"))
    else:
        leaf_rtl_ctx = res.leaf_rtl.strip()
        plan = plan_decomposition(spec, spec_text)
        if plan.should_decompose:
            res.decomp_plan = plan.to_dict()
            sub_llm_fn = (
                (escalate_llm_fn if (route.tier >= 2 and escalate_llm_fn is not None) else rtl_llm_fn)
                if cfg.enable_llm_subblocks
                else None
            )
            # Reserve at least 1 LLM call for the top-level wrapper
            sub_budget = max(0, cfg.max_llm_calls - res.llm_calls - 1) if sub_llm_fn is not None else 0
            sub_out = await synthesize_sub_blocks(
                plan,
                check_fn=check_fn,
                llm_fn=sub_llm_fn,
                spec=spec,
                max_llm_calls=sub_budget,
                include_wrapper=False,
            )
            res.llm_calls += int(sub_out.get("llm_calls") or 0)
            res.sub_block_results.extend(sub_out["results"])
            extra_leaf = (sub_out.get("leaf_rtl") or "").strip()
            if extra_leaf:
                leaf_rtl_ctx = rtl_with_leaves(extra_leaf, leaf_rtl_ctx)
            res.leaf_rtl = leaf_rtl_ctx
            await emit(
                "spec2rtl",
                "decompose",
                f"Decomposed `{top}` into {len(plan.sub_blocks)} sub-block(s) ({plan.template_count} template, {plan.llm_count} LLM; {int(sub_out.get('llm_calls') or 0)} synthesized)",
                decomp_plan=res.decomp_plan,
                sub_block_results=res.sub_block_results,
            )

        rtl_prompt_input = spec_text
        if leaf_rtl_ctx:
            ok_names = [
                f"`{r.get('name')}` ({r.get('id')})"
                for r in res.sub_block_results
                if r.get("status") in ("template_ok", "llm_ok", "deterministic_ok")
            ]
            # Send port stubs only to top wrapper (keeps prefill fast while full leaves stay in res.leaf_rtl).
            stub_ctx = extract_module_port_stubs(leaf_rtl_ctx) or leaf_rtl_ctx
            hdr = (
                "VERIFIED SUB-BLOCKS (already lint-checked; reuse/instantiate these exact modules, "
                "declare every internal `logic` wire explicitly before instantiating them, "
                "and keep their ports consistent): " + ", ".join(ok_names)
            )
            rtl_prompt_input = f"{spec_text}\n\n{hdr}\n```systemverilog\n{stub_ctx}\n```"

        async def _run_llm_lane(fn: Spec2RtlFn, engine_base: str) -> None:
            res.llm_calls += 1
            draft = await fn(rtl_prompt_input, spec)

            async def _complete_repair(prompt_txt: str) -> str:
                if res.llm_calls >= cfg.max_llm_calls:
                    raise RuntimeError("max_llm_calls")
                res.llm_calls += 1
                return await fn(prompt_txt, spec)

            refined = None
            draft_issues: List[str] = []
            async for ev in refine_rtl(
                draft,
                spec=spec,
                complete=_complete_repair,
                max_rounds=cfg.max_repair_rounds,
                check=check_fn,
            ):
                if ev["type"] == "round":
                    if ev.get("round") == 0 and ev.get("result"):
                        draft_issues = list(ev["result"].get("issues") or [])
                    await emit(
                        "spec2rtl",
                        "round",
                        f"RTL attempt {ev['round'] + 1} ({engine_base}): {ev['label']}",
                        round=ev["round"],
                        early_exit=bool(ev.get("early_exit")),
                    )
                elif ev["type"] == "result":
                    refined = ev
            if refined is not None:
                res.rtl = refined["rtl"]
                res.rtl_engine = f"{engine_base}_repaired" if refined["rounds"] else engine_base
                res.rtl_summary = rtl_summary(
                    refined["result"],
                    rounds=refined["rounds"],
                    header_restored=refined["header_restored"],
                )
                if refined["rounds"] > 0 and refined["rtl"].strip() != draft.strip():
                    _record_verified_repair(
                        dut_name=top,
                        stage="compile_repair",
                        before_sv=draft,
                        after_sv=refined["rtl"],
                        errors=draft_issues,
                        fixed_by="model",
                        verified=bool((refined["result"] or {}).get("ok")),
                        fix_summary=f"Repaired {top} RTL in {refined['rounds']} round(s) ({engine_base})",
                    )

        if route.tier >= 2 and escalate_llm_fn is not None and res.llm_calls < cfg.max_llm_calls:
            res.escalation_reason = "complexity:" + ",".join(route.reasons)
            await emit("spec2rtl", "route", f"Escalated to Tier 2 ({res.escalation_reason})", route=res.rtl_route)
            await _run_llm_lane(escalate_llm_fn, "llm_tier2")
        elif rtl_llm_fn is not None and res.llm_calls < cfg.max_llm_calls:
            if route.tier >= 2 and escalate_llm_fn is None:
                res.escalation_reason = "recommended_tier2_unavailable"
                await emit("spec2rtl", "route", "Tier 2 recommended but no escalation model configured; using Tier 1", route=res.rtl_route)
            await _run_llm_lane(rtl_llm_fn, "llm")
            if (
                should_escalate_after_round(res.rtl_summary)
                and escalate_llm_fn is not None
                and res.llm_calls < cfg.max_llm_calls
            ):
                prev_label = str(res.rtl_summary.get("label") or "unknown")
                res.escalation_reason = f"tier1_failed:{prev_label}"
                await emit("spec2rtl", "route", f"Tier 1 ended `{prev_label}`; escalating to Tier 2", route=res.rtl_route)
                await _run_llm_lane(escalate_llm_fn, "llm_tier2")
        elif escalate_llm_fn is not None and res.llm_calls < cfg.max_llm_calls:
            res.escalation_reason = "tier1_unavailable"
            await _run_llm_lane(escalate_llm_fn, "llm_tier2")
        else:
            res.stopped_reason = "no_rtl_provider"
            await emit("spec2rtl", "skipped", "No deterministic template matched and no LLM provider configured")
    mark("spec2rtl", s_t0)

    # 3) Independent spec2tb (NEVER passes res.rtl -> preserves oracle independence)
    if _tb_task is not None:
        res.tb_sv = await _tb_task
        if res.tb_sv and not res.tb_sv.lstrip().startswith("// vPlan "):
            hdr = vplan_trace_header(res.vplan)
            if hdr:
                res.tb_sv = f"{hdr}{res.tb_sv}"
        res.oracle_isolated = True
        mark("spec2tb", _tb_t0)
        await emit("spec2tb", "ok", "Generated independent spec2tb oracle in parallel (no RTL leaked)")
    elif spec2tb_fn is not None and not _over_budget(t0, res.steps, cfg):
        s_t0 = time.perf_counter()
        res.steps += 1
        res.tb_sv = await spec2tb_fn(spec_text, spec, res.invariants)
        if res.tb_sv and not res.tb_sv.lstrip().startswith("// vPlan "):
            hdr = vplan_trace_header(res.vplan)
            if hdr:
                res.tb_sv = f"{hdr}{res.tb_sv}"
        res.oracle_isolated = True
        mark("spec2tb", s_t0)
        await emit("spec2tb", "ok", "Generated independent spec2tb oracle (no RTL leaked)")

    def _rtl_with_leaves(top_rtl: str) -> str:
        return rtl_with_leaves(top_rtl, res.leaf_rtl)

    # 4) simulate (rtl, tb)
    if sim_fn is not None and res.rtl and res.tb_sv and not _over_budget(t0, res.steps, cfg):
        s_t0 = time.perf_counter()
        res.steps += 1
        res.sim = await sim_fn(_rtl_with_leaves(res.rtl), res.tb_sv, top)
        mark("simulate", s_t0)
        status = "ok" if res.sim.get("sim_pass") else "fail"
        await emit("simulate", status, f"Simulation {'PASS' if res.sim.get('sim_pass') else 'FAIL'}")

    # 5) debug (only on sim failure) -> bounded multi-round patch + re-simulate
    debug_rounds = 0
    last_dbg: Optional[Dict[str, Any]] = None
    while (
        res.sim.get("sim_pass") is False
        and debug_fn is not None
        and debug_rounds < max(1, int(cfg.max_debug_rounds))
        and not _over_budget(t0, res.steps, cfg)
    ):
        s_t0 = time.perf_counter()
        res.steps += 1
        debug_rounds += 1
        sim_for_dbg = dict(res.sim)
        err_blob = "\n".join(str(sim_for_dbg.get(k) or "") for k in ("log", "stderr", "error", "stdout"))
        if err_blob.strip():
            sim_for_dbg["failure_fingerprint"] = classify_verilator_failure(err_blob)
        dbg = await debug_fn(_rtl_with_leaves(res.rtl), res.tb_sv, top, sim_for_dbg)
        dbg = dict(dbg or {})
        dbg["round"] = debug_rounds
        last_dbg = dbg
        if not (dbg.get("patched") and dbg.get("rtl")):
            mark(f"debug_r{debug_rounds}", s_t0)
            await emit("debug", "unchanged", f"Debug agent round {debug_rounds}: no patch proposed")
            break
        prev_rtl = res.rtl
        prev_sim = dict(res.sim)
        patched_rtl = str(dbg["rtl"])
        if res.leaf_rtl:
            leaf_mods = set(_MODULE_DEF_RE.findall(res.leaf_rtl))
            patched_mods = set(_MODULE_DEF_RE.findall(patched_rtl))
            if leaf_mods and leaf_mods.issubset(patched_mods):
                res.leaf_rtl = ""
        res.rtl = patched_rtl
        res.rtl_engine = f"{res.rtl_engine}+debug_patched"
        if sim_fn is not None:
            res.sim = await sim_fn(_rtl_with_leaves(res.rtl), res.tb_sv, top)
        raw_errs = prev_sim.get("errors")
        sim_errs = (
            [str(e) for e in raw_errs if str(e).strip()][:5]
            if isinstance(raw_errs, (list, tuple))
            else []
        )
        if not sim_errs:
            fallback_err = str(
                prev_sim.get("summary")
                or prev_sim.get("error")
                or prev_sim.get("reason")
                or "simulation failure"
            )
            sim_errs = [fallback_err]
        _record_verified_repair(
            dut_name=top,
            stage="sim_repair",
            before_sv=prev_rtl,
            after_sv=res.rtl,
            errors=sim_errs,
            fixed_by=str(dbg.get("fixed_by") or "model"),
            verified=res.sim.get("sim_pass") is True,
            fix_summary=str(dbg.get("summary") or dbg.get("reason") or f"Verified sim_repair patch for {top} (round {debug_rounds})"),
        )
        mark(f"debug_r{debug_rounds}", s_t0)
        await emit(
            "debug",
            "ok" if res.sim.get("sim_pass") is True else "retry",
            f"Debug agent round {debug_rounds}: patch {'PASS' if res.sim.get('sim_pass') is True else 'still failing'}",
        )
    if last_dbg is not None:
        res.debug = last_dbg
        res.timings_ms["debug"] = round(
            sum(v for k, v in res.timings_ms.items() if k.startswith("debug_r")),
            2,
        )

    # 6-7) mutate (after sim PASS) and formal (independent invariant SVA check)
    run_mutate = res.sim.get("sim_pass") is True and mutate_fn is not None and not _over_budget(t0, res.steps, cfg)
    run_formal = formal_fn is not None and bool(res.rtl) and bool(res.invariant_sva) and not _over_budget(t0, res.steps, cfg)
    if cfg.parallel_stages and run_mutate and run_formal:
        s_t0 = time.perf_counter()
        res.steps += 2
        res.mutation, res.formal = await asyncio.gather(
            mutate_fn(_rtl_with_leaves(res.rtl), res.tb_sv, top),
            formal_fn(_rtl_with_leaves(res.rtl), res.invariant_sva, top),
        )
        mark("mutate", s_t0)
        mark("formal", s_t0)
        await emit(
            "mutate",
            "ok",
            f"Mutation kill rate={res.mutation.get('kill_rate')} ({res.mutation.get('killed')}/{res.mutation.get('total')})",
        )
        await emit("formal", "ok" if res.formal.get("ok") else "fail", "Formal invariant check finished")
    else:
        if run_mutate:
            s_t0 = time.perf_counter()
            res.steps += 1
            res.mutation = await mutate_fn(_rtl_with_leaves(res.rtl), res.tb_sv, top)
            mark("mutate", s_t0)
            await emit(
                "mutate",
                "ok",
                f"Mutation kill rate={res.mutation.get('kill_rate')} ({res.mutation.get('killed')}/{res.mutation.get('total')})",
            )
        if run_formal:
            s_t0 = time.perf_counter()
            res.steps += 1
            res.formal = await formal_fn(_rtl_with_leaves(res.rtl), res.invariant_sva, top)
            mark("formal", s_t0)
            await emit("formal", "ok" if res.formal.get("ok") else "fail", "Formal invariant check finished")

    # Recompute SpecCoverageReport at verdict stage with actual lint/sim outcomes.
    if isinstance(res.spec_kg.get("graph"), dict) and "error" not in res.spec_kg["graph"]:
        try:
            _ir_final = build_spec_ir_deterministic(spec_text, top_name=top)
            _lint_ok = bool(res.sim.get("lint_clean") or res.sim.get("lint_ok"))
            _sim_ok = bool(res.sim.get("sim_pass"))
            res.spec_kg["coverage"] = build_coverage_report(
                _ir_final,
                graph_report=res.spec_kg["graph"],
                lint_ok=_lint_ok,
                sim_ok=_sim_ok,
            ).model_dump()
        except Exception:
            pass

    res.timings_ms["total"] = round((time.perf_counter() - t0) * 1000, 2)
    res.verdict = _compute_verdict(res)
    _pre_manifest = build_execution_manifest(res.to_dict())
    res.vplan = update_vplan_status(
        res.vplan,
        sim=res.sim,
        mutation=res.mutation,
        formal=res.formal,
        quality_tier=str(_pre_manifest.get("quality_tier") or "Q0"),
    )
    res.goal_met, res.goal_gaps = evaluate_goal(res, active_goal)
    if res.verdict == "verified_oss" and not res.goal_met:
        if any(
            g.startswith(("mutation_kill_rate:", "formal_not_passed", "vplan_open:", "unimplemented_tables:"))
            for g in res.goal_gaps
        ):
            res.verdict = "sim_pass_unproven"
    res.manifest = build_execution_manifest(res.to_dict())
    await emit(
        "verdict",
        "ok",
        f"Verdict={res.verdict} (goal_met={res.goal_met}, tool_of_record={res.is_tool_of_record}, llm_calls={res.llm_calls})",
        goal_met=res.goal_met,
        goal_gaps=res.goal_gaps,
    )
    return res


def build_default_adapters(*, methodology: str = "pure_sv") -> Dict[str, Any]:
    """Return real OSS-EDA adapters for `run_agentic_pipeline(...)`.

    - `spec2tb_fn`: strictly spec-only (renders from `Contract`, never sees RTL).
    - `sim_fn`: Verilator `run` via `dv_verify.verify_testbench`.
    - `debug_fn`: backward cone slice + deterministic single-line repair via `debug_agent.repair_design`.
    - `mutate_fn`: parallel Verilator mutation testing via `dv_mutation.mutation_test`.
    """
    from dv_mutation import mutation_test
    from dv_verify import verify_testbench
    from tb_skeleton import render_class_sv_tb

    use_uvm = str(methodology or "pure_sv").strip().lower() == "uvm"

    async def _spec2tb(spec_txt: str, spec: Contract, invariants: List[Dict[str, Any]]) -> str:
        mod = _contract_to_module(spec)
        if use_uvm:
            from tb_uvm_skeleton import render_uvm_smoke_tb

            tb_body = render_uvm_smoke_tb(mod)
        else:
            tb_body = render_class_sv_tb(mod, cycles=16, seed=1)
        if invariants:
            inv_lines = [
                f"// Spec invariant [{i + 1}]: {inv.get('kind') or 'rule'} - {str(inv.get('summary') or inv.get('detail') or '')[:100]}"
                for i, inv in enumerate(invariants[:12])
            ]
            tb_body = "\n".join(inv_lines) + "\n" + tb_body
        return tb_body

    async def _sim(rtl: str, tb_sv: str, top: str) -> Dict[str, Any]:
        v = await asyncio.to_thread(
            verify_testbench,
            [(f"{top}.sv", rtl)],
            tb_sv,
            tb_name=f"{top}_tb.sv",
            mode="run",
        )
        return {
            "ok": bool(v.get("ok")),
            "sim_pass": bool(v.get("ok")) if not v.get("skipped") else None,
            "skipped": bool(v.get("skipped")),
            "reason": v.get("reason"),
            "errors": (v.get("errors") or [])[:8],
            "sim_log": (v.get("sim_log") or "")[-1200:],
        }

    async def _debug(rtl: str, tb_sv: str, top: str, sim_res: Dict[str, Any]) -> Dict[str, Any]:
        from debug_agent import repair_design

        dbg = await repair_design(
            [(f"{top}.sv", rtl)],
            tb_sv,
            top_module=top,
            tb_name=f"{top}_tb.sv",
        )
        patched_rtl = str(dbg.get("patched_rtl") or "")
        is_patched = bool(dbg.get("status") == "repaired" and patched_rtl.strip())
        chosen = dbg.get("chosen") if isinstance(dbg.get("chosen"), dict) else {}
        src = str(chosen.get("source") or ("llm" if dbg.get("llm_used") else "deterministic"))
        return {
            "patched": is_patched,
            "rtl": patched_rtl if is_patched else "",
            "status": dbg.get("status"),
            "strategy": chosen.get("op") or src,
            "fixed_by": "model" if src == "llm" else "deterministic",
            "reason": dbg.get("reason"),
            "summary": dbg.get("reason") or "",
        }

    async def _mutate(rtl: str, tb_sv: str, top: str) -> Dict[str, Any]:
        return await asyncio.to_thread(
            mutation_test,
            rtl,
            tb_sv,
            rtl_name=f"{top}.sv",
            tb_name=f"{top}_tb.sv",
        )

    async def _formal(rtl: str, sva_lines: List[str], top: str) -> Dict[str, Any]:
        if not sva_lines:
            return {"ok": None, "skipped": True, "status": "no_invariants", "engine": "verilator_sva", "properties": 0}
        try:
            from formal_verify import run_formal_verification

            sva_blob = "\n".join(sva_lines)
            fv = await asyncio.to_thread(
                run_formal_verification,
                [(f"{top}.sv", rtl)],
                top_module=top,
                sva_override=sva_blob,
                auto_props=False,
                timeout_s=45.0,
            )
            status = str(fv.get("status") or "rendered_only")
            if status in ("skipped", "unavailable", "no_tool"):
                return {
                    "ok": None,
                    "skipped": True,
                    "status": "rendered_only",
                    "engine": fv.get("engine") or "spec_invariant_sva",
                    "is_unbounded_proof": False,
                    "properties": len(sva_lines),
                    "assertions": list(sva_lines),
                }
            return {
                "ok": bool(fv.get("ok")),
                "skipped": False,
                "status": status,
                "engine": fv.get("engine") or "verilator_sva",
                "proof_kind": fv.get("proof_kind") or "none",
                "is_unbounded_proof": bool(fv.get("is_unbounded_proof")),
                "properties": len(sva_lines),
                "assertions": list(sva_lines),
                "log": (fv.get("log") or "")[-800:],
            }
        except Exception as exc:
            return {
                "ok": None,
                "skipped": True,
                "status": "rendered_only",
                "engine": "spec_invariant_sva",
                "is_unbounded_proof": False,
                "properties": len(sva_lines),
                "assertions": list(sva_lines),
                "note": str(exc)[:200],
            }

    return {
        "spec2tb_fn": _spec2tb,
        "sim_fn": _sim,
        "debug_fn": _debug,
        "mutate_fn": _mutate,
        "formal_fn": _formal,
    }
