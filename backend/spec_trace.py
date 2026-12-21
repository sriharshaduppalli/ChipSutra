"""Trace specification verification items to the tests and assertions that
exercise them, and check statically decidable spec facts against the RTL.

A trace row is evidence of intent plus a simulation outcome, never a proof:
`tested_pass` means a named bench test that targets the item ran and passed in
Verilator. Items no test targets stay `untraced`, so a missing test is visible
instead of being absorbed into an overall PASS.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Sequence

from core.sv import strip_sv_comments

ENGINE = "spec_trace"
PROOF_KIND = "simulation_trace"

_TEST_RESULT = re.compile(r"(?m)^[^\S\n]*TEST[ \t]+([A-Za-z_]\w*)[ \t]+(PASS|FAIL|SKIP)\b")
_BEGIN_TEST = re.compile(r"\bbegin_test\(\s*\"([A-Za-z_]\w*)\"\s*\)")
_SENSITIVITY = re.compile(r"@\s*\(([^()]{0,400})\)")
_NAME_SYNONYMS = {"rst": "reset", "b2b": "back-to-back", "ign": "ignore"}
_NAME_STOP = {
    "p", "a", "c", "prop", "assert", "cover", "uart", "tx", "rx", "the", "and", "of", "chk",
    "out", "in", "bit", "bits", "line", "data", "valid", "check",
}


def parse_test_results(log: str) -> Dict[str, str]:
    """`TEST <name> PASS|FAIL|SKIP` lines from a sim log, last result wins."""
    out: Dict[str, str] = {}
    for m in _TEST_RESULT.finditer(log or ""):
        out[m.group(1)] = m.group(2).lower()
    return out


def bench_tests(tb_sv: str, tags: Optional[Dict[str, Sequence[str]]] = None) -> List[Dict[str, Any]]:
    """Named tests a bench declares through `begin_test("...")`."""
    tags = tags or {}
    seen: List[str] = []
    for m in _BEGIN_TEST.finditer(tb_sv or ""):
        if m.group(1) not in seen:
            seen.append(m.group(1))
    return [
        {"id": n, "kind": "test", "tags": tuple(tags[n]) if n in tags else _name_tags(n)}
        for n in seen
    ]


def property_entries(properties: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for p in properties or []:
        name = str(p.get("name") or "")
        kind = str(p.get("kind") or "assert")
        if not name or kind == "assume":
            continue
        out.append({"id": name, "kind": "cover" if kind == "cover" else "assert", "tags": _name_tags(name)})
    return out


def _name_tags(name: str) -> tuple:
    words = [w for w in re.split(r"[_\W]+", name.lower()) if w and w not in _NAME_STOP]
    return tuple(_NAME_SYNONYMS.get(w, w) for w in words if len(w) >= 3)


def _matches(text: str, tags: Sequence[str]) -> bool:
    return any(t and t in text for t in tags)


def trace_items(
    items: Sequence[Dict[str, Any]],
    entries: Sequence[Dict[str, Any]],
    results: Dict[str, str],
) -> Dict[str, Any]:
    """One row per verification item with the tests/assertions that target it."""
    rows: List[Dict[str, Any]] = []
    for it in items or []:
        text = str(it.get("text") or "").lower()
        tests = [e["id"] for e in entries if e["kind"] == "test" and _matches(text, e["tags"])]
        props = [e["id"] for e in entries if e["kind"] != "test" and _matches(text, e["tags"])]
        outcomes = [results.get(t, "not_run") for t in tests]
        if any(o == "fail" for o in outcomes):
            status = "tested_fail"
        elif any(o == "pass" for o in outcomes):
            status = "tested_pass"
        elif tests:
            status = "tested_not_run"
        elif props:
            status = "assertion_only"
        else:
            status = "untraced"
        rows.append({
            "id": it.get("id"),
            "text": it.get("text"),
            "tests": tests,
            "properties": props,
            "outcomes": dict(zip(tests, outcomes)),
            "status": status,
        })
    counts: Dict[str, int] = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    if not rows:
        overall = "not_applicable"
    elif counts.get("tested_fail"):
        overall = "fail"
    elif counts.get("tested_pass") == len(rows):
        overall = "all_tested"
    else:
        overall = "gaps"
    return {"status": overall, "items": rows, "counts": counts, "total": len(rows)}


def _sensitivity_lists(rtl: str) -> List[str]:
    return [m.group(1) for m in _SENSITIVITY.finditer(strip_sv_comments(rtl or ""))]


def rtl_reset_style(rtl: str, rst_name: str) -> str:
    """"async" when the reset is in a clocked sensitivity list, "sync" when it is
    not, "" when the RTL has no clocked process to judge from."""
    if not rst_name:
        return ""
    edge = re.compile(r"\b(?:pos|neg)edge\s+" + re.escape(rst_name) + r"\b")
    clocked = [s for s in _sensitivity_lists(rtl) if "edge" in s]
    if not clocked:
        return ""
    return "async" if any(edge.search(s) for s in clocked) else "sync"


def reset_style_finding(spec_kind: str, rtl_style: str, rst_name: str) -> Optional[Dict[str, Any]]:
    """Spec reset style against the style measured in the RTL."""
    if spec_kind not in ("sync", "async") or rtl_style not in ("sync", "async") or not rst_name:
        return None
    want = "synchronous" if spec_kind == "sync" else "asynchronous"
    got = "synchronous" if rtl_style == "sync" else "asynchronous"
    return {
        "check": "reset_style",
        "status": "match" if want == got else "mismatch",
        "detail": f"spec: {want} `{rst_name}`; RTL: {got}"
        + (f" (`{rst_name}` is in an always sensitivity list)" if rtl_style == "async" else ""),
    }


def reset_style_check(reset_style: Optional[Dict[str, Any]], rtl: str, rst_name: str) -> Optional[Dict[str, Any]]:
    """Compare the spec's reset style with how the RTL samples the reset."""
    kind = (reset_style or {}).get("kind")
    if kind not in ("sync", "async") or not rst_name:
        return None
    return reset_style_finding(kind, rtl_reset_style(rtl, rst_name), rst_name)


def bit_period_check(timing: Optional[Dict[str, Any]], parameters: Dict[str, Any], names: Sequence[str]) -> Optional[Dict[str, Any]]:
    """Spec clocks-per-bit against a same-purpose RTL header parameter."""
    want = (timing or {}).get("clks_per_bit")
    if not want:
        return None
    upper = {str(k).upper(): v for k, v in (parameters or {}).items()}
    for n in names:
        if n in upper:
            try:
                got = int(upper[n])
            except (TypeError, ValueError):
                return None
            return {
                "check": "bit_period",
                "status": "match" if got == int(want) else "mismatch",
                "detail": f"spec: {want} clocks/bit; RTL parameter {n} = {got}",
            }
    return None


def summarize(trace: Dict[str, Any], checks: Sequence[Dict[str, Any]]) -> str:
    c = trace.get("counts") or {}
    parts = []
    if trace.get("total"):
        parts.append(
            f"{c.get('tested_pass', 0)}/{trace['total']} spec verification items tested and passing"
            + (f", {c['tested_fail']} failing" if c.get("tested_fail") else "")
            + (f", {c['assertion_only']} assertion-only" if c.get("assertion_only") else "")
            + (f", {c['untraced']} with no test" if c.get("untraced") else "")
        )
    for ch in checks:
        parts.append(f"{ch['check']} {ch['status']} ({ch['detail']})")
    return "; ".join(parts) or "no spec verification items or checkable facts"
