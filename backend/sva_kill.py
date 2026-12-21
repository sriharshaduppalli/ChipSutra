"""Assertion mutation scoring: keep only assertions that are shown to catch bugs.

Syntactically valid SVA is easy; SVA that actually detects bugs is not. This
engine measures every assertion of a `{dut}_sva` checker against the clean RTL
and against injected RTL faults (see `dv_mutation`), and reports per assertion:

- ``fails_on_clean``: fires on the unmodified RTL. Either the property is wrong
  or the RTL has a bug; it is never silently dropped, and its kills are ignored.
- ``vacuous``: its antecedent never fired on the clean run, so it checked nothing.
- ``killer``: sound on the clean RTL and fired on at least one mutant.
- ``no_kill``: sound and exercised, but caught none of the injected faults.

A greedy set cover then picks the minimal subset with the same kill set; every
other killer is marked ``redundant``. `strengthen_assertions` asks
`chipsutra-vlsi` for assertions aimed at surviving mutants and accepts a draft
only after it lints, holds on the clean RTL and kills its target mutant.

Honesty: the score is measured under bounded random stimulus. A surviving
mutant may be functionally equivalent or unreachable by that stimulus, and an
accepted assertion held within the bound; neither is a formal proof.
"""
from __future__ import annotations

import ast
import asyncio
import difflib
import math
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

from core.errors import public_error
from core.sv import strip_sv_comments
from dv_mutation import generate_mutants, mutation_worker_count
from dv_verify import is_toolchain_failure, verilator_bin, verify_sv_sources
from formal_props import build_auto_formal, rtl_has_sva
from formal_verify import _balanced, _extract_sv_with_bind, _render_sva_driver_harness
from rtl_ports import extract_modules
from sva_lint import lint_sva

ENGINE = "verilator_sva_mutation"
PROOF_KIND = "bounded_mutation_score"
HONESTY_NOTE = (
    "Assertion kill score measured under bounded random stimulus. A surviving mutant may be "
    "functionally equivalent or unreachable by this stimulus, and an assertion that held on the "
    "clean RTL held within the bound only; neither is a formal proof."
)

_ASSERT_HEAD_RE = re.compile(r"\bassert\s+property\s*\(")
_PROPERTY_HEAD_RE = re.compile(r"\bproperty\s+([A-Za-z_]\w*)\s*;")
_ENDPROPERTY_RE = re.compile(r"\bendproperty\b")
_IFDEF_FORMAL_RE = re.compile(r"`ifdef\s+FORMAL\b")
_ENDIF_RE = re.compile(r"`endif\b")
_CLOCK_RE = re.compile(r"^\s*@\s*\(\s*(posedge|negedge)\s+([A-Za-z_]\w*)\s*\)\s*")
_TEMPORAL_RE = re.compile(r"##|\[\*|\[=|\[->|\bthroughout\b|\bwithin\b|\bintersect\b|\bs_eventually\b|\beventually\b")
_FAIL_RE = re.compile(r"SVA_KILL_FAIL\s+(\d+)\s+(\d+)")
_ANTE_RE = re.compile(r"SVA_KILL_ANTE\s+(\d+)\s+(\d+)")
_IDENT_RE = re.compile(r"(?<![\w$`'])([A-Za-z_]\w*)\b")
_SV_WORDS = frozenset(
    """
    assert assume cover property endproperty sequence endsequence disable iff posedge negedge edge
    not and or if else iff implies until s_until until_with s_until_with nexttime s_nexttime always
    s_always eventually s_eventually throughout within intersect first_match strong weak accept_on
    reject_on sync_accept_on sync_reject_on logic bit int integer unsigned signed begin end
    """.split()
)
_UNSAFE_RE = re.compile(
    r"\b(?:module|endmodule|bind|initial|final|always|always_ff|always_comb|force|release|assign|"
    r"function|task|import|export|include|define)\b|\$(?:display|write|finish|stop|fatal|system|"
    r"fopen|fwrite|readmem\w*|writemem\w*)\b|`",
)

# Inputs here are user- or model-supplied text, so scanning helpers stay linear.


def _strip_comments(text: str) -> str:
    return strip_sv_comments(text or "", keep_lines=False)


def _skip_ws(text: str, i: int) -> int:
    n = len(text)
    while i < n and text[i].isspace():
        i += 1
    return i


def _is_ident_char(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


def _last_ident(text: str) -> Optional[str]:
    """Trailing identifier of `text` (after dropping trailing `[..]` dimensions), or None."""
    s = text.rstrip()
    while s.endswith("]"):
        cut = s.rfind("[")
        if cut < 0:
            return None
        s = s[:cut].rstrip()
    j = len(s)
    while j > 0 and _is_ident_char(s[j - 1]):
        j -= 1
    name = s[j:]
    return name if name and (name[0].isalpha() or name[0] == "_") else None


def _label_before(text: str, pos: int) -> Optional[str]:
    """`label` in `label : assert property (` ending just before `pos`, or None."""
    j = pos - 1
    while j >= 0 and text[j].isspace():
        j -= 1
    if j < 0 or text[j] != ":" or (j > 0 and text[j - 1] == ":"):
        return None
    return _last_ident(text[max(0, j - 256) : j])


def _blocks(text: str, head_re: re.Pattern, end_re: re.Pattern) -> List[Tuple[str, str, int, int]]:
    """(name, body, start, end) for each `head ... end` block; each end is used once."""
    ends = [m for m in end_re.finditer(text)]
    out: List[Tuple[str, str, int, int]] = []
    k = 0
    for m in head_re.finditer(text):
        if m.start() < (out[-1][3] if out else 0):
            continue
        while k < len(ends) and ends[k].start() < m.end():
            k += 1
        if k >= len(ends):
            break
        name = m.group(1) if m.groups() else ""
        out.append((name, text[m.end() : ends[k].start()], m.start(), ends[k].end()))
        k += 1
    return out


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def _statement_end(text: str, pos: int) -> int:
    """Index just past the `;` that ends the statement starting at `pos` (strings/parens aware)."""
    depth = 0
    in_str = False
    i = pos
    while i < len(text):
        ch = text[i]
        if in_str:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == ";" and depth <= 0:
            return i + 1
        i += 1
    return -1


def _split_implication(expr: str) -> Tuple[Optional[str], str, Optional[str]]:
    """(antecedent, consequent, operator) split at the first top-level `|->` / `|=>`."""
    depth = 0
    i = 0
    while i < len(expr) - 2:
        ch = expr[i]
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif depth == 0 and expr[i] == "|" and expr[i + 1] in "-=" and expr[i + 2] == ">":
            return expr[:i].strip(), expr[i + 3:].strip(), expr[i : i + 3]
        i += 1
    return None, expr.strip(), None


def _parse_clocked(body: str) -> Dict[str, Optional[str]]:
    """Split a clocked property body into edge, clock, disable condition, antecedent, consequent."""
    text = _strip_comments(body).strip().rstrip(";").strip()
    out: Dict[str, Optional[str]] = {
        "edge": None, "clock": None, "disable": None, "antecedent": None, "consequent": None, "op": None,
    }
    m = _CLOCK_RE.match(text)
    if not m:
        out["consequent"] = text
        return out
    out["edge"], out["clock"] = m.group(1), m.group(2)
    rest = text[m.end():]
    d = re.match(r"disable\s+iff\s*", rest)
    if d and d.end() < len(rest) and rest[d.end()] == "(":
        close = _balanced(rest, d.end())
        if close > 0:
            out["disable"] = rest[d.end() + 1 : close - 1].strip()
            rest = rest[close:]
    ante, cons, op = _split_implication(rest.strip())
    out["antecedent"], out["consequent"], out["op"] = ante, cons, op
    return out


def _canon_key(label: str) -> str:
    return f"p_{label[2:]}" if label.startswith("a_") else label


def parse_assertions(sva_text: str) -> List[Dict[str, Any]]:
    """Every `assert property` statement with its span, label and resolved clocked body.

    Assertions inside `` `ifdef FORMAL `` blocks are formal-only environment and
    are excluded, like the assumes they sit next to.
    """
    text = sva_text or ""
    props = {name: body for name, body, _s, _e in _blocks(text, _PROPERTY_HEAD_RE, _ENDPROPERTY_RE)}
    formal_spans = [(s, e) for _n, _b, s, e in _blocks(text, _IFDEF_FORMAL_RE, _ENDIF_RE)]
    rows: List[Dict[str, Any]] = []
    used_keys: Dict[str, int] = {}
    for m in _ASSERT_HEAD_RE.finditer(text):
        if any(a <= m.start() < b for a, b in formal_spans):
            continue
        open_idx = m.end() - 1
        close_idx = _balanced(text, open_idx)
        if close_idx < 0:
            continue
        end = _statement_end(text, close_idx)
        if end < 0:
            continue
        inner = text[open_idx + 1 : close_idx - 1].strip()
        found = _label_before(text, m.start())
        start = m.start()
        if found:
            start = text.rfind(found, 0, m.start())
        label = found or f"a_anon_{len(rows)}"
        key = _canon_key(label)
        if key in used_keys:
            used_keys[key] += 1
            key = f"{key}__{used_keys[key]}"
        else:
            used_keys[key] = 0
        prop_name = inner if re.fullmatch(r"[A-Za-z_]\w*", inner) else None
        body = props.get(prop_name, "") if prop_name else inner
        rows.append(
            {
                "index": len(rows),
                "label": label,
                "key": key,
                "property": prop_name,
                "start": start,
                "end": end,
                "inner": inner,
                "body": body,
                "clocked": _parse_clocked(body),
            }
        )
    return rows


# ---------------------------------------------------------------------------
# Instrumentation
# ---------------------------------------------------------------------------


def _paren_after(text: str, start: int, head: str, *, instance: bool = False) -> Optional[Tuple[int, int]]:
    """(open, close) of the `(...)` list after `head`, skipping `#(...)` and an instance name."""
    m = re.compile(head).search(text, start)
    if not m:
        return None
    i = _skip_ws(text, m.end())
    if i < len(text) and text[i] == "#":
        j = _skip_ws(text, i + 1)
        if j >= len(text) or text[j] != "(":
            return None
        close = _balanced(text, j)
        if close < 0:
            return None
        i = _skip_ws(text, close)
    if instance and i < len(text) and (text[i].isalpha() or text[i] == "_"):
        while i < len(text) and _is_ident_char(text[i]):
            i += 1
        i = _skip_ws(text, i)
    if i >= len(text) or text[i] != "(":
        return None
    close = _balanced(text, i)
    return (i, close - 1) if close > 0 else None


def _checker_ports_span(text: str, dut: str) -> Optional[Tuple[int, int]]:
    return _paren_after(text, 0, rf"\bmodule\s+{re.escape(dut)}_sva\b")


def _bind_ports_span(text: str, dut: str) -> Optional[Tuple[int, int]]:
    return _paren_after(text, 0, rf"\bbind\s+{re.escape(dut)}\s+{re.escape(dut)}_sva\b", instance=True)


def _checker_body_start(text: str, dut: str) -> int:
    """Index just after the `);` closing the `{dut}_sva` port list, or -1."""
    span = _checker_ports_span(text, dut)
    if not span:
        return -1
    semi = text.find(";", span[1])
    return semi + 1 if semi >= 0 else -1


def _vacuity_guard(row: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    """(edge, clock, guard expression) counting cycles where the assertion was exercised."""
    c = row["clocked"]
    if not c.get("clock"):
        return None
    ante = c.get("antecedent")
    if ante is None:
        ante = "1'b1"
    if _TEMPORAL_RE.search(ante):
        return None
    dis = c.get("disable")
    guard = f"!({dis}) && ({ante})" if dis else f"({ante})"
    return c["edge"], c["clock"], guard


def instrument_for_scoring(
    sva_text: str, dut: str, *, vacuity: bool = True
) -> Tuple[str, List[Dict[str, Any]]]:
    """Rewrite every assertion's fail action into a counter printed at `final`.

    Verilator stops at the first `$error`, which would hide which other
    assertions also fire. Counting instead yields the full assertion x mutant
    matrix from one run. Antecedent counters measure vacuity.
    """
    rows = parse_assertions(sva_text)
    body_at = _checker_body_start(sva_text, dut)
    end_mod = sva_text.rfind("endmodule", body_at if body_at >= 0 else 0)
    if not rows or body_at < 0 or end_mod < 0:
        return sva_text, []
    out = sva_text
    for row in sorted(rows, key=lambda r: r["start"], reverse=True):
        i = row["index"]
        stmt = f"{row['label']}: assert property ({row['inner']}) else _ck_fail_{i} = _ck_fail_{i} + 1;"
        out = out[: row["start"]] + stmt + out[row["end"] :]
    decls = [f"  int unsigned _ck_fail_{r['index']} = 0;" for r in rows]
    mons: List[str] = []
    for r in rows:
        i = r["index"]
        mons.append(f'  final $display("SVA_KILL_FAIL {i} %0d", _ck_fail_{i});')
        vg = _vacuity_guard(r) if vacuity else None
        r["vacuity_measured"] = vg is not None
        if vg:
            edge, clk, guard = vg
            decls.append(f"  int unsigned _ck_ante_{i} = 0;")
            mons.append(f"  always @({edge} {clk}) if ({guard}) _ck_ante_{i} = _ck_ante_{i} + 1;")
            mons.append(f'  final $display("SVA_KILL_ANTE {i} %0d", _ck_ante_{i});')
    end_new = out.rfind("endmodule", body_at)
    out = (
        out[:body_at]
        + "\n  // ChipSutra assertion-kill counters (simulation only)\n"
        + "\n".join(decls)
        + "\n"
        + out[body_at:end_new]
        + "\n".join(mons)
        + "\n"
        + out[end_new:]
    )
    return out, rows


def _counts(log: str, rx: re.Pattern) -> Dict[int, int]:
    found: Dict[int, int] = {}
    for m in rx.finditer(log or ""):
        idx = int(m.group(1))
        found[idx] = found.get(idx, 0) + int(m.group(2))
    return found


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


def _top_file_index(rtl_sources: Sequence[Tuple[str, str]], top: str) -> int:
    for i, (_, body) in enumerate(rtl_sources):
        if re.search(rf"\bmodule\s+{re.escape(top)}\b", body or ""):
            return i
    return 0


def _short_diff(before: str, after: str, limit: int = 6) -> str:
    lines = [
        ln
        for ln in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0)
        if ln and not ln.startswith(("---", "+++", "@@"))
    ]
    return "\n".join(lines[:limit])


def _run_variant(
    rtl_sources: Sequence[Tuple[str, str]],
    sva_inst: str,
    harnesses: Sequence[Tuple[str, List[Tuple[str, str]], str]],
    top: str,
    timeout_s: float,
) -> Dict[str, Any]:
    """Run one RTL variant through every harness; sum fail and antecedent counters."""
    fails: Dict[int, int] = {}
    ante: Dict[int, int] = {}
    runs = 0
    for label, files, h_top in harnesses:
        res = verify_sv_sources(
            list(rtl_sources) + [(f"{top}_sva.sv", sva_inst)] + list(files),
            top_module=h_top,
            mode="run",
            timeout_s=timeout_s,
        )
        log = (res.get("log") or "") + "\n" + (res.get("sim_log") or "")
        if is_toolchain_failure(res):
            return {"status": "toolchain_unavailable", "log": log[-1500:], "runs": runs}
        if res.get("reason") == "verilator_failed" and res.get("sim_pass") is None and "SVA_KILL_FAIL" not in log:
            return {"status": "build_failed", "log": log[-1500:], "runs": runs}
        f = _counts(log, _FAIL_RE)
        if not f:
            return {"status": "no_counters", "harness": label, "log": log[-1500:], "runs": runs}
        runs += 1
        for k, v in f.items():
            fails[k] = fails.get(k, 0) + v
        for k, v in _counts(log, _ANTE_RE).items():
            ante[k] = ante.get(k, 0) + v
    return {"status": "ok", "fails": fails, "ante": ante, "runs": runs}


def _harnesses(
    mod: dict,
    *,
    seeds: Sequence[int],
    cycles: int,
    has_ts: bool,
) -> List[Tuple[str, List[Tuple[str, str]], str]]:
    top = mod.get("name") or "dut"
    out: List[Tuple[str, List[Tuple[str, str]], str]] = []
    for sd in seeds:
        drv = _render_sva_driver_harness(mod, cycles=cycles, seed=int(sd), has_timescale=has_ts)
        out.append((f"seed_{sd}", [(f"{top}_sva_drv_{sd}.sv", drv)], f"{top}_sva_harness"))
    return out


def _greedy_cover(kills: Dict[str, List[str]]) -> List[str]:
    """Greedy set cover: a small subset of assertions whose union kills every killed mutant."""
    remaining = set().union(*kills.values()) if kills else set()
    chosen: List[str] = []
    pool = {k: set(v) for k, v in kills.items() if v}
    while remaining and pool:
        best = min(pool, key=lambda k: (-len(pool[k] & remaining), k))
        gain = pool[best] & remaining
        if not gain:
            break
        chosen.append(best)
        remaining -= gain
        pool.pop(best)
    return chosen


def score_assertions(
    rtl_sources: Sequence[Tuple[str, str]],
    *,
    sva_text: Optional[str] = None,
    spec_text: str = "",
    top_module: Optional[str] = None,
    seeds: Sequence[int] = (1, 7),
    cycles: int = 96,
    max_mutants: int = 8,
    workers: Optional[int] = None,
    timeout_s: float = 90.0,
    only_mutants: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Assertion x mutant kill matrix for a bound `{dut}_sva` checker (synchronous)."""
    clean = [(n or f"rtl_{i}.sv", b) for i, (n, b) in enumerate(rtl_sources or []) if (b or "").strip()]
    base: Dict[str, Any] = {"engine": ENGINE, "proof_kind": PROOF_KIND, "is_proof": False, "note": HONESTY_NOTE}
    if not clean:
        return {**base, "status": "error", "reason": "no readable RTL sources"}
    if not verilator_bin():
        return {**base, "status": "skipped", "reason": "verilator_not_on_path"}
    blob = "\n\n".join(b for _, b in clean)
    mods = extract_modules(blob)
    if not mods:
        return {**base, "status": "error", "reason": "no module with ports found"}
    top = top_module or mods[0].get("name") or "dut"
    mod = next((m for m in mods if m.get("name") == top), mods[0])
    if any(rtl_has_sva(b) for _, b in clean):
        return {**base, "status": "not_applicable", "reason": "RTL carries inline SVA; score a separate bound checker"}
    sva = sva_text
    if not (sva or "").strip():
        pack = build_auto_formal(rtl_text=blob, spec_text=spec_text, prompt=spec_text, dut=top)
        if not pack.get("has_clocked_props"):
            return {**base, "status": "not_applicable", "reason": "no clocked assertions (combinational DUT)"}
        sva = pack.get("sva") or ""
    has_ts = "`timescale" in blob
    if has_ts and "`timescale" not in sva:
        sva = "`timescale 1ns / 1ps\n" + sva
    sva_inst, rows = instrument_for_scoring(sva, top)
    if not rows:
        return {**base, "status": "not_applicable", "reason": f"no assert property statements in `{top}_sva`"}

    run_cycles = max(32, min(int(cycles or 96), 512))
    run_seeds = [int(s) for s in (seeds or (1,))][:4] or [1]
    harnesses = _harnesses(mod, seeds=run_seeds, cycles=run_cycles, has_ts=has_ts)

    clean_run = _run_variant(clean, sva_inst, harnesses, top, timeout_s)
    vacuity_on = True
    if clean_run["status"] == "build_failed":
        sva_inst, rows = instrument_for_scoring(sva, top, vacuity=False)
        clean_run = _run_variant(clean, sva_inst, harnesses, top, timeout_s)
        vacuity_on = False
    if clean_run["status"] == "toolchain_unavailable":
        return {**base, "status": "skipped", "reason": "toolchain_unavailable", "log": clean_run.get("log", "")}
    if clean_run["status"] != "ok":
        return {
            **base,
            "status": "error",
            "reason": f"clean RTL did not run with the instrumented checker ({clean_run['status']})",
            "log": clean_run.get("log", ""),
        }

    ti = _top_file_index(clean, top)
    mutants = generate_mutants(clean[ti][1])
    if only_mutants is not None:
        wanted = set(only_mutants)
        mutants = [(n, t) for n, t in mutants if n in wanted]
    else:
        mutants = mutants[: max(1, int(max_mutants))]

    def _one(job: Tuple[str, str]) -> Dict[str, Any]:
        name, mutated = job
        variant = list(clean)
        variant[ti] = (clean[ti][0], mutated)
        r = _run_variant(variant, sva_inst, harnesses, top, timeout_s)
        r["mutant"] = name
        r["diff"] = _short_diff(clean[ti][1], mutated)
        return r

    n_workers = mutation_worker_count(len(mutants), workers)
    if n_workers <= 1:
        mut_runs = [_one(j) for j in mutants]
    else:
        with ThreadPoolExecutor(max_workers=n_workers) as pool:
            mut_runs = list(pool.map(_one, mutants))

    clean_fails = clean_run["fails"]
    clean_ante = clean_run["ante"]
    unsound = {r["index"] for r in rows if clean_fails.get(r["index"], 0) > 0}
    kills: Dict[str, List[str]] = {r["key"]: [] for r in rows}
    mutant_rows: List[Dict[str, Any]] = []
    for mr in mut_runs:
        if mr["status"] != "ok":
            mutant_rows.append(
                {"mutant": mr["mutant"], "status": "invalid_mutant", "killed_by": [], "diff": mr.get("diff", ""),
                 "reason": mr["status"]}
            )
            continue
        by = [
            r["key"]
            for r in rows
            if r["index"] not in unsound and mr["fails"].get(r["index"], 0) > 0
        ]
        for k in by:
            kills[k].append(mr["mutant"])
        mutant_rows.append(
            {"mutant": mr["mutant"], "status": "killed" if by else "survived", "killed_by": by, "diff": mr["diff"]}
        )

    assertion_rows: List[Dict[str, Any]] = []
    for r in rows:
        i = r["index"]
        measured = vacuity_on and r.get("vacuity_measured", False)
        hits = clean_ante.get(i) if measured else None
        if i in unsound:
            status = "fails_on_clean"
        elif kills[r["key"]]:
            status = "killer"
        elif measured and not hits:
            status = "vacuous"
        else:
            status = "no_kill"
        assertion_rows.append(
            {
                "key": r["key"],
                "label": r["label"],
                "status": status,
                "kills": kills[r["key"]],
                "clean_failures": clean_fails.get(i, 0),
                "antecedent_hits": hits,
                "vacuity": ("not_measured" if not measured else ("non_vacuous" if hits else "vacuous")),
            }
        )

    sound_kills = {a["key"]: a["kills"] for a in assertion_rows if a["status"] == "killer"}
    minimal = _greedy_cover(sound_kills)
    for a in assertion_rows:
        a["redundant"] = a["status"] == "killer" and a["key"] not in minimal

    valid = [m for m in mutant_rows if m["status"] != "invalid_mutant"]
    killed = [m for m in valid if m["status"] == "killed"]
    ratio = round(len(killed) / len(valid), 3) if valid else None
    return {
        **base,
        "status": "scored",
        "top_module": top,
        "sva": sva,
        "seeds": run_seeds,
        "cycles": run_cycles,
        "vacuity_measured": vacuity_on,
        "assertions": assertion_rows,
        "mutants": mutant_rows,
        "killed": len(killed),
        "total": len(valid),
        "kill_ratio": ratio,
        "minimal_set": minimal,
        "redundant": [a["key"] for a in assertion_rows if a["redundant"]],
        "fails_on_clean": [a["key"] for a in assertion_rows if a["status"] == "fails_on_clean"],
        "vacuous": [a["key"] for a in assertion_rows if a["status"] == "vacuous"],
        "survivors": [m["mutant"] for m in valid if m["status"] == "survived"],
    }


# ---------------------------------------------------------------------------
# Signal table and constant evaluation
# ---------------------------------------------------------------------------

_PARAM_DECL_RE = re.compile(
    r"\b(?:localparam|parameter)\s+(?:(?:int|integer|unsigned)\s+|logic\s*(?:\[[^\]]*\])?\s*)?"
    r"([A-Za-z_]\w*)\s*=\s*([^;]+);"
)
_SIGNAL_DECL_RE = re.compile(
    r"^\s*(?:reg|logic|wire|bit)\s+(?:signed\s+)?(\[[^\]]+\])?\s*"
    r"([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*)\s*(\[[^\]]*\])?\s*(?:;|=)",
    re.M,
)
_STRING_RE = re.compile(r'"(?:\\.|[^"\\])*"')

_BIN_OPS = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.FloorDiv: lambda a, b: a // b if b else 0,
    ast.Mod: lambda a, b: a % b if b else 0,
    ast.Pow: lambda a, b: a ** b if 0 <= b <= 64 else 0,
    ast.LShift: lambda a, b: a << b if 0 <= b <= 64 else 0,
    ast.RShift: lambda a, b: a >> b if 0 <= b <= 64 else 0,
}
_CMP_OPS = {
    ast.Lt: lambda a, b: a < b,
    ast.LtE: lambda a, b: a <= b,
    ast.Gt: lambda a, b: a > b,
    ast.GtE: lambda a, b: a >= b,
    ast.Eq: lambda a, b: a == b,
    ast.NotEq: lambda a, b: a != b,
}


def _clog2(n: int) -> int:
    return 0 if n <= 1 else int(math.ceil(math.log2(n)))


def _eval_node(node: ast.AST, env: Dict[str, int]) -> int:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, env)
    if isinstance(node, ast.Constant) and isinstance(node.value, int):
        return int(node.value)
    if isinstance(node, ast.Name) and node.id in env:
        return int(env[node.id])
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        return int(_BIN_OPS[type(node.op)](_eval_node(node.left, env), _eval_node(node.right, env)))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        v = _eval_node(node.operand, env)
        return -v if isinstance(node.op, ast.USub) else v
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in _CMP_OPS:
        return int(_CMP_OPS[type(node.ops[0])](_eval_node(node.left, env), _eval_node(node.comparators[0], env)))
    if isinstance(node, ast.IfExp):
        return _eval_node(node.body if _eval_node(node.test, env) else node.orelse, env)
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "clog2"
        and len(node.args) == 1
    ):
        return _clog2(_eval_node(node.args[0], env))
    raise ValueError("unsupported constant expression")


def const_eval(expr: str, env: Optional[Dict[str, int]] = None) -> Optional[int]:
    """Evaluate a SystemVerilog constant expression (params, $clog2, ?:) or None."""
    s = (expr or "").strip()
    if not s or len(s) > 200:
        return None
    s = re.sub(r"\b\d*'[sS]?[dD]([0-9_]+)", lambda m: m.group(1).replace("_", ""), s)
    s = re.sub(r"\b\d*'[sS]?[hH]([0-9a-fA-F_]+)", lambda m: str(int(m.group(1).replace("_", ""), 16)), s)
    s = re.sub(r"\b\d*'[sS]?[bB]([01_]+)", lambda m: str(int(m.group(1).replace("_", ""), 2)), s)
    s = s.replace("$clog2", "clog2").replace("/", "//")
    tern = re.fullmatch(r"(.+?)\?(.+?):(.+)", s)
    if tern:
        s = f"(({tern.group(2)}) if ({tern.group(1)}) else ({tern.group(3)}))"
    try:
        return _eval_node(ast.parse(s.strip(), mode="eval"), env or {})
    except (SyntaxError, ValueError, TypeError, RecursionError, OverflowError):
        return None


def _resolve_width(width: str, env: Dict[str, int]) -> Optional[str]:
    """`[AW-1:0]` -> `[2:0] `; "" for scalars; None when the bounds are not constant."""
    w = (width or "").strip()
    if not w:
        return ""
    m = re.fullmatch(r"\[\s*(.+?)\s*:\s*(.+?)\s*\]", w)
    if not m:
        return None
    hi, lo = const_eval(m.group(1), env), const_eval(m.group(2), env)
    if hi is None or lo is None:
        return None
    return f"[{hi}:{lo}] "


def _module_body(rtl: str, top: str) -> str:
    m = re.search(rf"\bmodule\s+{re.escape(top)}\b", rtl or "")
    if not m:
        return ""
    end = rtl.find("endmodule", m.end())
    return rtl[m.end() : end if end >= 0 else len(rtl)]


def signal_table(rtl: str, mod: dict) -> Tuple[Dict[str, str], Dict[str, int]]:
    """({signal: checker width}, {param: value}) for the top module's ports and simple internals."""
    top = mod.get("name") or "dut"
    body = _strip_comments(_module_body(rtl, top))
    env: Dict[str, int] = {k: int(v) for k, v in (mod.get("parameters") or {}).items() if isinstance(v, int)}
    for m in _PARAM_DECL_RE.finditer(body):
        val = const_eval(m.group(2), env)
        if val is not None and m.group(1) not in env:
            env[m.group(1)] = val
    sigs: Dict[str, str] = {}
    for p in mod.get("ports") or []:
        name = p.get("name")
        w = _resolve_width(p.get("width") or "", env)
        if name and w is not None:
            sigs[name] = w
    for m in _SIGNAL_DECL_RE.finditer(body):
        if m.group(3):
            continue
        w = _resolve_width(m.group(1) or "", env)
        if w is None:
            continue
        for name in (n.strip() for n in m.group(2).split(",")):
            if name and name not in sigs and name not in env:
                sigs[name] = w
    return sigs, env


def _checker_signals(sva: str, dut: str) -> List[str]:
    span = _checker_ports_span(sva, dut)
    if not span:
        return []
    names: List[str] = []
    for chunk in _strip_comments(sva[span[0] + 1 : span[1]]).split(","):
        name = _last_ident(chunk)
        if name:
            names.append(name)
    return names


# ---------------------------------------------------------------------------
# Mutation-guided assertion synthesis (zero-trust)
# ---------------------------------------------------------------------------


def _norm_body(body: str) -> str:
    return "".join(_strip_comments(body).split()).rstrip(";")


def _reset_guard(rows: Sequence[Dict[str, Any]]) -> Optional[str]:
    """Most common DUT-reset `disable iff` condition used by the existing assertions."""
    seen: Dict[str, int] = {}
    for r in rows:
        dis = (r.get("clocked") or {}).get("disable")
        if dis and "_sva_armed" not in dis:
            seen[dis] = seen.get(dis, 0) + 1
    return max(seen, key=lambda d: (seen[d], d)) if seen else None


def build_kill_prompt(
    *,
    dut: str,
    rtl_text: str,
    mutant: str,
    diff: str,
    signals: Dict[str, str],
    clock: str,
    reset_guard: Optional[str],
    example: str = "",
    spec_text: str = "",
    feedback: str = "",
) -> str:
    sig_lines = "\n".join(f"  {(w or '').strip() or '1-bit':>10}  {n}" for n, w in sorted(signals.items()))
    guard = f" disable iff ({reset_guard})" if reset_guard else ""
    return (
        f"You are a senior formal verification engineer. The bound checker `{dut}_sva` does not "
        f"detect the injected bug `{mutant}` below.\n"
        "Write 1 or 2 NEW SystemVerilog concurrent assertions that HOLD on the ORIGINAL RTL and "
        "FAIL on the BUGGY RTL.\n\n"
        f"BUG (`-` original line, `+` buggy line):\n{diff or '(see RTL)'}\n\n"
        f"SIGNALS YOU MAY USE (DUT ports and internal signals, nothing else):\n{sig_lines}\n\n"
        f"CLOCKING: @(posedge {clock}){guard}\n\n"
        "RULES:\n"
        "1. Output only this form inside one ```systemverilog fence:\n"
        "   property p_<name>;\n"
        f"     @(posedge {clock}){guard} <antecedent> |-> <consequent>;\n"
        "   endproperty\n"
        '   a_<name>: assert property (p_<name>) else $error("SVA p_<name> failed");\n'
        "2. State the intended behaviour of the ORIGINAL design; do not describe the bug.\n"
        "3. No module, bind, always, initial, $display or force; never a 1'b1 consequent; "
        "no signals outside the list.\n"
        "4. Use $past/$stable/$rose/$fell for cycle relations and |=> for next-cycle effects.\n\n"
        + (f"EXISTING ASSERTION (style reference):\n{example.strip()[:600]}\n\n" if example else "")
        + (f"SPECIFICATION:\n{spec_text.strip()[:1000]}\n\n" if spec_text.strip() else "")
        + f"ORIGINAL RTL:\n```systemverilog\n{(rtl_text or '').strip()[:3500]}\n```\n"
        + (f"\nPREVIOUS ATTEMPT REJECTED: {feedback}\nFix that and try again.\n" if feedback else "")
    )


def prepare_candidate(
    raw: str,
    *,
    tag: str,
    signals: Dict[str, str],
    env: Dict[str, int],
    allow_armed: bool,
    max_asserts: int = 2,
) -> Dict[str, Any]:
    """Normalise an LLM draft into checker-ready SVA, or return the reason it is rejected.

    Only `property` blocks and `assert property` statements survive; labels and
    property names are rewritten to `a_ck_<tag>_<n>` / `p_ck_<tag>_<n>`, fail
    actions are normalised and parameters are substituted by their values.
    """
    text = _STRING_RE.sub('""', _strip_comments(_extract_sv_with_bind((raw or "")[:20000])))
    asserts = parse_assertions(text)[:max_asserts]
    if not asserts:
        return {"reason": "no assert property statement in the draft"}
    defined = {name: body for name, body, _s, _e in _blocks(text, _PROPERTY_HEAD_RE, _ENDPROPERTY_RE)}
    pieces: List[str] = []
    keys: List[str] = []
    bodies: List[str] = []
    for n, a in enumerate(asserts):
        label = f"a_ck_{tag}_{n}"
        pname = f"p_ck_{tag}_{n}"
        if a["property"]:
            if a["property"] not in defined:
                return {"reason": f"assertion references undefined property `{a['property']}`"}
            body = defined[a["property"]]
        else:
            body = a["inner"]
        body = " ".join(body.split()).rstrip(";").strip()
        if not _CLOCK_RE.match(body):
            return {"reason": "property is not clocked with @(posedge <clk>)"}
        bodies.append(body)
        pieces.append(
            f"// {pname}: mutation-guided (targets `{tag}`)\n"
            f"  property {pname};\n    {body};\n  endproperty\n"
            f'  {label}: assert property ({pname}) else $error("SVA {pname} failed");'
        )
        keys.append(pname)
    snippet = "\n\n  ".join(pieces)
    joined = " ".join(bodies)
    if _UNSAFE_RE.search(joined):
        return {"reason": "draft contains a construct not allowed in an assertion (module/always/$display/...)"}
    unknown: List[str] = []
    used: List[str] = []
    for tok in _IDENT_RE.findall(joined):
        if tok in _SV_WORDS or tok in env or tok in used or tok in unknown:
            continue
        if tok == "_sva_armed" and allow_armed:
            continue
        if tok in signals:
            used.append(tok)
        else:
            unknown.append(tok)
    if unknown:
        return {"reason": f"unknown signal(s): {', '.join(unknown[:4])}"}
    for pname_tok, val in env.items():
        snippet = re.sub(rf"(?<![\w$`']){re.escape(pname_tok)}\b", str(val), snippet)
    return {"snippet": snippet, "keys": keys, "signals": used, "bodies": bodies}


def add_to_checker(sva: str, dut: str, snippet: str, new_signals: Dict[str, str]) -> Optional[str]:
    """Insert assertions before the checker's `endmodule`, extending ports and bind as needed."""
    have = set(_checker_signals(sva, dut))
    extra = {n: w for n, w in new_signals.items() if n not in have}
    hdr = _checker_ports_span(sva, dut)
    bind = _bind_ports_span(sva, dut)
    if not hdr or (extra and not bind):
        return None
    end_mod = sva.find("endmodule", hdr[1])
    if end_mod < 0 or (bind and bind[0] < end_mod):
        return None
    out = sva
    if extra and bind:
        inner = out[bind[0] + 1 : bind[1]]
        conns = ",\n".join(f"  .{n}({n})" for n in extra)
        sep = ",\n" if inner.strip() else "\n"
        out = out[: bind[1]].rstrip() + sep + conns + "\n" + out[bind[1] :]
    out = out[:end_mod] + "\n  " + snippet + "\n\n" + out[end_mod:]
    if extra:
        decls = ",\n".join(f"  input logic {w}{n}" for n, w in extra.items())
        sep = ",\n" if have else "\n"
        out = out[: hdr[1]].rstrip() + sep + decls + "\n" + out[hdr[1] :]
    return out


async def strengthen_assertions(
    rtl_sources: Sequence[Tuple[str, str]],
    *,
    sva_text: Optional[str] = None,
    spec_text: str = "",
    top_module: Optional[str] = None,
    seeds: Sequence[int] = (1,),
    cycles: int = 96,
    max_mutants: int = 8,
    llm_complete: Optional[Callable[[str], Awaitable[str]]] = None,
    max_targets: int = 3,
    attempts: int = 2,
    baseline: Optional[Dict[str, Any]] = None,
    timeout_s: float = 90.0,
) -> Dict[str, Any]:
    """Score the checker, then let `chipsutra-vlsi` target surviving mutants.

    A draft is accepted only when it lints, holds on the clean RTL and kills the
    mutant it targets; the strengthened suite is then re-scored on every mutant.
    """
    clean = [(n or f"rtl_{i}.sv", b) for i, (n, b) in enumerate(rtl_sources or []) if (b or "").strip()]
    score_kw = {"spec_text": spec_text, "top_module": top_module, "seeds": seeds, "cycles": cycles, "timeout_s": timeout_s}
    before = baseline or await asyncio.to_thread(
        score_assertions, clean, sva_text=sva_text, max_mutants=max_mutants, **score_kw
    )
    out: Dict[str, Any] = {
        "engine": ENGINE,
        "proof_kind": PROOF_KIND,
        "is_proof": False,
        "note": HONESTY_NOTE,
        "status": before.get("status"),
        "before": before,
        "after": before,
        "sva": before.get("sva") or sva_text or "",
        "accepted": [],
        "rejected": [],
        "llm_used": False,
    }
    survivors = list(before.get("survivors") or [])
    if before.get("status") != "scored" or not llm_complete or not survivors:
        return out

    top = before["top_module"]
    score_kw["top_module"] = top
    blob = "\n\n".join(b for _, b in clean)
    mod = next((m for m in extract_modules(blob) if m.get("name") == top), None)
    if not mod:
        return out
    ti = _top_file_index(clean, top)
    signals, env = signal_table(clean[ti][1], mod)
    port_names = [p["name"] for p in mod.get("ports") or [] if p.get("name")]
    sva = out["sva"]
    rows = parse_assertions(sva)
    clock = next((r["clocked"]["clock"] for r in rows if r["clocked"].get("clock")), None) or "clk"
    guard = _reset_guard(rows)
    example = next(
        (sva[s:e] for _n, _b, s, e in _blocks(sva, _PROPERTY_HEAD_RE, _ENDPROPERTY_RE) if "_sva_armed" not in sva[s:e]),
        "",
    )
    mutated_by_name = dict(generate_mutants(clean[ti][1]))
    known_bodies = {_norm_body(r["body"]) for r in rows}

    queue = [s for s in survivors if s in mutated_by_name]
    tried = 0
    while queue and tried < max(0, int(max_targets)):
        target = queue.pop(0)
        tried += 1
        diff = _short_diff(clean[ti][1], mutated_by_name[target])
        feedback = ""
        for attempt in range(max(1, int(attempts))):
            prompt = build_kill_prompt(
                dut=top, rtl_text=clean[ti][1], mutant=target, diff=diff, signals=signals,
                clock=clock, reset_guard=guard, example=example, spec_text=spec_text, feedback=feedback,
            )
            out["llm_used"] = True
            try:
                raw = await llm_complete(prompt)
            except Exception as exc:
                out["rejected"].append({"target": target, "attempt": attempt + 1, "reason": public_error(exc, "assertion synthesis")})
                break
            cand = prepare_candidate(
                raw, tag=target, signals=signals, env=env, allow_armed="_sva_armed" in sva,
            )
            reason = cand.get("reason")
            new_sva = None
            if not reason and all(_norm_body(b) in known_bodies for b in cand["bodies"]):
                reason = "duplicates an existing assertion"
            if not reason:
                new_sva = add_to_checker(sva, top, cand["snippet"], {n: signals[n] for n in cand["signals"]})
                if not new_sva:
                    reason = "could not extend the checker ports/bind for the new signals"
            if not reason:
                ok_lint, issues = lint_sva(new_sva, required_ports=port_names)
                if not ok_lint or "sva_tautology" in issues:
                    reason = f"SVA lint rejected: {', '.join(issues[:4])}"
            check: Dict[str, Any] = {}
            if not reason:
                check = await asyncio.to_thread(
                    score_assertions, clean, sva_text=new_sva, only_mutants=[target] + queue, **score_kw
                )
                if check.get("status") != "scored":
                    reason = f"does not compile with the RTL ({check.get('reason') or check.get('status')})"
            if not reason:
                new_rows = [a for a in check["assertions"] if a["key"] in cand["keys"]]
                if any(a["status"] == "fails_on_clean" for a in new_rows):
                    reason = "assertion fired on the ORIGINAL RTL, so it does not describe the intended behaviour"
                elif not any(target in a["kills"] for a in new_rows):
                    reason = f"assertion held on the buggy RTL too; it did not detect `{target}`"
            if reason:
                out["rejected"].append({"target": target, "attempt": attempt + 1, "reason": reason})
                feedback = reason
                continue
            sva = new_sva
            known_bodies.update(_norm_body(b) for b in cand["bodies"])
            also = sorted({m for a in new_rows for m in a["kills"]} - {target})
            queue = [q for q in queue if q not in also]
            out["accepted"].append(
                {"target": target, "attempt": attempt + 1, "keys": cand["keys"], "also_kills": also,
                 "sva": cand["snippet"]}
            )
            break

    if out["accepted"]:
        after = await asyncio.to_thread(score_assertions, clean, sva_text=sva, max_mutants=max_mutants, **score_kw)
        if after.get("status") == "scored":
            out["after"] = after
            out["sva"] = sva
        else:
            out["rejected"].append({"target": "*", "attempt": 0, "reason": "strengthened suite failed the final re-score"})
            out["accepted"] = []
    return out


def assertion_kill_view(result: Dict[str, Any]) -> Dict[str, Any]:
    """Compact, JSON-safe view (no full SVA text or logs) for events, storage and the UI."""
    after = result.get("after") or result
    before = result.get("before") or after
    return {
        "status": after.get("status"),
        "reason": after.get("reason"),
        "engine": result.get("engine") or after.get("engine"),
        "proof_kind": result.get("proof_kind") or after.get("proof_kind"),
        "is_proof": False,
        "note": HONESTY_NOTE,
        "kill_ratio": after.get("kill_ratio"),
        "killed": after.get("killed"),
        "total": after.get("total"),
        "before_kill_ratio": before.get("kill_ratio"),
        "before_killed": before.get("killed"),
        "before_total": before.get("total"),
        "seeds": after.get("seeds"),
        "cycles": after.get("cycles"),
        "vacuity_measured": after.get("vacuity_measured"),
        "assertions": list(after.get("assertions") or []),
        "mutants": list(after.get("mutants") or []),
        "minimal_set": list(after.get("minimal_set") or []),
        "redundant": list(after.get("redundant") or []),
        "fails_on_clean": list(after.get("fails_on_clean") or []),
        "vacuous": list(after.get("vacuous") or []),
        "survivors": list(after.get("survivors") or []),
        "accepted": list(result.get("accepted") or []),
        "rejected": list(result.get("rejected") or [])[:12],
        "llm_used": bool(result.get("llm_used")),
        "summary": summarize(result),
    }


def summarize(result: Dict[str, Any]) -> str:
    """One-line evidence summary for findings and stage messages."""
    after = result.get("after") or result
    if after.get("status") != "scored":
        return str(after.get("reason") or after.get("status") or "not scored")
    before = result.get("before") or after
    parts = [f"assertions caught {after.get('killed')}/{after.get('total')} injected faults"]
    if before is not after and before.get("kill_ratio") != after.get("kill_ratio"):
        parts.append(f"(was {before.get('killed')}/{before.get('total')} before mutation-guided synthesis)")
    n_acc = len(result.get("accepted") or [])
    if n_acc:
        parts.append(f"{n_acc} assertion group(s) added by chipsutra-vlsi")
    if after.get("fails_on_clean"):
        parts.append(f"fails on clean RTL: {', '.join(after['fails_on_clean'][:3])}")
    if after.get("vacuous"):
        parts.append(f"vacuous: {', '.join(after['vacuous'][:3])}")
    if after.get("redundant"):
        parts.append(f"{len(after['redundant'])} redundant")
    return "; ".join(parts)
