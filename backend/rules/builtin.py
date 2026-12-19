"""Built-in ChipSutra SystemVerilog / Testbench / SVA lint rules.

Each rule has a stable ID (`CS-*`) so waivers and customer lint policies can
reference individual rules deterministically.
"""
from __future__ import annotations

import re
from typing import Dict, List

from rules.schema import LintRule


def _regex_checker(pattern: str, message: str, *, flags: int = 0, invert: bool = False):
    rx = re.compile(pattern, flags)

    def _run(sv: str) -> List[Dict[str, object]]:
        text = sv or ""
        if invert:
            if not rx.search(text):
                return [{"message": message, "line": 1}]
            return []
        hits: List[Dict[str, object]] = []
        for m in rx.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            hits.append({"message": message, "line": line})
        return hits

    return _run


def _strip_comments(sv: str) -> str:
    no_block = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), sv or "", flags=re.S)
    return re.sub(r"//[^\n]*", "", no_block)


def _check_tautological_sva(sv: str) -> List[Dict[str, object]]:
    clean = _strip_comments(sv)
    rx = re.compile(r"\bassert\s+property\s*\([^;]*\b1'b1\b[^;]*\)", re.I | re.S)
    out: List[Dict[str, object]] = []
    for m in rx.finditer(clean):
        line = clean.count("\n", 0, m.start()) + 1
        out.append({"message": "Tautological `1'b1` assertion proves nothing.", "line": line})
    return out


def _check_self_compare_scoreboard(sv: str) -> List[Dict[str, object]]:
    clean = _strip_comments(sv)
    rx = re.compile(r"\b([A-Za-z_]\w*)\s*(?:===|==|!==|!=)\s*\1\b")
    out: List[Dict[str, object]] = []
    for m in rx.finditer(clean):
        ident = m.group(1)
        if ident.lower() in ("0", "1"):
            continue
        line = clean.count("\n", 0, m.start()) + 1
        out.append({"message": f"Self-comparison `{ident} == {ident}` is a tautology.", "line": line})
    return out


def _check_vacuous_check_return(sv: str) -> List[Dict[str, object]]:
    clean = _strip_comments(sv)
    rx = re.compile(r"\bfunction\s+bit\s+check\s*\([^)]*\)\s*;\s*return\s+1(?:'b1)?\s*;\s*endfunction", re.I | re.S)
    out: List[Dict[str, object]] = []
    for m in rx.finditer(clean):
        line = clean.count("\n", 0, m.start()) + 1
        out.append({"message": "Scoreboard `check()` unconditionally returns 1 without checking outputs.", "line": line})
    return out


BUILTIN_RULES: List[LintRule] = [
    LintRule(
        id="CS-SVA-001",
        pack="chipsutra.sva",
        severity="error",
        target="any",
        summary="Disallow tautological `assert property (... 1'b1)` assertions",
        check=_check_tautological_sva,
        tags=["sva", "honesty"],
    ),
    LintRule(
        id="CS-SVA-002",
        pack="chipsutra.sva",
        severity="warning",
        target="sva",
        summary="Clocked SVA properties should guard reset with `disable iff`",
        check=lambda sv: (
            [{"message": "Clocked `assert property` missing `disable iff` reset guard.", "line": 1}]
            if "assert property" in _strip_comments(sv)
            and "@(" in _strip_comments(sv)
            and "disable iff" not in _strip_comments(sv)
            else []
        ),
        tags=["sva", "reset"],
    ),
    LintRule(
        id="CS-TB-001",
        pack="chipsutra.tb",
        severity="error",
        target="tb",
        summary="Disallow self-comparing tautologies (`sig === sig`) in scoreboards",
        check=_check_self_compare_scoreboard,
        tags=["tb", "scoreboard", "honesty"],
    ),
    LintRule(
        id="CS-TB-002",
        pack="chipsutra.tb",
        severity="error",
        target="tb",
        summary="Disallow vacuous `function bit check(); return 1; endfunction`",
        check=_check_vacuous_check_return,
        tags=["tb", "scoreboard", "honesty"],
    ),
    LintRule(
        id="CS-TB-003",
        pack="chipsutra.tb",
        severity="warning",
        target="tb",
        summary="Testbench must terminate cleanly via `$finish`",
        check=_regex_checker(r"\$finish\b", "Testbench has no `$finish` termination call.", invert=True),
        tags=["tb", "sim"],
    ),
    LintRule(
        id="CS-TB-004",
        pack="chipsutra.tb",
        severity="error",
        target="tb",
        summary="Disallow `$system` shell execution inside untrusted testbenches",
        check=_regex_checker(r"\$system\s*\(", "Forbidden `$system(...)` shell invocation in testbench."),
        tags=["tb", "security"],
    ),
    LintRule(
        id="CS-RTL-001",
        pack="chipsutra.rtl",
        severity="warning",
        target="rtl",
        summary="Sequential `always_ff` blocks should use non-blocking (`<=`) assignments",
        check=lambda sv: (
            [{"message": "Blocking assignment `=` detected inside `always_ff` block.", "line": 1}]
            if re.search(r"\balways_ff\b.*?\b\w+\s*=\s*[^=]", _strip_comments(sv), re.S)
            else []
        ),
        tags=["rtl", "synthesis"],
    ),
    LintRule(
        id="CS-RTL-002",
        pack="chipsutra.rtl",
        severity="warning",
        target="rtl",
        summary="Avoid legacy `#delay` constructs inside synthesizable RTL",
        check=_regex_checker(r"(?<!`)#\d+", "Synthesizable RTL contains explicit `#delay`."),
        tags=["rtl", "synthesis"],
    ),
    LintRule(
        id="CS-RTL-003",
        pack="chipsutra.rtl",
        severity="info",
        target="rtl",
        summary="Prefer SystemVerilog `always_ff`/`always_comb` over legacy `always @(*)`",
        check=_regex_checker(r"\balways\s*@\s*\(\s*\*\s*\)", "Consider `always_comb` instead of `always @(*)` for stricter latch checks."),
        tags=["rtl", "style"],
    ),
    LintRule(
        id="CS-SEC-001",
        pack="chipsutra.security",
        severity="error",
        target="any",
        summary="Disallow absolute host path traversal in `$readmemh`/`$readmemb`/`$fopen`",
        check=_regex_checker(
            r"\$(?:readmemh|readmemb|fopen)\s*\(\s*\"(?:/|[A-Za-z]:\\|\.\./)",
            "System task references host root or parent-traversal path.",
        ),
        tags=["security", "sandbox"],
    ),
]
