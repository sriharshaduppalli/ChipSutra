"""Shared SV lint patterns that stay linear-time on hostile input.

Linters run on user-supplied text, so nothing here may backtrack super-linearly:
identifier wildcards are bounded and multi-line searches use plain scans.
"""
from __future__ import annotations

import re
from typing import Callable, Iterator, List, Optional, Tuple

IDENT_MAX = 64


def ident_with(part: str) -> str:
    """Regex for one identifier containing `part`.

    `\\w*part\\w*` backtracks quadratically on names like `partpartpart…`;
    the bounded form cannot.
    """
    return rf"\w{{0,{IDENT_MAX}}}?{part}\w{{0,{IDENT_MAX}}}"


SCOREBOARD_CLASS = re.compile(
    rf"\bclass\s+{ident_with('scoreboard')}\b[\s\S]*?\bendclass\b", re.I
)

# Expected value derived from a DUT output (`expected = count + 1`). The lookahead
# keeps self-increment goldens (`expected_count = expected_count + 1`) legal.
CIRCULAR_GOLDEN = re.compile(
    r"\b(?:exp|expected|exp_count|golden)\w*\s*<?=\s*"
    rf"(?!(?:exp|expected|golden)){ident_with('(?:count|q|data_out|rd_data)')}\s*\+",
    re.I,
)

def iter_blocks(
    text: str, opener: re.Pattern, closer: re.Pattern
) -> Iterator[Tuple[re.Match, re.Match]]:
    """(open, close) for each `re.finditer(opener + r"[\\s\\S]*?" + closer)` match.

    The combined regex rescans to EOF from every opener once no closer follows;
    here the first such opener ends the scan, since no later one can match.
    """
    i = 0
    while True:
        o = opener.search(text, i)
        if not o:
            return
        c = closer.search(text, o.end())
        if not c:
            return
        yield o, c
        i = c.end()


def sub_blocks(
    text: str,
    opener: re.Pattern,
    closer: re.Pattern,
    repl: Callable[[re.Match, str, re.Match], str],
) -> str:
    """`re.sub` form of `iter_blocks`; `repl(open, body, close)` gives the replacement."""
    out: List[str] = []
    i = 0
    for o, c in iter_blocks(text, opener, closer):
        out.append(text[i : o.start()])
        out.append(repl(o, text[o.end() : c.start()], c))
        i = c.end()
    out.append(text[i:])
    return "".join(out)


_INITIAL_BEGIN = re.compile(r"initial\s+begin", re.I)
_FOR_OPEN = re.compile(r"for\s*\(", re.I)


def initial_prologue(body: str) -> Optional[Tuple[int, int]]:
    """Span captured by `initial\\s+begin([\\s\\S]*?)\\n\\s*for\\s*\\(`.

    Returns (start, newline) — the text after the first `initial begin` up to the
    newline that opens the whitespace run before its first `for (` — or None.
    """
    m0 = _INITIAL_BEGIN.search(body)
    if not m0:
        return None
    lo = m0.end()
    for f in _FOR_OPEN.finditer(body, lo):
        i, nl = f.start(), -1
        while i > lo and body[i - 1].isspace():
            i -= 1
            if body[i] == "\n":
                nl = i
        if nl >= 0:
            return lo, nl
    return None
