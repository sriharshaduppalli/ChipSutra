"""1-Click Auto-Verify Orchestrator & ChipSutra-VLSI Sign-Off Analyst.

Unifies automatic testbench generation, closed-loop Verilator simulation +
coverage + parallel mutation testing, auto-formal SVA verification, deep CDC
analysis, hash-stamped sign-off evidence creation, and executive DV sign-off
analysis so engineers can verify and sign off designs from one workspace flow.

Honesty invariants (non-negotiable):
- Never silently weakens `signoff_evidence` gates.
- Never upgrades Verilator/SymbiYosys runs into a commercial `tool_of_record`.
- Unknown-protocol scoreboards drafted by `chipsutra-vlsi` are promoted from
  `unproven` to `promoted` ONLY if they pass clean-DUT simulation AND kill at
  least one injected RTL mutant (`first_killing_mutant`).
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

from bench_claim import admit_tb_source, default_checker_source, public_claim
from best_of_n import candidate_temperature, select_best_testbench
from cdc import analyze_rtl_texts
from cdc_deep import analyze_deep
from closed_loop import run_closed_loop
from core.errors import public_error
from design_analyze import analyze_design
from dv.bench import ENGINE as ASSEMBLED_ENGINE
from dv.bench import route_bench
from dv.contract import contract_from_rtl, contract_from_spec, merge_contracts
from dv_mutation import first_killing_mutant, mutation_test
from dv_verify import verilator_bin, verify_testbench
from eda_tools import tool_versions
from equiv_check import rename_modules, run_equivalence
from exhaustive_tb import run_exhaustive
from formal_verify import enrich_sva_with_llm, run_formal_modes
from rtl_ports import extract_modules
from signoff_evidence import PROFILE_READINESS, PROFILE_SIGNOFF, verify_record
from spec_ir import extract_spec_ir
from spec_trace import ENGINE as SPEC_TRACE_ENGINE
from spec_trace import PROOF_KIND as SPEC_TRACE_PROOF_KIND
from spec_trace import bench_tests, parse_test_results, property_entries, trace_items
from spec_trace import summarize as summarize_spec_trace
from sva_kill import assertion_kill_view, strengthen_assertions
from sva_kill import summarize as summarize_assertion_kill
from tb_class_lint import lint_class_sv_tb, repair_class_sv_tb, score_class_sv_competitive
from tb_lint import extract_sv, stamp_tb_header
from tb_model_fill import ScoreboardFillError, build_fill_prompt, scoreboard_from_reply
from tb_dut_goldens import UART_TX_TEST_TAGS
from tb_spec_fill import build_spec_fill_prompt, function_is_opaque, parse_spec_fill, spec_checker_claim
from tb_skeleton import render_class_sv_tb
from verify_strategies import PROFILES, advise_plan, build_plan, design_traits, plan_runs

GATE_METADATA: Dict[str, Dict[str, str]] = {
    "g_compile": {
        "label": "RTL + TB Elaboration",
        "category": "Simulation",
        "remediation": "Fix SystemVerilog syntax, port-width mismatches, or undeclared identifiers in RTL/TB.",
    },
    "g_sim": {
        "label": "Clean-DUT Functional Simulation",
        "category": "Simulation",
        "remediation": "Inspect waveform/mismatch log; ensure reset polarity, clocking (@negedge drive), and scoreboard prediction match spec.",
    },
    "g_claim": {
        "label": "Predictor Claim",
        "category": "Methodology",
        "remediation": "Add a golden reference predictor or run Auto-Verify with ChipSutra-VLSI scoreboard synthesis + mutant kill proof.",
    },
    "g_independent_checker": {
        "label": "Checker Independent of RTL",
        "category": "Methodology",
        "remediation": "Attach a spec with numbered requirements, a reference model, or reference RTL so the checker is not derived from the design under test.",
    },
    "g_tool_of_record": {
        "label": "Commercial Simulator of Record",
        "category": "Provenance",
        "remediation": "Verilator/SymbiYosys provide fast internal readiness; run VCS, Xcelium, or Questa for foundry tapeout sign-off.",
    },
    "g_mutation": {
        "label": "Mutation Fault Injection (>=80% Kill)",
        "category": "Checker Quality",
        "remediation": "Strengthen scoreboard assertions and stimulus corner cases so injected RTL faults fail the testbench.",
    },
    "g_coverage": {
        "label": "Code & Toggle Coverage (>=70%)",
        "category": "Completeness",
        "remediation": "Increase transaction count, exercise boundary/error states, or run Coverage Closure loop.",
    },
    "g_formal": {
        "label": "Formal / SVA Property Verification",
        "category": "Formal",
        "remediation": "Run Auto-Formal (SymbiYosys BMC or Verilator --assert SVA) and resolve any counterexample violations.",
    },
    "g_strategies": {
        "label": "Selected Verification Algorithms",
        "category": "Strategy",
        "remediation": "Reproduce the blocking finding (failing seed, exhaustive vector, equivalence counterexample or low assertion kill score) and fix the RTL, bench or assertions.",
    },
}


def build_signoff_analysis(
    verdict: Dict[str, Any],
    records: Sequence[Dict[str, Any]],
    *,
    formal_runs: Optional[Sequence[Dict[str, Any]]] = None,
    cdc_runs: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Deterministic DV Sign-Off Review grounded strictly in stamped evidence."""
    status = str((verdict or {}).get("status") or "NO_EVIDENCE")
    recs = [r for r in (records or []) if isinstance(r, dict) and r.get("gates")]
    primary = recs[0] if recs else None

    if not primary:
        return {
            "verdict_status": status,
            "ready_to_sign": False,
            "already_signed": False,
            "confidence_score": 0,
            "headline": "No verification evidence record yet — run 1-Click Auto-Verify to generate TB, Formal SVA, Coverage & Mutation proof.",
            "gate_breakdown": [],
            "strengths": [],
            "blockers": list((verdict or {}).get("blockers") or []),
            "conditions": [],
            "waiver_candidates": [],
            "next_actions": [
                {
                    "id": "run_auto_verify",
                    "title": "Run 1-Click Auto-Verify",
                    "detail": "Automatically generates a golden layered SV testbench, runs Verilator coverage + mutation testing, proves SVA assertions, and stamps a sign-off record.",
                    "priority": "high",
                }
            ],
        }

    dec = primary.get("decision") or {}
    rec_status = str(dec.get("status") or "FAIL")
    profile = str(dec.get("profile") or PROFILE_READINESS)
    sig = primary.get("signature") or {}
    signed_by = sig.get("signed_by")
    integrity = verify_record(primary)

    gates = list(primary.get("gates") or [])
    breakdown: List[Dict[str, Any]] = []
    strengths: List[str] = []
    waiver_candidates: List[Dict[str, str]] = []
    next_actions: List[Dict[str, str]] = []

    passed_weight = 0
    total_weight = 0
    default_expiry = (datetime.now(timezone.utc).date() + timedelta(days=30)).isoformat()

    for g in gates:
        gid = str(g.get("id") or "")
        meta = GATE_METADATA.get(gid, {"label": gid, "category": "Gate", "remediation": "Inspect gate evidence."})
        gstat = str(g.get("status") or "missing")
        req = bool(g.get("required"))
        w = 20 if req else 10
        total_weight += w
        if gstat == "pass":
            passed_weight += w
            strengths.append(f"{meta['label']}: {g.get('detail')}")
        elif gstat == "waived":
            passed_weight += int(w * 0.7)

        breakdown.append(
            {
                "id": gid,
                "label": meta["label"],
                "category": meta["category"],
                "required": req,
                "status": gstat,
                "detail": g.get("detail") or "",
                "remediation": None if gstat == "pass" else meta["remediation"],
            }
        )

        if gstat in ("fail", "missing"):
            if req and gid not in ("g_compile", "g_sim"):
                waiver_candidates.append(
                    {
                        "gate": gid,
                        "label": meta["label"],
                        "suggested_expires": default_expiry,
                        "hint": f"Requires owner + justification if waiving {meta['label']}.",
                    }
                )
            next_actions.append(
                {
                    "id": f"fix_{gid}",
                    "title": f"{'Resolve blocker' if req else 'Clear condition'}: {meta['label']}",
                    "detail": meta["remediation"],
                    "priority": "high" if req else "medium",
                }
            )

    # Check CDC high-severity findings if present
    cdc_crossings = 0
    if cdc_runs:
        latest_cdc = cdc_runs[0] or {}
        cdc_crossings = int((latest_cdc.get("summary") or {}).get("unsafe_crossings") or 0)
        if cdc_crossings > 0:
            next_actions.append(
                {
                    "id": "review_cdc",
                    "title": f"Review {cdc_crossings} CDC/RDC crossing warning(s)",
                    "detail": "Add 2-FF synchronizers, Gray-coded pointers, or FIFO handshakes on asynchronous domain crossings.",
                    "priority": "medium",
                }
            )

    confidence = int(round(100 * passed_weight / max(1, total_weight)))
    ready_to_sign = rec_status in ("PASS", "CONDITIONAL_PASS") and not signed_by
    already_signed = bool(signed_by) and (integrity.get("crypto_verified") is not False)

    if already_signed:
        headline = (
            f"Signed off by {signed_by} ({rec_status}, Ed25519 verified) — "
            f"Record {str(primary.get('record_id') or '')[:20]}… ready for export."
        )
    elif ready_to_sign:
        headline = (
            f"All required gates passed ({rec_status} under {profile} profile) — "
            "Ready for 1-Click Ed25519 Human Sign-Off."
        )
        next_actions.insert(
            0,
            {
                "id": "sign_record",
                "title": "Sign & Seal Evidence Record (Ed25519)",
                "detail": "Attach your named engineering acceptance and cryptographic Ed25519 signature to finalize sign-off.",
                "priority": "ready",
            },
        )
    else:
        headline = (
            f"Sign-off blocked ({len(dec.get('blockers') or [])} required gate blocker(s)) — "
            "resolve blockers below or re-run 1-Click Auto-Verify."
        )

    return {
        "verdict_status": status,
        "record_status": rec_status,
        "profile": profile,
        "generation_id": primary.get("generation_id"),
        "record_id": primary.get("record_id"),
        "dut": (primary.get("design") or {}).get("dut"),
        "ready_to_sign": ready_to_sign,
        "already_signed": already_signed,
        "signed_by": signed_by,
        "crypto_verified": integrity.get("crypto_verified"),
        "confidence_score": confidence,
        "headline": headline,
        "gate_breakdown": breakdown,
        "strengths": strengths,
        "blockers": list(dec.get("blockers") or []),
        "conditions": list(dec.get("conditions") or []),
        "waiver_candidates": waiver_candidates,
        "next_actions": next_actions[:6],
    }


def _build_llm_signoff_prompt(analysis: Dict[str, Any], record: Dict[str, Any]) -> str:
    design = (record or {}).get("design") or {}
    runs = (record or {}).get("runs") or {}
    gates_txt = "\n".join(
        f"- {g['id']} ({g['label']}): status={g['status']}, required={g['required']} — {g['detail']}"
        for g in (analysis.get("gate_breakdown") or [])
    )
    return (
        f"Perform an executive VLSI DV Sign-Off Review for DUT `{design.get('dut')}` "
        f"(protocol: `{design.get('protocol')}`, scope: `{design.get('level')}`, "
        f"profile: `{analysis.get('profile')}`).\n\n"
        f"STAMPED GATE EVIDENCE (DO NOT invent numbers outside this record):\n{gates_txt}\n\n"
        f"RUN METRICS:\n"
        f"- Simulator: {(record.get('simulator') or {}).get('engine')} "
        f"(tool_of_record={(record.get('simulator') or {}).get('is_tool_of_record')})\n"
        f"- Seeds: {(runs.get('sim') or {}).get('seeds')}\n"
        f"- Mutation: {runs.get('mutation')}\n"
        f"- Coverage: {runs.get('coverage')}\n"
        f"- Formal: {runs.get('formal')}\n"
        f"- Current Decision: {analysis.get('record_status')} (ready_to_sign={analysis.get('ready_to_sign')})\n\n"
        "Respond in 4 concise markdown bullet sections (<= 180 words total):\n"
        "1. **Verdict Summary**: Whether internal block readiness sign-off is recommended right now.\n"
        "2. **Key Verification Proof**: Highlight concrete simulation, mutation kill-rate, coverage, and formal SVA results.\n"
        "3. **Residual Risks / Conditions**: Note OSS simulator limits or any open conditions.\n"
        "4. **Sign-Off Action**: Exact next step for the verification lead.\n"
    )


async def analyze_signoff_with_llm(
    verdict: Dict[str, Any],
    records: Sequence[Dict[str, Any]],
    *,
    formal_runs: Optional[Sequence[Dict[str, Any]]] = None,
    cdc_runs: Optional[Sequence[Dict[str, Any]]] = None,
    llm_complete: Optional[Callable[[str], Awaitable[str]]] = None,
    model_name: str = "chipsutra-vlsi",
) -> Dict[str, Any]:
    """Deterministic sign-off analysis + optional `chipsutra-vlsi` executive review."""
    analysis = build_signoff_analysis(
        verdict, records, formal_runs=formal_runs, cdc_runs=cdc_runs
    )
    recs = [r for r in (records or []) if isinstance(r, dict) and r.get("gates")]
    if not recs or not llm_complete:
        analysis["llm_review"] = None
        analysis["llm_model"] = None
        return analysis

    prompt = _build_llm_signoff_prompt(analysis, recs[0])
    try:
        review_md = (await llm_complete(prompt) or "").strip()
        analysis["llm_review"] = review_md[:2400] if review_md else None
        analysis["llm_model"] = model_name if review_md else None
    except Exception as exc:
        analysis["llm_review"] = None
        analysis["llm_error"] = public_error(exc, "ChipSutra-VLSI Sign-Off review")
    return analysis


_RESEED_RE = re.compile(r"void'\(\$urandom\(\s*\d+\s*\)\)")
_RERENDERABLE_ENGINES = ("golden_class_sv", "auto_class_sv", "chipsutra_vlsi_promoted_tb")


def reseed_tb(tb_sv: str, seed: int) -> Optional[str]:
    """Swap the bench's seeding call; None when the bench has no seed hook."""
    if not _RESEED_RE.search(tb_sv or ""):
        return None
    return _RESEED_RE.sub(f"void'($urandom({int(seed)}))", tb_sv, count=1)


def _finding(
    sid: str,
    status: str,
    *,
    engine: Optional[str] = None,
    proof_kind: Optional[str] = None,
    proof: bool = False,
    blocking: bool = False,
    detail: str = "",
) -> Dict[str, Any]:
    return {
        "id": sid,
        "status": status,
        "engine": engine,
        "proof_kind": proof_kind,
        "proof": bool(proof),
        "blocking": bool(blocking),
        "detail": detail[:300],
    }


async def run_auto_verify_pipeline(
    *,
    project_id: str,
    generation_id: str,
    rtl_sources: List[Tuple[str, str]],
    spec_text: str = "",
    profile: str = PROFILE_READINESS,
    level: str = "block",
    seeds: Sequence[int] = (1, 7),
    cycles: int = 48,
    use_llm: bool = True,
    llm_tb_complete: Optional[Callable[[str, dict, dict], Awaitable[Tuple[str, str]]]] = None,
    llm_fill_complete: Optional[Callable[[str], Awaitable[str]]] = None,
    llm_sva_complete: Optional[Callable[[str], Awaitable[str]]] = None,
    llm_review_complete: Optional[Callable[[str], Awaitable[str]]] = None,
    model_label: str = "chipsutra-vlsi",
    strategy_profile: str = "standard",
    strategy_goal: Optional[str] = None,
    budget: str = "standard",
    enable_strategies: Sequence[str] = (),
    disable_strategies: Sequence[str] = (),
    knob_overrides: Optional[Dict[str, Any]] = None,
    reference_sources: Optional[List[Tuple[str, str]]] = None,
    llm_candidate_complete: Optional[Callable[[str, float], Awaitable[str]]] = None,
    llm_advisor_complete: Optional[Callable[[str], Awaitable[str]]] = None,
    llm_assertion_complete: Optional[Callable[[str], Awaitable[str]]] = None,
) -> AsyncIterator[Dict[str, Any]]:
    """End-to-end Auto-Verify async generator yielding structured events.

    `strategy_profile` selects the verification algorithms (see
    `verify_strategies.PROFILES`); ``"auto"`` lets the deterministic recommender
    pick from measured design traits. The default ``"standard"`` profile is the
    original 6-stage flow.

    Final yielded item has `type == "pipeline_result"` with all artifacts (`tb_sv`,
    `sva_sv`, `formal_result`, `cdc_result`, `learning`, `signoff_record`,
    `analysis`, `plan`, `strategy_results`) ready for DB persistence by `server.py`.
    """
    clean_rtl = [(n or f"dut_{i}.sv", b) for i, (n, b) in enumerate(rtl_sources or []) if (b or "").strip()]
    if not clean_rtl:
        yield {"type": "error", "stage": "analyze", "message": "No readable RTL sources in project."}
        return
    ref_rtl = [(n or f"ref_{i}.sv", b) for i, (n, b) in enumerate(reference_sources or []) if (b or "").strip()]

    rtl_blob = "\n\n".join(b for _, b in clean_rtl)

    # ---- Stage 1: Design & Protocol Intelligence ----
    yield {"type": "stage", "stage": "analyze", "status": "running", "message": "Analyzing RTL ports, clocks/resets, and protocol contracts…"}
    mods = extract_modules(rtl_blob)
    if not mods or not mods[0].get("ports"):
        yield {"type": "error", "stage": "analyze", "message": "Could not extract a SystemVerilog module with ports from selected RTL."}
        return

    mod0 = mods[0]
    dut_name = mod0.get("name") or "dut"
    spec_ir = extract_spec_ir(spec_text) if (spec_text or "").strip() else {}
    if (spec_ir.get("timing") or {}).get("clks_per_bit"):
        mod0["spec_timing"] = dict(spec_ir["timing"])
    design_analysis = analyze_design(mods, rtl_text=rtl_blob, prompt=spec_text)
    proto = design_analysis.get("protocol") or "generic"
    tb_claim = admit_tb_source(rtl_blob, prompt=spec_text)
    claim_label = str(tb_claim.get("label") or "unproven")
    checker_source = default_checker_source(claim_label)
    spec_contract = contract_from_spec(spec_text) if (spec_text or "").strip() else None
    top_file = next((n for n, b in clean_rtl if re.search(rf"\bmodule\s+{re.escape(dut_name)}\b", b)), clean_rtl[0][0])
    contract = merge_contracts(spec_contract, contract_from_rtl(rtl_blob, top=dut_name, file_name=top_file))
    spec_reqs = list(spec_ir.get("requirements") or [])
    use_spec_fill = bool(spec_reqs) and not function_is_opaque(spec_reqs, spec_text)

    yield {
        "type": "stage",
        "stage": "analyze",
        "status": "done",
        "message": f"Detected `{dut_name}` (protocol: `{proto}`, {len(mod0.get('ports') or [])} ports, initial claim: `{claim_label}`)",
        "dut": dut_name,
        "protocol": proto,
        "claim": claim_label,
        "contract": contract.summary() if contract else None,
    }
    for amb in (spec_contract.ambiguities if spec_contract else []):
        yield {
            "type": "log", "stage": "analyze", "level": "warn" if amb.blocking else "info",
            "line": f"[contract] {amb.id}{' (blocking)' if amb.blocking else ''}: {amb.question}"
            + (f" Assuming: {amb.default}." if amb.default else ""),
        }

    # ---- Stage 1b: Verification Strategy Plan ----
    yield {"type": "stage", "stage": "plan", "status": "running", "message": "Selecting verification algorithms for this design…"}
    knobs_in: Dict[str, Any] = {}
    if (strategy_profile or "standard") == "standard" and not strategy_goal:
        knobs_in.update(
            {"seeds": list(seeds or (1,)), "cycles": int(cycles), "signoff_profile": profile}
        )
    knobs_in.update(knob_overrides or {})
    if not use_llm:
        knobs_in["use_llm"] = False
    traits = design_traits(
        mod0,
        rtl_text=rtl_blob,
        analysis=design_analysis,
        claim=claim_label,
        has_reference=bool(ref_rtl),
        max_bits=int((knob_overrides or {}).get("exhaustive_max_bits") or 16),
    )
    plan = build_plan(
        traits,
        profile=None if (strategy_profile or "") == "auto" else (strategy_profile or "standard"),
        goal=strategy_goal,
        budget=budget,
        enable=enable_strategies,
        disable=disable_strategies,
        knobs=knobs_in,
    )
    knobs = plan["knobs"]
    use_llm_eff = bool(use_llm and knobs.get("use_llm"))
    if use_llm_eff and llm_advisor_complete:
        plan = await advise_plan(plan, spec_text=spec_text, llm_complete=llm_advisor_complete, model_name=model_label)
        knobs = plan["knobs"]
    # A strict sign-off request from the caller is a floor no profile may relax.
    prof = PROFILE_SIGNOFF if PROFILE_SIGNOFF in (profile, knobs.get("signoff_profile")) else PROFILE_READINESS
    run_seeds = [int(s) for s in (knobs.get("seeds") or [1])] or [1]
    run_cycles = int(knobs.get("cycles") or cycles)
    yield {"type": "plan", "plan": plan}
    yield {
        "type": "stage",
        "stage": "plan",
        "status": "done",
        "message": (
            f"Profile `{plan['label']}`: {len(plan['run_ids'])} algorithm(s) selected "
            f"({', '.join(plan['run_ids'])})"
        ),
    }
    findings: List[Dict[str, Any]] = []
    strategy_results: Dict[str, Any] = {}
    if contract:
        strategy_results["contract"] = contract.summary()

    # ---- Stage 2: Automatic Layered Testbench Synthesis ----
    yield {"type": "stage", "stage": "testbench", "status": "running", "message": f"Synthesizing layered SystemVerilog testbench for `{dut_name}`…"}
    seed0 = run_seeds[0]
    routed = route_bench(mod0, "sv", seed=seed0) if claim_label == "golden" else None
    if routed is not None:
        skeleton_sv = routed.tb
        tb_engine = ASSEMBLED_ENGINE
        checker_source = routed.plan.model.checker_source
        strategy_results["assembled_bench"] = routed.summary()
        yield {"type": "log", "stage": "testbench", "level": "info", "line": f"[assembler] {routed.message()}"}
    else:
        skeleton_sv = render_class_sv_tb(mod0, cycles=run_cycles, seed=seed0)
        tb_engine = "golden_class_sv" if claim_label == "golden" else "auto_class_sv"
    tb_sv = skeleton_sv
    promoted_fill: Optional[dict] = None

    port_specs = mod0.get("ports") or []
    req_ports = [p["name"] for p in port_specs if p.get("name")]
    dut_outs = [
        p["name"]
        for p in port_specs
        if p.get("name") and (p.get("direction") or "").lower() in ("output", "out", "inout")
    ]
    out_name = str(dut_outs[0]) if dut_outs else "y"

    def _score(sv: str) -> int:
        return int(
            score_class_sv_competitive(
                sv, required_ports=req_ports, dut_outputs=dut_outs, protocol=proto, port_specs=port_specs
            ).get("score")
            or 0
        )

    def _assemble_llm_tb(raw: str) -> Optional[str]:
        cand = extract_sv(raw or "")
        if not cand:
            return None
        cand = repair_class_sv_tb(
            cand, dut_name=dut_name, required_ports=req_ports, dut_outputs=dut_outs,
            protocol=proto, port_specs=port_specs,
        )
        ok_cls, _ = lint_class_sv_tb(
            cand, dut_name=dut_name, required_ports=req_ports, dut_outputs=dut_outs,
            protocol=proto, port_specs=port_specs,
        )
        sc = score_class_sv_competitive(
            cand, required_ports=req_ports, dut_outputs=dut_outs, protocol=proto, port_specs=port_specs
        )
        return cand if ok_cls and sc.get("premium_bar") else None

    async def _first_candidate_fill(p: str) -> str:
        return await llm_candidate_complete(p, candidate_temperature(0))

    fill_complete = llm_fill_complete or (_first_candidate_fill if llm_candidate_complete else None)

    def _fill_prompt(source: str) -> str:
        if source == "spec_derived":
            return build_spec_fill_prompt(module=mod0, requirements=spec_reqs, protocol=proto)
        return build_fill_prompt(module=mod0, rtl=rtl_blob[:4000], protocol=proto)

    def _parse_fill(source: str, reply: str) -> Tuple[dict, str]:
        """Scoreboard fill and the checker source it earns; raises ScoreboardFillError."""
        if source != "spec_derived":
            return scoreboard_from_reply(reply or "", out_name=out_name), "model_from_rtl"
        parsed = parse_spec_fill(reply or "", out_name=out_name, requirements=spec_reqs, spec_text=spec_text)
        earned = spec_checker_claim(parsed)["checker_source"]
        if earned != "spec_derived":
            raise ScoreboardFillError("spec checker encodes none of the numbered requirements")
        return {"predict_fn": parsed["predict_fn"], "check_fn": parsed["check_fn"]}, earned

    fill_sources = (["spec_derived"] if use_spec_fill else []) + ["model_from_rtl"]

    bon_n = int(knobs.get("best_of_n") or 0)
    can_bon = plan_runs(plan, "best_of_n") and use_llm_eff and bon_n > 0 and (
        (claim_label == "unproven" and (llm_candidate_complete or fill_complete))
        or (claim_label != "unproven" and llm_tb_complete)
    )

    if can_bon:
        fills: Dict[int, Tuple[dict, str]] = {}
        bon_source = fill_sources[0]
        yield {
            "type": "log", "stage": "testbench", "level": "info",
            "line": f"[best-of-{bon_n}] Drafting {bon_n} candidate bench(es) with {model_label}; the simulator picks the winner"
            + (" (checkers from the spec requirements, no RTL shown)" if claim_label == "unproven" and bon_source == "spec_derived" else ""),
        }

        async def _draft(i: int) -> Optional[str]:
            if claim_label == "unproven":
                prompt = _fill_prompt(bon_source) + (
                    f"\nIndependent attempt {i + 1} of {bon_n}: re-derive the function from the "
                    + ("requirements.\n" if bon_source == "spec_derived" else "source.\n")
                )
                if llm_candidate_complete:
                    reply = await llm_candidate_complete(prompt, candidate_temperature(i))
                else:
                    reply = await fill_complete(prompt)
                fill, earned = _parse_fill(bon_source, reply or "")
                fills[i] = (fill, earned)
                return render_class_sv_tb(mod0, cycles=run_cycles, seed=seed0, scoreboard_fill=fill)
            raw, _m = await llm_tb_complete(rtl_blob, mod0, design_analysis)
            return _assemble_llm_tb(raw)

        bon = await select_best_testbench(
            n=bon_n,
            rtl_sources=clean_rtl,
            tb_name=f"{dut_name}_tb.sv",
            baseline_tb=skeleton_sv,
            baseline_label=tb_engine,
            draft=_draft,
            score=_score,
            baseline_can_win=claim_label != "unproven",
        )
        winner = bon["winner"]
        for row in bon["candidates"]:
            sim_txt = {True: "PASS", False: "FAIL"}.get(row.get("sim_pass"), "n/a")
            yield {
                "type": "log", "stage": "testbench", "level": "info",
                "line": (
                    f"[best-of-{bon_n}] {row['label']}: sim={sim_txt}"
                    f", mutant_kill={'yes' if row.get('mutant_killed') else 'no'}, score={row.get('score', 0)}"
                    + (f", error={row['error']}" if row.get("error") else "")
                ),
            }
        promoted = False
        if winner.get("origin") == "llm" and winner.get("sim_pass"):
            if claim_label == "unproven":
                won = fills.get(int(winner.get("index", -1)))
                if winner.get("mutant_killed") and won:
                    tb_sv = winner["tb_sv"]
                    promoted_fill, checker_source = won
                    tb_engine = "chipsutra_vlsi_promoted_tb"
                    claim_label = "promoted"
                    promoted = True
            else:
                tb_sv = winner["tb_sv"]
                tb_engine = f"llm:best_of_{bon_n}"
                promoted = True
        strategy_results["best_of_n"] = {k: v for k, v in bon.items() if k != "winner"}
        strategy_results["best_of_n"]["winner"] = winner.get("label")
        findings.append(
            _finding(
                "best_of_n",
                "improved" if promoted else "baseline_kept",
                engine="verilator",
                detail=f"winner {winner.get('label')} of {len(bon['candidates'])} judged by sim PASS + mutant kill",
            )
        )
        yield {
            "type": "log", "stage": "testbench", "level": "success" if promoted else "info",
            "line": f"[best-of-{bon_n}] Winner: {winner.get('label')}" + (" — claim promoted" if claim_label == "promoted" and promoted else ""),
        }

    # 2a. Single-shot predictor synthesis for custom DUTs, promoted only on mutant kill.
    elif claim_label == "unproven" and use_llm_eff and fill_complete and plan_runs(plan, "llm_scoreboard"):
        yield {
            "type": "log",
            "stage": "testbench",
            "level": "info",
            "line": f"[auto-verify] Custom DUT `{dut_name}` has no built-in protocol golden — invoking {model_label} scoreboard synthesis…",
        }
        for source in fill_sources:
            if claim_label == "promoted":
                break
            origin = "spec requirements (no RTL shown)" if source == "spec_derived" else "RTL source"
            try:
                fill_reply = await fill_complete(_fill_prompt(source))
                filled, earned = _parse_fill(source, fill_reply or "")
                cand_fill_tb = render_class_sv_tb(mod0, cycles=run_cycles, seed=seed0, scoreboard_fill=filled)
                if verilator_bin():
                    v_clean = await asyncio.to_thread(
                        verify_testbench, clean_rtl, cand_fill_tb, tb_name=f"{dut_name}_tb.sv", mode="run"
                    )
                    if v_clean.get("ok"):
                        kill_chk = await asyncio.to_thread(
                            first_killing_mutant, rtl_blob, cand_fill_tb, clean_rtl[0][0], f"{dut_name}_tb.sv"
                        )
                        if kill_chk.get("killed"):
                            tb_sv = cand_fill_tb
                            promoted_fill = filled
                            tb_engine = "chipsutra_vlsi_promoted_tb"
                            claim_label = "promoted"
                            checker_source = earned
                            yield {
                                "type": "log",
                                "stage": "testbench",
                                "level": "success",
                                "line": f"[auto-verify] {model_label} scoreboard from the {origin} verified & killed mutant `{kill_chk.get('mutant')}` — claim promoted!",
                            }
                        else:
                            yield {"type": "log", "stage": "testbench", "level": "info", "line": f"[auto-verify] Scoreboard from the {origin} killed no mutant; not promoted"}
                    else:
                        yield {
                            "type": "log", "stage": "testbench", "level": "warn" if source == "spec_derived" else "info",
                            "line": f"[auto-verify] Scoreboard from the {origin} failed on the DUT; not promoted"
                            + (" (either the checker misreads the spec or the RTL deviates from it — review)" if source == "spec_derived" else ""),
                        }
            except ScoreboardFillError as sfe:
                yield {"type": "log", "stage": "testbench", "level": "warn", "line": f"[auto-verify] Scoreboard fill from the {origin} skipped: {sfe.public}"}
            except Exception as exc:
                yield {"type": "log", "stage": "testbench", "level": "warn", "line": public_error(exc, "Scoreboard synthesis")}

    # 2b. Optional full LLM layered TB generation when requested.
    elif use_llm_eff and llm_tb_complete:
        try:
            cand_raw, used_model = await llm_tb_complete(rtl_blob, mod0, design_analysis)
            cand_sv = _assemble_llm_tb(cand_raw)
            if cand_sv:
                tb_sv = cand_sv
                tb_engine = f"llm:{used_model}"
        except Exception as exc:
            yield {"type": "log", "stage": "testbench", "level": "warn", "line": public_error(exc, "LLM TB draft fallback to golden engine")}

    tb_score = score_class_sv_competitive(
        tb_sv,
        required_ports=req_ports,
        dut_outputs=dut_outs,
        protocol=proto,
        port_specs=port_specs,
    )
    yield {
        "type": "stage",
        "stage": "testbench",
        "status": "done",
        "message": f"Testbench `{dut_name}_tb.sv` ready (engine: `{tb_engine}`, quality score: {tb_score.get('score')}/100)",
        "tb_score": tb_score.get("score"),
        "engine": tb_engine,
    }

    # ---- Stage 3: Auto Formal / SVA Property Synthesis & Verification ----
    formal_modes = list(knobs.get("formal_modes") or []) or ["bmc"]
    formal_depth = int(knobs.get("formal_depth") or 20)
    yield {
        "type": "stage", "stage": "formal", "status": "running",
        "message": f"Synthesizing & checking formal SVA properties for `{dut_name}` (modes: {', '.join(formal_modes)})…",
    }
    sva_pack = await enrich_sva_with_llm(
        rtl_text=rtl_blob,
        spec_text=spec_text,
        dut=dut_name,
        depth=formal_depth,
        llm_complete=llm_sva_complete if (use_llm_eff and plan_runs(plan, "llm_sva_enrichment")) else None,
    )

    # ---- Stage 3a: Assertion mutation score (+ mutation-guided synthesis) ----
    want_synth = plan_runs(plan, "llm_assertion_synthesis") and use_llm_eff and llm_assertion_complete is not None
    if (plan_runs(plan, "assertion_kill") or want_synth) and sva_pack.get("has_clocked_props"):
        yield {
            "type": "stage", "stage": "assertions", "status": "running",
            "message": f"Scoring `{dut_name}_sva` assertions against injected RTL faults…",
        }
        ak = await strengthen_assertions(
            clean_rtl,
            sva_text=sva_pack.get("sva"),
            spec_text=spec_text,
            top_module=dut_name,
            seeds=tuple(run_seeds[:2]),
            cycles=max(run_cycles, 64),
            max_mutants=int(knobs.get("assertion_mutants") or 6),
            llm_complete=llm_assertion_complete if want_synth else None,
            max_targets=int(knobs.get("assertion_targets") or 3),
        )
        after = ak.get("after") or {}
        if ak.get("accepted"):
            sva_pack["sva"] = ak["sva"]
            sva_pack["mutation_guided"] = True
        strategy_results["assertion_kill"] = assertion_kill_view(ak)
        kill_min = float(knobs.get("assertion_kill_min") or 0.0)
        ratio = after.get("kill_ratio")
        below = after.get("status") == "scored" and kill_min > 0 and ratio is not None and ratio < kill_min
        if after.get("status") == "scored":
            ak_status = "below_target" if below else ("all_killed" if not after.get("survivors") else "survivors")
        else:
            ak_status = str(after.get("status") or "skipped")
        findings.append(
            _finding(
                "assertion_kill",
                ak_status,
                engine=ak.get("engine"),
                proof_kind=ak.get("proof_kind"),
                blocking=below,
                detail=summarize_assertion_kill(ak)
                + (f"; target {kill_min:.0%} of injected faults" if kill_min > 0 else ""),
            )
        )
        yield {
            "type": "stage", "stage": "assertions",
            "status": "done" if after.get("status") in ("scored", "not_applicable", "skipped") and not below else "error",
            "message": f"Assertion kill score: {summarize_assertion_kill(ak)}",
        }

    formal_res = await asyncio.to_thread(
        run_formal_modes,
        clean_rtl,
        modes=formal_modes,
        spec_text=spec_text,
        top_module=dut_name,
        depth=formal_depth,
        sva_override=sva_pack.get("sva"),
        tb_sources=[(f"{dut_name}_tb.sv", tb_sv)],
        seeds=tuple(run_seeds),
    )
    f_stat = "done" if formal_res.get("ok") else "error"
    cov_sum = formal_res.get("cover_summary") or {}
    yield {
        "type": "stage",
        "stage": "formal",
        "status": f_stat,
        "message": (
            f"Formal SVA {str(formal_res.get('status') or '').upper()} via `{formal_res.get('engine')}` "
            f"({len(formal_res.get('properties') or [])} properties"
            + (f", covers reached {cov_sum.get('reached')}/{cov_sum.get('total')}" if cov_sum.get("total") else "")
            + ")"
        ),
        "engine": formal_res.get("engine"),
        "property_count": len(formal_res.get("properties") or []),
    }
    if plan_runs(plan, "formal_prove"):
        pr = (formal_res.get("mode_results") or {}).get("prove") or {}
        findings.append(
            _finding(
                "formal_prove",
                str(pr.get("status") or "unknown"),
                engine=pr.get("engine"),
                proof_kind=pr.get("proof_kind"),
                proof=bool(pr.get("is_unbounded_proof")),
                blocking=pr.get("status") == "fail",
                detail=pr.get("note") or ("unbounded k-induction proof" if pr.get("is_unbounded_proof") else ""),
            )
        )
    if plan_runs(plan, "cover_reachability") and cov_sum.get("total"):
        findings.append(
            _finding(
                "cover_reachability",
                "all_reached" if not cov_sum.get("unreached") else "holes_found",
                engine=formal_res.get("engine"),
                detail=(
                    f"{cov_sum.get('reached')}/{cov_sum.get('total')} covers reached"
                    + (f"; unreached: {', '.join(cov_sum.get('unreached') or [])}" if cov_sum.get("unreached") else "")
                ),
            )
        )

    # ---- Stage 3b: Exhaustive input-space enumeration ----
    if plan_runs(plan, "exhaustive"):
        yield {"type": "stage", "stage": "exhaustive", "status": "running", "message": f"Enumerating every input vector of `{dut_name}`…"}
        ref_named, ref_map = rename_modules(ref_rtl, "__ref") if ref_rtl else ([], {})
        exh = await asyncio.to_thread(
            run_exhaustive,
            clean_rtl,
            mod0,
            scoreboard_fill=promoted_fill,
            reference_sources=ref_named if dut_name in ref_map else None,
            reference_top=ref_map.get(dut_name),
            max_bits=int(knobs.get("exhaustive_max_bits") or 16),
        )
        strategy_results["exhaustive"] = {k: v for k, v in exh.items() if k not in ("tb_sv", "log")}
        findings.append(
            _finding(
                "exhaustive",
                str(exh.get("status")),
                engine="verilator",
                proof_kind=f"exhaustive_{exh.get('checker')}",
                proof=bool(exh.get("is_proof")),
                blocking=exh.get("status") == "fail",
                detail=f"{exh.get('vectors')} vectors, checker={exh.get('checker')}; " + (exh.get("note") or "; ".join(exh.get("failures") or [])[:200]),
            )
        )
        yield {
            "type": "stage", "stage": "exhaustive",
            "status": "done" if exh.get("status") in ("pass", "not_applicable", "skipped") else "error",
            "message": (
                f"Exhaustive {str(exh.get('status')).upper()}: {exh.get('vectors')} vectors, checker `{exh.get('checker')}`"
                + (" — complete proof for this input space" if exh.get("is_proof") else "")
            ),
        }

    # ---- Stage 3c: RTL-vs-RTL equivalence ----
    if plan_runs(plan, "equivalence") and ref_rtl:
        yield {"type": "stage", "stage": "equivalence", "status": "running", "message": f"Checking `{dut_name}` against the reference RTL…"}
        eq = await asyncio.to_thread(
            run_equivalence,
            ref_rtl,
            clean_rtl,
            top=dut_name,
            depth=formal_depth,
            seeds=tuple(run_seeds),
            max_exhaustive_bits=int(knobs.get("exhaustive_max_bits") or 16),
        )
        strategy_results["equivalence"] = {k: v for k, v in eq.items() if k != "log"}
        findings.append(
            _finding(
                "equivalence",
                str(eq.get("status")),
                engine=eq.get("engine"),
                proof_kind=eq.get("proof_kind"),
                proof=bool(eq.get("is_proof")),
                blocking=eq.get("status") in ("not_equivalent", "interface_mismatch"),
                detail=(eq.get("note") or "") + (" " + "; ".join(eq.get("counterexample") or [])[:200] if eq.get("counterexample") else ""),
            )
        )
        yield {
            "type": "stage", "stage": "equivalence",
            "status": "done" if eq.get("ok") else "error",
            "message": f"Equivalence {str(eq.get('status')).upper()} via `{eq.get('engine')}`" + (" (proof)" if eq.get("is_proof") else ""),
        }

    have_v = bool(verilator_bin())

    # ---- Stage 3d: Coverage-driven closure (re-renders deterministic benches only) ----
    if plan_runs(plan, "coverage_closure") and have_v:
        target = float(knobs.get("coverage_target") or 70.0)
        iters = int(knobs.get("closure_iterations") or 0)
        yield {"type": "stage", "stage": "closure", "status": "running", "message": f"Coverage closure toward {target:.0f}%…"}
        if tb_engine not in _RERENDERABLE_ENGINES and tb_engine != ASSEMBLED_ENGINE:
            findings.append(_finding("coverage_closure", "skipped", detail=f"bench engine `{tb_engine}` cannot be re-rendered with more stimulus"))
            yield {"type": "stage", "stage": "closure", "status": "done", "message": "Closure skipped: model-written bench cannot be re-rendered"}
        else:
            if tb_engine == ASSEMBLED_ENGINE:
                iters = 0
                yield {
                    "type": "log", "stage": "closure", "level": "info",
                    "line": "[closure] assembled bench: its named tests set the stimulus, so coverage is measured once, not grown by re-rendering",
                }
            history: List[Dict[str, Any]] = []
            best = None
            for it in range(iters + 1):
                c_cycles = min(run_cycles * (2 ** it), 1024)
                c_seed = run_seeds[it % len(run_seeds)] if it else seed0
                cand = tb_sv if it == 0 else render_class_sv_tb(
                    mod0, cycles=c_cycles, seed=c_seed, scoreboard_fill=promoted_fill
                )
                v = await asyncio.to_thread(
                    verify_testbench, clean_rtl, cand, tb_name=f"{dut_name}_tb.sv", mode="run", coverage=True
                )
                pct = ((v.get("coverage") or {}).get("overall")) if v.get("ok") else None
                history.append({"iteration": it, "cycles": c_cycles, "seed": c_seed, "sim_pass": bool(v.get("ok")), "coverage": pct})
                yield {
                    "type": "log", "stage": "closure", "level": "info",
                    "line": f"[closure] iteration {it}: cycles={c_cycles} seed={c_seed} sim={'PASS' if v.get('ok') else 'FAIL'} coverage={pct}",
                }
                if pct is not None and (best is None or pct > best["coverage"]):
                    best = {"coverage": float(pct), "tb": cand, "cycles": c_cycles}
                if pct is not None and float(pct) >= target:
                    break
            start = history[0].get("coverage") if history else None
            if best and best["tb"] is not tb_sv and (start is None or best["coverage"] > float(start)):
                tb_sv = best["tb"]
                run_cycles = best["cycles"]
            met = bool(best and best["coverage"] >= target)
            strategy_results["coverage_closure"] = {"target": target, "history": history, "adopted_cycles": run_cycles}
            findings.append(
                _finding(
                    "coverage_closure",
                    "not_measured" if best is None else "target_met" if met else "below_target",
                    engine="verilator",
                    detail=f"coverage {start} -> {best['coverage'] if best else None}% (target {target:.0f}%) over {len(history)} run(s)",
                )
            )
            yield {
                "type": "stage", "stage": "closure", "status": "done",
                "message": f"Coverage {start}% → {best['coverage'] if best else 'n/a'}% (target {target:.0f}%, {'met' if met else 'not met'})",
            }

    # ---- Stage 3e: Constrained-random multi-seed regression ----
    if plan_runs(plan, "constrained_random") and have_v and len(run_seeds) > 1:
        yield {"type": "stage", "stage": "regression", "status": "running", "message": f"Regressing {len(run_seeds)} seeds…"}
        rows: List[Dict[str, Any]] = []
        for sd in run_seeds:
            cand = reseed_tb(tb_sv, sd)
            if cand is None:
                rows = []
                break
            v = await asyncio.to_thread(verify_testbench, clean_rtl, cand, tb_name=f"{dut_name}_tb.sv", mode="run")
            rows.append({"seed": sd, "pass": bool(v.get("ok")), "reason": v.get("reason")})
        if not rows:
            findings.append(_finding("constrained_random", "skipped", detail="bench has no seed hook to re-seed"))
            yield {"type": "stage", "stage": "regression", "status": "done", "message": "Regression skipped: bench has no seed hook"}
        else:
            failing = [r["seed"] for r in rows if not r["pass"]]
            strategy_results["constrained_random"] = {"seeds": rows}
            findings.append(
                _finding(
                    "constrained_random",
                    "fail" if failing else "pass",
                    engine="verilator",
                    blocking=bool(failing),
                    detail=f"{len(rows) - len(failing)}/{len(rows)} seeds pass" + (f"; failing seeds {failing}" if failing else ""),
                )
            )
            yield {
                "type": "stage", "stage": "regression", "status": "error" if failing else "done",
                "message": f"Regression {len(rows) - len(failing)}/{len(rows)} seeds PASS" + (f" — reproduce with seed {failing[0]}" if failing else ""),
            }

    tb_sv = stamp_tb_header(tb_sv, engine=tb_engine, model=model_label, protocol=proto)

    # ---- Stage 3f: Spec traceability + statically checkable spec facts ----
    checks = [asdict(f) for f in contract.findings] if contract and contract.origin == "merged" else []
    if spec_ir.get("verification_items") or checks:
        yield {"type": "stage", "stage": "spec", "status": "running", "message": "Tracing spec verification items to tests and assertions…"}
        trace_tags = routed.plan.trace_tags() if routed is not None and tb_engine == ASSEMBLED_ENGINE else UART_TX_TEST_TAGS
        entries = bench_tests(tb_sv, trace_tags) + property_entries(formal_res.get("properties") or [])
        results: Dict[str, str] = {}
        if spec_ir.get("verification_items") and have_v and any(e["kind"] == "test" for e in entries):
            v_trace = await asyncio.to_thread(
                verify_testbench, clean_rtl, tb_sv, tb_name=f"{dut_name}_tb.sv", mode="run"
            )
            results = parse_test_results(v_trace.get("sim_log") or "")
        trace = trace_items(spec_ir.get("verification_items") or [], entries, results)
        mismatched = [c for c in checks if c["status"] == "mismatch"]
        st_status = "fail" if trace["status"] == "fail" else "spec_mismatch" if mismatched else (
            trace["status"] if trace["total"] else "match"
        )
        strategy_results["spec_trace"] = {
            "status": st_status,
            "trace": trace,
            "checks": checks,
            "timing": spec_ir.get("timing") or {},
            "reset_style": spec_ir.get("reset_style") or {},
            "engine": SPEC_TRACE_ENGINE,
            "proof_kind": SPEC_TRACE_PROOF_KIND,
            "is_proof": False,
        }
        findings.append(
            _finding(
                "spec_trace",
                st_status,
                engine=SPEC_TRACE_ENGINE,
                proof_kind=SPEC_TRACE_PROOF_KIND,
                blocking=st_status == "fail" or (bool(mismatched) and prof == PROFILE_SIGNOFF),
                detail=summarize_spec_trace(trace, checks),
            )
        )
        yield {
            "type": "stage", "stage": "spec",
            "status": "done" if st_status in ("all_tested", "match", "not_applicable") else "error",
            "message": f"Spec trace: {summarize_spec_trace(trace, checks)}",
        }

    # ---- Stage 4: Closed-Loop Simulation, Coverage & Parallel Mutation ----
    yield {"type": "stage", "stage": "simulate", "status": "running", "message": "Running Verilator simulation, line/toggle coverage, and parallel mutation fault injection…"}
    tvers = tool_versions()
    repro_cmd = [
        "verilator",
        "--binary",
        "--timing",
        "--assert",
        "--x-initial",
        "unique",
        "--top-module",
        f"{dut_name}_tb",
        f"{dut_name}.sv",
        f"{dut_name}_tb.sv",
    ]
    mut_max = int(knobs.get("mutation_max") or 4)
    mut_explicit = "mutation_max" in (knob_overrides or {}) or "mutation_max" in (
        PROFILES.get(plan["profile"], {}).get("knobs") or {}
    )

    def _mutation_sized(rtl_text: str, bench: str) -> Dict[str, Any]:
        return mutation_test(
            rtl_text, bench, rtl_name=clean_rtl[0][0], tb_name=f"{dut_name}_tb.sv", max_mutants=mut_max
        )

    def _mutation_off(rtl_text: str, bench: str) -> Dict[str, Any]:
        return {"skipped": True, "reason": "mutation not selected in strategy profile"}

    if not plan_runs(plan, "mutation"):
        mutation_fn: Optional[Callable[..., Dict[str, Any]]] = _mutation_off
    else:
        mutation_fn = _mutation_sized if mut_explicit else None

    loop = await run_closed_loop(
        tb_sv=tb_sv,
        rtl_sources=clean_rtl,
        tb_name=f"{dut_name}_tb.sv",
        dut_name=dut_name,
        protocol=proto,
        skeleton_sv=skeleton_sv,
        stamp=lambda code, engine, model, protocol: stamp_tb_header(
            code, engine=engine, model=model, protocol=protocol
        ),
        mechanical_repair=lambda s: repair_class_sv_tb(
            s,
            dut_name=dut_name,
            required_ports=req_ports,
            dut_outputs=dut_outs,
            protocol=proto,
            port_specs=port_specs,
        ),
        mutation_fn=mutation_fn,
        analysis=design_analysis,
        tool_versions=tvers,
        model=model_label,
        seeds=list(run_seeds),
        claim_label=claim_label,
        checker_source=checker_source,
        level=level,
        profile=prof,
        reproduce_command=repro_cmd,
        coverage=True,
        project_id=project_id,
        generation_id=generation_id,
        formal=formal_res.get("signoff_formal"),
        sva_source=formal_res.get("sva") or sva_pack.get("sva") or "",
        strategies=findings or None,
    )
    for ev in loop.events:
        yield ev
    final_tb = loop.tb_sv or tb_sv
    learning = dict(loop.learning or {})
    tb_claim_final = dict(tb_claim)
    tb_claim_final["label"] = claim_label
    learning["claim"] = public_claim(tb_claim_final, sim_pass=learning.get("sim_pass"))
    learning["claim"]["checker_source"] = checker_source
    learning["tb_competitive_score"] = tb_score
    learning["formal_verify"] = {
        "ok": formal_res.get("ok"),
        "status": formal_res.get("status"),
        "engine": formal_res.get("engine"),
        "proof_kind": formal_res.get("proof_kind"),
        "property_count": len(formal_res.get("properties") or []),
        "llm_enriched": bool(sva_pack.get("llm_enriched")),
        "modes": formal_res.get("mode_results"),
        "cover_summary": formal_res.get("cover_summary"),
    }
    learning["strategy_plan"] = {
        "profile": plan["profile"],
        "label": plan["label"],
        "run_ids": plan["run_ids"],
        "knobs": {k: v for k, v in knobs.items() if k != "formal_modes"},
        "advisor": plan.get("advisor"),
    }
    learning["strategy_findings"] = findings
    sim_ok = bool(learning.get("sim_pass"))
    mut_info = learning.get("mutation") or {}
    yield {
        "type": "stage",
        "stage": "simulate",
        "status": "done" if sim_ok else "error",
        "message": (
            f"Simulation {'PASS' if sim_ok else 'FAIL'} · "
            f"Mutation kill rate: {mut_info.get('kill_rate') if mut_info.get('kill_rate') is not None else 'n/a'}"
        ),
    }

    # ---- Stage 5: Deep CDC / RDC Analysis ----
    yield {"type": "stage", "stage": "cdc", "status": "running", "message": "Running structural CDC / RDC domain check…"}
    cdc_heur = analyze_rtl_texts(clean_rtl)
    try:
        cdc_dp = analyze_deep(clean_rtl)
    except Exception:
        cdc_dp = None
    unsafe_cnt = len(
        [
            f
            for f in (cdc_heur.get("findings") or [])
            if str(f.get("severity") or "").lower() in ("error", "high", "critical")
        ]
    )
    cdc_result = {
        "heuristic": cdc_heur,
        "deep": cdc_dp,
        "summary": {
            "clock_count": len(cdc_heur.get("clocks") or []),
            "unsafe_crossings": unsafe_cnt,
        },
    }
    yield {
        "type": "stage",
        "stage": "cdc",
        "status": "done",
        "message": f"CDC check complete ({len(cdc_heur.get('clocks') or [])} clock domain(s), {unsafe_cnt} high-risk crossing(s))",
    }

    # ---- Stage 6: Sign-Off Stamp & ChipSutra-VLSI Executive Review ----
    yield {"type": "stage", "stage": "signoff", "status": "running", "message": f"Stamping SHA-256 evidence record & running {model_label} Sign-Off Analyst…"}
    signoff_rec = learning.get("signoff_record")
    recs = [signoff_rec] if isinstance(signoff_rec, dict) else []
    from signoff_evidence import aggregate_project_verdict

    proj_verdict = aggregate_project_verdict(recs)
    analysis = await analyze_signoff_with_llm(
        proj_verdict,
        recs,
        formal_runs=[formal_res],
        cdc_runs=[cdc_result],
        llm_complete=llm_review_complete if (use_llm_eff and plan_runs(plan, "llm_signoff_review")) else None,
        model_name=model_label,
    )
    analysis["strategy_findings"] = findings
    learning["signoff_analysis"] = analysis
    yield {
        "type": "stage",
        "stage": "signoff",
        "status": "done",
        "message": analysis.get("headline") or "Sign-off analysis complete.",
    }

    yield {
        "type": "pipeline_result",
        "dut_name": dut_name,
        "protocol": proto,
        "tb_sv": final_tb,
        "tb_engine": loop.engine or tb_engine,
        "sva_sv": formal_res.get("sva") or sva_pack.get("sva") or "",
        "formal_result": formal_res,
        "cdc_result": cdc_result,
        "learning": learning,
        "signoff_record": signoff_rec,
        "analysis": analysis,
        "plan": plan,
        "strategy_results": strategy_results,
        "findings": findings,
    }
