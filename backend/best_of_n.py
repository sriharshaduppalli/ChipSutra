"""Best-of-N testbench selection decided by the simulator, never by the model.

N candidates are drafted (typically by `chipsutra-vlsi` at increasing sampling
temperature) and each is judged on evidence alone:

1. clean-DUT Verilator simulation must PASS;
2. the bench must kill at least one injected RTL mutant (a checker that cannot
   fail proves nothing);
3. ties break on the deterministic competitive structure score.

The deterministic baseline bench always competes as candidate 0, so best-of-N
can only match or improve on the single-shot flow, never regress it.
"""
from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

from core.errors import public_error
from dv_mutation import first_killing_mutant
from dv_verify import verilator_bin, verify_testbench

MAX_CANDIDATES = 4
BASE_TEMPERATURE = 0.08
TEMPERATURE_STEP = 0.15


def candidate_temperature(index: int) -> float:
    return round(BASE_TEMPERATURE + TEMPERATURE_STEP * max(0, int(index)), 2)


def clamp_n(n: Any) -> int:
    try:
        return max(0, min(int(n or 0), MAX_CANDIDATES))
    except (TypeError, ValueError):
        return 0


def _rank_key(row: Dict[str, Any]) -> Tuple[int, int, int, int]:
    # Baseline wins ties: a model candidate must be strictly better to replace it.
    return (
        1 if row.get("sim_pass") else 0,
        1 if row.get("mutant_killed") else 0,
        int(row.get("score") or 0),
        1 if row.get("origin") == "deterministic" else 0,
    )


def _judge(
    tb_sv: str,
    *,
    rtl_sources: Sequence[Tuple[str, str]],
    tb_name: str,
    kill_check: bool,
) -> Dict[str, Any]:
    v = verify_testbench(list(rtl_sources), tb_sv, tb_name=tb_name, mode="run")
    row: Dict[str, Any] = {
        "sim_pass": bool(v.get("ok")) and not v.get("skipped"),
        "sim_reason": v.get("reason"),
        "mutant_killed": False,
        "mutant": None,
    }
    if row["sim_pass"] and kill_check:
        rtl_blob = "\n\n".join(b for _, b in rtl_sources)
        kill = first_killing_mutant(rtl_blob, tb_sv, rtl_sources[0][0], tb_name)
        row["mutant_killed"] = bool(kill.get("killed"))
        row["mutant"] = kill.get("mutant")
    return row


async def select_best_testbench(
    *,
    n: int,
    rtl_sources: Sequence[Tuple[str, str]],
    tb_name: str,
    baseline_tb: str,
    draft: Callable[[int], Awaitable[Optional[str]]],
    score: Callable[[str], int],
    baseline_label: str = "deterministic",
    kill_check: bool = True,
    baseline_can_win: bool = True,
) -> Dict[str, Any]:
    """Draft up to `n` candidates, judge all of them plus the baseline, return the winner.

    `draft(i)` returns an assembled candidate testbench or None when the model
    output could not be turned into one (it is then recorded, not judged).

    `baseline_can_win=False` is for benches whose baseline has no functional
    oracle (X-checks only): the baseline is kept only as the fallback and is not
    judged, and a candidate wins only with a clean PASS plus a mutant kill.
    """
    count = clamp_n(n)
    rows: List[Dict[str, Any]] = [
        {"label": baseline_label, "origin": "deterministic", "index": -1, "tb_sv": baseline_tb}
    ]
    for i in range(count):
        row: Dict[str, Any] = {
            "label": f"candidate_{i + 1}",
            "origin": "llm",
            "index": i,
            "temperature": candidate_temperature(i),
        }
        try:
            cand = await draft(i)
        except Exception as exc:
            cand = None
            row["error"] = public_error(exc, "Best-of-N draft")
        if cand and cand.strip():
            row["tb_sv"] = cand
        else:
            row.setdefault("error", "model output was not a usable testbench")
        rows.append(row)

    if not verilator_bin():
        for r in rows:
            r["score"] = score(r["tb_sv"]) if r.get("tb_sv") else 0
        return {
            "selected_by": "structure_score_only",
            "simulator": None,
            "winner": rows[0],
            "candidates": [_public(r) for r in rows],
            "note": "Verilator not on PATH: candidates could not be judged, baseline kept.",
        }

    for r in rows:
        if not r.get("tb_sv"):
            continue
        r["score"] = score(r["tb_sv"])
        if r["origin"] == "deterministic" and not baseline_can_win:
            r["judged"] = False
            continue
        verdict = await asyncio.to_thread(
            _judge, r["tb_sv"], rtl_sources=rtl_sources, tb_name=tb_name, kill_check=kill_check
        )
        r.update(verdict)

    if baseline_can_win:
        winner = max((r for r in rows if r.get("tb_sv")), key=_rank_key)
    else:
        qualified = [
            r for r in rows[1:]
            if r.get("tb_sv") and r.get("sim_pass") and (r.get("mutant_killed") or not kill_check)
        ]
        winner = max(qualified, key=_rank_key) if qualified else rows[0]
    return {
        "selected_by": "simulator_verdict_and_mutant_kill",
        "simulator": "verilator",
        "winner": winner,
        "candidates": [_public(r) for r in rows],
        "improved_on_baseline": winner.get("origin") != "deterministic",
    }


def _public(row: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in row.items() if k != "tb_sv"}
