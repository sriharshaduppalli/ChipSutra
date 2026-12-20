"""Multi-algorithm verification: strategy registry, profiles and advisor.

Users pick a verification *profile* (Quick Smoke, Bug Hunt, Formal Proof, ...)
or individual *strategies*; ChipSutra resolves that into an executable plan for
the concrete design and the tools actually installed.

Division of labour (non-negotiable):
- The plan is chosen by deterministic rules over measured design traits, so the
  same design + goal + toolchain always yields the same plan, with or without
  an LLM.
- `chipsutra-vlsi` explains the plan and may *add* registered, applicable
  strategies. It cannot remove a strategy, invent one, change a gate, or
  produce a verdict. Verdicts come only from simulators and solvers.
- Every strategy states its proof strength honestly: ``bug_finding`` (can find
  bugs, proves nothing), ``bounded`` (no failure within a stated bound) or
  ``complete`` (exhaustive / unbounded for the stated scope).
"""
from __future__ import annotations

import re
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence

from core.toolchain import find_tool
from dv_verify import verilator_bin
from exhaustive_tb import DEFAULT_MAX_BITS, exhaustive_applicability
from tb_skeleton import classify_ports

FAMILIES = {
    "stimulus": "Stimulus generation",
    "checking": "Checking / oracles",
    "formal": "Formal & property",
    "confidence": "Checker confidence",
    "reasoning": "ChipSutra-VLSI reasoning",
}

# requires: tool groups; each inner tuple is any-of. scope: any|sequential|combinational.
STRATEGIES: Dict[str, Dict[str, Any]] = {
    "directed_smoke": {
        "family": "stimulus",
        "label": "Directed + reset smoke",
        "description": "Layered Pure SV bench with reset, mid-test reset and directed corner cases.",
        "proof_strength": "bug_finding",
        "scope": "any",
        "requires": [("verilator",)],
        "cost": 1,
        "llm": False,
        "always_on": True,
    },
    "constrained_random": {
        "family": "stimulus",
        "label": "Constrained-random multi-seed regression",
        "description": "Re-runs the bench across independent seeds; any failing seed is a reproducible bug.",
        "proof_strength": "bug_finding",
        "scope": "any",
        "requires": [("verilator",)],
        "cost": 2,
        "llm": False,
    },
    "exhaustive": {
        "family": "stimulus",
        "label": "Exhaustive input-space enumeration",
        "description": "Applies every input vector of a small combinational DUT; complete for that input space.",
        "proof_strength": "complete",
        "scope": "combinational",
        "requires": [("verilator",)],
        "cost": 1,
        "llm": False,
    },
    "coverage_closure": {
        "family": "stimulus",
        "label": "Coverage-driven closure loop",
        "description": "Escalates transaction count and seeds until line/toggle coverage reaches the target.",
        "proof_strength": "bug_finding",
        "scope": "any",
        "requires": [("verilator",)],
        "cost": 3,
        "llm": False,
    },
    "reference_scoreboard": {
        "family": "checking",
        "label": "Reference-model scoreboard",
        "description": "Protocol golden predictor, or a promoted model predictor, checks every transaction.",
        "proof_strength": "bug_finding",
        "scope": "any",
        "requires": [],
        "cost": 1,
        "llm": False,
        "always_on": True,
    },
    "llm_scoreboard": {
        "family": "checking",
        "label": "ChipSutra-VLSI predictor synthesis",
        "description": "For custom DUTs the model drafts predict()/check(); promoted only after a mutant kill.",
        "proof_strength": "bug_finding",
        "scope": "any",
        "requires": [("verilator",)],
        "cost": 2,
        "llm": True,
    },
    "best_of_n": {
        "family": "checking",
        "label": "Best-of-N testbench selection",
        "description": "Drafts N candidate benches and keeps the one the simulator proves best (PASS + mutant kill).",
        "proof_strength": "bug_finding",
        "scope": "any",
        "requires": [("verilator",)],
        "cost": 4,
        "llm": True,
    },
    "sva_bmc": {
        "family": "formal",
        "label": "Bounded SVA property check",
        "description": "Auto-synthesized protocol SVA under SymbiYosys BMC or Verilator --assert.",
        "proof_strength": "bounded",
        "scope": "sequential",
        "requires": [("sby", "verilator")],
        "cost": 2,
        "llm": False,
    },
    "formal_prove": {
        "family": "formal",
        "label": "k-induction full proof",
        "description": "Unbounded proof of every assertion with SymbiYosys; bounded fallback without it.",
        "proof_strength": "complete",
        "scope": "sequential",
        "requires": [("sby", "verilator")],
        "cost": 3,
        "llm": False,
    },
    "cover_reachability": {
        "family": "formal",
        "label": "Cover-property reachability",
        "description": "Measures which cover properties are reached; an unreached cover is a stimulus or design hole.",
        "proof_strength": "bounded",
        "scope": "sequential",
        "requires": [("sby", "verilator")],
        "cost": 2,
        "llm": False,
    },
    "equivalence": {
        "family": "formal",
        "label": "RTL-vs-RTL equivalence",
        "description": "Proves a revised RTL (ECO / refactor) matches the reference RTL output-for-output.",
        "proof_strength": "complete",
        "scope": "any",
        "requires": [("eqy", "yosys", "verilator")],
        "cost": 3,
        "llm": False,
        "needs_reference": True,
    },
    "mutation": {
        "family": "confidence",
        "label": "Mutation fault injection",
        "description": "Injects RTL faults; a bench that cannot kill them is not checking anything.",
        "proof_strength": "bug_finding",
        "scope": "any",
        "requires": [("verilator",)],
        "cost": 3,
        "llm": False,
    },
    "assertion_kill": {
        "family": "confidence",
        "label": "Assertion mutation score",
        "description": "Scores every SVA assertion against injected RTL faults; flags vacuous, unsound and redundant ones.",
        "proof_strength": "bug_finding",
        "scope": "sequential",
        "requires": [("verilator",)],
        "cost": 3,
        "llm": False,
    },
    "cdc": {
        "family": "confidence",
        "label": "Structural CDC / RDC check",
        "description": "Finds unsynchronized clock- and reset-domain crossings.",
        "proof_strength": "bug_finding",
        "scope": "any",
        "requires": [],
        "cost": 1,
        "llm": False,
        "always_on": True,
    },
    "llm_sva_enrichment": {
        "family": "reasoning",
        "label": "ChipSutra-VLSI SVA enrichment",
        "description": "Model drafts design-specific invariants, accepted only after SVA lint and Verilator lint.",
        "proof_strength": "bounded",
        "scope": "sequential",
        "requires": [],
        "cost": 2,
        "llm": True,
    },
    "llm_assertion_synthesis": {
        "family": "reasoning",
        "label": "Mutation-guided assertion synthesis",
        "description": "Model drafts assertions aimed at faults nothing caught; kept only if they hold on clean RTL and kill the fault.",
        "proof_strength": "bug_finding",
        "scope": "sequential",
        "requires": [("verilator",)],
        "cost": 3,
        "llm": True,
    },
    "llm_signoff_review": {
        "family": "reasoning",
        "label": "ChipSutra-VLSI sign-off analyst",
        "description": "Executive review grounded strictly in the stamped evidence record.",
        "proof_strength": "bug_finding",
        "scope": "any",
        "requires": [],
        "cost": 1,
        "llm": True,
    },
}

_DEFAULT_KNOBS: Dict[str, Any] = {
    "seeds": [1, 7],
    "cycles": 48,
    "formal_depth": 20,
    "mutation_max": 4,
    "best_of_n": 0,
    "coverage_target": 70.0,
    "closure_iterations": 0,
    "exhaustive_max_bits": DEFAULT_MAX_BITS,
    "assertion_mutants": 6,
    "assertion_targets": 3,
    "assertion_kill_min": 0.0,
    "use_llm": True,
    "model_tier": "7b",
    "signoff_profile": "readiness",
}

PROFILES: Dict[str, Dict[str, Any]] = {
    "standard": {
        "label": "Standard Auto-Verify",
        "goal": "Balanced block readiness in one click.",
        "strategies": [
            "directed_smoke", "reference_scoreboard", "llm_scoreboard", "sva_bmc",
            "llm_sva_enrichment", "mutation", "cdc", "llm_signoff_review",
        ],
        "knobs": {},
    },
    "quick_smoke": {
        "label": "Quick Smoke",
        "goal": "Seconds on a laptop: does it elaborate, reset and run cleanly?",
        "strategies": ["directed_smoke", "reference_scoreboard", "sva_bmc", "cdc"],
        "knobs": {"seeds": [1], "cycles": 32, "formal_depth": 12, "use_llm": False, "model_tier": "3b"},
    },
    "bug_hunt": {
        "label": "Bug Hunt",
        "goal": "Find failures fast: many seeds, strongest bench, cover holes, mutation.",
        "strategies": [
            "directed_smoke", "constrained_random", "reference_scoreboard", "llm_scoreboard",
            "best_of_n", "sva_bmc", "cover_reachability", "assertion_kill", "llm_assertion_synthesis",
            "mutation", "cdc", "llm_signoff_review",
        ],
        "knobs": {"seeds": [1, 7, 13, 29, 101], "cycles": 96, "best_of_n": 3, "mutation_max": 6},
    },
    "coverage_closure": {
        "label": "Coverage Closure",
        "goal": "Drive line/toggle coverage to target and expose unreached covers.",
        "strategies": [
            "directed_smoke", "constrained_random", "coverage_closure", "reference_scoreboard",
            "cover_reachability", "sva_bmc", "mutation", "cdc", "llm_signoff_review",
        ],
        "knobs": {"seeds": [1, 7, 13], "coverage_target": 90.0, "closure_iterations": 3},
    },
    "formal_proof": {
        "label": "Formal Proof",
        "goal": "Prove properties instead of sampling them: k-induction, covers, exhaustive.",
        "strategies": [
            "directed_smoke", "reference_scoreboard", "exhaustive", "sva_bmc", "formal_prove",
            "cover_reachability", "llm_sva_enrichment", "assertion_kill", "llm_assertion_synthesis",
            "cdc", "llm_signoff_review",
        ],
        "knobs": {"formal_depth": 30, "seeds": [1, 7, 13]},
    },
    "equivalence_eco": {
        "label": "Equivalence / ECO",
        "goal": "Prove a revised RTL is output-equivalent to the reference before re-sign-off.",
        "strategies": [
            "equivalence", "directed_smoke", "reference_scoreboard", "sva_bmc", "cdc", "llm_signoff_review",
        ],
        "knobs": {"seeds": [1, 7, 13]},
    },
    "tapeout_signoff": {
        "label": "Tapeout Sign-Off",
        "goal": "Every applicable algorithm under the strict sign-off gate profile.",
        "strategies": [
            "directed_smoke", "constrained_random", "exhaustive", "coverage_closure",
            "reference_scoreboard", "llm_scoreboard", "best_of_n", "sva_bmc", "formal_prove",
            "cover_reachability", "equivalence", "llm_sva_enrichment", "assertion_kill",
            "llm_assertion_synthesis", "mutation", "cdc", "llm_signoff_review",
        ],
        "knobs": {
            "seeds": [1, 7, 13, 29, 101], "cycles": 96, "best_of_n": 2, "mutation_max": 6,
            "coverage_target": 90.0, "closure_iterations": 3, "formal_depth": 30,
            "assertion_mutants": 8, "assertion_kill_min": 0.5, "signoff_profile": "signoff",
        },
    },
    "ci_regression": {
        "label": "CI Regression",
        "goal": "Reproducible fixed-seed regression with no model calls.",
        "strategies": [
            "directed_smoke", "constrained_random", "reference_scoreboard", "sva_bmc", "mutation", "cdc",
        ],
        "knobs": {"seeds": [1, 7, 13], "use_llm": False},
    },
}

GOALS = {
    "smoke": "quick_smoke",
    "bugs": "bug_hunt",
    "coverage": "coverage_closure",
    "proof": "formal_proof",
    "eco": "equivalence_eco",
    "signoff": "tapeout_signoff",
    "ci": "ci_regression",
    "balanced": "standard",
}

_STRONG_PROTOCOLS = ("axi", "apb", "ahb", "fifo", "stream", "ready_valid", "spi", "i2c", "uart")


def available_tools() -> Dict[str, bool]:
    return {
        "verilator": bool(verilator_bin()),
        "sby": bool(find_tool("sby")),
        "yosys": bool(find_tool("yosys")),
        "eqy": bool(find_tool("eqy")),
    }


def design_traits(
    module: dict,
    *,
    rtl_text: str = "",
    analysis: Optional[Dict[str, Any]] = None,
    claim: str = "",
    has_reference: bool = False,
    max_bits: int = DEFAULT_MAX_BITS,
) -> Dict[str, Any]:
    """Measured facts about the design that strategy selection depends on."""
    ports = [p for p in (module.get("ports") or []) if p.get("name")]
    roles = classify_ports(ports)
    exh = exhaustive_applicability(module, rtl_text=rtl_text, max_bits=max_bits)
    clocks = sorted(set(re.findall(r"\b(?:posedge|negedge)\s+([A-Za-z_]\w*)", rtl_text or "")))
    rst_name = (roles["rst"] or {}).get("name")
    clock_nets = [c for c in clocks if c != rst_name]
    combinational = roles["clk"] is None and not clock_nets
    return {
        "dut": module.get("name") or "dut",
        "protocol": str((analysis or {}).get("protocol") or "generic"),
        "combinational": combinational,
        "input_bits": exh["input_bits"],
        "exhaustive_feasible": exh["applicable"],
        "exhaustive_reason": exh["reason"],
        "has_reset": roles["rst"] is not None,
        "clock_domains": max(len(clock_nets), 0 if combinational else 1),
        "port_count": len(ports),
        "claim": claim or "unknown",
        "has_reference": bool(has_reference),
    }


def _tools_ok(strategy: Dict[str, Any], tools: Dict[str, bool]) -> bool:
    return all(any(tools.get(t) for t in group) for group in strategy.get("requires") or [])


def _engine_for(sid: str, tools: Dict[str, bool], traits: Dict[str, Any]) -> Dict[str, str]:
    """Which concrete engine will run, and the proof strength it really delivers."""
    st = STRATEGIES[sid]
    strength = st["proof_strength"]
    if sid in ("sva_bmc", "cover_reachability"):
        return {"engine": "sby" if tools.get("sby") else "verilator_sva", "proof_strength": "bounded"}
    if sid == "formal_prove":
        if tools.get("sby"):
            return {"engine": "sby (k-induction)", "proof_strength": "complete"}
        return {"engine": "verilator_sva (bounded fallback)", "proof_strength": "bounded"}
    if sid == "equivalence":
        if tools.get("eqy") and tools.get("yosys"):
            return {"engine": "eqy", "proof_strength": "complete"}
        if tools.get("yosys"):
            return {
                "engine": "yosys_sat",
                "proof_strength": "complete" if traits.get("combinational") else "bounded",
            }
        if traits.get("exhaustive_feasible"):
            return {"engine": "verilator_exhaustive", "proof_strength": "complete"}
        return {"engine": "verilator_lockstep", "proof_strength": "bug_finding"}
    if sid == "exhaustive":
        # Complete only when something functional checks the vectors; X-checks alone prove nothing.
        return {
            "engine": "verilator",
            "proof_strength": "complete" if traits.get("has_reference") else "oracle_dependent",
        }
    if sid in (
        "llm_scoreboard", "best_of_n", "llm_sva_enrichment", "llm_assertion_synthesis", "llm_signoff_review",
    ):
        return {"engine": "chipsutra-vlsi", "proof_strength": strength}
    if sid == "assertion_kill":
        return {"engine": "verilator_sva_mutation", "proof_strength": strength}
    if sid == "cdc":
        return {"engine": "chipsutra_cdc", "proof_strength": strength}
    if sid == "reference_scoreboard":
        return {"engine": "golden_or_promoted_predictor", "proof_strength": strength}
    return {"engine": "verilator", "proof_strength": strength}


def _skip_reason(
    sid: str,
    traits: Dict[str, Any],
    tools: Dict[str, bool],
    knobs: Dict[str, Any],
) -> Optional[str]:
    st = STRATEGIES[sid]
    if not _tools_ok(st, tools):
        need = " or ".join(t for g in st.get("requires") or [] for t in g)
        return f"requires {need} on PATH"
    if st.get("llm") and not knobs.get("use_llm"):
        return "model calls disabled for this profile"
    scope = st.get("scope")
    if scope == "sequential" and traits.get("combinational"):
        return "combinational DUT: no clocked properties to check"
    if sid == "exhaustive" and not traits.get("exhaustive_feasible"):
        return traits.get("exhaustive_reason") or "input space too large"
    if st.get("needs_reference") and not traits.get("has_reference"):
        return "needs a reference RTL to compare against"
    if sid == "llm_scoreboard" and traits.get("claim") == "golden":
        return "protocol golden predictor already exact"
    if sid == "constrained_random" and len(knobs.get("seeds") or []) < 2:
        return "single seed configured"
    if sid == "coverage_closure" and int(knobs.get("closure_iterations") or 0) < 1:
        return "closure iterations set to 0"
    if sid == "best_of_n" and int(knobs.get("best_of_n") or 0) < 1:
        return "N set to 0"
    if sid == "llm_assertion_synthesis" and int(knobs.get("assertion_targets") or 0) < 1:
        return "assertion targets set to 0"
    return None


def recommend_profile(
    traits: Dict[str, Any],
    *,
    goal: Optional[str] = None,
    budget: str = "standard",
    tools: Optional[Dict[str, bool]] = None,
) -> Dict[str, Any]:
    """Deterministic profile choice with the reasons a verification lead would give."""
    tools = tools or available_tools()
    g = (goal or "").strip().lower()
    if g in PROFILES:
        return {"profile": g, "reasons": [f"profile `{g}` requested explicitly"]}
    if g in GOALS:
        return {"profile": GOALS[g], "reasons": [f"goal `{g}` maps to `{GOALS[g]}`"]}
    if (budget or "").lower() == "low":
        return {"profile": "quick_smoke", "reasons": ["low compute budget: fastest meaningful check"]}
    if traits.get("has_reference"):
        return {"profile": "equivalence_eco", "reasons": ["a reference RTL was supplied: prove the revision matches it"]}
    if traits.get("exhaustive_feasible"):
        return {
            "profile": "formal_proof",
            "reasons": [
                f"combinational DUT with {traits.get('input_bits')} input bits: every input vector "
                "can be applied in seconds (a complete proof when a functional oracle checks it)"
            ],
        }
    proto = str(traits.get("protocol") or "").lower()
    if any(p in proto for p in _STRONG_PROTOCOLS):
        if tools.get("sby"):
            return {
                "profile": "formal_proof",
                "reasons": [f"`{proto}` has strong protocol invariants and SymbiYosys is installed for k-induction"],
            }
        return {
            "profile": "bug_hunt",
            "reasons": [
                f"`{proto}` protocol: deep handshake state is best exposed by many seeds plus cover reachability",
                "SymbiYosys not installed, so an unbounded proof is not available",
            ],
        }
    if traits.get("claim") == "unproven":
        return {
            "profile": "bug_hunt",
            "reasons": ["custom DUT with no protocol golden: best-of-N predictor synthesis with mutant-kill proof"],
        }
    return {"profile": "standard", "reasons": ["general sequential block: balanced default"]}


def build_plan(
    traits: Dict[str, Any],
    *,
    profile: Optional[str] = None,
    goal: Optional[str] = None,
    budget: str = "standard",
    enable: Sequence[str] = (),
    disable: Sequence[str] = (),
    knobs: Optional[Dict[str, Any]] = None,
    tools: Optional[Dict[str, bool]] = None,
) -> Dict[str, Any]:
    """Resolve a profile (+ user overrides) into an executable, explained plan."""
    tools = tools or available_tools()
    if profile and profile in PROFILES:
        rec = {"profile": profile, "reasons": [f"profile `{profile}` selected"]}
    else:
        rec = recommend_profile(traits, goal=goal, budget=budget, tools=tools)
    pid = rec["profile"]
    prof = PROFILES[pid]
    k = dict(_DEFAULT_KNOBS)
    k.update(prof.get("knobs") or {})
    for key, val in (knobs or {}).items():
        if key in _DEFAULT_KNOBS and val is not None:
            k[key] = val
    k["seeds"] = [int(s) for s in (k.get("seeds") or [1])][:8] or [1]
    k["best_of_n"] = max(0, min(int(k.get("best_of_n") or 0), 4))
    k["closure_iterations"] = max(0, min(int(k.get("closure_iterations") or 0), 4))
    k["mutation_max"] = max(1, min(int(k.get("mutation_max") or 4), 6))
    k["cycles"] = max(16, min(int(k.get("cycles") or 48), 256))
    k["formal_depth"] = max(4, min(int(k.get("formal_depth") or 20), 40))
    k["assertion_mutants"] = max(1, min(int(k.get("assertion_mutants") or 6), 10))
    k["assertion_targets"] = max(0, min(int(k.get("assertion_targets") or 0), 6))
    k["assertion_kill_min"] = max(0.0, min(float(k.get("assertion_kill_min") or 0.0), 1.0))

    wanted = [s for s in prof["strategies"] if s not in disable]
    for s in enable:
        if s in STRATEGIES and s not in wanted:
            wanted.append(s)
    for sid, st in STRATEGIES.items():
        if st.get("always_on") and sid not in wanted:
            wanted.insert(0, sid)
    if traits.get("exhaustive_feasible") and "exhaustive" not in wanted and "exhaustive" not in disable:
        wanted.append("exhaustive")
        rec["reasons"].append("exhaustive enumeration added: the whole input space is cheap to apply for this DUT")
    if traits.get("has_reference") and "equivalence" not in wanted and "equivalence" not in disable:
        wanted.append("equivalence")
        rec["reasons"].append("equivalence added: a reference RTL was supplied")
    if "best_of_n" in wanted and k["best_of_n"] < 1:
        k["best_of_n"] = 2

    rows: List[Dict[str, Any]] = []
    for sid in wanted:
        st = STRATEGIES[sid]
        reason = _skip_reason(sid, traits, tools, k)
        eng = _engine_for(sid, tools, traits)
        rows.append(
            {
                "id": sid,
                "label": st["label"],
                "family": st["family"],
                "status": "skipped" if reason else "run",
                "reason": reason or st["description"],
                "engine": eng["engine"] if not reason else None,
                "proof_strength": eng["proof_strength"] if not reason else None,
                "cost": st["cost"],
                "llm": st["llm"],
            }
        )
    running = [r for r in rows if r["status"] == "run"]
    formal_modes: List[str] = []
    ids = {r["id"] for r in running}
    if "sva_bmc" in ids:
        formal_modes.append("bmc")
    if "formal_prove" in ids:
        formal_modes.append("prove")
    if "cover_reachability" in ids:
        formal_modes.append("cover")
    k["formal_modes"] = formal_modes
    return {
        "profile": pid,
        "label": prof["label"],
        "goal": prof["goal"],
        "knobs": k,
        "strategies": rows,
        "run_ids": [r["id"] for r in running],
        "rationale": rec["reasons"],
        "traits": traits,
        "tools": tools,
        "estimated_cost": sum(r["cost"] for r in running),
    }


def plan_runs(plan: Optional[Dict[str, Any]], sid: str) -> bool:
    return bool(plan) and sid in (plan.get("run_ids") or [])


def catalog() -> Dict[str, Any]:
    """Everything the UI needs to render the strategy and profile pickers."""
    return {
        "families": FAMILIES,
        "strategies": [
            {"id": sid, **{k: v for k, v in st.items() if k != "requires"}}
            for sid, st in STRATEGIES.items()
        ],
        "profiles": [
            {"id": pid, "label": p["label"], "goal": p["goal"], "strategies": p["strategies"]}
            for pid, p in PROFILES.items()
        ],
        "goals": GOALS,
        "tools": available_tools(),
    }


def build_advisor_prompt(plan: Dict[str, Any], *, spec_text: str = "") -> str:
    t = plan.get("traits") or {}
    run = [f"- {r['id']}: {r['label']} ({r.get('engine')}, {r.get('proof_strength')})" for r in plan["strategies"] if r["status"] == "run"]
    skipped = [f"- {r['id']}: {r['reason']}" for r in plan["strategies"] if r["status"] == "skipped"]
    allowed = ", ".join(sorted(STRATEGIES))
    return (
        f"You are advising a DV lead on how to verify DUT `{t.get('dut')}`.\n"
        f"Measured traits: protocol={t.get('protocol')}, combinational={t.get('combinational')}, "
        f"input_bits={t.get('input_bits')}, reset={t.get('has_reset')}, clock_domains={t.get('clock_domains')}, "
        f"bench_claim={t.get('claim')}, reference_rtl={t.get('has_reference')}.\n"
        f"Spec excerpt: {(spec_text or '(none)').strip()[:600]}\n\n"
        f"Selected profile: {plan.get('label')} — {plan.get('goal')}\n"
        "Strategies that will run:\n" + "\n".join(run) + "\n"
        "Skipped:\n" + ("\n".join(skipped) or "- none") + "\n\n"
        "Respond in <= 120 words of markdown: why this mix fits this design, the single biggest "
        "residual risk, and what evidence would close it. Never claim a bounded or simulation "
        "result is a proof.\n"
        f"Optionally add strategies on their own lines as `ADD: <id>` using only these ids: {allowed}.\n"
    )


_ADD_RE = re.compile(r"^\s*ADD:\s*([a-z_]+)\s*$", re.M | re.I)


def apply_advisor_reply(plan: Dict[str, Any], reply: str) -> Dict[str, Any]:
    """Zero-trust merge: only registered strategies that pass applicability are added."""
    out = dict(plan)
    rows = [dict(r) for r in plan.get("strategies") or []]
    have = {r["id"] for r in rows}
    traits = plan.get("traits") or {}
    tools = plan.get("tools") or {}
    knobs = dict(plan.get("knobs") or {})
    added: List[str] = []
    rejected: List[str] = []
    for sid in _ADD_RE.findall(reply or ""):
        sid = sid.lower()
        if sid in have:
            continue
        if sid not in STRATEGIES:
            rejected.append(sid)
            continue
        if sid == "best_of_n" and knobs.get("best_of_n", 0) < 1:
            knobs["best_of_n"] = 2
        reason = _skip_reason(sid, traits, tools, knobs)
        if reason:
            rejected.append(sid)
            continue
        st = STRATEGIES[sid]
        eng = _engine_for(sid, tools, traits)
        rows.append(
            {
                "id": sid,
                "label": st["label"],
                "family": st["family"],
                "status": "run",
                "reason": st["description"],
                "engine": eng["engine"],
                "proof_strength": eng["proof_strength"],
                "cost": st["cost"],
                "llm": st["llm"],
                "added_by": "chipsutra-vlsi",
            }
        )
        have.add(sid)
        added.append(sid)
    out["strategies"] = rows
    out["knobs"] = knobs
    out["run_ids"] = [r["id"] for r in rows if r["status"] == "run"]
    modes = list(knobs.get("formal_modes") or [])
    for sid, mode in (("sva_bmc", "bmc"), ("formal_prove", "prove"), ("cover_reachability", "cover")):
        if sid in added and mode not in modes:
            modes.append(mode)
    out["knobs"]["formal_modes"] = modes
    out["estimated_cost"] = sum(r["cost"] for r in rows if r["status"] == "run")
    out["advisor"] = {
        "rationale": _ADD_RE.sub("", reply or "").strip()[:1500] or None,
        "added": added,
        "rejected": rejected,
    }
    return out


async def advise_plan(
    plan: Dict[str, Any],
    *,
    spec_text: str = "",
    llm_complete: Optional[Callable[[str], Awaitable[str]]] = None,
    model_name: str = "chipsutra-vlsi",
) -> Dict[str, Any]:
    """Attach a `chipsutra-vlsi` explanation (and safe additions) to a deterministic plan."""
    if not llm_complete:
        out = dict(plan)
        out["advisor"] = None
        return out
    try:
        reply = await llm_complete(build_advisor_prompt(plan, spec_text=spec_text))
    except Exception as exc:
        from core.errors import public_error

        out = dict(plan)
        out["advisor"] = {"error": public_error(exc, "ChipSutra-VLSI strategy advisor")}
        return out
    out = apply_advisor_reply(plan, reply or "")
    out["advisor"]["model"] = model_name
    return out
