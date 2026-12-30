"""Spec-derived checkers: a scoreboard written from requirements, not from RTL.

Why this is the important one
-----------------------------
A checker read off the DUT source (`tb_model_fill`) shares the RTL's
misunderstandings: if the designer misread the spec, the checker misreads it the
same way and passes. That catches regressions, never spec bugs.

A checker written from the *requirement text* is independent of the
implementation. If the RTL and the requirements disagree, it fails — which is
exactly what verification is for.

What this enables
-----------------
"Any specification as input": a spec with ports (parsed by `spec_ir`) and
numbered requirements (REQ-1 …) now produces a staged bench with a functional
checker, compiled against a port stub. The bench cannot be *simulated* without
RTL, but it is a real, reviewable artifact and, once RTL exists, the same
checker becomes the oracle.

Honesty
-------
- The checker is only as good as the requirement text. Vague requirements
  produce a weak checker, and we say so per-requirement.
- Requirements that cannot be turned into a checkable predicate are reported as
  unmapped, never silently dropped.
- This does not invent signals, protocols, or timings.
"""
from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
import re
from typing import Any, Dict, List, Optional

_SPEC_FILL_CACHE_VER = "v1"
_SPEC_FILL_CACHE_MAX = 128
_SPEC_FILL_CACHE: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()


def spec_fill_cache_key(
    module: Dict[str, Any],
    requirements: List[Any],
    protocol: str = "generic",
) -> str:
    """Deterministic cache key for validated spec_fill outputs."""
    ports = sorted(
        (
            str(p.get("direction") or "").lower(),
            str(p.get("name") or ""),
            str(p.get("width") or "1"),
        )
        for p in (module.get("ports") or [])
    )
    payload = {
        "v": _SPEC_FILL_CACHE_VER,
        "name": str(module.get("name") or ""),
        "ports": ports,
        "reqs": [str(r).strip() for r in (requirements or [])],
        "protocol": str(protocol or "generic").lower(),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def get_cached_spec_fill(key: str) -> Optional[Dict[str, Any]]:
    val = _SPEC_FILL_CACHE.get(key)
    if val is None:
        return None
    _SPEC_FILL_CACHE.move_to_end(key)
    return dict(val)


def put_cached_spec_fill(key: str, value: Dict[str, Any]) -> None:
    if not key or not value.get("predict_fn") or not value.get("check_fn"):
        return
    _SPEC_FILL_CACHE[key] = dict(value)
    _SPEC_FILL_CACHE.move_to_end(key)
    while len(_SPEC_FILL_CACHE) > _SPEC_FILL_CACHE_MAX:
        _SPEC_FILL_CACHE.popitem(last=False)

from core.sv import ports_brief as _ports_brief
from core.sv import raw_decl, strip_sv_comments
from tb_model_fill import (
    ScoreboardFillError,
    _CHECK_RE,
    _PREDICT_RE,
    _strip_fences,
    _indent,
    _self_referential,
)

# Output budget: predict + check, potentially with comments per requirement.
SPEC_FILL_NUM_PREDICT = 420


def _invariant_hint_block(invariants: List[Dict[str, Any]]) -> str:
    if not invariants:
        return ""
    notes: List[str] = []
    for inv in invariants:
        if inv["kind"] == "onehot":
            notes.append(f"- Output mutual exclusion: check `{inv['expr']}`.")
        elif inv["kind"].startswith("crc"):
            poly = f" (poly {inv['poly']})" if inv.get("poly") else ""
            notes.append(f"- {inv['kind'].upper()}{poly}: compute exact shift/XOR CRC; do not leave output unchecked.")
    return ("\n\nDetected spec invariants:\n" + "\n".join(notes)) if notes else ""


def build_spec_fill_prompt(
    *,
    module: dict,
    requirements: List[dict],
    protocol: str = "generic",
) -> str:
    """Ask for a checker derived ONLY from the requirements.

    The prompt deliberately contains no RTL source. That is the whole point: if
    the model saw the implementation it would copy it and the checker would stop
    being independent.
    """
    name = module.get("name") or "dut"
    ports = [p for p in (module.get("ports") or []) if p.get("name")]
    outs = [
        p.get("name")
        for p in ports
        if (p.get("direction") or "").lower() in ("output", "inout") and p.get("name")
    ]
    out_t = outs[0] if outs else "y"

    ins = [
        p
        for p in ports
        if (p.get("direction") or "").lower() == "input"
        and (p.get("name") or "").lower()
        not in {"clk", "clock", "aclk", "pclk", "hclk", "sclk", "rst", "reset", "rst_n", "rstn", "reset_n"}
    ]
    in_decls = ", ".join(raw_decl(p) for p in ins) or "logic unused"
    out_port = next((p for p in ports if (p.get("name") or "") == out_t), {})
    out_decl = raw_decl(out_port) if out_port else f"logic {out_t}"

    req_lines = []
    for r in (requirements or [])[:12]:
        rid = r.get("id") or "REQ"
        txt = (r.get("text") or "").replace("\n", " ")[:220]
        req_lines.append(f"  {rid} [{r.get('kind') or 'functional'}]: {txt}")

    return (
        f"Module `{name}` (protocol: {protocol}).\n"
        f"Ports:\n{_ports_brief(ports)}\n\n"
        "REQUIREMENTS (the only source of truth — implement the checker from these):\n"
        + ("\n".join(req_lines) if req_lines else "  (no numbered requirements found)")
        + _invariant_hint_block(detect_spec_invariants(module, requirements))
        + "\n\nWrite ONLY two SystemVerilog functions for a scoreboard class.\n"
        "The checker must encode what the REQUIREMENTS say, not a guess at the DUT.\n"
        "Reference each requirement you check as `// REQ-n` inside the body.\n\n"
        "Required signatures (copy exactly):\n\n"
        f"  function void predict({in_decls});\n"
        "    // compute expected from inputs per the requirements\n"
        "  endfunction\n"
        f"  function bit check({out_decl});\n"
        f"    return ({out_t} === expected);\n"
        "  endfunction\n\n"
        "Rules:\n"
        "- `expected` is declared by the caller; assign it, do not declare it.\n"
        "- Never compare the output to itself.\n"
        "- Do not reference the DUT, vif, env, $display, or $error.\n"
        "- If a requirement cannot be expressed as a check on these ports, skip it.\n"
    )


def _strip_comments(text: str) -> str:
    """Remove // and /* */ comments so a // REQ-n label cannot count as a check."""
    return strip_sv_comments(text, keep_lines=False)


# A spec that withholds the function cannot yield a functional checker. Models
# will happily invent one (measured: a 3B wrote `expected = key ^ salt` for a
# "proprietary" mixing function). That is hallucination, not verification.
_OPAQUE_MARKERS = (
    "proprietary",
    "not described",
    "not specified",
    "implementation defined",
    "undefined",
    "vendor specific",
    "internal algorithm",
    "black box",
    "opaque",
)


def function_is_opaque(requirements: List[dict], spec_text: str = "") -> bool:
    """True when the functional mapping is deliberately withheld."""
    blob = " ".join(
        [str((r or {}).get("text") or "") for r in requirements or []] + [spec_text or ""]
    ).lower()
    return any(m in blob for m in _OPAQUE_MARKERS)


def _assigns_expected(body: str) -> bool:
    """A predict() that never writes `expected` cannot check anything."""
    code = _strip_comments(body)
    return bool(re.search(r"\bexpected\b\s*(<=|=)(?!=)", code))


def _mentions_expected_value(chk_body: str, out_name: str) -> bool:
    """check() must compare its argument against expected, not a constant."""
    code = _strip_comments(chk_body)
    return "expected" in code and out_name in code


def _mentioned_reqs(text: str, requirements: List[dict]) -> List[str]:
    ids = {str((r or {}).get("id") or "") for r in requirements or []}
    found = re.findall(r"\bREQ[-_]?(\d+)\b", text or "", re.I)
    out = []
    for n in found:
        rid = f"REQ-{n}"
        if rid in ids and rid not in out:
            out.append(rid)
    return out


def parse_spec_fill(
    text: str,
    *,
    out_name: str = "y",
    requirements: Optional[List[dict]] = None,
    spec_text: str = "",
) -> Dict[str, Any]:
    """Parse a spec-derived checker and report requirement coverage.

    Raises ScoreboardFillError when the reply cannot be trusted. Two failure
    modes matter most, both measured on real models:

    - A predict() that only carries `// REQ-n` comments and never assigns
      `expected` compiles and passes vacuously. Comments are not coverage.
    - If the spec withholds the function ("proprietary"), any functional
      predictor is invented. A 3B wrote `expected = key ^ salt` for a spec that
      says the mixing function is not described. That is hallucination.
    """
    body = _strip_fences(text)
    pm = _PREDICT_RE.search(body)
    cm = _CHECK_RE.search(body)
    if not pm or not cm:
        raise ScoreboardFillError("missing predict() or check() in model output")

    pred_body = pm.group("body")
    chk_body = cm.group("body")
    if not pred_body.strip():
        raise ScoreboardFillError("predict() is empty")
    if not chk_body.strip():
        raise ScoreboardFillError("check() is empty")
    if "expected" not in pred_body:
        raise ScoreboardFillError("predict() never touches `expected`")
    # Comments do not implement anything: require a real assignment.
    if not _assigns_expected(pred_body):
        raise ScoreboardFillError(
            "predict() never assigns `expected` (a comment is not a prediction)"
        )
    if "return" not in chk_body:
        raise ScoreboardFillError("check() does not return a value")
    if not _mentions_expected_value(chk_body, out_name):
        raise ScoreboardFillError(
            f"check() does not compare {out_name} against `expected`"
        )
    if _self_referential(chk_body, out_name):
        raise ScoreboardFillError(f"check() compares {out_name} to itself")
    for banned in ("vif.", "env.", "$display", "$error", "$finish"):
        if banned in pred_body or banned in chk_body:
            raise ScoreboardFillError(f"checker body references {banned!r}")

    reqs = list(requirements or [])
    if function_is_opaque(reqs, spec_text):
        raise ScoreboardFillError(
            "spec withholds the functional mapping (proprietary/unstated), so any "
            "predictor would be invented rather than derived — refusing"
        )

    # A requirement is normally tagged in a comment next to the code that
    # implements it, so map over the full body. The assignment check above is
    # what prevents a comment-only reply from counting (measured: a 7B emitted
    # `// REQ-1 …` and no assignment, which used to pass vacuously).
    mapped = _mentioned_reqs(pred_body + "\n" + chk_body, reqs)
    unmapped = [
        str(r.get("id"))
        for r in reqs
        if str(r.get("id")) and str(r.get("id")) not in mapped
    ]
    return {
        "predict_fn": _indent(pm.group(0)),
        "check_fn": _indent(cm.group(0)),
        "source": "spec_derived",
        "requirements_total": len(reqs),
        "requirements_mapped": mapped,
        "requirements_unmapped": unmapped,
        "coverage_ratio": (len(mapped) / len(reqs)) if reqs else 0.0,
    }


def spec_checker_claim(result: Dict[str, Any]) -> Dict[str, Any]:
    """What a spec-derived checker is allowed to claim.

    Independent of the implementation, so it CAN catch spec deviations — but
    only for the requirements it actually encodes. Unmapped requirements are a
    stated hole, not a silent one.
    """
    total = int(result.get("requirements_total") or 0)
    mapped = result.get("requirements_mapped") or []
    ratio = float(result.get("coverage_ratio") or 0.0)
    if total == 0:
        return {
            "label": "unproven",
            "checker_source": "x_check_only",
            "note": "No numbered requirements in the spec; the bench can only check for X.",
        }
    if not mapped:
        return {
            "label": "unproven",
            "checker_source": "x_check_only",
            "note": (
                "Requirements exist but the checker encodes none of them; "
                "review the spec wording (numbered, testable requirements work best)."
            ),
        }
    label = "golden" if ratio >= 0.5 else "unproven"
    note = (
        f"Checker derived from {len(mapped)}/{total} spec requirements — independent of the "
        "RTL, so it can catch spec deviations on those requirements."
    )
    if (result.get("requirements_unmapped") or []):
        note += f" Unmapped (not verified): {', '.join(result['requirements_unmapped'])}."
    return {"label": label, "checker_source": "spec_derived", "note": note}


# ---------------- deterministic spec invariant templates ----------------
_ONEHOT_RE = re.compile(r"\b(?:one[- ]?hot|mutually\s+exclusive|exactly\s+one\s+(?:of|output|light|state))\b", re.I)
_TRAFFIC_LIGHTS = ("red", "yellow", "green")
_CRC_RE = re.compile(r"\bcrc[-_ ]?(8|16|32)\b", re.I)
_CRC_POLY_RE = re.compile(r"\b(?:poly(?:nomial)?\s*(?:=|:|is)?\s*)?(0x[0-9a-fA-F]+|\d+'h[0-9a-fA-F]+)\b", re.I)


def detect_spec_invariants(module: Dict[str, Any], requirements: List[dict]) -> List[Dict[str, Any]]:
    """Detect deterministic, checkable invariants from module ports & requirements.

    Never invents signals: every referenced port must exist in ``module["ports"]``.
    """
    ports = [p for p in (module.get("ports") or []) if p.get("name")]
    outs_1b = [
        p["name"]
        for p in ports
        if (p.get("direction") or "").lower() == "output"
        and (p.get("width") or "").strip() in ("", "1", "[0:0]")
    ]
    out_names_lc = {p["name"].lower(): p["name"] for p in ports if (p.get("direction") or "").lower() == "output"}
    req_blob = "\n".join(str(r.get("text") or "") for r in (requirements or []))
    invariants: List[Dict[str, Any]] = []

    # 1) One-hot FSM / mutually exclusive outputs
    if _ONEHOT_RE.search(req_blob):
        if len(outs_1b) >= 2:
            invariants.append({"kind": "onehot", "signals": outs_1b, "expr": f"$onehot({{{', '.join(outs_1b)}}})"})
        else:
            state_out = next(
                (
                    p["name"]
                    for p in ports
                    if (p.get("direction") or "").lower() == "output"
                    and p["name"].lower() in {"state", "fsm_state", "cur_state", "current_state", "ps"}
                    and (p.get("width") or "").strip() not in ("", "1", "[0:0]")
                ),
                None,
            )
            if state_out:
                invariants.append({"kind": "onehot", "signals": [state_out], "expr": f"$onehot({state_out})"})
    elif all(k in out_names_lc for k in _TRAFFIC_LIGHTS):
        sigs = [out_names_lc[k] for k in _TRAFFIC_LIGHTS]
        invariants.append({"kind": "onehot", "signals": sigs, "expr": f"$onehot({{{', '.join(sigs)}}})"})

    # 2) CRC-8 / CRC-16 / CRC-32 stream invariants
    crc_m = _CRC_RE.search(f"{module.get('name') or ''}\n{req_blob}")
    if crc_m:
        bits = int(crc_m.group(1))
        crc_out = next((n for lc, n in out_names_lc.items() if "crc" in lc), None)
        valid_out = next((n for lc, n in out_names_lc.items() if "valid" in lc), None)
        poly_m = _CRC_POLY_RE.search(req_blob)
        entry: Dict[str, Any] = {
            "kind": f"crc{bits}",
            "bits": bits,
            "poly": poly_m.group(1) if poly_m else None,
        }
        if crc_out:
            entry["data_signal"] = crc_out
        if valid_out:
            entry["valid_signal"] = valid_out
        invariants.append(entry)

    # 3) AXI / AXI-Stream / AXI-Lite protocol invariants (only on real declared ports)
    in_names_lc = {p["name"].lower(): p["name"] for p in ports if (p.get("direction") or "").lower() == "input"}
    for v_key, r_key, d_key, label in (
        ("bvalid", "bready", "bresp", "axi_b_handshake"),
        ("rvalid", "rready", "rdata", "axi_r_handshake"),
        ("m_tvalid", "m_tready", "m_tdata", "axis_m_handshake"),
    ):
        v_sig = out_names_lc.get(v_key)
        r_sig = in_names_lc.get(r_key)
        d_sig = out_names_lc.get(d_key)
        if v_sig and r_sig:
            expr = f"({v_sig} && !{r_sig}) |=> ({v_sig} && $stable({d_sig}))" if d_sig else f"({v_sig} && !{r_sig}) |=> {v_sig}"
            sigs = [s for s in (v_sig, r_sig, d_sig) if s]
            invariants.append({"kind": label, "signals": sigs, "expr": expr})
    for resp_key in ("bresp", "rresp"):
        resp_sig = out_names_lc.get(resp_key)
        if resp_sig:
            invariants.append({
                "kind": f"axi_{resp_key}_legal",
                "signals": [resp_sig],
                "expr": f"{resp_sig} inside {{2'b00, 2'b10}}",
            })
    rlast_sig = out_names_lc.get("rlast")
    if rlast_sig and out_names_lc.get("rvalid") and in_names_lc.get("rready"):
        invariants.append({
            "kind": "axi_rlast_handshake",
            "signals": [rlast_sig, out_names_lc["rvalid"], in_names_lc["rready"]],
            "expr": f"{rlast_sig} |-> {out_names_lc['rvalid']}",
        })

    return invariants


def render_spec_invariant_sva(module: Dict[str, Any], requirements: List[dict]) -> List[str]:
    """Render concise Verilator-lintable SVA lines for detected spec invariants."""
    ports = [p for p in (module.get("ports") or []) if p.get("name")]
    clk = next(
        (p["name"] for p in ports if (p.get("direction") or "").lower() == "input" and p["name"].lower() in {"clk", "clock", "aclk", "pclk", "hclk", "sclk"}),
        None,
    )
    rst = next(
        (p["name"] for p in ports if (p.get("direction") or "").lower() == "input" and p["name"].lower() in {"rst", "reset", "rst_n", "rstn", "reset_n"}),
        None,
    )
    if not clk:
        return []
    dis = ""
    if rst:
        dis = f" disable iff (!{rst})" if rst.lower().endswith("n") else f" disable iff ({rst})"

    lines: List[str] = []
    for idx, inv in enumerate(detect_spec_invariants(module, requirements), 1):
        if inv["kind"] == "onehot":
            lines.append(
                f"a_spec_onehot_{idx}: assert property (@(posedge {clk}){dis} {inv['expr']});"
            )
        elif inv["kind"].startswith("crc") and inv.get("data_signal"):
            sig = inv["data_signal"]
            if inv.get("valid_signal"):
                vsig = inv["valid_signal"]
                lines.append(
                    f"a_spec_crc_known_{idx}: assert property (@(posedge {clk}){dis} {vsig} |-> !$isunknown({sig}));"
                )
            else:
                lines.append(
                    f"a_spec_crc_known_{idx}: assert property (@(posedge {clk}){dis} !$isunknown({sig}));"
                )
    return lines
