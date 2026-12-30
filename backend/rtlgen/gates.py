"""Gates for generated RTL, cheapest first. A gate that could not run is `not_run`, never `pass`.

| gate     | engine                      | blocking |
|----------|-----------------------------|----------|
| parse    | rtl_ports.extract_modules   | yes      |
| contract | dv.contract.merge_contracts | yes      |
| lint     | Verilator --lint-only -Wall | yes      |
| synth    | Yosys proc/check/synth      | yes      |
| rules    | fpga_lint, delay check      | no       |
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from dataclasses import asdict
from typing import Any, Callable, Dict, List, Optional

from core.errors import public_error
from core.names import safe_source_name
from core.toolchain import find_tool
from dv.contract import contract_from_rtl, merge_contracts
from dv.contract.schema import Contract
from fpga_lint import lint_fpga
from rtl_ports import extract_modules

RTL_LABELS = ("exploratory", "failing", "unchecked", "draft", "spec_consistent", "self_consistent", "verified")
GATE_STATUSES = ("pass", "fail", "not_run", "not_applicable")

# Verilator -Wall codes that mean the RTL does not describe the intended hardware.
_BLOCKING_WARNINGS = {
    "LATCH": "latch inferred",
    "MULTIDRIVEN": "signal driven from more than one block",
    "BLKANDNBLK": "blocking and non-blocking assignments to the same signal",
    "WIDTHTRUNC": "width truncation (possible overflow/saturation bug)",
}
_DELAY = re.compile(r"#\s*\d")
_MAX_ISSUES = 16

LintFn = Callable[[str, str], Dict[str, Any]]
SynthFn = Callable[[str, str], Dict[str, Any]]


def _gate(gid: str, status: str, detail: str = "", *, blocking: bool = True) -> Dict[str, Any]:
    return {"id": gid, "status": status, "blocking": blocking, "detail": (detail or "")[:400]}


def verilator_lint(rtl: str, top: str) -> Dict[str, Any]:
    from dv_verify import verify_sv_sources

    return verify_sv_sources([(f"{top}.sv", rtl)], top_module=top, mode="lint", lint_args=("-Wall",))


def yosys_synth(rtl: str, top: str, *, timeout_s: float = 90.0) -> Dict[str, Any]:
    """Run Yosys elaboration and generic synthesis. `skipped` when Yosys is absent."""
    ybin = find_tool("yosys")
    if not ybin:
        return {"skipped": True, "ok": None, "log": "", "reason": "yosys_not_on_path"}
    name = safe_source_name(f"{top}.sv", "dut.sv")
    script = "\n".join(
        [
            f"read_verilog -sv {name}",
            f"hierarchy -check -top {top}",
            "proc",
            "check",
            f"synth -top {top}",
            "stat",
        ]
    )
    with tempfile.TemporaryDirectory(prefix="chipsutra_rtlgen_", ignore_cleanup_errors=True) as tmp:
        with open(os.path.join(tmp, name), "w", encoding="utf-8") as fh:
            fh.write(rtl)
        with open(os.path.join(tmp, "synth.ys"), "w", encoding="utf-8") as fh:
            fh.write(script)
        try:
            proc = subprocess.run(
                [ybin, "-q", "-s", "synth.ys"], cwd=tmp, capture_output=True, text=True, timeout=timeout_s
            )
        except subprocess.TimeoutExpired:
            return {"skipped": False, "ok": False, "log": f"yosys timed out after {timeout_s:.0f}s", "reason": "timeout"}
        except Exception as exc:
            return {"skipped": False, "ok": False, "log": public_error(exc, "Yosys"), "reason": "exec_error"}
    log = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    return {"skipped": False, "ok": proc.returncode == 0, "log": log[-6000:], "reason": "pass" if proc.returncode == 0 else "yosys_failed"}


def parse_verilator_log(log: str, output_ports: List[str]) -> Dict[str, List[str]]:
    """Split a Verilator log into errors, blocking warnings and other warnings (line scan only)."""
    outs = {p.lower() for p in output_ports}
    errors: List[str] = []
    blocking: List[str] = []
    warnings: List[str] = []
    for raw in (log or "").splitlines():
        line = raw.strip()
        if line.startswith("%Error"):
            if "Exiting due to" not in line:
                errors.append(line[:300])
            continue
        if not line.startswith("%Warning-"):
            continue
        code = line[len("%Warning-"):].split(":", 1)[0]
        if code in _BLOCKING_WARNINGS:
            blocking.append(f"{_BLOCKING_WARNINGS[code]}: {line[:260]}")
        elif code == "UNDRIVEN" and _quoted_signal(line) in outs:
            blocking.append(f"output never driven: {line[:260]}")
        else:
            warnings.append(line[:260])
    return {"errors": errors, "blocking": blocking, "warnings": warnings}


def _quoted_signal(line: str) -> str:
    """Last `'name'` in a Verilator message, without any hierarchy prefix."""
    end = line.rfind("'")
    start = line.rfind("'", 0, end) if end > 0 else -1
    if start < 0:
        return ""
    return line[start + 1:end].rsplit(".", 1)[-1].lower()


def parse_yosys_log(log: str) -> Dict[str, List[str]]:
    errors, latches = [], []
    for raw in (log or "").splitlines():
        line = raw.strip()
        low = line.lower()
        if low.startswith("error"):
            errors.append(line[:300])
        elif "latch inferred" in low:
            latches.append(line[:300])
    return {"errors": errors, "latches": latches}


def _top_module(rtl: str, spec: Optional[Contract]) -> Optional[dict]:
    mods = [m for m in extract_modules(rtl or "") if m.get("ports")]
    if not mods:
        return None
    want = spec.design.name if spec is not None and spec.design.name != "dut" else ""
    return next((m for m in mods if want and m.get("name") == want), mods[0])


def check_rtl(
    rtl: str,
    spec: Optional[Contract] = None,
    *,
    lint_fn: Optional[LintFn] = None,
    synth_fn: Optional[SynthFn] = None,
) -> Dict[str, Any]:
    """Run every gate on one generated module and return gates, issues and the RTL label."""
    gates: List[Dict[str, Any]] = []
    issues: List[str] = []
    warnings: List[str] = []
    findings: List[Dict[str, str]] = []

    module = _top_module(rtl, spec)
    if module is None:
        gates.append(_gate("parse", "fail", "no module with a port list"))
        issues.append("The reply contains no SystemVerilog module with a port list.")
        return _result(gates, issues, warnings, findings, top="", spec=spec)
    top = module.get("name") or "dut"
    gates.append(_gate("parse", "pass", f"module `{top}` with {len(module.get('ports') or [])} ports"))

    if spec is not None and spec.ports:
        merged = merge_contracts(spec, contract_from_rtl(rtl, top=top))
        findings = [asdict(f) for f in (merged.findings if merged else [])]
        bad = [f for f in findings if f["status"] != "match"]
        if bad:
            gates.append(_gate("contract", "fail", "; ".join(f"{f['check']}: {f['detail']}" for f in bad)))
            issues.extend(f"Spec/RTL {f['check']} {f['status']}: {f['detail']}" for f in bad)
        else:
            gates.append(_gate("contract", "pass", ", ".join(f"{f['check']} match" for f in findings) or "no checkable facts"))
    else:
        gates.append(_gate("contract", "not_applicable", "the spec lists no ports"))

    outs = [p.get("name") or "" for p in module.get("ports") or [] if (p.get("direction") or "").lower() in ("output", "inout")]
    lint = (lint_fn or verilator_lint)(rtl, top)
    if lint.get("skipped"):
        gates.append(_gate("lint", "not_run", "Verilator not available"))
    else:
        parsed = parse_verilator_log(lint.get("log") or "", outs)
        errs = parsed["errors"] or ([] if lint.get("ok") else list(lint.get("errors") or ["Verilator failed"]))
        if errs or parsed["blocking"]:
            gates.append(_gate("lint", "fail", "; ".join((errs + parsed["blocking"])[:4])))
            issues.extend(errs + parsed["blocking"])
        else:
            gates.append(_gate("lint", "pass", f"Verilator -Wall: no errors, {len(parsed['warnings'])} warning(s)"))
        warnings.extend(parsed["warnings"])

    syn = (synth_fn or yosys_synth)(rtl, top)
    if syn.get("skipped"):
        gates.append(_gate("synth", "not_run", "Yosys not available"))
    else:
        ys = parse_yosys_log(syn.get("log") or "")
        problems = ys["errors"] + [f"latch inferred: {x}" for x in ys["latches"]]
        if not syn.get("ok") and not problems:
            problems = [str(syn.get("log") or "Yosys failed")[-300:]]
        if problems:
            gates.append(_gate("synth", "fail", "; ".join(problems[:4])))
            issues.extend(f"Synthesis: {p}" for p in problems)
        else:
            gates.append(_gate("synth", "pass", "Yosys elaborated and synthesized the module"))

    _ok, fpga = lint_fpga(rtl)
    rule_notes = [i for i in fpga if i != "fpga_empty"]
    if _DELAY.search(re.sub(r"//[^\n]*", "", rtl or "")):
        rule_notes.append("rtl_delay")
    gates.append(_gate("rules", "fail" if rule_notes else "pass", ", ".join(rule_notes) or "no rule findings", blocking=False))
    warnings.extend(rule_notes)

    sub_notes = check_rtl_substance(rtl, module.get("ports"))
    if sub_notes:
        gates.append(_gate("substance", "fail", ", ".join(sub_notes), blocking=True))
        issues.extend(f"Substance: {n}" for n in sub_notes)
    else:
        gates.append(_gate("substance", "pass", "no TODO/stub/always_comb-NBA findings", blocking=True))

    return _result(gates, issues, warnings, findings, top=top, spec=spec)


_TODO_RE = re.compile(r"(?://|/\*)\s*(?:TODO|FIXME|XXX)\b", re.I)
_CONST_ASSIGN_RE = re.compile(r"^\s*assign\s+(\w+)\s*=\s*(?:\d+'[bhdoBHDO][0-9a-fA-F_xzXZ]+|'[01xzXZ]|\d+)\s*;\s*$")
_ALWAYS_RE = re.compile(r"\balways(?:_ff|_comb|_latch|\s*@)\b")


def check_rtl_substance(rtl: str, ports: Optional[List[dict]] = None) -> List[str]:
    """Detect non-substantive RTL stubs and common LLM synthesis bugs (linear scan, no ReDoS)."""
    text = rtl or ""
    notes: List[str] = []
    if _TODO_RE.search(text):
        notes.append("todo_placeholder")

    # Detect non-blocking assignment `<=` inside an `always_comb` block (between `always_comb` and `end`).
    in_comb = False
    comb_depth = 0
    for raw in text.splitlines():
        line = raw.split("//", 1)[0]
        if re.search(r"\balways_comb\b", line):
            in_comb = True
            comb_depth = 0
        if in_comb:
            comb_depth += len(re.findall(r"\bbegin\b", line))
            if "<=" in line and not re.search(r"\b(?:if|while)\s*\(", line):
                if "nba_in_always_comb" not in notes:
                    notes.append("nba_in_always_comb")
            comb_depth -= len(re.findall(r"\bend\b", line))
            if comb_depth <= 0 and ("end" in line or ";" in line):
                in_comb = False

    # Flag pure constant-tied output shells (no always block, >= 2 outputs all tied to literals).
    if not _ALWAYS_RE.search(text):
        out_names = {
            str(p.get("name") or "")
            for p in (ports or [])
            if str(p.get("direction") or "").lower() == "output" and p.get("name")
        }
        const_driven = set()
        for raw in text.splitlines():
            line = raw.split("//", 1)[0]
            m = _CONST_ASSIGN_RE.match(line)
            if m:
                const_driven.add(m.group(1))
        if len(out_names) >= 2 and out_names.issubset(const_driven):
            notes.append("stub_tied_outputs")
        elif not out_names and len(const_driven) >= 3:
            notes.append("stub_tied_outputs")

    return notes


def _result(gates, issues, warnings, findings, *, top: str, spec: Optional[Contract]) -> Dict[str, Any]:
    blocking_fail = [g for g in gates if g["blocking"] and g["status"] == "fail"]
    lint = next((g for g in gates if g["id"] == "lint"), None)
    blocking_amb = [a for a in (spec.ambiguities if spec is not None else []) if a.blocking]
    if blocking_fail:
        label = "failing"
    elif lint is None or lint["status"] == "not_run":
        label = "unchecked"
    elif blocking_amb:
        label = "exploratory"
    else:
        label = "draft"
    return {
        "label": label,
        "ok": not blocking_fail,
        "top": top,
        "gates": gates,
        "findings": findings,
        "issues": list(dict.fromkeys(issues))[:_MAX_ISSUES],
        "warnings": list(dict.fromkeys(warnings))[:_MAX_ISSUES],
        "blocking_ambiguities": [a.id for a in blocking_amb],
    }


def rtl_summary(result: Dict[str, Any], *, rounds: int = 0, header_restored: bool = False) -> Dict[str, Any]:
    """Compact, JSON-safe view for the generation record and the UI."""
    return {
        "label": result.get("label"),
        "top": result.get("top"),
        "gates": [{k: g[k] for k in ("id", "status", "blocking", "detail")} for g in result.get("gates") or []],
        "findings": result.get("findings") or [],
        "issues": (result.get("issues") or [])[:8],
        "warnings": (result.get("warnings") or [])[:8],
        "blocking_ambiguities": result.get("blocking_ambiguities") or [],
        "repair_rounds": rounds,
        "header_restored": header_restored,
        "is_signoff": False,
    }
