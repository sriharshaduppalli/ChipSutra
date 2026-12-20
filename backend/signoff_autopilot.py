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
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

from bench_claim import admit_tb_source, public_claim
from cdc import analyze_rtl_texts
from cdc_deep import analyze_deep
from closed_loop import run_closed_loop
from core.errors import public_error
from design_analyze import analyze_design
from dv_mutation import first_killing_mutant
from dv_verify import verilator_bin, verify_testbench
from eda_tools import tool_versions
from formal_verify import enrich_sva_with_llm, run_formal_verification
from rtl_ports import extract_modules
from signoff_evidence import PROFILE_READINESS, PROFILE_SIGNOFF, verify_record
from tb_class_lint import lint_class_sv_tb, repair_class_sv_tb, score_class_sv_competitive
from tb_lint import extract_sv, stamp_tb_header
from tb_model_fill import ScoreboardFillError, build_fill_prompt, scoreboard_from_reply
from tb_skeleton import render_class_sv_tb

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
        "label": "Independent Predictor Provenance",
        "category": "Methodology",
        "remediation": "Add a golden reference predictor or run Auto-Verify with ChipSutra-VLSI scoreboard synthesis + mutant kill proof.",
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
) -> AsyncIterator[Dict[str, Any]]:
    """End-to-end 1-Click Auto-Verify async generator yielding structured events.

    Final yielded item has `type == "pipeline_result"` with all artifacts (`tb_sv`,
    `sva_sv`, `formal_result`, `cdc_result`, `learning`, `signoff_record`, `analysis`)
    ready for DB persistence by `server.py`.
    """
    prof = profile if profile in (PROFILE_READINESS, PROFILE_SIGNOFF) else PROFILE_READINESS
    clean_rtl = [(n or f"dut_{i}.sv", b) for i, (n, b) in enumerate(rtl_sources or []) if (b or "").strip()]
    if not clean_rtl:
        yield {"type": "error", "stage": "analyze", "message": "No readable RTL sources in project."}
        return

    rtl_blob = "\n\n".join(b for _, b in clean_rtl)
    rtl_names = [n for n, _ in clean_rtl]

    # ---- Stage 1: Design & Protocol Intelligence ----
    yield {"type": "stage", "stage": "analyze", "status": "running", "message": "Analyzing RTL ports, clocks/resets, and protocol contracts…"}
    mods = extract_modules(rtl_blob)
    if not mods or not mods[0].get("ports"):
        yield {"type": "error", "stage": "analyze", "message": "Could not extract a SystemVerilog module with ports from selected RTL."}
        return

    mod0 = mods[0]
    dut_name = mod0.get("name") or "dut"
    design_analysis = analyze_design(mods, rtl_text=rtl_blob, prompt=spec_text)
    proto = design_analysis.get("protocol") or "generic"
    tb_claim = admit_tb_source(rtl_blob, prompt=spec_text)
    claim_label = str(tb_claim.get("label") or "unproven")
    checker_source = "golden_class" if claim_label == "golden" else "x_check_only"

    yield {
        "type": "stage",
        "stage": "analyze",
        "status": "done",
        "message": f"Detected `{dut_name}` (protocol: `{proto}`, {len(mod0.get('ports') or [])} ports, initial claim: `{claim_label}`)",
        "dut": dut_name,
        "protocol": proto,
        "claim": claim_label,
    }

    # ---- Stage 2: Automatic Layered Testbench Synthesis ----
    yield {"type": "stage", "stage": "testbench", "status": "running", "message": f"Synthesizing layered SystemVerilog testbench for `{dut_name}`…"}
    seed0 = int(seeds[0]) if seeds else 1
    skeleton_sv = render_class_sv_tb(mod0, cycles=cycles, seed=seed0)
    tb_sv = skeleton_sv
    tb_engine = "golden_class_sv" if claim_label == "golden" else "auto_class_sv"

    port_specs = mod0.get("ports") or []
    req_ports = [p["name"] for p in port_specs if p.get("name")]
    dut_outs = [
        p["name"]
        for p in port_specs
        if p.get("name") and (p.get("direction") or "").lower() in ("output", "out", "inout")
    ]

    # 2a. If custom/unknown DUT (`unproven`) and LLM fill callback available, synthesize scoreboard + prove mutant kill!
    if claim_label == "unproven" and use_llm and llm_fill_complete:
        yield {
            "type": "log",
            "stage": "testbench",
            "level": "info",
            "line": f"[auto-verify] Custom DUT `{dut_name}` has no built-in protocol golden — invoking {model_label} scoreboard synthesis…",
        }
        try:
            fill_prompt = build_fill_prompt(module=mod0, rtl=rtl_blob[:4000], protocol=proto)
            fill_reply = await llm_fill_complete(fill_prompt)
            out_name = dut_outs[0] if dut_outs else "y"
            filled = scoreboard_from_reply(fill_reply or "", out_name=str(out_name))
            cand_fill_tb = render_class_sv_tb(mod0, cycles=cycles, seed=seed0, scoreboard_fill=filled)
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
                        tb_engine = "chipsutra_vlsi_promoted_tb"
                        claim_label = "promoted"
                        checker_source = "model_from_rtl"
                        yield {
                            "type": "log",
                            "stage": "testbench",
                            "level": "success",
                            "line": f"[auto-verify] {model_label} scoreboard verified & killed mutant `{kill_chk.get('mutant')}` — claim promoted!",
                        }
        except ScoreboardFillError as sfe:
            yield {"type": "log", "stage": "testbench", "level": "warn", "line": f"[auto-verify] Scoreboard fill skipped: {sfe.public}"}
        except Exception as exc:
            yield {"type": "log", "stage": "testbench", "level": "warn", "line": public_error(exc, "Scoreboard synthesis")}

    # 2b. Optional full LLM layered TB generation when requested & golden not needed/comparable
    elif use_llm and llm_tb_complete:
        try:
            cand_raw, used_model = await llm_tb_complete(rtl_blob, mod0, design_analysis)
            cand_sv = extract_sv(cand_raw or "")
            if cand_sv:
                cand_sv = repair_class_sv_tb(
                    cand_sv,
                    dut_name=dut_name,
                    required_ports=req_ports,
                    dut_outputs=dut_outs,
                    protocol=proto,
                    port_specs=port_specs,
                )
                ok_cls, _ = lint_class_sv_tb(
                    cand_sv,
                    dut_name=dut_name,
                    required_ports=req_ports,
                    dut_outputs=dut_outs,
                    protocol=proto,
                    port_specs=port_specs,
                )
                sc_cand = score_class_sv_competitive(
                    cand_sv,
                    required_ports=req_ports,
                    dut_outputs=dut_outs,
                    protocol=proto,
                    port_specs=port_specs,
                )
                if ok_cls and sc_cand.get("premium_bar"):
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
    tb_sv = stamp_tb_header(tb_sv, engine=tb_engine, model=model_label, protocol=proto)
    yield {
        "type": "stage",
        "stage": "testbench",
        "status": "done",
        "message": f"Testbench `{dut_name}_tb.sv` ready (engine: `{tb_engine}`, quality score: {tb_score.get('score')}/100)",
        "tb_score": tb_score.get("score"),
        "engine": tb_engine,
    }

    # ---- Stage 3: Auto Formal / SVA Property Synthesis & Verification ----
    yield {"type": "stage", "stage": "formal", "status": "running", "message": f"Synthesizing & proving formal SVA properties for `{dut_name}`…"}
    sva_pack = await enrich_sva_with_llm(
        rtl_text=rtl_blob,
        spec_text=spec_text,
        dut=dut_name,
        depth=20,
        llm_complete=llm_sva_complete if use_llm else None,
    )
    formal_res = await asyncio.to_thread(
        run_formal_verification,
        clean_rtl,
        spec_text=spec_text,
        top_module=dut_name,
        depth=20,
        sva_override=sva_pack.get("sva"),
        tb_sources=[(f"{dut_name}_tb.sv", tb_sv)],
        seeds=tuple(seeds or (1,)),
    )
    f_stat = "done" if formal_res.get("ok") else "error"
    yield {
        "type": "stage",
        "stage": "formal",
        "status": f_stat,
        "message": (
            f"Formal SVA {str(formal_res.get('status') or '').upper()} via `{formal_res.get('engine')}` "
            f"({len(formal_res.get('properties') or [])} properties)"
        ),
        "engine": formal_res.get("engine"),
        "property_count": len(formal_res.get("properties") or []),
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
        analysis=design_analysis,
        tool_versions=tvers,
        model=model_label,
        seeds=list(seeds or [1]),
        claim_label=claim_label,
        level=level,
        profile=prof,
        reproduce_command=repro_cmd,
        coverage=True,
        project_id=project_id,
        generation_id=generation_id,
        formal=formal_res.get("signoff_formal"),
        sva_source=formal_res.get("sva") or sva_pack.get("sva") or "",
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
    }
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
        llm_complete=llm_review_complete if use_llm else None,
        model_name=model_label,
    )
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
    }
