"""Simulator-verified bug localization and repair.

Given RTL plus a testbench that FAILS on it, the agent:

1. reproduces the failure and reads which DUT outputs the bench complained about;
2. slices the design: a backward cone of influence (data and control) from those
   outputs ranks the statements that can possibly explain the failure;
3. proposes single-line patches, deterministic operator repairs first (the
   inverse of the faults `dv_mutation` injects) and then, only if none works,
   edits drafted by `chipsutra-vlsi` for the slice;
4. accepts a patch only if the failing bench now PASSES and a seed regression
   (the same bench re-seeded) still passes.

The model never produces a verdict. A patch is "plausible", not "correct": it
satisfies this bench and these seeds, and a weak bench can accept a wrong fix.
The result says so, flags ambiguity when several distinct patches pass, and is
never reported as a proof.
"""
from __future__ import annotations

import asyncio
import bisect
import difflib
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

from core.errors import public_error
from core.sv import strip_sv_comments
from dv_mutation import mutation_worker_count
from dv_verify import is_toolchain_failure, verilator_bin, verify_testbench
from rtl_ports import extract_modules

ENGINE = "verilator_repair"
PROOF_KIND = "bench_validated_patch"
HONESTY_NOTE = (
    "A plausible patch makes this testbench and these seeds pass. It is not proven correct: a weak "
    "bench can accept a wrong fix, and a fix may be equivalent to others. Review the diff, and "
    "re-run Auto-Verify (mutation score, exhaustive, formal) on the patched RTL before sign-off."
)

_MAX_LINE = 2000  # statements longer than this are not single-line edits; also bounds scan cost
_IDENT_RE = re.compile(r"[A-Za-z_]\w*")
_ASSIGN_RE = re.compile(r"\b([A-Za-z_]\w*)\s*(<=|=)(?![=>])")
_COND_RE = re.compile(r"\b(?:if|case[xz]?)\s*\(")
_BLOCK_START_RE = re.compile(r"\b(?:always(?:_ff|_comb|_latch)?|assign|initial|endmodule)\b")
_FAIL_LINE_RE = re.compile(r"fail|error|mismatch|differs|expected|assert", re.I)
_UNSAFE_RE = re.compile(
    r"\b(?:module|endmodule|initial|final|force|release|function|task|import|include|define)\b"
    r"|\$(?:display|write|finish|stop|fatal|system|fopen|fwrite|readmem\w*|writemem\w*)\b|`"
)
_KEYWORDS = frozenset(
    "if else begin end case casez casex endcase default for while assign always always_ff always_comb "
    "always_latch posedge negedge or and not logic reg wire integer int bit signed unsigned".split()
)


# ---------------------------------------------------------------------------
# Slicing
# ---------------------------------------------------------------------------


def _paren_depths(line: str) -> List[int]:
    depth, out = 0, []
    for ch in line:
        if ch == "(":
            depth += 1
        out.append(depth)
        if ch == ")":
            depth = max(0, depth - 1)
    return out


def _blank_brackets(code: str) -> str:
    """Same-length copy with every `[...]` (index/range) blanked, so `a[i] <= x` reads `a    <= x`."""
    out, level = [], 0
    for ch in code:
        if ch == "[":
            level += 1
            out.append(" ")
        elif ch == "]" and level:
            level -= 1
            out.append(" ")
        else:
            out.append(" " if level else ch)
    return "".join(out)


def _code_part(line: str) -> str:
    cut = line.find("//")
    return line if cut < 0 else line[:cut]


def _module_span(lines: Sequence[str], top: str) -> Tuple[int, int]:
    start = next((i for i, ln in enumerate(lines) if re.match(rf"\s*module\s+{re.escape(top)}\b", ln)), 0)
    end = next((i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith("endmodule")), len(lines))
    return start, end


def build_statements(rtl: str, top: str) -> List[Dict[str, Any]]:
    """Single-line assignments and conditions of module `top`, with their control context.

    Over-approximate by design: an assignment depends on its right-hand side and on every
    `if`/`case` condition earlier in the same always block. A superset slice is safe;
    it only widens what is tried.
    """
    lines = strip_sv_comments(rtl or "", keep_lines=True).splitlines()
    lo, hi = _module_span(lines, top)
    stmts: List[Dict[str, Any]] = []
    block_conds: List[Tuple[int, List[str]]] = []
    for i in range(lo + 1, hi):
        code = _code_part(lines[i])
        if not code.strip() or len(code) > _MAX_LINE:
            continue
        if _BLOCK_START_RE.search(code):
            block_conds = []
        depths = _paren_depths(code)
        cond_ids: List[str] = []
        cm = _COND_RE.search(code)
        if cm:
            end = cm.end() - 1
            close = end
            level = 0
            for j in range(end, len(code)):
                if code[j] == "(":
                    level += 1
                elif code[j] == ")":
                    level -= 1
                    if level == 0:
                        close = j
                        break
            cond_ids = [t for t in _IDENT_RE.findall(code[end : close + 1]) if t not in _KEYWORDS]
            block_conds.append((i + 1, cond_ids))
            stmts.append({"line": i + 1, "kind": "cond", "lhs": None, "deps": cond_ids, "text": lines[i]})
        semis = [k for k, ch in enumerate(code) if ch == ";"]
        for m in _ASSIGN_RE.finditer(_blank_brackets(code)):
            if depths[m.start()] != 0:
                continue
            at = bisect.bisect_left(semis, m.end())
            rhs = code[m.end() : semis[at] if at < len(semis) else len(code)]
            deps = [t for t in _IDENT_RE.findall(rhs) if t not in _KEYWORDS]
            for _ln, ids in block_conds:
                deps.extend(ids)
            stmts.append({"line": i + 1, "kind": "assign", "lhs": m.group(1), "deps": deps, "text": lines[i]})
    return stmts


def cone_of_influence(stmts: Sequence[Dict[str, Any]], targets: Sequence[str]) -> Dict[int, Dict[str, Any]]:
    """{line: {depth, signal}}: statements that can influence `targets`, nearest first."""
    depth: Dict[str, int] = {t: 0 for t in targets}
    frontier = list(targets)
    by_lhs: Dict[str, List[Dict[str, Any]]] = {}
    for s in stmts:
        if s["lhs"]:
            by_lhs.setdefault(s["lhs"], []).append(s)
    suspects: Dict[int, Dict[str, Any]] = {}
    while frontier:
        sig = frontier.pop(0)
        d = depth[sig]
        for s in by_lhs.get(sig, []):
            cur = suspects.get(s["line"])
            if cur is None or d < cur["depth"]:
                suspects[s["line"]] = {"depth": d, "signal": sig}
            for dep in s["deps"]:
                if dep not in depth:
                    depth[dep] = d + 1
                    frontier.append(dep)
    # Control lines: keep a condition when it feeds a suspect assignment's block.
    cone = set(depth)
    for s in stmts:
        if s["kind"] == "cond" and s["line"] not in suspects and cone & set(s["deps"]):
            suspects[s["line"]] = {"depth": 1 + min(depth[d] for d in s["deps"] if d in depth), "signal": None}
    return suspects


def failing_outputs(log: str, outputs: Sequence[str]) -> List[str]:
    """DUT outputs named on the bench's failure lines; every output when none are named."""
    named: List[str] = []
    for ln in (log or "").splitlines():
        if _FAIL_LINE_RE.search(ln):
            for tok in _IDENT_RE.findall(ln):
                if tok in outputs and tok not in named:
                    named.append(tok)
    return named or list(outputs)


# ---------------------------------------------------------------------------
# Deterministic operator repairs
# ---------------------------------------------------------------------------

# (name, pattern, replacement-or-callable, skip-inside-brackets)
_NUM_RE = re.compile(r"\b(\d+)'([bdh])([0-9a-fA-F_]+)\b")


def _bump_literal(m: "re.Match[str]", delta: int) -> Optional[str]:
    width, base, digits = int(m.group(1)), m.group(2), m.group(3).replace("_", "")
    radix = {"b": 2, "d": 10, "h": 16}[base]
    try:
        val = int(digits, radix) + delta
    except ValueError:
        return None
    if val < 0 or val >= (1 << min(width, 32)):
        return None
    txt = format(val, {"b": "b", "d": "d", "h": "x"}[base])
    return f"{width}'{base}{txt}"


_SIMPLE_OPS: List[Tuple[str, "re.Pattern[str]", str]] = [
    ("lt_to_gt", re.compile(r"(?<![<>=!\-])<(?![<=])"), ">"),
    ("gt_to_lt", re.compile(r"(?<![<>=\-])>(?![>=])"), "<"),
    ("lt_to_le", re.compile(r"(?<![<>=!\-])<(?![<=])"), "<="),
    ("gt_to_ge", re.compile(r"(?<![<>=\-])>(?![>=])"), ">="),
    ("ge_to_gt", re.compile(r">="), ">"),
    ("plus_to_minus", re.compile(r"(?<![+\-])\+(?![+=])"), "-"),
    ("minus_to_plus", re.compile(r"(?<![\-<])-(?![\->=])"), "+"),
    ("and_to_or", re.compile(r"&&"), "||"),
    ("or_to_and", re.compile(r"\|\|"), "&&"),
    ("eq_to_neq", re.compile(r"(?<![=!<>])==(?!=)"), "!="),
    ("neq_to_eq", re.compile(r"!=(?!=)"), "=="),
    ("lt_to_ge", re.compile(r"(?<![<>=!])<(?![<=])"), ">="),
    ("gt_to_le", re.compile(r"(?<![<>=\-])>(?![>=])"), "<="),
    ("ge_to_lt", re.compile(r">="), "<"),
    ("bitand_to_bitor", re.compile(r"(?<![&])&(?![&])"), "|"),
    ("bitor_to_bitand", re.compile(r"(?<![|])\|(?![|])"), "&"),
    ("xor_to_bitor", re.compile(r"\^"), "|"),
    ("drop_not", re.compile(r"[!~](?!=)"), ""),
]


def _bracket_mask(code: str) -> List[bool]:
    inside, level = [], 0
    for ch in code:
        if ch == "[":
            level += 1
        inside.append(level > 0)
        if ch == "]":
            level = max(0, level - 1)
    return inside


def line_candidates(line: str) -> List[Tuple[str, str]]:
    """[(operator, repaired_line)] for every single edit site on one source line."""
    if "/*" in line or "*/" in line:
        return []
    code = _code_part(line)
    tail = line[len(code) :]
    if not code.strip() or _UNSAFE_RE.search(code):
        return []
    inside = _bracket_mask(code)
    out: List[Tuple[str, str]] = []
    for name, pat, repl in _SIMPLE_OPS:
        for m in pat.finditer(code):
            if inside[m.start()] and name in ("plus_to_minus", "minus_to_plus"):
                continue
            out.append((name, code[: m.start()] + repl + code[m.end() :] + tail))
    for m in _NUM_RE.finditer(code):
        if inside[m.start()]:
            continue
        for tag, delta in (("literal_plus1", 1), ("literal_minus1", -1)):
            new = _bump_literal(m, delta)
            if new:
                out.append((tag, code[: m.start()] + new + code[m.end() :] + tail))
    seen = set()
    uniq: List[Tuple[str, str]] = []
    for name, new in out:
        if new != line and new not in seen:
            seen.add(new)
            uniq.append((name, new))
    return uniq


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


def _replace_line(text: str, line_no: int, new_line: str) -> str:
    lines = text.splitlines(keepends=True)
    old = lines[line_no - 1]
    ending = old[len(old.rstrip("\r\n")) :]
    lines[line_no - 1] = new_line.rstrip("\r\n") + ending
    return "".join(lines)


def _reindent(original: str, new: str) -> str:
    indent = original[: len(original) - len(original.lstrip())]
    return indent + new.strip()


def _diff(before: str, after: str) -> str:
    return "\n".join(
        ln
        for ln in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0)
        if ln and not ln.startswith(("---", "+++", "@@"))
    )


def _run(rtl_sources: Sequence[Tuple[str, str]], tb_sv: str, tb_name: str, timeout_s: float) -> Dict[str, Any]:
    r = verify_testbench(list(rtl_sources), tb_sv, tb_name=tb_name, mode="run", timeout_s=timeout_s)
    log = ((r.get("log") or "") + "\n" + (r.get("sim_log") or "")).strip()
    return {
        "ok": bool(r.get("ok")),
        "compiled": not (r.get("reason") == "verilator_failed" and r.get("sim_pass") is None)
        and not is_toolchain_failure(r),
        "toolchain_error": is_toolchain_failure(r),
        "log": log,
        "raw": r,
    }


def _regression(
    rtl_sources: Sequence[Tuple[str, str]], tb_sv: str, tb_name: str, seeds: Sequence[int], timeout_s: float
) -> Dict[str, Any]:
    """Re-run the bench under each seed; reports which seeds pass."""
    from signoff_autopilot import reseed_tb  # lazy: avoids an import cycle at module load

    rows: List[Dict[str, Any]] = []
    for sd in seeds:
        tb = reseed_tb(tb_sv, int(sd))
        if tb is None:
            continue
        r = _run(rtl_sources, tb, tb_name, timeout_s)
        rows.append({"seed": int(sd), "pass": r["ok"]})
        if not r["ok"]:
            break
    failed = next((x["seed"] for x in rows if not x["pass"]), None)
    return {"seeds": rows, "all_pass": failed is None, "failed_seed": failed, "seed_hook": bool(rows)}


def _try_patch(
    cand: Dict[str, Any],
    sources: Sequence[Tuple[str, str]],
    file_idx: int,
    tb_sv: str,
    tb_name: str,
    seeds: Sequence[int],
    timeout_s: float,
) -> Dict[str, Any]:
    patched = list(sources)
    patched[file_idx] = (sources[file_idx][0], _replace_line(sources[file_idx][1], cand["line"], cand["after"]))
    first = _run(patched, tb_sv, tb_name, timeout_s)
    row = {**cand, "compiled": first["compiled"], "bench_pass": first["ok"], "regression": None, "plausible": False}
    if not first["ok"]:
        return row
    reg = _regression(patched, tb_sv, tb_name, seeds, timeout_s)
    row["regression"] = reg
    row["plausible"] = reg["all_pass"]
    row["patched_text"] = patched[file_idx][1]
    return row


def _partial_view(p: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "line": p["line"], "op": p["op"], "before": p["before"].strip(), "after": p["after"].strip(),
        "failed_seed": (p.get("regression") or {}).get("failed_seed"),
    }


def _map_batch(fn: Callable[[Dict[str, Any]], Dict[str, Any]], batch: Sequence[Dict[str, Any]], workers: int) -> List[Dict[str, Any]]:
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(fn, batch))


def _rank_key(c: Dict[str, Any]) -> Tuple[int, int, int, int]:
    return (c["depth"], c["order"], c["line"], len(c["after"]))


def build_repair_prompt(
    *, dut: str, slice_lines: Sequence[Tuple[int, str]], log: str, outputs: Sequence[str], rtl_failing: Sequence[str],
    feedback: str = "",
) -> str:
    body = "\n".join(f"{n:>4}: {t}" for n, t in slice_lines)
    return (
        f"A SystemVerilog testbench FAILS on DUT `{dut}`. The failing outputs are: {', '.join(rtl_failing)}.\n"
        "Below are the only statements that can influence them (line number: code).\n\n"
        f"{body}\n\n"
        f"SIMULATOR LOG (tail):\n{(log or '').strip()[-900:]}\n\n"
        "Find the single-line bug and give the corrected line(s). Reply with up to 2 lines, "
        "each exactly `FIX <line number>: <complete replacement line>`, and nothing else. "
        "Change only what is wrong, keep names and widths, never add $display, force, module or defines.\n"
        + (f"\nPREVIOUS ATTEMPT REJECTED: {feedback}\n" if feedback else "")
    )


def parse_fixes(reply: str, allowed: Sequence[int], *, limit: int = 2) -> List[Tuple[int, str]]:
    out: List[Tuple[int, str]] = []
    for raw in (reply or "")[:4000].splitlines():
        s = raw.strip().strip("`")
        if not s.upper().startswith("FIX"):
            continue
        head, sep, text = s.partition(":")
        if not sep:
            continue
        digits = "".join(ch for ch in head if ch.isdigit())
        if not digits:
            continue
        n = int(digits)
        text = text.rstrip()
        if n in allowed and text.strip() and not _UNSAFE_RE.search(text) and "\n" not in text:
            out.append((n, text if text.startswith((" ", "\t")) else "    " + text))
        if len(out) >= limit:
            break
    return out


def _file_index(sources: Sequence[Tuple[str, str]], top: str) -> int:
    for i, (_n, body) in enumerate(sources):
        if re.search(rf"\bmodule\s+{re.escape(top)}\b", body or ""):
            return i
    return 0


async def repair_design(
    rtl_sources: Sequence[Tuple[str, str]],
    tb_sv: str,
    *,
    tb_name: str = "dut_tb.sv",
    top_module: Optional[str] = None,
    seeds: Sequence[int] = (1, 7, 13),
    max_candidates: int = 48,
    llm_complete: Optional[Callable[[str], Awaitable[str]]] = None,
    llm_attempts: int = 2,
    workers: Optional[int] = None,
    timeout_s: float = 90.0,
) -> Dict[str, Any]:
    """Localize a failing bench's bug and return simulator-verified candidate patches."""
    base: Dict[str, Any] = {"engine": ENGINE, "proof_kind": PROOF_KIND, "is_proof": False, "note": HONESTY_NOTE}
    clean = [(n or f"rtl_{i}.sv", b) for i, (n, b) in enumerate(rtl_sources or []) if (b or "").strip()]
    if not clean or not (tb_sv or "").strip():
        return {**base, "status": "error", "reason": "RTL and a testbench are both required"}
    if not verilator_bin():
        return {**base, "status": "skipped", "reason": "verilator_not_on_path"}
    mods = extract_modules("\n\n".join(b for _, b in clean))
    if not mods:
        return {**base, "status": "error", "reason": "no module with ports found"}
    top = top_module or mods[0].get("name") or "dut"
    mod = next((m for m in mods if m.get("name") == top), mods[0])
    outputs = [p["name"] for p in mod.get("ports") or [] if p.get("name") and (p.get("direction") or "").lower() in ("output", "out", "inout")]

    first = await asyncio.to_thread(_run, clean, tb_sv, tb_name, timeout_s)
    if first.get("toolchain_error"):
        return {**base, "status": "skipped", "reason": "toolchain_unavailable", "log_tail": first["log"][-800:]}
    if not first["compiled"]:
        return {**base, "status": "error", "reason": "design and bench do not compile together", "log_tail": first["log"][-800:]}
    if first["ok"]:
        return {**base, "status": "not_failing", "reason": "the bench already passes on this RTL", "log_tail": first["log"][-400:]}

    fidx = _file_index(clean, top)
    fail_sigs = failing_outputs(first["log"], outputs)
    stmts = build_statements(clean[fidx][1], top)
    cone = cone_of_influence(stmts, fail_sigs)
    src_lines = clean[fidx][1].splitlines()
    suspects = [
        {"line": ln, "text": src_lines[ln - 1].strip(), "depth": info["depth"], "signal": info["signal"]}
        for ln, info in sorted(cone.items(), key=lambda kv: (kv[1]["depth"], kv[0]))
    ]
    result: Dict[str, Any] = {
        **base,
        "status": "no_repair",
        "top_module": top,
        "file": clean[fidx][0],
        "failing": {"signals": fail_sigs, "log_tail": first["log"][-600:]},
        "suspects": suspects[:12],
        "slice_size": len(suspects),
        "statements_total": len({s["line"] for s in stmts}),
        "candidates_tried": 0,
        "patches": [],
        "rejected": [],
        "llm_used": False,
    }
    if not suspects:
        result["reason"] = "no statement in the design drives the failing outputs"
        return result

    cands: List[Dict[str, Any]] = []
    for sp in suspects:
        old = src_lines[sp["line"] - 1]
        for order, (op, new) in enumerate(line_candidates(old)):
            cands.append(
                {"line": sp["line"], "op": op, "before": old, "after": new, "depth": sp["depth"], "order": order,
                 "source": "operator"}
            )
    cands.sort(key=_rank_key)
    cands = cands[: max(1, int(max_candidates))]
    n_workers = mutation_worker_count(len(cands), workers)

    def _one(c: Dict[str, Any]) -> Dict[str, Any]:
        return _try_patch(c, clean, fidx, tb_sv, tb_name, seeds, timeout_s)

    tried = 0
    plausible: List[Dict[str, Any]] = []
    partial: List[Dict[str, Any]] = []
    batch_n = max(1, n_workers)
    for i in range(0, len(cands), batch_n):
        batch = cands[i : i + batch_n]
        if n_workers <= 1:
            rows = [_one(c) for c in batch]
        else:
            rows = await asyncio.to_thread(_map_batch, _one, batch, n_workers)
        tried += len(rows)
        for r in rows:
            if r["plausible"]:
                plausible.append(r)
            elif r["bench_pass"] and r.get("regression") is not None:
                partial.append(r)
                result["rejected"].append(
                    {"line": r["line"], "op": r["op"],
                     "reason": f"passed the failing seed but failed seed {r['regression'].get('failed_seed')}"}
                )
        if plausible:
            break
    result["candidates_tried"] = tried

    if not plausible and llm_complete is not None and suspects:
        slice_lines = [(sp["line"], src_lines[sp["line"] - 1]) for sp in sorted(suspects, key=lambda s: s["line"])][:40]
        allowed = [n for n, _ in slice_lines]
        feedback = ""
        for attempt in range(max(1, int(llm_attempts))):
            result["llm_used"] = True
            prompt = build_repair_prompt(
                dut=top, slice_lines=slice_lines, log=first["log"], outputs=outputs, rtl_failing=fail_sigs, feedback=feedback
            )
            try:
                reply = await llm_complete(prompt)
            except Exception as exc:
                result["rejected"].append({"line": None, "op": "llm", "reason": public_error(exc, "repair draft")})
                break
            fixes = parse_fixes(reply, allowed)
            if not fixes:
                feedback = "no valid `FIX <line>: <code>` lines inside the listed statements"
                result["rejected"].append({"line": None, "op": "llm", "reason": feedback})
                continue
            edited = clean[fidx][1]
            fixes = [(n, _reindent(src_lines[n - 1], text)) for n, text in fixes]
            for n, text in fixes:
                edited = _replace_line(edited, n, text)
            patched = list(clean)
            patched[fidx] = (clean[fidx][0], edited)
            run1 = await asyncio.to_thread(_run, patched, tb_sv, tb_name, timeout_s)
            tried += 1
            if not run1["compiled"]:
                feedback = "the edit does not compile"
            elif not run1["ok"]:
                feedback = "the bench still fails: " + (run1["log"][-200:] or "no log")
            else:
                reg = await asyncio.to_thread(_regression, patched, tb_sv, tb_name, seeds, timeout_s)
                if reg["all_pass"]:
                    plausible.append(
                        {"line": fixes[0][0], "op": "llm", "before": src_lines[fixes[0][0] - 1], "after": fixes[0][1],
                         "depth": cone[fixes[0][0]]["depth"], "order": 0, "source": "llm", "compiled": True,
                         "bench_pass": True, "regression": reg, "plausible": True, "patched_text": edited,
                         "extra_lines": [n for n, _ in fixes[1:]]}
                    )
                    break
                feedback = "passed the failing seed but failed the seed regression"
            result["rejected"].append({"line": fixes[0][0], "op": "llm", "reason": feedback})
        result["candidates_tried"] = tried

    if not plausible:
        if partial:
            partial.sort(key=_rank_key)
            result["status"] = "partial_repair"
            result["partial"] = [_partial_view(p) for p in partial[:5]]
            seeds_bad = sorted({p["regression"].get("failed_seed") for p in partial})
            result["reason"] = (
                f"{len(partial)} patch(es) fix the failing seed but all fail seed(s) {seeds_bad}: either the fix is "
                "incomplete or the bench is unreliable on that seed (check it on the original RTL). Nothing is applied."
            )
        else:
            result["reason"] = "no single-line patch made the bench and the seed regression pass"
        return result

    plausible.sort(key=_rank_key)
    chosen = plausible[0]
    distinct = {p["patched_text"] for p in plausible}
    views = []
    for p in plausible[:5]:
        views.append(
            {
                "line": p["line"], "op": p["op"], "source": p["source"], "before": p["before"].strip(),
                "after": p["after"].strip(), "depth": p["depth"],
                "seeds_passed": [r["seed"] for r in (p["regression"] or {}).get("seeds", []) if r["pass"]],
                "diff": _diff(clean[fidx][1], p["patched_text"]),
            }
        )
    result.update(
        {
            "status": "repaired",
            "patches": views,
            "chosen": views[0],
            "ambiguous": len(distinct) > 1,
            "patched_file": clean[fidx][0],
            "patched_rtl": chosen["patched_text"],
            "regression": chosen["regression"],
            "reason": (
                f"line {chosen['line']}: `{chosen['before'].strip()}` -> `{chosen['after'].strip()}`"
                + (f"; {len(distinct)} distinct patches pass, review which matches the spec" if len(distinct) > 1 else "")
            ),
        }
    )
    return result


def repair_view(res: Dict[str, Any]) -> Dict[str, Any]:
    """JSON-safe view without the full patched RTL (kept out of stored run records)."""
    return {k: v for k, v in res.items() if k != "patched_rtl"}
