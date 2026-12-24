"""Mutation testing for generated testbenches.

Inject known bugs (mutants) into the DUT RTL and run the TB against each.
A verification-grade TB must FAIL every mutant while PASSing the clean DUT.
Kill rate = killed mutants / applicable mutants. No premium chat model
offers this proof — it is ChipSutra's EDA differentiator.
"""
from __future__ import annotations

import os
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, List, Optional, Tuple

from dv_verify import TOOLCHAIN_REASON, is_toolchain_failure, verify_testbench, verilator_bin


def _mut_off_by_one(rtl: str) -> Optional[str]:
    """`+ 1` / `+ 1'b1` → `+ 2` (classic off-by-one)."""
    pat = re.compile(r"\+\s*(?:\d+'(?:b0*1|d0*1|h0*1)|1)\b")
    m = pat.search(rtl)
    if not m:
        return None
    return rtl[: m.start()] + "+ 2" + rtl[m.end() :]


def _mut_minus_for_plus(rtl: str) -> Optional[str]:
    """First arithmetic `+` in an assignment RHS → `-`."""
    pat = re.compile(r"(=\s*[\w\[\]']+\s*)\+(\s*[\w\[\]']+)")
    m = pat.search(rtl)
    if not m:
        return None
    return rtl[: m.start()] + m.group(1) + "-" + m.group(2) + rtl[m.end() :]


def _mut_eq_to_neq(rtl: str) -> Optional[str]:
    """First `==` comparison → `!=` (not `===`)."""
    pat = re.compile(r"(?<![=!<>])==(?!=)")
    m = pat.search(rtl)
    if not m:
        return None
    return rtl[: m.start()] + "!=" + rtl[m.end() :]


def _mut_and_to_or(rtl: str) -> Optional[str]:
    """Flip a functionally visible `&&` (handshake/access), not a dead setup wire."""
    for pat in (
        r"\b(?:wr_hs|rd_hs|access|do_wr|do_rd)\b[^=]{0,8}=\s*[^;]+",
        r"\b(?:wr_start|rd_start)\b[^=]{0,8}=\s*[^;]+",
        r"always[\s\S]{0,400}?&&",
        r"&&",
    ):
        m = re.search(pat, rtl)
        if not m:
            continue
        inner = m.group(0)
        pos = inner.rfind("&&")
        if pos < 0:
            continue
        abs_pos = m.start() + pos
        return rtl[:abs_pos] + "||" + rtl[abs_pos + 2 :]
    return None


def _mut_stuck_output(rtl: str) -> Optional[str]:
    """First continuous assign RHS → '0 (stuck-at-zero output).

    Indexed LHS (`assign bin[3] = gray[3]`) counts. A bare name-only pattern
    misses gray-to-binary bit chains.
    """
    pat = re.compile(
        r"(\bassign\s+[A-Za-z_]\w*(?:\s*\[[^\]]+\])?\s*=\s*)[^;]+;"
    )
    m = pat.search(rtl)
    if not m:
        return None
    return rtl[: m.start()] + m.group(1) + "'0;" + rtl[m.end() :]


def _mut_bit_and_to_or(rtl: str) -> Optional[str]:
    """Flip one bitwise `&` (not `&&`) so a combo equation changes."""
    for m in re.finditer(r"&", rtl):
        i = m.start()
        if i > 0 and rtl[i - 1] == "&":
            continue
        if i + 1 < len(rtl) and rtl[i + 1] == "&":
            continue
        return rtl[:i] + "|" + rtl[i + 1 :]
    return None


def _mut_bump_decimal(rtl: str) -> Optional[str]:
    """Bump the first sized decimal literal (`2'd3` → `2'd0`) by one, wrapping."""
    pat = re.compile(r"\b(\d+)'d([0-9]+)\b")
    m = pat.search(rtl)
    if not m:
        return None
    width = int(m.group(1))
    val = int(m.group(2))
    span = 1 << min(width, 16)
    nxt = (val + 1) % span
    if nxt == val:
        return None
    return rtl[: m.start()] + f"{width}'d{nxt}" + rtl[m.end() :]


def _mut_invert_nba(rtl: str) -> Optional[str]:
    """Invert one signal copied by non-blocking assign (`q <= d` → `q <= ~d`)."""
    pat = re.compile(r"(<=\s*)(?!~)([A-Za-z_]\w*)\b")
    m = pat.search(rtl)
    if not m:
        return None
    return rtl[: m.start()] + m.group(1) + "~" + m.group(2) + rtl[m.end() :]


def _mut_xor_to_or(rtl: str) -> Optional[str]:
    """Flip one `^` to `|` so a gray/parity equation changes."""
    i = rtl.find("^")
    if i < 0:
        return None
    return rtl[:i] + "|" + rtl[i + 1 :]


def _mut_drop_reset(rtl: str) -> Optional[str]:
    """Disable the active-low reset branch: `if (!rst_n)` / `if (!aresetn)` → `if (1'b0)`."""
    pat = re.compile(
        r"if\s*\(\s*[!~]\s*(?:rst_n|rstn|reset_n|nrst|aresetn|presetn|hresetn)\s*\)",
        re.I,
    )
    m = pat.search(rtl)
    if not m:
        return None
    return rtl[: m.start()] + "if (1'b0)" + rtl[m.end() :]


def _mut_comb_plus_to_minus(rtl: str) -> Optional[str]:
    """First braced/expression `+` (e.g. `{1'b0, a} + {1'b0, b}`) → `-`."""
    pat = re.compile(r"(\{[^;\n{}]+\}|\b[\w\[\]']+)\s*\+\s*(\{[^;\n{}]+\}|\b[\w\[\]']+)")
    m = pat.search(rtl)
    if not m:
        return None
    repl = f"{m.group(1)} - {m.group(2)}"
    return rtl[: m.start()] + repl + rtl[m.end() :]


def _mut_ternary_swap(rtl: str) -> Optional[str]:
    """Swap ternary arms (`cond ? a : b` → `cond ? b : a`)."""
    pat = re.compile(r"([^?:;\n]+?)\s*\?\s*([^?:;\n]+?)\s*:\s*([^?:;\n;]+?)(?=\s*;)")
    m = pat.search(rtl)
    if not m:
        return None
    a, b = m.group(2).strip(), m.group(3).strip()
    if a == b:
        return None
    return rtl[: m.start()] + f"{m.group(1).strip()} ? {b} : {a}" + rtl[m.end() :]


def _mut_comb_stuck_zero(rtl: str) -> Optional[str]:
    """Zero the first blocking assignment inside an `always_comb` block."""
    cb = re.search(r"\balways_comb\b[\s\S]{0,400}?\b([A-Za-z_]\w*|\{[^}]+\})\s*=\s*([^;]+);", rtl)
    if not cb:
        return None
    if cb.group(2).strip() in ("'0", "0", "1'b0"):
        return None
    return rtl[: cb.start(2)] + "'0" + rtl[cb.end(2) :]


MUTATORS: List[Tuple[str, Callable[[str], Optional[str]]]] = [
    ("off_by_one", _mut_off_by_one),
    ("minus_for_plus", _mut_minus_for_plus),
    ("comb_plus_to_minus", _mut_comb_plus_to_minus),
    ("ternary_swap", _mut_ternary_swap),
    ("comb_stuck_zero", _mut_comb_stuck_zero),
    ("eq_to_neq", _mut_eq_to_neq),
    ("and_to_or", _mut_and_to_or),
    ("stuck_output", _mut_stuck_output),
    ("drop_reset", _mut_drop_reset),
    ("invert_nba", _mut_invert_nba),
    ("xor_to_or", _mut_xor_to_or),
    ("bit_and_to_or", _mut_bit_and_to_or),
    ("bump_decimal", _mut_bump_decimal),
]


def generate_mutants(rtl: str) -> List[Tuple[str, str]]:
    """Return [(mutator_name, mutated_rtl)] for every applicable mutator."""
    out: List[Tuple[str, str]] = []
    for name, fn in MUTATORS:
        try:
            mutated = fn(rtl)
        except Exception:
            mutated = None
        if mutated and mutated != rtl:
            out.append((name, mutated))
    return out


_MUTATION_WORKER_CAP = 4


def mutation_worker_count(n_jobs: int, requested: Optional[int] = None) -> int:
    """How many Verilator mutant runs to overlap (1–4).

    Default: min(4, CPU count, n_jobs). Set CHIPSUTRA_MUTATION_WORKERS=1 for serial.
    """
    if n_jobs <= 1:
        return 1
    if requested is None:
        raw = (os.environ.get("CHIPSUTRA_MUTATION_WORKERS") or "").strip()
        if raw:
            try:
                requested = int(raw)
            except ValueError:
                requested = None
        if requested is None:
            requested = min(_MUTATION_WORKER_CAP, os.cpu_count() or 2)
    cap = max(1, min(_MUTATION_WORKER_CAP, int(requested)))
    return max(1, min(cap, n_jobs))


_BIT_PERIOD_RE = re.compile(r"bit period measured from the start bit:\s*(\d+)\s*clocks", re.I)


def _measured_bit_period(sim_log: str) -> Optional[int]:
    m = _BIT_PERIOD_RE.search(sim_log or "")
    return int(m.group(1)) if m else None


def _classify_mutant_run(mname: str, r: Dict, *, base_period: Optional[int] = None) -> Dict:
    """Killed = TB failed the buggy DUT. Build errors are invalid mutants.

    A toolchain outage says nothing about the mutant, so it is neither a kill
    nor a survivor and is left out of the denominator. For self-calibrating
    UART benches whose monitor measures the bit period from the first frame,
    a changed bit period vs. baseline is also caught as a kill so baud-divider
    mutants (e.g. ``eq_to_neq``) cannot hide behind recalibration.
    """
    if is_toolchain_failure(r):
        return {"mutant": mname, "status": "tool_error"}
    if r.get("reason") == "verilator_failed":
        return {"mutant": mname, "status": "invalid_mutant"}
    is_killed = not r.get("ok")
    detail = ""
    if not is_killed and base_period is not None:
        mut_period = _measured_bit_period(r.get("sim_log") or "")
        if mut_period is not None and mut_period != base_period:
            is_killed = True
            detail = f"bit_period_changed: {base_period} -> {mut_period}"
    out = {
        "mutant": mname,
        "status": "killed" if is_killed else "survived",
        "sim_log_tail": ("" if is_killed else (r.get("sim_log") or "")[-200:]),
    }
    if detail:
        out["detail"] = detail
    return out


def first_killing_mutant(rtl: str, tb_sv: str, rtl_name: str, tb_name: str, timeout_s: float = 90.0) -> Dict:
    """Run mutants serially and stop at the first one the TB fails.

    Mutants that do not elaborate (verilator_failed with no sim verdict) are skipped,
    not counted as kills. Returns ``{"killed", "mutant", "tried"}``.
    """
    tried: List[str] = []
    for name, mutated in generate_mutants(rtl):
        tried.append(name)
        r = verify_testbench([(rtl_name, mutated)], tb_sv, tb_name=tb_name, mode="run", timeout_s=timeout_s)
        if is_toolchain_failure(r) or (r.get("reason") == "verilator_failed" and r.get("sim_pass") is None):
            continue
        if not r.get("ok"):
            return {"killed": True, "mutant": name, "tried": tried}
    return {"killed": False, "mutant": None, "tried": tried}


def _run_one_mutant(
    mname: str,
    mutated: str,
    rtl_name: str,
    tb_sv: str,
    tb_name: str,
    base_period: Optional[int] = None,
) -> Dict:
    r = verify_testbench([(rtl_name, mutated)], tb_sv, tb_name=tb_name, mode="run")
    return _classify_mutant_run(mname, r, base_period=base_period)


def mutation_test(
    rtl: str,
    tb_sv: str,
    *,
    rtl_name: str = "dut.sv",
    tb_name: str = "dut_tb.sv",
    max_mutants: int = 6,
    workers: Optional[int] = None,
) -> Dict:
    """Run the TB against the clean DUT and each mutant.

    Baseline is always serial (need PASS before scoring kills). Mutant sims
    overlap via a thread pool — each Verilator run is a subprocess, so the GIL
    is not the bottleneck.

    Returns {baseline_pass, killed, survived, total, kill_rate, workers, mutants}.
    A mutant is killed when the sim run FAILs (ok=False) against it.
    """
    if not verilator_bin():
        return {"skipped": True, "reason": "verilator_not_on_path"}

    base = verify_testbench([(rtl_name, rtl)], tb_sv, tb_name=tb_name, mode="run")
    if is_toolchain_failure(base):
        return {
            "skipped": True,
            "reason": TOOLCHAIN_REASON,
            "toolchain_error": base.get("toolchain_error"),
        }
    if not base.get("ok"):
        return {
            "skipped": False,
            "baseline_pass": False,
            "reason": "baseline_failed",
            "baseline": {
                "reason": base.get("reason"),
                "errors": (base.get("errors") or [])[:5],
                "sim_log_tail": (base.get("sim_log") or "")[-400:],
            },
            "killed": 0,
            "survived": 0,
            "total": 0,
            "kill_rate": None,
            "workers": 1,
        }

    base_period = _measured_bit_period(base.get("sim_log") or "")
    jobs = generate_mutants(rtl)[:max_mutants]
    n_workers = mutation_worker_count(len(jobs), workers)
    if n_workers <= 1:
        results = [
            _run_one_mutant(mname, mutated, rtl_name, tb_sv, tb_name, base_period=base_period)
            for mname, mutated in jobs
        ]
    else:
        with ThreadPoolExecutor(max_workers=n_workers) as pool:
            futs = [
                pool.submit(_run_one_mutant, mname, mutated, rtl_name, tb_sv, tb_name, base_period)
                for mname, mutated in jobs
            ]
            results = [f.result() for f in futs]

    killed = sum(1 for r in results if r.get("status") == "killed")
    tool_errors = sum(1 for r in results if r["status"] == "tool_error")
    applicable = [r for r in results if r["status"] not in ("invalid_mutant", "tool_error")]
    total = len(applicable)
    survived = total - killed
    out = {
        "skipped": False,
        "baseline_pass": True,
        "killed": killed,
        "survived": survived,
        "total": total,
        "kill_rate": (round(killed / total, 3) if total else None),
        "workers": n_workers,
        "mutants": results,
    }
    if tool_errors:
        out["tool_errors"] = tool_errors
    return out
