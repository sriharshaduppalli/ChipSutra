"""Exhaustive input-space verification for small combinational DUTs.

For a clockless DUT whose stimulus inputs total N bits (N <= `max_bits`), every
one of the 2**N input vectors is applied and checked. Against a trusted oracle
this is a complete functional proof for that input space, which random
stimulus can never claim.

Oracles, strongest first:
- ``reference_rtl``: a second implementation instantiated alongside the DUT
  (equivalence by enumeration).
- ``model_predictor``: `predict()`/`check()` bodies from `tb_model_fill` (the
  caller is responsible for having gated them, e.g. by mutant kill).
- ``x_check_only``: outputs must never be X/Z. No functional oracle; reported
  as such and never as a proof.

Sequential DUTs are refused: their state space is not enumerable by input
vectors alone, and pretending otherwise would overstate the evidence.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.sv import port_bits, sv_type
from dv_verify import verilator_bin, verify_sv_sources
from tb_skeleton import classify_ports

DEFAULT_MAX_BITS = 16
HARD_MAX_BITS = 20
_FAIL_PRINT_LIMIT = 8
_SEQ_RE = re.compile(r"\b(posedge|negedge)\b")
_VEC_FAIL_RE = re.compile(r"FAIL: exhaustive vector [^\n]*")


def with_timescale(sources: Sequence[Tuple[str, str]]) -> List[Tuple[str, str]]:
    """Give every source a timescale so a timed harness elaborates without TIMESCALEMOD."""
    return [
        (n, b if "`timescale" in b else "`timescale 1ns / 1ps\n" + b) for n, b in sources
    ]


def _clamp_bits(max_bits: int) -> int:
    return max(1, min(int(max_bits or DEFAULT_MAX_BITS), HARD_MAX_BITS))


def exhaustive_applicability(
    module: dict,
    *,
    rtl_text: str = "",
    max_bits: int = DEFAULT_MAX_BITS,
) -> Dict[str, Any]:
    """Whether the full input space of `module` can be enumerated."""
    limit = _clamp_bits(max_bits)
    ports = [p for p in (module.get("ports") or []) if p.get("name")]
    roles = classify_ports(ports)
    stim = [p for p in roles["inputs"] if p.get("name")]
    outs = [p for p in roles["outputs"] if p.get("name")]
    bits = sum(max(1, port_bits(p)) for p in stim)
    out = {
        "applicable": False,
        "reason": "",
        "input_bits": bits,
        "vectors": (1 << bits) if bits <= 63 else None,
        "max_bits": limit,
        "inputs": [p["name"] for p in stim],
        "outputs": [p["name"] for p in outs],
    }
    if roles["clk"] is not None or (rtl_text and _SEQ_RE.search(rtl_text)):
        out["reason"] = "sequential DUT: state space is not enumerable by input vectors"
        return out
    if any((p.get("direction") or "").lower() == "inout" for p in ports):
        out["reason"] = "inout ports are not supported by the exhaustive engine"
        return out
    if not stim or not outs:
        out["reason"] = "needs at least one stimulus input and one output"
        return out
    if bits > limit:
        out["reason"] = f"{bits} input bits exceeds the {limit}-bit exhaustive limit"
        return out
    out["applicable"] = True
    out["reason"] = f"{bits} input bits: {1 << bits} vectors cover the complete input space"
    return out


def _decl(p: dict) -> str:
    return f"  {sv_type(p.get('width') or '', p)} {p['name']};"


def render_exhaustive_tb(
    module: dict,
    *,
    scoreboard_fill: Optional[dict] = None,
    reference_top: Optional[str] = None,
    max_bits: int = DEFAULT_MAX_BITS,
) -> str:
    """Emit a self-checking TB that applies every input vector to `module`."""
    info = exhaustive_applicability(module, max_bits=max_bits)
    if not info["applicable"]:
        raise ValueError(f"exhaustive TB not applicable: {info['reason']}")

    name = module.get("name") or "dut"
    ports = [p for p in (module.get("ports") or []) if p.get("name")]
    roles = classify_ports(ports)
    stim = [p for p in roles["inputs"] if p.get("name")]
    outs = [p for p in roles["outputs"] if p.get("name")]
    nbits = info["input_bits"]
    total = 1 << nbits

    lines: List[str] = [
        "// ChipSutra exhaustive input-space TB (combinational DUT)",
        f"// DUT: {name} | input_bits={nbits} | vectors={total}",
        "`timescale 1ns / 1ps",
        f"module {name}_exh_tb;",
    ]
    lines += [_decl(p) for p in stim + outs]
    lines.append(f"  logic [{nbits - 1}:0] vec;")
    lines.append("  int unsigned errors = 0;")
    lines.append("  longint unsigned vectors = 0;")
    lines.append("")
    conns = ",\n".join(f"    .{p['name']}({p['name']})" for p in ports)
    lines.append(f"  {name} dut (\n{conns}\n  );")

    checker = "x_check_only"
    if reference_top:
        checker = "reference_rtl"
        lines += [f"  {sv_type(p.get('width') or '', p)} ref_{p['name']};" for p in outs]
        ref_conns = ",\n".join(
            f"    .{p['name']}({'ref_' + p['name'] if p in outs else p['name']})" for p in ports
        )
        lines.append(f"  {reference_top} u_ref (\n{ref_conns}\n  );")
    elif scoreboard_fill and scoreboard_fill.get("predict_fn") and scoreboard_fill.get("check_fn"):
        checker = "model_predictor"
        et = sv_type(outs[0].get("width") or "", outs[0])
        lines.append(f"  class {name}_exh_sb;")
        lines.append(f"    {et} expected;")
        lines.append("    function new(); expected = '0; endfunction")
        lines += ["  " + ln if ln.strip() else "" for ln in scoreboard_fill["predict_fn"]]
        lines += ["  " + ln if ln.strip() else "" for ln in scoreboard_fill["check_fn"]]
        lines.append("  endclass")
        lines.append(f"  {name}_exh_sb sb;")

    out_cat = "{" + ", ".join(p["name"] for p in outs) + "}"
    lhs = "{" + ", ".join(p["name"] for p in stim) + "}"
    lines += [
        "",
        "  initial begin",
    ]
    if checker == "model_predictor":
        lines.append("    sb = new();")
    lines += [
        f"    for (longint unsigned v = 0; v < 64'd{total}; v++) begin",
        f"      vec = {nbits}'(v);",
        f"      {lhs} = vec;",
        "      #1;",
        "      vectors++;",
        f"      if ($isunknown({out_cat})) begin",
        "        errors++;",
        f"        if (errors <= {_FAIL_PRINT_LIMIT}) $display(\"FAIL: exhaustive vector %0h: X/Z on outputs\", vec);",
        "      end",
    ]
    if checker == "reference_rtl":
        ref_cat = "{" + ", ".join("ref_" + p["name"] for p in outs) + "}"
        lines += [
            f"      else if ({out_cat} !== {ref_cat}) begin",
            "        errors++;",
            f"        if (errors <= {_FAIL_PRINT_LIMIT}) $display(\"FAIL: exhaustive vector %0h: dut=%0h ref=%0h\", vec, {out_cat}, {ref_cat});",
            "      end",
        ]
    elif checker == "model_predictor":
        o0 = outs[0]["name"]
        args = ", ".join(p["name"] for p in stim)
        lines += [
            "      else begin",
            f"        sb.predict({args});",
            f"        if (!sb.check({o0})) begin",
            "          errors++;",
            f"          if (errors <= {_FAIL_PRINT_LIMIT}) $display(\"FAIL: exhaustive vector %0h: {o0}=%0h expected=%0h\", vec, {o0}, sb.expected);",
            "        end",
            "      end",
        ]
    lines += [
        "    end",
        f"    if (errors == 0 && vectors == 64'd{total})",
        f"      $display(\"PASS: exhaustive %0d/%0d input vectors checked ({checker})\", vectors, {total});",
        "    else",
        "      $display(\"FAIL: exhaustive %0d of %0d vectors failed\", errors, vectors);",
        "    $finish;",
        "  end",
        "endmodule",
        "",
    ]
    return "\n".join(lines)


def run_exhaustive(
    rtl_sources: Sequence[Tuple[str, str]],
    module: dict,
    *,
    scoreboard_fill: Optional[dict] = None,
    reference_sources: Optional[Sequence[Tuple[str, str]]] = None,
    reference_top: Optional[str] = None,
    max_bits: int = DEFAULT_MAX_BITS,
    timeout_s: float = 120.0,
) -> Dict[str, Any]:
    """Build and run the exhaustive TB under Verilator (call via `asyncio.to_thread`)."""
    rtl_blob = "\n".join(b for _, b in rtl_sources or [])
    info = exhaustive_applicability(module, rtl_text=rtl_blob, max_bits=max_bits)
    base = {
        "engine": "exhaustive_sim",
        "input_bits": info["input_bits"],
        "vectors": info["vectors"],
        "applicability": info["reason"],
        "complete_input_space": False,
        "is_proof": False,
        "failures": [],
    }
    if not info["applicable"]:
        return {**base, "ok": True, "status": "not_applicable", "checker": None}
    if not verilator_bin():
        return {**base, "ok": None, "status": "skipped", "checker": None, "log": "verilator not on PATH"}

    ref_top = reference_top if reference_sources else None
    tb = render_exhaustive_tb(
        module, scoreboard_fill=scoreboard_fill, reference_top=ref_top, max_bits=max_bits
    )
    checker = (
        "reference_rtl" if ref_top
        else "model_predictor" if (scoreboard_fill and scoreboard_fill.get("predict_fn"))
        else "x_check_only"
    )
    name = module.get("name") or "dut"
    srcs = with_timescale(list(rtl_sources) + list(reference_sources or []))
    srcs.append((f"{name}_exh_tb.sv", tb))
    res = verify_sv_sources(srcs, top_module=f"{name}_exh_tb", mode="run", timeout_s=timeout_s)
    sim_log = (res.get("sim_log") or "") + "\n" + (res.get("log") or "")
    failures = _VEC_FAIL_RE.findall(sim_log)[:_FAIL_PRINT_LIMIT]
    ok = bool(res.get("ok"))
    built = res.get("reason") != "verilator_failed"
    if ok:
        status = "pass"
    elif built and (failures or res.get("sim_pass") is False):
        status = "fail"
    else:
        status = "error"
    complete = ok and checker != "x_check_only"
    return {
        **base,
        "ok": ok,
        "status": status,
        "checker": checker,
        "complete_input_space": ok,
        "is_proof": complete,
        "failures": failures,
        "tb_sv": tb,
        "log": sim_log.strip()[-3000:],
        "note": (
            "Every input vector applied and checked against an independent oracle."
            if complete
            else "Every input vector applied, but only X/Z was checked: no functional oracle."
            if ok
            else ""
        ),
    }
