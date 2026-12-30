"""Bounded repair loop for generated RTL.

Each round sends the failing evidence back to the model. The best attempt so
far is kept; a later attempt never replaces a better one.
"""
from __future__ import annotations

import asyncio
import os
import re
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, Optional, Tuple

from dv.contract.schema import Contract
from failfix_log import retrieve_failfix_hint
from knowledge_graph import get_default_graph
from rtlgen.gates import check_rtl
from rtlgen.shell import restore_header, rtl_header
from tb_lint import extract_sv

_RANK = {"failing": 0, "unchecked": 1, "exploratory": 2, "draft": 3}
_MAX_RTL_IN_PROMPT = 6000

CheckFn = Callable[[str, Optional[Contract]], Dict[str, Any]]
DEFAULT_REPAIR_ROUNDS = 2
MAX_REPAIR_ROUNDS = 4


def spec2rtl_repair_rounds() -> int:
    """CHIPSUTRA_SPEC2RTL_REPAIRS: model repair rounds after the first attempt (0 disables, max 4)."""
    raw = (os.environ.get("CHIPSUTRA_SPEC2RTL_REPAIRS") or "").strip()
    try:
        n = int(raw) if raw else DEFAULT_REPAIR_ROUNDS
    except ValueError:
        n = DEFAULT_REPAIR_ROUNDS
    return max(0, min(MAX_REPAIR_ROUNDS, n))


def _score(result: Dict[str, Any]) -> Tuple[int, int, int]:
    blocking = sum(1 for g in result.get("gates") or [] if g["blocking"] and g["status"] == "fail")
    return _RANK.get(result.get("label") or "", 0), -blocking, -len(result.get("issues") or [])


def _targeted_repair_hints(issues: list) -> list:
    """Concise, surgical repair guidance for recurring Verilator failures.

    Only emitted during a repair round (0 extra prefill tokens on the first attempt).
    """
    blob = "\n".join(str(i) for i in (issues or []))
    hints = []
    if "BLKANDNBLK" in blob or "MULTIDRIVEN" in blob:
        hints.append(
            "Drive each register in ONE always_ff block only using <= (never mix =, assign, or always_comb with always_ff on the same signal)."
        )
    if "WIDTHTRUNC" in blob:
        hints.append(
            "Match RHS bit widths explicitly (use (W+1)-bit temp for overflow/saturation and emit 1'b0/1'b1 for 1-bit flags)."
        )
    if "LATCH" in blob:
        hints.append(
            "Assign a default value to every signal at the top of always_comb so all branches are covered."
        )
    codes = sorted(set(_VERILATOR_CODE_RE.findall(blob)))
    kg = get_default_graph()
    for code in codes:
        kg_fix = kg.lookup_verilator_fix(code)
        if kg_fix and kg_fix not in hints:
            hints.append(kg_fix)
    mem_hint = retrieve_failfix_hint(codes) if codes else None
    if mem_hint:
        hints.append(f"Verified prior fix: {mem_hint}")
    return hints


def repair_prompt(rtl: str, result: Dict[str, Any], spec: Optional[Contract] = None) -> str:
    lines = ["The SystemVerilog module below fails ChipSutra's checks. Fix every problem listed."]
    if spec is not None and spec.ports:
        lines += ["", "The module header is fixed by the specification; keep it exactly:", rtl_header(spec, name=result.get("top") or "")]
    issues = result.get("issues") or []
    lines += ["", "Problems:"]
    lines += [f"- {i}" for i in issues]
    hints = _targeted_repair_hints(issues)
    if hints:
        lines += ["", "Fix strategy:"]
        lines += [f"- {h}" for h in hints]
    body = (rtl or "")[:_MAX_RTL_IN_PROMPT]
    lines += [
        "",
        "Current RTL:",
        "```systemverilog",
        body,
        "```",
        "",
        "Return the complete corrected module only (header, body, endmodule), synthesizable, "
        "with no initial blocks, no # delays and no latches.",
    ]
    return "\n".join(lines)


_VERILATOR_CODE_RE = re.compile(r"%(?:Error|Warning)-[A-Z0-9_]+")
_IMPLICIT_SIG_RE = re.compile(
    r"(?:Warning-IMPLICIT.*?(?:creating implicitly|implicit wire)|Can't find definition of variable):\s*['`]?([A-Za-z_][A-Za-z0-9_]*)['`]?",
    re.IGNORECASE,
)
_BIN_LIT_RE = re.compile(r"\b(\d+'[sS]?)[bB]([0-9_]+)\b")
_ILLEGAL_LOGIC_REG_RE = re.compile(r"\blogic\s+(?:signed\s+)?(?:\[[^\]]+\]\s+)?reg(?=\s*[;,=\[])")
_REG_TOKEN_RE = re.compile(r"\breg\b")
_REG_DECL_TYPE_AFTER_RE = re.compile(r"^\s*(?:\[[^\]]+\]\s+)?[A-Za-z_]")
_REG_IO_BEFORE_RE = re.compile(r"\b(?:input|output|inout)\s+$")


_TB_CLK_GEN_LINE_RE = re.compile(
    r"^always #\s?\d+(?:\.\d+)?\s?(?:ns|ps|us|ms|s)? (\w+) = ~\1;$"
)


def auto_strip_tb_clock_gen(rtl: str) -> Tuple[str, list]:
    """Strip non-synthesizable testbench clock generators like `always #5 clk = ~clk;`."""
    removed: list = []
    kept: list = []
    for line in rtl.splitlines(keepends=True):
        norm = " ".join(line.split())
        if _TB_CLK_GEN_LINE_RE.match(norm):
            removed.append(norm)
            continue
        kept.append(line)
    return "".join(kept), removed


def auto_fix_illegal_binary_literals(rtl: str) -> Tuple[str, list]:
    """Rewrite illegal binary literals like ``3'b2`` -> ``3'd2``.

    Small RTL models occasionally emit decimal digits (2-9) after a ``'b``
    prefix, which Verilator rejects as ``Illegal character in binary constant``.
    Returns ``(new_rtl, replacements)``.
    """
    if not rtl or "'b" not in rtl.lower():
        return rtl, []
    fixes: list = []

    def _repl(m: re.Match[str]) -> str:
        prefix, digits = m.group(1), m.group(2)
        if not any(ch in "23456789" for ch in digits):
            return m.group(0)
        fixed = f"{prefix}d{digits}"
        entry = f"{m.group(0)}->{fixed}"
        if entry not in fixes:
            fixes.append(entry)
        return fixed

    return _BIN_LIT_RE.sub(_repl, rtl), fixes


def auto_rename_reserved_reg_signal(rtl: str, issues: Optional[list] = None) -> Tuple[str, Optional[str]]:
    """Rename an illegally declared internal signal named ``reg`` (SV keyword).

    Only triggers when ``rtl`` declares ``logic ... reg`` (or Verilator flags
    ``unexpected reg`` alongside such a declaration). Leaves valid Verilog
    ``reg`` data-type declarations (``reg [7:0] q;``, ``output reg y``) intact.
    Returns ``(new_rtl, new_name_or_none)``.
    """
    if not rtl or "reg" not in rtl:
        return rtl, None
    has_decl = any(_ILLEGAL_LOGIC_REG_RE.search(ln) for ln in rtl.splitlines())
    if not has_decl:
        return rtl, None
    if issues is not None and issues and not any("unexpected reg" in str(i).lower() for i in issues):
        # Even if Verilator surfaced a cascading error first, the `logic ... reg` declaration is never legal SV.
        pass

    target = "reg_val"
    for cand in ("reg_val", "reg_q", "reg_data", "cs_reg_val"):
        if not re.search(rf"\b{cand}\b", rtl):
            target = cand
            break

    changed = False
    out_lines: list = []
    for ln in rtl.splitlines():
        code_part, sep, comment_part = ln.partition("//")
        if "reg" not in code_part:
            out_lines.append(ln)
            continue
        pieces: list = []
        pos = 0
        for m in _REG_TOKEN_RE.finditer(code_part):
            before = code_part[: m.start()]
            after = code_part[m.end() :]
            # Preserve Verilog `reg` data type keywords: `output reg y`, `reg [7:0] foo`.
            if _REG_IO_BEFORE_RE.search(before) or _REG_DECL_TYPE_AFTER_RE.match(after):
                pieces.append(code_part[pos : m.end()])
            else:
                pieces.append(code_part[pos : m.start()] + target)
                changed = True
            pos = m.end()
        pieces.append(code_part[pos:])
        out_lines.append("".join(pieces) + sep + comment_part)
    if not changed:
        return rtl, None
    trailing = "\n" if rtl.endswith("\n") else ""
    return "\n".join(out_lines) + trailing, target


def auto_declare_implicit_signals(rtl: str, issues: list) -> Tuple[str, list]:
    """Deterministically declare signals reported by Verilator %Warning-IMPLICIT.

    Inserts `logic <sig>;` right after the first module header semicolon `;`
    for any signal not already declared in `rtl`. Returns `(new_rtl, added_names)`.
    """
    if not rtl or not issues:
        return rtl, []
    found: list = []
    for raw in issues:
        for m in _IMPLICIT_SIG_RE.finditer(str(raw)):
            name = m.group(1)
            # Skip ALL_CAPS identifiers (FSM enum states / parameters like IDLE, LOAD, SHIFT, DONE).
            if name.isupper() and len(name) >= 2:
                continue
            if name not in found:
                found.append(name)
    if not found:
        return rtl, []

    decl_lines = [ln for ln in rtl.splitlines() if re.search(r"\b(?:logic|wire|reg)\b", ln)]
    missing = [
        name
        for name in found
        if not any(re.search(rf"\b{re.escape(name)}\b\s*[;,=\[]", ln) for ln in decl_lines)
    ]
    if not missing:
        return rtl, []

    mod_match = re.search(r"\bmodule\s+[A-Za-z_][A-Za-z0-9_]*", rtl)
    if not mod_match:
        return rtl, []
    semi_at = rtl.find(";", mod_match.end())
    if semi_at == -1:
        return rtl, []
    insert_at = semi_at + 1
    decls = "\n" + "\n".join(f"  logic {name};" for name in missing)
    return rtl[:insert_at] + decls + rtl[insert_at:], missing


def _blocking_sig(result: Dict[str, Any]) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    """Normalized signature of failing blocking gates + Verilator codes for early-exit."""
    gates = tuple(
        sorted(g["id"] for g in (result.get("gates") or []) if g.get("blocking") and g.get("status") == "fail")
    )
    codes = tuple(sorted(set(_VERILATOR_CODE_RE.findall("\n".join(str(i) for i in (result.get("issues") or []))))))
    return gates, codes


async def refine_rtl(
    rtl: str,
    *,
    spec: Optional[Contract],
    complete: Optional[Callable[[str], Awaitable[str]]],
    max_rounds: int = 2,
    check: Optional[CheckFn] = None,
    cancelled: Optional[Callable[[], Awaitable[bool]]] = None,
) -> AsyncIterator[Dict[str, Any]]:
    """Yield `{"type": "round", ...}` per attempt, then one `{"type": "result", ...}`.

    Repair only runs while a blocking gate fails: a result that is `unchecked`
    because a tool is missing cannot be improved by asking the model again.
    """
    run_check = check or check_rtl
    best, restored = restore_header(extract_sv(rtl) or rtl, spec)
    best_res = await asyncio.to_thread(run_check, best, spec)
    best_restored = restored
    # Deterministic 0-token fixes: TB clock gen, binary literal typos, reserved `reg` signal name, implicit signals.
    patched_rtl = best
    patched_any = False
    patched_rtl, stripped_clk = auto_strip_tb_clock_gen(patched_rtl)
    if stripped_clk:
        patched_any = True
    patched_rtl, fixed_lits = auto_fix_illegal_binary_literals(patched_rtl)
    if fixed_lits:
        patched_any = True
    patched_rtl, renamed_reg = auto_rename_reserved_reg_signal(patched_rtl, best_res.get("issues") or [])
    if renamed_reg:
        patched_any = True
    patched_rtl, added_sigs = auto_declare_implicit_signals(patched_rtl, best_res.get("issues") or [])
    if added_sigs:
        patched_any = True
    if patched_any:
        patched_res = await asyncio.to_thread(run_check, patched_rtl, spec)
        if _score(patched_res) >= _score(best_res):
            best, best_res = patched_rtl, patched_res
    yield {"type": "round", "round": 0, "label": best_res["label"], "header_restored": restored, "result": best_res}

    rounds = 0
    for n in range(1, max(0, int(max_rounds)) + 1):
        if best_res["ok"] or complete is None:
            break
        if cancelled is not None and await cancelled():
            break
        prev_sig = _blocking_sig(best_res)
        rounds = n
        try:
            reply = await complete(repair_prompt(best, best_res, spec))
        except Exception as exc:
            yield {"type": "error", "round": n, "error": type(exc).__name__}
            break
        cand, restored = restore_header(extract_sv(reply or "") or (reply or ""), spec)
        if not cand.strip():
            yield {"type": "round", "round": n, "label": "failing", "kept_previous": True, "result": None}
            continue
        cand, _ = auto_strip_tb_clock_gen(cand)
        res = await asyncio.to_thread(run_check, cand, spec)
        better = _score(res) > _score(best_res)
        stagnant = (not better) and prev_sig != ((), ()) and _blocking_sig(res) == prev_sig
        ev = {
            "type": "round",
            "round": n,
            "label": res["label"],
            "header_restored": restored,
            "kept_previous": not better,
            "result": res,
        }
        if stagnant:
            ev["early_exit"] = True
        yield ev
        if better:
            best, best_res, best_restored = cand, res, restored
        elif stagnant:
            break

    yield {"type": "result", "rtl": best, "result": best_res, "rounds": rounds, "header_restored": best_restored}
