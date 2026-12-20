"""Built-in ChipSutra SystemVerilog / Testbench / SVA lint rules.

Each rule has a stable ID (`CS-*`) so waivers and customer lint policies can
reference individual rules deterministically.

Every check runs in O(n log n) on untrusted input: scans are bounded to one
statement or block, never "from this match to the end of the file".
"""
from __future__ import annotations

import re
from bisect import bisect_right
from collections import Counter
from typing import Dict, Iterator, List, Tuple

from core.sv import strip_sv_comments as _strip_comments
from rules.schema import LintRule

_Hits = List[Dict[str, object]]
_STRING = re.compile(r'"(?:[^"\\\n]|\\.)*"')
_DIRECTIVE = re.compile(r"\b(assert|assume|cover)\s+property\b", re.I)
_DIRECTIVE_END = re.compile(r";|\b(?:assert|assume|cover)\s+property\b", re.I)
_UNBOUNDED = re.compile(r"##\s*\[\s*\d+\s*:\s*\$\s*\]|\[\s*(?:\*|=|->)\s*\d+\s*:\s*\$\s*\]|\bs_eventually\b", re.I)
_IMPLICATION = re.compile(r"\|->|\|=>")
_ELSE = re.compile(r"\belse\b")
_ONE = re.compile(r"\b1'b1\b")
_COVERGROUP = re.compile(r"\bcovergroup\s+(\w+)")
_COVERGROUP_END = re.compile(r"\b(?:endgroup|covergroup)\b")
_UVM_COMPONENT = re.compile(
    r"\bclass\s+(\w+)\s+extends\s+uvm_(?:component|driver|monitor|agent|env|test|scoreboard|sequencer|subscriber)\b"
)
_CLASS_END = re.compile(r"\b(?:endclass|class)\b")
_ALWAYS_FF = re.compile(r"\balways_ff\b")
_PROC_END = re.compile(r"\b(?:always\w*|assign|initial|final|endmodule|module)\b")
_BLOCKING = re.compile(r"\b\w+\s*=\s*[^=]")


def _code_only(sv: str) -> str:
    """Comments and string contents blanked; line numbers preserved."""
    return _STRING.sub('""', _strip_comments(sv or ""))


class _Lines:
    def __init__(self, text: str):
        self._nl = [i for i, c in enumerate(text) if c == "\n"]

    def __call__(self, pos: int) -> int:
        return bisect_right(self._nl, pos - 1) + 1


def _spans(text: str, start: re.Pattern, end: re.Pattern) -> Iterator[Tuple[re.Match, int]]:
    """Each `start` match with the offset of the first `end` match after it (or len)."""
    ends = [m.start() for m in end.finditer(text)]
    for m in start.finditer(text):
        i = bisect_right(ends, m.end() - 1)
        while i < len(ends) and ends[i] < m.end():
            i += 1
        yield m, ends[i] if i < len(ends) else len(text)


def _regex_checker(pattern: str, message: str, *, flags: int = 0, invert: bool = False, code_only: bool = False):
    rx = re.compile(pattern, flags)

    def _run(sv: str) -> _Hits:
        text = _code_only(sv) if code_only else (sv or "")
        if invert:
            return [] if rx.search(text) else [{"message": message, "line": 1}]
        line = _Lines(text)
        return [{"message": message, "line": line(m.start())} for m in rx.finditer(text)]

    return _run


def _directives(clean: str, kind: str) -> Iterator[Tuple[int, str]]:
    """(start, statement) for each `<kind> property`, ending at its `;` or the next directive."""
    for m, end in _spans(clean, _DIRECTIVE, _DIRECTIVE_END):
        if m.group(1).lower() == kind:
            yield m.start(), clean[m.start(): end]


def _directive_rule(kind: str, keep, message: str):
    def _run(sv: str) -> _Hits:
        clean = _strip_comments(sv)
        line = _Lines(clean)
        return [{"message": message, "line": line(pos)} for pos, stmt in _directives(clean, kind) if keep(stmt)]

    return _run


_check_tautological_sva = _directive_rule(
    "assert",
    lambda stmt: (m := _ONE.search(stmt)) is not None and ")" in stmt[m.end():],
    "Tautological `1'b1` assertion proves nothing.",
)
_check_unbounded_assert = _directive_rule(
    "assert",
    lambda stmt: bool(_UNBOUNDED.search(stmt)),
    "Unbounded `[n:$]` / `s_eventually` in an `assert` is a liveness check: it can never fail in a finite "
    "simulation. Bound it (`##[1:N]`) or prove it with formal.",
)
_check_vacuous_cover = _directive_rule(
    "cover",
    lambda stmt: bool(_IMPLICATION.search(stmt)),
    "`cover property` with `|->`/`|=>` is hit vacuously whenever the antecedent is false; cover the sequence "
    "(`a ##1 b`) instead.",
)
_check_assert_fail_action = _directive_rule(
    "assert",
    lambda stmt: not _ELSE.search(stmt),
    "`assert property` has no `else $error(...)` fail action; the failure message will not say what broke.",
)


def _check_self_compare_scoreboard(sv: str) -> _Hits:
    clean = _strip_comments(sv)
    line = _Lines(clean)
    rx = re.compile(r"\b([A-Za-z_]\w*)\s*(?:===|==|!==|!=)\s*\1\b")
    return [
        {"message": f"Self-comparison `{m.group(1)} == {m.group(1)}` is a tautology.", "line": line(m.start())}
        for m in rx.finditer(clean)
    ]


def _check_vacuous_check_return(sv: str) -> _Hits:
    clean = _strip_comments(sv)
    line = _Lines(clean)
    rx = re.compile(
        r"\bfunction\s+bit\s+check\s*\([^)]{0,400}\)\s*;\s*return\s+1(?:'b1)?\s*;\s*endfunction", re.I
    )
    return [
        {"message": "Scoreboard `check()` unconditionally returns 1 without checking outputs.", "line": line(m.start())}
        for m in rx.finditer(clean)
    ]


def _check_unlabeled_directive(sv: str) -> _Hits:
    clean = _strip_comments(sv)
    line = _Lines(clean)
    out: _Hits = []
    for m in _DIRECTIVE.finditer(clean):
        i = m.start() - 1
        while i >= 0 and clean[i].isspace():
            i -= 1
        if i < 0 or clean[i] != ":":
            out.append({
                "message": f"Unlabeled `{m.group(1).lower()} property`; name it "
                "(`a_<what>: assert property ...`) so failures and waivers can refer to it.",
                "line": line(m.start()),
            })
    return out


def _covergroups(clean: str) -> Iterator[Tuple[int, str, str, int, str]]:
    """(start, name, header, body_start, body) per covergroup; body ends at `endgroup` or the next covergroup."""
    for m, end in _spans(clean, _COVERGROUP, _COVERGROUP_END):
        semi = clean.find(";", m.end(), end)
        if semi >= 0:
            yield m.start(), m.group(1), clean[m.end(): semi], semi + 1, clean[semi + 1: end]


def _check_unsampled_covergroup(sv: str) -> _Hits:
    clean = _strip_comments(sv)
    if re.search(r"\.\s*sample\s*\(|\bwith\s+function\s+sample\b", clean):
        return []
    line = _Lines(clean)
    return [
        {"message": f"Covergroup `{name}` has no sampling event and nothing calls `.sample()`; it never "
         "collects coverage.",
         "line": line(pos)}
        for pos, name, header, _at, _body in _covergroups(clean) if "@" not in header
    ]


def _check_unconstructed_covergroup(sv: str) -> _Hits:
    clean = _strip_comments(sv)
    uses = Counter(re.findall(r"[A-Za-z_]\w*", clean))
    line = _Lines(clean)
    return [
        {"message": f"Covergroup `{name}` is declared but never constructed (`{name} = new;`), so it reports "
         "no coverage.",
         "line": line(pos)}
        for pos, name, _header, _at, _body in _covergroups(clean) if uses[name] == 1
    ]


def _check_auto_bins(sv: str) -> _Hits:
    clean = _strip_comments(sv)
    line = _Lines(clean)
    out: _Hits = []
    for _pos, _name, _header, base, body in _covergroups(clean):
        for m in re.finditer(r"\bcoverpoint\b", body):
            item_end = re.compile(r"[;{]").search(body, m.end())
            if item_end and item_end.group() == ";":
                out.append({
                    "message": "Coverpoint relies on automatic bins (capped by `auto_bin_max`); declare "
                    "explicit bins for wide or sparse values.",
                    "line": line(base + m.start()),
                })
    return out


def _check_component_super_new(sv: str) -> _Hits:
    clean = _strip_comments(sv)
    line = _Lines(clean)
    out: _Hits = []
    for m, end in _spans(clean, _UVM_COMPONENT, _CLASS_END):
        body = clean[m.end(): end]
        if re.search(r"\bfunction\s+new\b", body) and "super.new" not in body:
            out.append({
                "message": f"`{m.group(1)}::new` does not call `super.new(name, parent)`; UVM component "
                "constructors take arguments, so this does not compile.",
                "line": line(m.start()),
            })
    return out


def _check_blocking_in_always_ff(sv: str) -> _Hits:
    clean = _strip_comments(sv)
    for m, end in _spans(clean, _ALWAYS_FF, _PROC_END):
        if _BLOCKING.search(clean, m.end(), end):
            return [{"message": "Blocking assignment `=` detected inside `always_ff` block.", "line": 1}]
    return []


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
        check=_check_blocking_in_always_ff,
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
    LintRule(
        id="CS-SVA-003",
        pack="chipsutra.sva",
        severity="warning",
        target="sva",
        summary="Label every concurrent `assert`/`assume`/`cover property`",
        check=_check_unlabeled_directive,
        tags=["sva", "style"],
    ),
    LintRule(
        id="CS-SVA-004",
        pack="chipsutra.sva",
        severity="warning",
        target="sva",
        summary="No unbounded `[n:$]` / `s_eventually` inside a simulated `assert property`",
        check=_check_unbounded_assert,
        tags=["sva", "honesty"],
    ),
    LintRule(
        id="CS-SVA-005",
        pack="chipsutra.sva",
        severity="warning",
        target="sva",
        summary="No implication (`|->`, `|=>`) inside `cover property` (vacuous hits)",
        check=_check_vacuous_cover,
        tags=["sva", "coverage", "honesty"],
    ),
    LintRule(
        id="CS-SVA-006",
        pack="chipsutra.sva",
        severity="info",
        target="sva",
        summary="Give `assert property` an `else $error(...)` fail action",
        check=_check_assert_fail_action,
        tags=["sva", "debug"],
    ),
    LintRule(
        id="CS-FCOV-001",
        pack="chipsutra.fcov",
        severity="warning",
        target="fcov",
        summary="Covergroup needs a sampling event or an explicit `.sample()` call",
        check=_check_unsampled_covergroup,
        tags=["coverage", "honesty"],
    ),
    LintRule(
        id="CS-FCOV-002",
        pack="chipsutra.fcov",
        severity="warning",
        target="fcov",
        summary="Covergroup must be constructed (`cg = new;`) to report coverage",
        check=_check_unconstructed_covergroup,
        tags=["coverage", "honesty"],
    ),
    LintRule(
        id="CS-FCOV-003",
        pack="chipsutra.fcov",
        severity="info",
        target="fcov",
        summary="Prefer explicit bins over automatic bins on coverpoints",
        check=_check_auto_bins,
        tags=["coverage", "style"],
    ),
    LintRule(
        id="CS-TB-005",
        pack="chipsutra.tb",
        severity="error",
        target="tb",
        summary="UVM component constructors must call `super.new(name, parent)`",
        check=_check_component_super_new,
        tags=["tb", "uvm"],
    ),
    LintRule(
        id="CS-TB-006",
        pack="chipsutra.tb",
        severity="warning",
        target="tb",
        summary="Avoid `#0` zero-delay race workarounds",
        check=_regex_checker(
            r"#\s*0(?![\w.'])",
            "`#0` hides a race instead of fixing it; use an event, a clocking block or a non-blocking update.",
            code_only=True,
        ),
        tags=["tb", "sim"],
    ),
    LintRule(
        id="CS-TB-007",
        pack="chipsutra.tb",
        severity="info",
        target="tb",
        summary="Prefer `$urandom`/`randomize()` over `$random` for seed stability",
        check=_regex_checker(
            r"\$random\b",
            "`$random` is not thread-stable under one seed; use `$urandom`, `$urandom_range` or `randomize()`.",
            code_only=True,
        ),
        tags=["tb", "random"],
    ),
    LintRule(
        id="CS-RTL-004",
        pack="chipsutra.rtl",
        severity="warning",
        target="rtl",
        summary="No `full_case` / `parallel_case` synthesis pragmas (sim/synth mismatch)",
        check=_regex_checker(
            r"\b(?:full_case|parallel_case)\b",
            "`full_case`/`parallel_case` changes synthesis but not simulation; use `unique`/`priority case` "
            "or a `default` branch.",
        ),
        tags=["rtl", "synthesis"],
    ),
    LintRule(
        id="CS-RTL-005",
        pack="chipsutra.rtl",
        severity="info",
        target="rtl",
        summary="`$display`/`$write`/`$monitor` in RTL are ignored by synthesis",
        check=_regex_checker(
            r"\$(?:display|write|monitor|strobe)\b",
            "Display task in RTL is simulation-only; keep reporting in the testbench.",
            code_only=True,
        ),
        tags=["rtl", "synthesis"],
    ),
    LintRule(
        id="CS-RTL-006",
        pack="chipsutra.rtl",
        severity="warning",
        target="rtl",
        summary="No `real`/`shortreal`/`realtime` variables in synthesizable RTL",
        check=_regex_checker(
            r"\b(?:real|shortreal|realtime)\s+[A-Za-z_]",
            "Floating-point types are simulation-only; use fixed-point or integer math in RTL.",
            code_only=True,
        ),
        tags=["rtl", "synthesis", "fpga"],
    ),
    LintRule(
        id="CS-RTL-007",
        pack="chipsutra.rtl",
        severity="info",
        target="rtl",
        summary="`initial` blocks in RTL are FPGA power-up values at best; ASIC synthesis drops them",
        check=_regex_checker(
            r"\binitial\b",
            "`initial` in RTL: use a reset for ASIC; FPGA treats it as a power-up value only.",
            code_only=True,
        ),
        tags=["rtl", "synthesis", "fpga"],
    ),
]
