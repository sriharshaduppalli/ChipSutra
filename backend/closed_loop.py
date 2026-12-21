"""Generate closed loop: sim → classify/repair ≤N → skeleton → mutation → evidence.

Keeps LLM generate+repair serial (one stream). Overlaps only mutation Verilator jobs.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from core.errors import public_error

from debug_classify import classify_log, debug_prompt_block
from dv_verify import (
    is_toolchain_failure,
    verify_skip_message,
    verify_status_for_learning,
    verify_testbench,
    verilator_bin,
)
from evidence_pack import evidence_document
from failfix_log import append_failfix
from signoff_evidence import artifact_entry, build_record


def env_enabled(name: str, default: str = "auto", *, tool_present: bool = True) -> bool:
    raw = (os.environ.get(name) or default).strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    if raw in ("1", "true", "yes", "on"):
        return True
    return bool(tool_present)


def repair_round_limit() -> int:
    try:
        n = int((os.environ.get("CHIPSUTRA_REPAIR_ROUNDS") or "2").strip())
    except ValueError:
        n = 2
    return max(0, min(4, n))


def mutation_max_mutants() -> int:
    try:
        n = int((os.environ.get("CHIPSUTRA_MUTATION_MAX") or "4").strip())
    except ValueError:
        n = 4
    return max(1, min(6, n))


def compact_mutation(mut: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not mut:
        return None
    return {
        "skipped": mut.get("skipped"),
        "reason": mut.get("reason"),
        "baseline_pass": mut.get("baseline_pass"),
        "kill_rate": mut.get("kill_rate"),
        "killed": mut.get("killed"),
        "survived": mut.get("survived"),
        "total": mut.get("total"),
        "workers": mut.get("workers"),
        "mutants": [
            {"mutant": m.get("mutant"), "status": m.get("status")}
            for m in (mut.get("mutants") or [])[:8]
        ],
    }


@dataclass
class ClosedLoopResult:
    tb_sv: str
    engine: Optional[str] = None
    learning: Dict[str, Any] = field(default_factory=dict)
    events: List[Dict[str, Any]] = field(default_factory=list)
    # before→after repair pairs (sim evidence + who fixed it) for the learning loop
    repair_pairs: List[Dict[str, Any]] = field(default_factory=list)


def _progress(stage: str, message: str, **extra: Any) -> Dict[str, Any]:
    ev: Dict[str, Any] = {"type": "progress", "stage": stage, "message": message}
    ev.update(extra)
    return ev


def _replace(content: str, engine: str) -> Dict[str, Any]:
    return {"type": "replace", "content": content, "engine": engine}


def _sim_ok(vres: Dict[str, Any]) -> bool:
    return bool(vres.get("ok")) and not vres.get("skipped")


def _code_lines(sv: str) -> List[str]:
    """Bench body without comment-only lines, so a stamped header does not count as a change."""
    return [ln.strip() for ln in (sv or "").splitlines() if ln.strip() and not ln.strip().startswith("//")]


async def run_closed_loop(
    *,
    tb_sv: str,
    rtl_sources: List[Tuple[str, str]],
    tb_name: str,
    dut_name: str = "dut",
    protocol: str = "generic",
    skeleton_sv: str = "",
    stamp: Optional[Callable[..., str]] = None,
    mechanical_repair: Optional[Callable[[str], str]] = None,
    llm_repair: Optional[Callable[..., Awaitable[Tuple[str, bool]]]] = None,
    verify_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    mutation_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    analysis: Optional[Dict[str, Any]] = None,
    tool_versions: Optional[Dict[str, Any]] = None,
    model: str = "",
    seeds: Optional[List[Any]] = None,
    claim_label: str = "",
    checker_source: str = "",
    level: str = "block",
    profile: str = "readiness",
    reproduce_command: Optional[List[str]] = None,
    coverage: bool = False,
    project_id: str = "",
    generation_id: Optional[str] = None,
    formal: Optional[Dict[str, Any]] = None,
    sva_source: str = "",
    strategies: Optional[List[Dict[str, Any]]] = None,
) -> ClosedLoopResult:
    """Sim-run gate with bounded repair, then mutation + evidence on PASS."""
    verify = verify_fn or verify_testbench
    has_v = bool(verilator_bin()) if verify_fn is None else True
    if not env_enabled("CHIPSUTRA_SIM_GATE", "auto", tool_present=has_v):
        return ClosedLoopResult(tb_sv=tb_sv, learning={"sim_gate": "disabled"})

    events: List[Dict[str, Any]] = []
    learning: Dict[str, Any] = {}
    engine: Optional[str] = None
    tb = tb_sv
    proto = protocol or "generic"

    # Whether the injected verifier understands the coverage kwarg. A custom
    # verify_fn (tests, alternate engine) may not; the sim result matters more
    # than the coverage number, so degrade rather than fail.
    _verify_takes_coverage = True
    if coverage and verify_fn is not None:
        try:
            import inspect as _inspect

            _params = _inspect.signature(verify_fn).parameters
            _verify_takes_coverage = "coverage" in _params or any(
                p.kind == p.VAR_KEYWORD for p in _params.values()
            )
        except (TypeError, ValueError):
            _verify_takes_coverage = False

    def _run(code: str) -> Dict[str, Any]:
        # Coverage is collected on the sim run itself: Verilator needs the flags
        # at build time, so it cannot be measured after the fact without a
        # second build. Passing it here means the final vrun carries the numbers
        # the sign-off gate needs.
        if coverage and _verify_takes_coverage:
            return verify(
                rtl_sources, code, tb_name=tb_name, mode="run", coverage=True
            )
        return verify(rtl_sources, code, tb_name=tb_name, mode="run")

    def _stamp(code: str, eng: str) -> str:
        if stamp:
            return stamp(code, engine=eng, model=model or "llm", protocol=proto)
        return code

    events.append(_progress("verify", "Sim-run closed loop…"))
    vrun = _run(tb)
    if vrun.get("skipped"):
        outage = is_toolchain_failure(vrun)
        learning["sim_gate"] = "toolchain_unavailable" if outage else "skipped"
        learning.update(verify_status_for_learning(vrun))
        events.append(_progress("verify", verify_skip_message(vrun)))
        learning["evidence"] = evidence_document(
            dut_name=dut_name or "dut",
            protocol=proto,
            sim_pass=None,
            analysis=analysis,
            tool_versions=tool_versions,
            notes=[
                (
                    "Community evidence pack — Verilator toolchain failed to launch; not verified."
                    if outage
                    else "Community evidence pack — Verilator skipped (not on PATH or gate off)."
                ),
                "Not vendor sign-off.",
            ],
        )
        return ClosedLoopResult(tb_sv=tb, learning=learning, events=events)

    max_rounds = repair_round_limit()
    rounds = 0
    repair_pairs: List[Dict[str, Any]] = []
    # An independent golden bench that built and then reported FAIL is evidence
    # against the DUT. Editing that bench until it passes would weaken the check.
    golden_hold = (claim_label or "").strip().lower() == "golden" and vrun.get("reason") == "sim_failed"
    if golden_hold:
        learning["golden_fail_held"] = True
        events.append(_progress(
            "verify",
            "Golden bench FAIL on a clean build: the DUT disagrees with the independent model; the bench is not edited",
        ))

    def _pair(before: str, after: str, prior: Dict[str, Any], classified: Dict[str, Any], fixed_by: str, after_run: Dict[str, Any]) -> None:
        errs = list(prior.get("errors") or [])[:4]
        log_tail = (prior.get("sim_log") or "").strip().splitlines()[-4:]
        repair_pairs.append(
            {
                "stage": "sim_repair",
                "fixed_by": fixed_by,
                "category": (classified or {}).get("top_category") or "sim_fail",
                "errors": errs + log_tail,
                "before_sv": before,
                "after_sv": after,
                "verified": bool(_sim_ok(after_run)),
            }
        )

    while (not golden_hold) and (not _sim_ok(vrun)) and rounds < max_rounds:
        rounds += 1
        log = ((vrun.get("sim_log") or "") + "\n" + "\n".join(vrun.get("errors") or []))[:8000]
        classified = classify_log(log, prior_code=tb)
        learning["last_debug"] = {
            "top_category": classified.get("top_category"),
            "summary": classified.get("summary"),
        }
        hint = (classified.get("summary") or "sim FAIL")[:120]
        events.append(_progress("repair", f"Repair round {rounds}/{max_rounds}: {hint}"))

        changed = False
        if mechanical_repair:
            try:
                fixed = mechanical_repair(tb)
            except Exception:
                fixed = tb
            if fixed and fixed.strip() and fixed != tb:
                prior_tb, prior_run = tb, vrun
                tb = _stamp(fixed, "llm_repaired")
                engine = "llm_repaired"
                changed = True
                events.append(_replace(tb, engine))
                vrun = _run(tb)
                _pair(prior_tb, tb, prior_run, classified, "mechanical", vrun)
                if _sim_ok(vrun):
                    break

        if (not _sim_ok(vrun)) and llm_repair:
            try:
                events.append(_progress("repair", f"LLM repair round {rounds}…"))
                block = debug_prompt_block(classified)
                cand, ok_llm = await llm_repair(
                    tb,
                    classified,
                    vrun,
                    extra_hint=block,
                )
            except Exception:
                cand, ok_llm = tb, False
            if ok_llm and cand and cand.strip():
                if mechanical_repair:
                    try:
                        cand = mechanical_repair(cand)
                    except Exception:
                        pass
                prior_tb, prior_run = tb, vrun
                tb = _stamp(cand, "llm_repaired")
                engine = "llm_repaired"
                changed = True
                events.append(_replace(tb, engine))
                vrun = _run(tb)
                _pair(prior_tb, tb, prior_run, classified, "model", vrun)
        if not changed:
            break

    learning["repair_rounds"] = rounds

    if (not _sim_ok(vrun)) and (skeleton_sv or "").strip() and not (
        golden_hold and _code_lines(skeleton_sv) == _code_lines(tb)
    ):
        tb = _stamp(skeleton_sv, "skeleton_fallback")
        engine = "skeleton_fallback"
        learning["skeleton_fallback"] = True
        events.append(_replace(tb, engine))
        events.append(_progress("verify", "Sim FAIL — DUT-correct skeleton fallback"))
        vrun = _run(tb)

    learning.update(verify_status_for_learning(vrun))
    sim_pass = bool(_sim_ok(vrun))
    learning["sim_pass"] = sim_pass
    if sim_pass:
        events.append(_progress("verify", "Sim-run PASS"))
    else:
        events.append(_progress("verify", "Sim-run FAIL (kept best candidate)"))

    mut_compact = None
    want_mut = env_enabled("CHIPSUTRA_MUTATION", "auto", tool_present=has_v)
    # Cost gate: mutation on an unproven bench buys nothing. The sign-off record
    # blocks on g_claim for unproven inputs regardless of kill rate, so those
    # builds cannot change any verdict. Measured cost: 1 baseline + up to 4
    # mutants per generate, each a full Verilator build.
    claim_l = (claim_label or "").strip().lower()
    mut_blocked_by_claim = claim_l in ("unproven", "refuse")
    if sim_pass and want_mut and mut_blocked_by_claim:
        events.append(
            _progress(
                "mutation",
                f"Mutation skipped: bench claim is '{claim_l}' — kill rate cannot unblock sign-off",
            )
        )
        learning["mutation_skipped_claim"] = claim_l
    elif sim_pass and want_mut:
        events.append(_progress("mutation", "Mutation test (parallel Verilator)…"))
        rtl_blob = "\n\n".join(body for _n, body in rtl_sources if body)
        rtl_name = (rtl_sources[0][0] if rtl_sources else "dut.sv") or "dut.sv"
        try:
            if mutation_fn:
                mut = mutation_fn(rtl_blob, tb)
            else:
                from dv_mutation import mutation_test

                mut = mutation_test(
                    rtl_blob,
                    tb,
                    rtl_name=rtl_name,
                    tb_name=tb_name,
                    max_mutants=mutation_max_mutants(),
                )
        except Exception as e:
            mut = {"skipped": True, "reason": public_error(e, "Mutation run")}
        mut_compact = compact_mutation(mut)
        learning["mutation"] = mut_compact
        kr = (mut_compact or {}).get("kill_rate")
        if kr is not None:
            events.append(
                _progress(
                    "mutation",
                    f"Kill rate {kr} ({(mut_compact or {}).get('killed')}/{(mut_compact or {}).get('total')})",
                    kill_rate=kr,
                )
            )
        elif (mut_compact or {}).get("skipped"):
            events.append(_progress("mutation", "Mutation skipped"))

    formal_doc = formal
    sva_art_body = sva_source or ""
    if (
        formal_doc is None
        and verify_fn is None
        and sim_pass
        and has_v
        and env_enabled("CHIPSUTRA_AUTO_FORMAL", "auto", tool_present=has_v)
    ):
        try:
            import asyncio as _aio
            from formal_verify import run_formal_verification

            events.append(_progress("formal", "Auto-formal SVA verification…"))
            fres = await _aio.to_thread(
                run_formal_verification,
                rtl_sources,
                top_module=dut_name or None,
                tb_sources=[(tb_name or "dut_tb.sv", tb)] if (tb or "").strip() else None,
                seeds=(1,),
            )
            formal_doc = fres.get("signoff_formal")
            sva_art_body = fres.get("sva") or ""
            learning["formal_verify"] = {
                "ok": fres.get("ok"),
                "status": fres.get("status"),
                "engine": fres.get("engine"),
                "proof_kind": fres.get("proof_kind"),
                "property_count": len(fres.get("properties") or []),
                "failed_properties": fres.get("failed_properties") or [],
            }
            events.append(
                _progress(
                    "formal",
                    f"Auto-formal {str(fres.get('status') or 'done').upper()} via {fres.get('engine')} "
                    f"({len(fres.get('properties') or [])} properties)",
                )
            )
        except Exception as exc:
            learning["formal_verify_error"] = public_error(exc, "Auto-formal SVA run")

    evidence = evidence_document(
        dut_name=dut_name or "dut",
        protocol=proto,
        sim_pass=sim_pass,
        mutation=mut_compact,
        analysis=analysis,
        tool_versions=tool_versions,
        notes=[
            "Community evidence pack — Verilator/Yosys/SBY, not vendor sign-off.",
            f"repair_rounds={rounds}",
        ],
    )
    learning["evidence"] = evidence

    # Immutable sign-off evidence record: SHAs, tools, seeds, gates, decision.
    # Separate from the community evidence pack — this one is hash-stamped and
    # gated, and it never promotes a Verilator run to vendor sign-off.
    try:
        arts: Dict[str, Any] = {}
        rtl_arts = [
            artifact_entry(name or f"dut{idx}.sv", body)
            for idx, (name, body) in enumerate(rtl_sources or [])
            if (body or "").strip()
        ]
        if rtl_arts:
            arts["rtl"] = rtl_arts
        if (tb or "").strip():
            arts["tb"] = [artifact_entry(tb_name or "dut_tb.sv", tb)]
        if sva_art_body.strip():
            arts["sva"] = [artifact_entry(f"{dut_name or 'dut'}_sva.sv", sva_art_body)]
        learning["signoff_record"] = build_record(
            project_id=project_id,
            generation_id=generation_id,
            dut_name=dut_name or "dut",
            top_module=dut_name or None,
            level=level,
            profile=profile,
            protocol=proto,
            claim_label=claim_label or "",
            checker_source=checker_source or "",
            artifacts=arts,
            simulator={
                "engine": vrun.get("engine") or "verilator",
                "version": (tool_versions or {}).get("verilator"),
                "provenance": "local",
            },
            tool_versions=tool_versions,
            compile_ok=True if vrun.get("reason") == "sim_failed" else vrun.get("ok"),
            sim_pass=sim_pass,
            seeds=seeds or [],
            sim_log=(vrun.get("sim_log") or ""),
            mutation=mut_compact,
            coverage=(vrun.get("coverage") if coverage else None),
            formal=formal_doc,
            reproduce_command=reproduce_command,
            strategies=strategies,
        )
    except Exception as exc:  # evidence must never break generation
        learning["signoff_record_error"] = public_error(exc, "Sign-off evidence record")

    if rounds or engine == "skeleton_fallback":
        append_failfix(
            {
                "dut": dut_name,
                "protocol": proto,
                "engine": engine,
                "repair_rounds": rounds,
                "sim_pass": sim_pass,
                "kill_rate": (mut_compact or {}).get("kill_rate"),
                "debug": learning.get("last_debug"),
            }
        )

    return ClosedLoopResult(
        tb_sv=tb, engine=engine, learning=learning, events=events, repair_pairs=repair_pairs
    )
