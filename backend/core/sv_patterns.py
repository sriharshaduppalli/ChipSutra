"""Shared SV lint patterns that stay linear-time on hostile input.

Linters run on user-supplied text, so nothing here may backtrack super-linearly:
identifier wildcards are bounded and multi-line searches use plain scans.
"""
from __future__ import annotations

import re
from typing import Callable, Iterator, List, Optional, Tuple, Union

IDENT_MAX = 64


def ident_with(part: str) -> str:
    """Regex for one identifier containing `part`.

    `\\w*part\\w*` backtracks quadratically on names like `partpartpart…`;
    the bounded form cannot.
    """
    return rf"\w{{0,{IDENT_MAX}}}?{part}\w{{0,{IDENT_MAX}}}"


class BlockMatch:
    """One `opener … closer` match; `group(0)`, `start()`, `end()` as in `re.Match`."""

    __slots__ = ("string", "open", "close")

    def __init__(self, string: str, open_m: re.Match, close_m: re.Match):
        self.string, self.open, self.close = string, open_m, close_m

    def start(self) -> int:
        return self.open.start()

    def end(self) -> int:
        return self.close.end()

    def group(self, idx: int = 0) -> str:
        if idx:
            raise IndexError("BlockMatch has only group 0; use .open / .body / .close")
        return self.string[self.start() : self.end()]

    @property
    def body(self) -> str:
        """Text between opener and closer — the regex's lazy `([\\s\\S]*?)`."""
        return self.string[self.open.end() : self.close.start()]


class Block:
    """`opener[\\s\\S]*?closer` with the `re.Pattern` methods the linters use.

    The combined regex rescans to EOF from every opener once no closer follows,
    which is quadratic on a file of unclosed `class`/`function`/`module` lines.
    Here the first such opener ends the scan: no later opener can match either.
    """

    def __init__(self, opener: str, closer: str, flags: int = 0):
        self.opener = re.compile(opener, flags)
        self.closer = re.compile(closer, flags)

    def finditer(self, text: str) -> Iterator[BlockMatch]:
        i = 0
        while True:
            o = self.opener.search(text, i)
            if not o:
                return
            c = self.closer.search(text, o.end())
            if not c:
                return
            yield BlockMatch(text, o, c)
            i = c.end()

    def search(self, text: str) -> Optional[BlockMatch]:
        return next(self.finditer(text), None)

    def findall(self, text: str) -> List[str]:
        return [m.group(0) for m in self.finditer(text)]

    def bodies(self, text: str) -> List[str]:
        """`findall` of the regex with the body as its only group."""
        return [m.body for m in self.finditer(text)]

    def sub(self, repl: Union[str, Callable[[BlockMatch], str]], text: str) -> str:
        """`re.sub`; a string `repl` is inserted literally (no backreferences)."""
        out: List[str] = []
        i = 0
        for m in self.finditer(text):
            out.append(text[i : m.start()])
            out.append(repl(m) if callable(repl) else repl)
            i = m.end()
        out.append(text[i:])
        return "".join(out)


SCOREBOARD_CLASS = Block(rf"\bclass\s+{ident_with('scoreboard')}\b", r"\bendclass\b", re.I)

# Expected value derived from a DUT output (`expected = count + 1`). The lookahead
# keeps self-increment goldens (`expected_count = expected_count + 1`) legal.
CIRCULAR_GOLDEN = re.compile(
    r"\b(?:exp|expected|exp_count|golden)\w*\s*<?=\s*"
    rf"(?!(?:exp|expected|golden)){ident_with('(?:count|q|data_out|rd_data)')}\s*\+",
    re.I,
)

def first_newline_of_gap(text: str, i: int, lo: int = 0) -> int:
    """Earliest `\\n` in the whitespace run that ends at `i` (not before `lo`), or -1.

    Lets `\\n\\s*word` be found from `word` backwards instead of rescanning
    every blank-line run from each of its newlines.
    """
    nl = -1
    while i > lo and text[i - 1].isspace():
        i -= 1
        if text[i] == "\n":
            nl = i
    return nl


def first_gap_before(text: str, word: re.Pattern, lo: int = 0) -> int:
    """Start of the leftmost `\\n\\s*` + `word` match at or after `lo`, or -1."""
    for w in word.finditer(text, lo):
        nl = first_newline_of_gap(text, w.start(), lo)
        if nl >= 0:
            return nl
    return -1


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
    nl = first_gap_before(body, _FOR_OPEN, lo)
    return (lo, nl) if nl >= 0 else None
