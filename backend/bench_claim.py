"""What a testbench Generate is allowed to claim for a piece of source.

One intake for RTL and for specifications. Both end as the same module dict
(`{name, ports[{direction,width,bits,name}], parameters}`) that the skeleton,
the lints, and Verilator already consume, so a spec with a port list walks
the same path as RTL.

Labels:
  golden   - a port-matched skeleton with an independent expected model checks this DUT.
  unproven - a bench is still emitted; a sim PASS is not functional proof.
  refuse   - no port list anywhere, so there is no bench.
`promoted` and `proven` are earned later from evidence (see core.claims).

`source` says where the ports came from: "rtl" or "spec". A spec bench is
compiled against a generated port stub (`dut_stub_sv`), never simulated as
proof, because there is no RTL to be right or wrong against.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from core.claims import (  # noqa: F401  (re-exported for callers of bench_claim)
    CLAIM_LABELS,
    INDEPENDENT_CHECKERS,
    PASSING_CLAIM_LABELS,
    checker_is_independent,
    default_checker_source,
)
from rtl_ports import extract_modules, looks_like_vhdl, resolve_width_expr
from spec_ir import extract_spec_ir
from tb_skeleton import module_has_known_golden

LABEL_NOTES = {
    "golden": "Expected values come from an independent model of this DUT class; a sim PASS is a functional check.",
    "unproven": "No independent model matched these ports. The bench drives and samples the DUT, but a sim PASS only shows it ran; add a scoreboard model or a reference before treating it as proof.",
    "refuse": "No port list was found in the selected files or prompt, so no bench was generated.",
}

# Where the expected-value model came from. This is the honesty axis that a
# single golden/unproven label cannot express.
#
#   golden_class     — a port-matched predictor written for that DUT class.
#                      Independent of this RTL. Catches implementation bugs AND
#                      spec deviations.
#   model_from_rtl   — the LLM read the DUT source and wrote predict()/check()
#                      (see tb_model_fill). This is a real checker: measured
#                      4/4 mutants killed on a XOR DUT. But it is DERIVED FROM
#                      THE IMPLEMENTATION, so if the RTL misreads the spec, the
#                      checker misreads it identically and passes. It proves the
#                      RTL does what the RTL does. Useful against regressions and
#                      hand-edits; NOT evidence of spec conformance.
#   x_check_only     — no model at all; only "outputs are not X".
#
# reference_rtl, spec_model_validated, spec_model_unvalidated and
# confirmed_intent are the oracle kinds of docs/SPEC2TB_RTL2TB_ARCHITECTURE.md.
CHECKER_SOURCES = {
    "golden_class": "Independent model for this DUT class — catches implementation and spec bugs.",
    "reference_rtl": "Compared against a user-supplied reference design, not derived from this RTL.",
    "spec_derived": (
        "Checker derived from the written requirements, not the RTL — independent of the "
        "implementation, so a spec deviation in the RTL is caught. Only covers the "
        "requirements it actually encodes."
    ),
    "spec_model_validated": (
        "Reference model written from the specification only; its versions agree and it "
        "passes the spec's own examples."
    ),
    "spec_model_unvalidated": (
        "Reference model written from the specification only, but not yet validated against "
        "the spec's examples, so a PASS is not independent evidence."
    ),
    "confirmed_intent": (
        "Model written from a spec recovered from the RTL and confirmed by a reviewer; "
        "independent only through that confirmation."
    ),
    "model_from_rtl": (
        "Checker derived from the DUT implementation. Catches implementation bugs and "
        "regressions, but a spec misunderstanding in the RTL is copied into the checker, "
        "so it cannot prove spec conformance."
    ),
    "x_check_only": "No functional model; only uninitialised-output detection.",
}


_SPEC_NAME_PATTERNS = (
    re.compile(r"\bmodule\s*(?:name)?\s*[:=]\s*[`\"']?([A-Za-z_]\w*)", re.I),
    re.compile(r"\b(?:dut|design|block|ip|core|top)\s*(?:name)?\s*[:=]\s*[`\"']?([A-Za-z_]\w*)", re.I),
    re.compile(r"^\s*#+\s*[`\"']?([A-Za-z_]\w*)[`\"']?\s*(?:spec|specification|module|design|block)?\s*$", re.I | re.M),
    re.compile(r"^\s*#+\s*[`\"']?([A-Za-z_]\w*)[`\"']?\s*(?::|-|\u2013|\u2014)\s", re.I | re.M),
    re.compile(r"^\s*spec(?:ification)?\s*[:=]\s*[`\"']?([A-Za-z_]\w*)", re.I | re.M),
    re.compile(r"[`\"']([A-Za-z_]\w*)[`\"']\s+(?:module|block|design|ip)\b", re.I),
    re.compile(r"\b(?:module|block|design)\s+[`\"']?([A-Za-z_]\w*)[`\"']?", re.I),
)
_RESERVED_NAMES = {
    "the", "a", "an", "this", "that", "which", "is", "has", "with", "of", "for", "in", "and", "or",
    "shall", "must", "should", "will", "can", "may", "input", "output", "inout", "spec",
    "specification", "design", "dut", "module", "block", "interface", "ports", "port",
    "requirements", "requirement", "overview", "description", "name", "level", "under", "test",
}


def spec_width(raw: str) -> tuple[str, int]:
    """`(sv_range, bits)` for a spec width such as `[7:0]` or `8-bit`."""
    w = (raw or "").strip()
    if not w:
        return "", 1
    if w.startswith("["):
        return resolve_width_expr(w, {})
    w_low = " ".join(w.lower().split())
    num_end = 0
    while num_end < len(w_low) and w_low[num_end].isdigit():
        num_end += 1
    if num_end > 0:
        rest = w_low[num_end:].lstrip(" -")
        if rest.startswith("bit") or rest == "":
            n = max(int(w_low[:num_end]), 1)
            return ("" if n == 1 else f"[{n - 1}:0]"), n
    return "", 1


def spec_dut_name(text: str, *, prompt: str = "") -> str:
    blob = f"{prompt or ''}\n{text or ''}"
    for pat in _SPEC_NAME_PATTERNS:
        for m in pat.finditer(blob):
            cand = (m.group(1) or "").strip()
            if cand and cand.lower() not in _RESERVED_NAMES and not cand[0].isdigit():
                return cand
    return "dut"


def module_from_spec(text: str, *, prompt: str = "") -> Optional[dict]:
    """A module dict from a specification, or None when it has no usable port list."""
    ir = extract_spec_ir(text or "", prompt=prompt or "")
    ports: List[dict] = []
    for p in ir.get("ports") or []:
        name = (p.get("name") or "").strip()
        direction = (p.get("direction") or "").lower()
        if not name or direction not in ("input", "output", "inout"):
            continue
        width, bits = spec_width(p.get("width") or "")
        ports.append({"direction": direction, "width": width, "bits": bits, "name": name})
    ins = [p for p in ports if p["direction"] in ("input", "inout")]
    outs = [p for p in ports if p["direction"] in ("output", "inout")]
    if not ins or not outs:
        return None
    return {
        "name": spec_dut_name(text, prompt=prompt),
        "ports": ports,
        "parameters": {},
        "source": "spec",
        "spec_requirements": len(ir.get("requirements") or []),
        "spec_clocks": list(ir.get("clocks") or []),
        "spec_resets": list(ir.get("resets") or []),
    }


def dut_stub_sv(module: dict) -> str:
    """A compile-only port stub so a spec-derived bench can be elaborated.

    Outputs are tied to zero; this is not a model and is never used as proof.
    """
    name = module.get("name") or "dut"
    lines = [
        f"// ChipSutra port stub for `{name}` — generated from the specification.",
        "// Compile target only. Replace with the real RTL before trusting any PASS.",
        f"module {name} (",
    ]
    ports = list(module.get("ports") or [])
    decls = []
    for p in ports:
        d = p.get("direction") or "input"
        w = f"{p.get('width')} " if p.get("width") else ""
        decls.append(f"  {d:<6} wire {w}{p.get('name')}")
    lines.append(",\n".join(decls))
    lines.append(");")
    for p in ports:
        if (p.get("direction") or "") in ("output", "inout"):
            lines.append(f"  assign {p.get('name')} = '0;")
    lines.append("endmodule")
    return "\n".join(lines) + "\n"


def _public(claim: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(claim)
    out.pop("module", None)
    return out


def admit_tb_source(text: str, *, prompt: str = "") -> Dict[str, Any]:
    """Classify RTL or a spec before a testbench is treated as proof.

    Returns `action` (bench|refuse), `label`, `source`, `benched_module`,
    `module_count`, `first_module_only`, `note`, and for `bench` the `module`
    dict to hand to the skeleton.
    """
    if looks_like_vhdl(text or ""):
        return {
            "action": "refuse",
            "reason": "vhdl_not_supported",
            "label": "refuse",
            "source": "rtl",
            "note": "VHDL entity found. The closed-loop path is Pure SystemVerilog on Verilator; "
            "supply a Verilog/SystemVerilog wrapper or a spec port list.",
        }
    mods = extract_modules(text or "")
    with_ports: List[dict] = [m for m in mods if m.get("ports")]
    if with_ports:
        first = with_ports[0]
        if first.get("interface_ports"):
            return {
                "action": "refuse",
                "reason": "interface_ports_unsupported",
                "label": "refuse",
                "source": "rtl",
                "benched_module": first.get("name") or "",
                "note": "Module uses interface/modport ports ("
                + ", ".join(first["interface_ports"][:4])
                + "). Flatten them to signal ports or supply a wrapper; ChipSutra will not guess an interface definition.",
            }
        if first.get("unsupported_ports"):
            why = "; ".join(f"{u['name']}: {u['why']}" for u in first["unsupported_ports"][:3])
            return {
                "action": "refuse",
                "reason": "unsupported_port_type",
                "label": "refuse",
                "source": "rtl",
                "benched_module": first.get("name") or "",
                "note": f"Port types the bench cannot drive yet ({why}). Pack them into a vector or add a wrapper.",
            }
        label = "golden" if module_has_known_golden(first) else "unproven"
        out = {
            "action": "bench",
            "label": label,
            "source": "rtl",
            "benched_module": first.get("name") or "",
            "module_count": len(mods),
            "first_module_only": len(mods) > 1,
            "note": LABEL_NOTES[label],
            "module": first,
        }
        try:
            from dv_planner import classify_dut

            cls = classify_dut([first], rtl_text=text or "")
            out["protocol"] = cls.get("protocol")
            if "require_user_vip" in (cls.get("tags") or []):
                out["vip_required"] = True
                out["note"] += (
                    f" Protocol {cls.get('protocol')} needs user-supplied VIP for pin-level checking; "
                    "no burst/flit/PHY golden is invented."
                )
        except Exception:
            pass
        return out
    spec_mod = module_from_spec(text or "", prompt=prompt)
    if spec_mod:
        label = "golden" if module_has_known_golden(spec_mod) else "unproven"
        return {
            "action": "bench",
            "label": label,
            "source": "spec",
            "benched_module": spec_mod.get("name") or "dut",
            "module_count": 1,
            "first_module_only": False,
            "port_count": len(spec_mod.get("ports") or []),
            "note": LABEL_NOTES[label]
            + " Ports came from the specification: the bench is compiled against a port stub and was not simulated against RTL.",
            "module": spec_mod,
        }
    return {
        "action": "refuse",
        "reason": "no_port_list",
        "label": "refuse",
        "source": "none",
        "note": LABEL_NOTES["refuse"],
    }


def public_claim(claim: Dict[str, Any], *, sim_pass: Optional[bool] = None) -> Dict[str, Any]:
    """Claim as stored in `learning` / sent to the UI (no module dict)."""
    out = _public(claim)
    if sim_pass is not None:
        out["sim_pass"] = sim_pass
        if sim_pass is False and out.get("label") == "golden":
            out["downgraded_from"] = "golden"
            out["label"] = "unproven"
            out["note"] = (
                "Downgraded from golden: simulation did not pass on this RTL. "
                + LABEL_NOTES["unproven"]
            )
        elif out.get("label") == "unproven" and sim_pass:
            out["note"] = (
                "Sim PASS with an unproven bench means the DUT ran without the bench "
                "flagging anything; expected values were not independently derived. "
                + LABEL_NOTES["unproven"]
            )
    return out
