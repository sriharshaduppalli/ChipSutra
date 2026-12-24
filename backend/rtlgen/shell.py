"""Deterministic module shell from a spec contract.

The header (name, parameters, ports, widths) is the part of generated RTL that
the spec states exactly, so it is written here rather than by the model. The
model is told to copy it; `restore_header` puts it back when a reply drifts.
"""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

from dv.contract.schema import Contract, Port
from rtl_ports import extract_modules

_MODULE = re.compile(r"\bmodule\s+([A-Za-z_]\w*)")
_ANSI_DIR = re.compile(r"\b(?:input|output|inout)\b")
_MAX_REQS = 16


def _range(p: Port) -> str:
    if (p.width or "").startswith("["):
        return p.width
    if isinstance(p.bits, int) and p.bits > 1:
        return f"[{p.bits - 1}:0]"
    return ""


def _port_lines(c: Contract) -> List[str]:
    rows = []
    for p in c.ports:
        kind = "wire" if p.direction == "inout" else "logic"
        rows.append((f"{p.direction:<6} {kind}", _range(p), p.name))
    pad = max((len(r[1]) for r in rows), default=0)
    out = []
    for i, (decl, rng, name) in enumerate(rows):
        sep = "," if i < len(rows) - 1 else ""
        out.append(f"  {decl} {rng:<{pad}} {name}{sep}")
    return out


def _params(c: Contract) -> List[str]:
    if c.timing.clks_per_bit:
        return [f"parameter int CLKS_PER_BIT = {int(c.timing.clks_per_bit)}"]
    return []


def module_name(c: Contract, fallback: str = "") -> str:
    """Contract name, unless the spec named none and the model chose one."""
    name = c.design.name or "dut"
    return fallback if name == "dut" and fallback else name


def rtl_header(c: Contract, *, name: str = "", param_group: str = "") -> str:
    """`module ... ( ports );` for the contract. `param_group` keeps a `#(...)` verbatim."""
    nm = name or module_name(c)
    if param_group:
        head = f"module {nm} {param_group.strip()} ("
    else:
        params = _params(c)
        head = f"module {nm} #(\n  " + ",\n  ".join(params) + "\n) (" if params else f"module {nm} ("
    return head + "\n" + "\n".join(_port_lines(c)) + "\n);"


def reset_guidance(c: Contract) -> str:
    if not c.resets or not c.clocks:
        return ""
    r, clk = c.resets[0], c.clocks[0].name
    edge = "negedge" if r.active == "low" else "posedge"
    test = f"!{r.name}" if r.active == "low" else r.name
    if r.style == "async":
        return f"Reset `{r.name}` is asynchronous, active-{r.active}: always_ff @(posedge {clk} or {edge} {r.name}) if ({test}) ... (use <= only; never mix = and <=)"
    if r.style == "sync":
        return f"Reset `{r.name}` is synchronous, active-{r.active}: always_ff @(posedge {clk}) if ({test}) ... (never put the reset in the sensitivity list; use <= only; never mix = and <=)"
    return ""


def shell_prompt_block(c: Contract) -> str:
    """System-prompt block: the exact header plus what the spec fixes about reset and timing."""
    if not c.ports:
        return ""
    lines = [
        "--- Module header from the specification (copy it exactly; do not rename, add or drop ports) ---",
        rtl_header(c),
        "",
        "Write the module body after this header and finish with `endmodule`.",
    ]
    if (c.design.name or "dut") == "dut":
        lines.append("The spec does not name the module: replace `dut` with a short descriptive name.")
    guide = reset_guidance(c)
    if guide:
        lines.append(guide)
    if c.timing.clks_per_bit:
        lines.append(f"Use the parameter CLKS_PER_BIT (= {int(c.timing.clks_per_bit)}) for the bit period; do not hard-code it.")
    reqs = [r for r in c.requirements if r.kind in ("functional", "timing", "reset")][:_MAX_REQS]
    if reqs:
        lines.append("Requirements the RTL must meet:")
        lines.extend(f"  {r.id}: {r.text[:220]}" for r in reqs)
    assumed = [a for a in c.ambiguities if a.default and not a.blocking]
    for a in assumed:
        lines.append(f"Assume ({a.id}): {a.default} — {a.question}")
    lines.append("Synthesizable SystemVerilog only: no initial blocks, no # delays, no latches.")
    return "\n".join(lines)


def _skip_ws_comments(text: str, i: int) -> int:
    n = len(text)
    while i < n:
        if text[i].isspace():
            i += 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j + 1
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
        else:
            break
    return i


def _skip_group(text: str, i: int) -> int:
    """Index just past the `)` matching the `(` at i, or -1. Comments are skipped."""
    depth, n = 0, len(text)
    while i < n:
        ch = text[i]
        if text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j + 1
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return -1


def header_span(text: str, name: str = "") -> Optional[Tuple[int, int, str, str, str]]:
    """(start, end, module name, `#(...)` group, port group) for the named or first module."""
    found = None
    for m in _MODULE.finditer(text or ""):
        if not name or m.group(1) == name:
            found = m
            break
    if found is None:
        return None
    i = _skip_ws_comments(text, found.end())
    params = ""
    if text.startswith("#", i):
        j = _skip_ws_comments(text, i + 1)
        if not text.startswith("(", j):
            return None
        end = _skip_group(text, j)
        if end < 0:
            return None
        params, i = text[i:end], _skip_ws_comments(text, end)
    if not text.startswith("(", i):
        return None
    end = _skip_group(text, i)
    if end < 0:
        return None
    ports = text[i:end]
    k = _skip_ws_comments(text, end)
    if not text.startswith(";", k):
        return None
    return found.start(), k + 1, found.group(1), params, ports


def _signature(module: dict) -> List[Tuple[str, str, Optional[int]]]:
    return sorted(
        ((p.get("name") or "").lower(), (p.get("direction") or "").lower(), p.get("bits"))
        for p in module.get("ports") or []
    )


def restore_header(rtl: str, c: Optional[Contract]) -> Tuple[str, bool]:
    """Put the contract header back on an ANSI module whose ports drifted.

    Non-ANSI headers are left alone (their port declarations live in the body)
    and reported by the contract gate instead. The model's own parameter group
    is kept so parameters used in the body still resolve.
    """
    if c is None or not c.ports or not (rtl or "").strip():
        return rtl, False
    span = header_span(rtl, c.design.name if c.design.name != "dut" else "")
    if span is None:
        span = header_span(rtl)
    if span is None:
        return rtl, False
    start, end, found_name, params, ports = span
    if not _ANSI_DIR.search(ports):
        return rtl, False
    mods = [m for m in extract_modules(rtl) if m.get("name") == found_name]
    want = sorted((p.name.lower(), p.direction, p.bits) for p in c.ports)
    name = module_name(c, found_name)
    if mods and _signature(mods[0]) == want and name == found_name:
        return rtl, False
    header = rtl_header(c, name=name, param_group=params)
    return rtl[:start] + header + rtl[end:], True
