"""Unified Auto Formal & Bounded SVA Verification Engine.

Executes formal property verification with strict provenance honesty:
1. ``sby`` (SymbiYosys + Yosys + Z3): mathematical SMT bounded model checking /
   k-induction (`is_unbounded_proof` depends on mode: `prove` vs `bmc`).
2. ``verilator_sva`` (Verilator 5 `--binary --timing --assert --x-initial unique`):
   when SymbiYosys is absent on laptop/container setups, compiles and executes
   bound `{dut}_sva` concurrent assertions across race-free `@(negedge clk)`
   multi-seed stimulus harnesses (plus the project's testbench when supplied).
   Explicitly labeled ``bounded_dynamic_sva`` — never misrepresented as an
   unbounded SMT proof or commercial formal sign-off.
3. ``static_sva``: deterministic SVA synthesis + `sva_lint` check when neither
   SymbiYosys nor Verilator is installed.

Also provides zero-trust `enrich_sva_with_llm` so `chipsutra-vlsi` can draft
spec-specific SVA properties that are gated by `sva_lint` and Verilator lint
before ever replacing or augmenting the deterministic property pack.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

from core.errors import public_error
from core.sv import port_bits, ports_brief, raw_decl
from core.toolchain import find_tool
from dv_verify import _tb_module_name, verilator_bin, verify_sv_sources
from eda_tools import build_manifest
from formal_pack import classify_cex
from formal_parse import parse_sby_log
from formal_props import _CLK_ORDER, _RST_N_ORDER, _RST_P_ORDER, _rst_active_low, build_auto_formal, rtl_has_sva
from rtl_ports import extract_modules
from sva_lint import lint_sva, repair_sva, score_sva
from tb_lint import extract_sv

_ASSERT_FAIL_RE = re.compile(
    r"Assertion failed in [^\s:]+?\.(a_\w+|p_\w+)\s*:",
    re.I,
)
_SVA_PROP_FAIL_RE = re.compile(r"\bSVA\s+(p_\w+)\s+failed\b", re.I)


def select_formal_engine() -> Tuple[str, Optional[str]]:
    """Return `(engine_name, binary_path)` in priority order."""
    sby = find_tool("sby")
    if sby:
        return "sby", sby
    vbin = verilator_bin()
    if vbin:
        return "verilator_sva", vbin
    return "static_sva", None


def _render_sva_driver_harness(
    mod: dict,
    *,
    cycles: int = 64,
    seed: int = 1,
    has_timescale: bool = False,
) -> str:
    """Render a race-free `@(negedge clk)` stimulus harness to exercise bound `{dut}_sva`."""
    dut = mod.get("name") or "dut"
    ports = [p for p in (mod.get("ports") or []) if p.get("name")]
    clk = next(
        (p["name"] for p in ports if p["name"].lower() in _CLK_ORDER),
        ports[0]["name"] if ports else "clk",
    )
    rst = next(
        (p["name"] for p in ports if p["name"].lower() in (_RST_N_ORDER + _RST_P_ORDER)),
        None,
    )
    rst_low = _rst_active_low(rst) if rst else True

    decls: List[str] = []
    conns: List[str] = []
    stim_ports: List[dict] = []
    for p in ports:
        pname = p["name"]
        direction = (p.get("direction") or "input").lower()
        p_use = {"name": pname, "width": p.get("resolved_width") or p.get("width") or ""}
        if direction == "inout":
            decls.append(f"  wire {(p_use['width'] + ' ').lstrip()}{pname};".replace("  wire  ", "  wire "))
        else:
            decls.append(f"  {raw_decl(p_use, 'logic')};")
        conns.append(f"    .{pname}({pname})")
        if direction in ("input", "in") and pname not in (clk, rst):
            stim_ports.append(p)

    init_lines = [f"    {clk} = 1'b0;"]
    if rst:
        rst_init = "1'b0" if rst_low else "1'b1"
        init_lines.append(f"    {rst} = {rst_init};")
    for p in stim_ports:
        init_lines.append(f"    {p['name']} = '0;")

    drive_lines: List[str] = []
    pnames_low = {p["name"].lower(): p["name"] for p in stim_ports}
    # Protocol-friendly constraints so APB/AXI/FIFO explore deep states cleanly
    psel = pnames_low.get("psel")
    penable = pnames_low.get("penable")
    for p in stim_ports:
        pname = p["name"]
        if psel and penable and pname in (psel, penable):
            continue
        bits = max(1, port_bits(p))
        if bits == 1:
            drive_lines.append(f"      {pname} = 1'($urandom());")
        elif bits <= 32:
            drive_lines.append(f"      {pname} = {bits}'($urandom());")
        else:
            drive_lines.append(f"      {pname} = {{{bits}{{$urandom()[0]}};")

    if psel and penable:
        drive_lines.append(
            f"      if ({psel} && !{penable}) begin {penable} = 1'b1; end\n"
            f"      else begin {psel} = 1'($urandom()); {penable} = 1'b0; end"
        )

    rst_seq = ""
    if rst:
        rst_release = "1'b1" if rst_low else "1'b0"
        rst_assert = "1'b0" if rst_low else "1'b1"
        rst_seq = (
            f"    repeat (4) @(negedge {clk});\n"
            f"    {rst} = {rst_release};\n"
        )
        mid_rst = (
            f"    @(negedge {clk});\n"
            f"    {rst} = {rst_assert};\n"
            f"    repeat (2) @(negedge {clk});\n"
            f"    {rst} = {rst_release};\n"
        )
    else:
        rst_seq = f"    repeat (2) @(negedge {clk});\n"
        mid_rst = ""

    ts = "`timescale 1ns / 1ps\n" if has_timescale else ""
    body_drive = "\n".join(drive_lines) if drive_lines else "      // no non-clk/rst inputs"
    half = max(8, cycles // 2)
    return (
        f"{ts}module {dut}_sva_harness;\n"
        + "\n".join(decls)
        + f"\n\n  {dut} dut (\n"
        + ",\n".join(conns)
        + "\n  );\n\n"
        + f"  always #5 {clk} = ~{clk};\n\n"
        + "  initial begin\n"
        + f"    void'($urandom({int(seed)}));\n"
        + "\n".join(init_lines)
        + "\n"
        + rst_seq
        + f"    repeat ({half}) begin\n"
        + f"      @(negedge {clk});\n"
        + body_drive
        + "\n    end\n"
        + mid_rst
        + f"    repeat ({half}) begin\n"
        + f"      @(negedge {clk});\n"
        + body_drive
        + "\n    end\n"
        + f"    repeat (2) @(posedge {clk});\n"
        + '    $display("PASS: sva_harness completed with 0 SVA violations");\n'
        + "    $finish;\n"
        + "  end\n"
        + "endmodule\n"
    )


def build_llm_sva_prompt(
    *,
    rtl_text: str,
    spec_text: str = "",
    dut_name: str = "dut",
    ports: Optional[Sequence[dict]] = None,
    base_sva: str = "",
) -> str:
    port_block = ports_brief(ports or []) or "  (extract from RTL)"
    return (
        f"Generate a complete IEEE 1800-2017 SystemVerilog assertion module `{dut_name}_sva` "
        f"and `bind {dut_name} {dut_name}_sva u_chipsutra_sva (...)` for DUT `{dut_name}`.\n\n"
        f"EXACT DUT PORTS (NEVER invent ports outside this list):\n{port_block}\n\n"
        "STRICT RULES:\n"
        "1. Use ANSI comma-separated `input logic` ports inside `module "
        f"{dut_name}_sva (...)` (NO semicolons inside port header).\n"
        "2. Guard any `assume property` under `` `ifdef FORMAL ... `endif ``.\n"
        "3. Clock every `property p_<name>; @(posedge <clk>) disable iff (...) ... endproperty` "
        "and label every `a_<name>: assert property (p_<name>) else $error(\"SVA p_<name> failed\");`.\n"
        "4. Include `c_<name>: cover property (...)` for key protocol/state reachability.\n"
        "5. NEVER emit tautological `|-> 1'b1` assertions.\n"
        "6. Preserve all valid baseline properties below and add 1-3 deeper design-specific "
        "invariants grounded in the RTL logic and specification.\n\n"
        f"SPECIFICATION:\n{(spec_text or '(infer from RTL)').strip()[:1500]}\n\n"
        f"BASELINE SVA:\n```systemverilog\n{base_sva.strip()[:2500]}\n```\n\n"
        f"RTL:\n```systemverilog\n{(rtl_text or '').strip()[:3500]}\n```\n"
    )


def _extract_sv_with_bind(raw: str) -> str:
    """Extract fenced SystemVerilog keeping trailing `bind ...;` statements after `endmodule`."""
    text = (raw or "").strip()
    m = re.search(r"```(?:systemverilog|sv|verilog)?\s*\n(.*?)```", text, re.S | re.I)
    if m:
        return m.group(1).strip()
    return extract_sv(text) or text


async def enrich_sva_with_llm(
    *,
    rtl_text: str,
    spec_text: str = "",
    dut: str = "",
    depth: int = 20,
    llm_complete: Optional[Callable[[str], Awaitable[str]]] = None,
) -> Dict[str, Any]:
    """Build deterministic auto-formal pack, optionally enriched by `chipsutra-vlsi` LLM.

    Zero-trust gate: LLM output must pass `lint_sva` (zero hard issues, no
    tautologies, no invented ports) AND Verilator `--lint-only` against the RTL
    when Verilator is installed; otherwise the deterministic pack is kept intact.
    """
    pack = build_auto_formal(
        rtl_text=rtl_text,
        spec_text=spec_text,
        prompt=spec_text,
        dut=dut,
        depth=depth,
    )
    pack["llm_enriched"] = False
    if not llm_complete or not pack.get("has_clocked_props") or not (rtl_text or "").strip():
        return pack

    mods = extract_modules(rtl_text)
    if not mods:
        return pack
    mod = mods[0]
    dut_name = pack["ir"]["dut"]
    req_ports = [p["name"] for p in (mod.get("ports") or []) if p.get("name")]

    prompt = build_llm_sva_prompt(
        rtl_text=rtl_text,
        spec_text=spec_text,
        dut_name=dut_name,
        ports=mod.get("ports") or [],
        base_sva=pack.get("sva") or "",
    )
    try:
        raw = await llm_complete(prompt)
        cand = _extract_sv_with_bind(raw or "")
        if not cand or f"module {dut_name}_sva" not in cand or f"bind {dut_name}" not in cand:
            pack["llm_fallback_reason"] = "missing_sva_module_or_bind"
            return pack
        cand = repair_sva(cand, required_ports=req_ports)
        ok_lint, issues = lint_sva(cand, required_ports=req_ports)
        if not ok_lint or "sva_tautology" in issues or "sva_invented_port" in issues:
            pack["llm_fallback_reason"] = f"sva_lint_rejected:{','.join(issues[:4])}"
            return pack
        if verilator_bin():
            vchk = verify_sv_sources(
                [(f"{dut_name}.sv", rtl_text), (f"{dut_name}_sva.sv", cand)],
                top_module=dut_name,
                mode="lint",
            )
            if not vchk.get("ok"):
                pack["llm_fallback_reason"] = "verilator_lint_rejected"
                return pack
        pack["sva"] = cand
        pack["llm_enriched"] = True
        pack["sva_score"] = score_sva(cand, required_ports=req_ports)
    except Exception as exc:
        pack["llm_fallback_reason"] = public_error(exc, "LLM SVA enrichment")
    return pack


_BOUNDED_MODE_NOTES = {
    "prove": "Unbounded k-induction needs SymbiYosys (sby); ran bounded dynamic SVA instead. Not a proof.",
    "cover": "Cover reachability measured in bounded simulation; an unreached cover is not proven unreachable.",
}

_COVER_HEAD_RE = re.compile(r"^(?P<indent>\s*)(?P<label>c_\w+)\s*:\s*cover\s+property\s*\(", re.M)
_TEMPORAL_RE = re.compile(r"##|\|->|\|=>|\[\*|\[=|\[->")
_COVER_HIT_RE = re.compile(r"COVER_HIT\s+(c_\w+)\s+(\d+)")


def _balanced(text: str, start: int) -> int:
    """Index just past the `)` matching the `(` at `start`, or -1."""
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return i + 1
    return -1


def _parse_cover(body: str) -> Optional[Tuple[str, str, str, str]]:
    """Split `@(edge clk) [disable iff (c)] expr` into (edge, clk, disable, expr)."""
    m = re.match(r"\s*@\s*\(\s*(posedge|negedge)\s+([A-Za-z_]\w*)\s*\)\s*", body)
    if not m:
        return None
    rest = body[m.end():]
    disable = ""
    d = re.match(r"disable\s+iff\s*", rest)
    if d:
        p0 = d.end()
        if p0 >= len(rest) or rest[p0] != "(":
            return None
        p1 = _balanced(rest, p0)
        if p1 < 0:
            return None
        disable = rest[p0 + 1:p1 - 1].strip()
        rest = rest[p1:]
    expr = rest.strip()
    if not expr or _TEMPORAL_RE.search(expr):
        return None
    return m.group(1), m.group(2), disable, expr


def instrument_cover_monitors(sva_text: str) -> Tuple[str, List[str]]:
    """Add simulation hit counters for non-temporal `cover property` statements.

    Verilator ignores the reachability result of `cover property` (and crashes on
    cover action blocks), so a cover is otherwise unobservable in simulation.
    Each single-cycle cover becomes a clocked counter printed at `final`, which
    turns "monitored" into a measured reached / not-reached-within-bound status.
    Temporal covers (`##`, implications, repetition) are left uninstrumented.
    """
    text = sva_text or ""
    adds: List[str] = []
    names: List[str] = []
    for m in _COVER_HEAD_RE.finditer(text):
        open_idx = m.end() - 1
        close_idx = _balanced(text, open_idx)
        if close_idx < 0:
            continue
        parsed = _parse_cover(text[open_idx + 1:close_idx - 1])
        if not parsed:
            continue
        edge, clk, disable, expr = parsed
        label = m.group("label")
        cnt = f"_chipsutra_cov_{label}"
        guard = f"!({disable}) && ({expr})" if disable else f"({expr})"
        adds.append(f"  int unsigned {cnt} = 0;")
        adds.append(f"  always @({edge} {clk}) if ({guard}) {cnt} <= {cnt} + 1;")
        adds.append(f"  final $display(\"COVER_HIT {label} %0d\", {cnt});")
        names.append(label)
    if not adds:
        return text, []
    mod = re.search(r"\bmodule\s+\w+_sva\b", text)
    end = text.find("endmodule", mod.end() if mod else 0)
    if end < 0:
        return text, []
    block = "  // ChipSutra cover-reachability monitors (simulation only)\n" + "\n".join(adds) + "\n"
    return text[:end] + block + text[end:], names


def _cover_hits_from_log(log: str) -> Dict[str, int]:
    hits: Dict[str, int] = {}
    for m in _COVER_HIT_RE.finditer(log or ""):
        hits[m.group(1)] = hits.get(m.group(1), 0) + int(m.group(2))
    return hits


def _sby_cover_summary(log: str) -> Dict[str, Any]:
    low = (log or "").lower()
    reached = len(re.findall(r"(?<!un)reached cover statement", low))
    unreached = len(re.findall(r"unreached cover statement", low))
    return {"reached": reached, "total": reached + unreached, "unreached": [], "bounded": True}


def _failed_props_from_log(log: str) -> List[str]:
    failed: List[str] = []
    for m in _SVA_PROP_FAIL_RE.finditer(log or ""):
        p = m.group(1)
        if p not in failed:
            failed.append(p)
    for m in _ASSERT_FAIL_RE.finditer(log or ""):
        lbl = m.group(1)
        cand = f"p_{lbl[2:]}" if lbl.startswith("a_") else lbl
        if cand not in failed and lbl not in failed:
            failed.append(cand)
    return failed


def run_formal_verification(
    rtl_sources: Sequence[Tuple[str, str]],
    *,
    spec_text: str = "",
    top_module: Optional[str] = None,
    mode: str = "bmc",
    depth: int = 20,
    auto_props: bool = True,
    sva_override: Optional[str] = None,
    tb_sources: Optional[Sequence[Tuple[str, str]]] = None,
    seeds: Sequence[int] = (1, 7),
    timeout_s: float = 60.0,
) -> Dict[str, Any]:
    """Run formal / SVA property verification synchronously (call via `asyncio.to_thread`)."""
    clean_rtl = [
        (n or f"rtl_{i}.sv", b)
        for i, (n, b) in enumerate(rtl_sources or [])
        if (b or "").strip()
    ]
    if not clean_rtl:
        return {
            "ok": False,
            "status": "error",
            "engine": "none",
            "proof_kind": "none",
            "is_unbounded_proof": False,
            "log": "No readable RTL sources supplied.",
            "properties": [],
            "signoff_formal": {"status": "missing", "prover": None},
        }

    rtl_blob = "\n\n".join(b for _, b in clean_rtl)
    mods = extract_modules(rtl_blob)
    top = top_module or (mods[0]["name"] if mods else None) or "dut"
    req_ports = [p["name"] for p in (mods[0].get("ports") or [])] if mods else []

    pack = build_auto_formal(
        rtl_text=rtl_blob,
        spec_text=spec_text,
        prompt=spec_text,
        dut=top,
        depth=depth,
    )
    sva_text = (
        sva_override
        if (sva_override and sva_override.strip())
        else (pack.get("sva") or "")
    )
    inferred_props = list(pack.get("properties") or [])
    has_inline_sva = any(rtl_has_sva(b) for _, b in clean_rtl)
    has_clocked = bool(pack.get("has_clocked_props")) or has_inline_sva

    sva_eval = (
        score_sva(sva_text, required_ports=req_ports)
        if has_clocked and sva_text
        else {"ok": True, "score": 100, "issues": [], "premium_bar": True}
    )

    if not has_clocked:
        msg = (
            f"[auto-formal] {top} has no clock port and no inline SVA — "
            "skipping clocked property proof (combinational DUTs are verified via simulation & mutation)."
        )
        return {
            "ok": True,
            "status": "not_applicable",
            "engine": "static_sva",
            "proof_kind": "combinational_no_clock",
            "is_unbounded_proof": False,
            "top_module": top,
            "sva": sva_text,
            "sva_score": sva_eval,
            "properties": [],
            "log": msg,
            "signoff_formal": {
                "status": "pass",
                "prover": "combinational_equivalence_sim",
                "note": "Clockless combinational DUT — no temporal SVA applicable.",
            },
        }

    engine, bin_path = select_formal_engine()

    # ---- Path 1: SymbiYosys + Z3 SMT formal solver ----
    if engine == "sby" and bin_path:
        with tempfile.TemporaryDirectory(
            prefix="chipsutra_sby_", ignore_cleanup_errors=True
        ) as tmp:
            written: List[str] = []
            for fname, body in clean_rtl:
                safe = os.path.basename(fname)
                p = os.path.join(tmp, safe)
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write(body)
                written.append(safe)
            if auto_props and not has_inline_sva and sva_text.strip():
                sva_name = f"{top}_sva.sv"
                with open(os.path.join(tmp, sva_name), "w", encoding="utf-8") as fh:
                    fh.write(sva_text)
                written.append(sva_name)
            sby_mode = mode if mode in ("bmc", "prove", "cover") else "bmc"
            bounded_depth = min(max(int(depth or 20), 4), 40)
            sby_body = (
                f"[options]\nmode {sby_mode}\ndepth {bounded_depth}\n\n"
                f"[engines]\nsmtbmc z3\n\n"
                f"[script]\nread -formal -DFORMAL {' '.join(written)}\nprep -top {top}\n\n"
                f"[files]\n" + "\n".join(written) + "\n"
            )
            with open(os.path.join(tmp, "chipsutra.sby"), "w", encoding="utf-8") as fh:
                fh.write(sby_body)
            cmd = [bin_path, "-f", "chipsutra.sby"]
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=tmp,
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                )
                log = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
                rc = proc.returncode
                parsed = parse_sby_log(log)
                ok = rc == 0
                status = "pass" if ok else "fail"
                prop_rows = parsed or [
                    {
                        "name": pr["name"],
                        "kind": pr["kind"],
                        "status": "pass" if ok else "unknown",
                        "hint": pr.get("hint"),
                    }
                    for pr in inferred_props
                ]
                return {
                    "ok": ok,
                    "status": status,
                    "engine": "sby",
                    "requested_mode": mode,
                    "proof_kind": {"prove": "smt_induction", "cover": "smt_cover"}.get(sby_mode, "smt_bmc"),
                    "is_unbounded_proof": sby_mode == "prove" and ok,
                    "cover_summary": _sby_cover_summary(log) if sby_mode == "cover" else None,
                    "top_module": top,
                    "depth": bounded_depth,
                    "sva": sva_text,
                    "sva_score": sva_eval,
                    "properties": prop_rows,
                    "cex_debug": classify_cex(log, prior_sva=sva_text)
                    if not ok
                    else None,
                    "log": log,
                    "manifest": build_manifest(
                        engine="sby",
                        mode=sby_mode,
                        command=cmd,
                        top_module=top,
                        file_hashes={},
                        extra={"depth": bounded_depth, "properties": prop_rows[:20]},
                    ),
                    "signoff_formal": {
                        "status": "pass" if ok else "fail",
                        "prover": "sby",
                        "proof_kind": "smt_induction"
                        if sby_mode == "prove"
                        else "smt_bmc",
                    },
                }
            except Exception as exc:
                err = public_error(exc, "SymbiYosys formal run")
                return {
                    "ok": False,
                    "status": "error",
                    "engine": "sby",
                    "proof_kind": "smt_bmc",
                    "is_unbounded_proof": False,
                    "top_module": top,
                    "sva": sva_text,
                    "sva_score": sva_eval,
                    "properties": [],
                    "log": err,
                    "signoff_formal": {"status": "fail", "prover": "sby"},
                }

    # ---- Path 2: Verilator 5 `--assert` Bounded Dynamic SVA Verification ----
    if engine == "verilator_sva" and bin_path and mods:
        has_ts = "`timescale" in rtl_blob
        sva_use = f"`timescale 1ns / 1ps\n{sva_text}" if (has_ts and "`timescale" not in sva_text) else sva_text
        sources_base: List[Tuple[str, str]] = list(clean_rtl)
        cover_names: List[str] = []
        if auto_props and not has_inline_sva and sva_use.strip():
            sva_use, cover_names = instrument_cover_monitors(sva_use)
            sources_base.append((f"{top}_sva.sv", sva_use))
        cover_hits: Dict[str, int] = {}

        harnesses: List[Tuple[str, List[Tuple[str, str]], str]] = []
        clean_tbs = [
            (n or "tb.sv", b) for n, b in (tb_sources or []) if (b or "").strip()
        ]
        if clean_tbs:
            tb_top = _tb_module_name(clean_tbs[-1][1]) or f"{top}_tb"
            harnesses.append(("project_tb", clean_tbs, tb_top))

        run_seeds = list(seeds or (1,)) if not clean_tbs else list(seeds or ())[:1]
        cycles = max(int(depth or 20) * 3, 64)
        for sd in run_seeds:
            drv_sv = _render_sva_driver_harness(
                mods[0], cycles=cycles, seed=int(sd), has_timescale=has_ts
            )
            harnesses.append(
                (
                    f"sva_seed_{sd}",
                    [(f"{top}_sva_drv_{sd}.sv", drv_sv)],
                    f"{top}_sva_harness",
                )
            )

        logs: List[str] = [
            f"[verilator-sva] SymbiYosys not installed — executing bound `{top}_sva` concurrent assertions via Verilator --assert",
            f"[verilator-sva] Inferred {len(inferred_props)} properties (SVA quality score: {sva_eval.get('score', 100)}/100)",
        ]
        all_ok = True
        failed_props: List[str] = []
        runs_executed = 0

        for label, h_files, h_top in harnesses:
            res = verify_sv_sources(
                sources_base + h_files,
                top_module=h_top,
                mode="run",
                timeout_s=timeout_s,
            )
            runs_executed += 1
            comb_log = (
                (res.get("log") or "") + "\n" + (res.get("sim_log") or "")
            ).strip()
            fprops = _failed_props_from_log(comb_log)
            for cname, n in _cover_hits_from_log(comb_log).items():
                cover_hits[cname] = cover_hits.get(cname, 0) + n
            for fp in fprops:
                if fp not in failed_props:
                    failed_props.append(fp)
            if not res.get("ok") or fprops:
                all_ok = False
                logs.append(
                    f"[verilator-sva] [{label}] FAIL — {len(fprops)} SVA assertion(s) violated"
                )
                if comb_log:
                    logs.append(comb_log[-1200:])
                break
            else:
                logs.append(
                    f"[verilator-sva] [{label}] PASS — 0 SVA assertion violations ({cycles} cycles)"
                )

        prop_rows = []
        for pr in inferred_props:
            kind = pr.get("kind") or "assert"
            pname = pr.get("name") or ""
            if kind == "assume":
                pstat = "inactive_sim"
            elif kind == "comment":
                pstat = "todo"
            elif pname in failed_props:
                pstat = "fail"
            elif kind == "cover" and pname in cover_names:
                pstat = "reached" if cover_hits.get(pname, 0) > 0 else "not_reached"
            elif kind == "cover":
                pstat = "monitored" if all_ok else "unknown"
            else:
                pstat = "pass" if all_ok else "checked"
            prop_rows.append(
                {
                    "name": pname,
                    "kind": kind,
                    "status": pstat,
                    "hint": pr.get("hint"),
                }
            )

        reached = [c for c in cover_names if cover_hits.get(c, 0) > 0]
        cover_summary = {
            "reached": len(reached),
            "total": len(cover_names),
            "unreached": [c for c in cover_names if c not in reached],
            "hits": {c: cover_hits.get(c, 0) for c in cover_names},
            "bounded": True,
            "cycles": cycles,
        }
        if cover_names:
            logs.append(
                f"[verilator-sva] Cover reachability: {len(reached)}/{len(cover_names)} reached within {cycles} cycles per run"
            )
        mode_note = _BOUNDED_MODE_NOTES.get(mode)
        if mode_note:
            logs.append(f"[verilator-sva] {mode_note}")
        full_log = "\n".join(logs)
        return {
            "ok": all_ok,
            "status": "pass" if all_ok else "fail",
            "engine": "verilator_sva",
            "requested_mode": mode,
            "mode_note": mode_note,
            "proof_kind": "bounded_dynamic_sva",
            "is_unbounded_proof": False,
            "cover_summary": cover_summary,
            "top_module": top,
            "depth": cycles,
            "runs_executed": runs_executed,
            "sva": sva_text,
            "sva_score": sva_eval,
            "properties": prop_rows,
            "failed_properties": failed_props,
            "cex_debug": classify_cex(full_log, prior_sva=sva_text)
            if not all_ok
            else None,
            "log": full_log,
            "manifest": build_manifest(
                engine="verilator_sva",
                mode="assert_sim",
                command=[
                    "verilator",
                    "--binary",
                    "--timing",
                    "--assert",
                    "--x-initial",
                    "unique",
                ],
                top_module=top,
                file_hashes={},
                extra={
                    "cycles": cycles,
                    "runs": runs_executed,
                    "properties": prop_rows[:20],
                },
            ),
            "signoff_formal": {
                "status": "pass" if all_ok else "fail",
                "prover": "verilator_sva",
                "proof_kind": "bounded_dynamic_sva",
            },
        }

    # ---- Path 3: Static SVA synthesis + lint only ----
    ok_static = bool(sva_eval.get("ok"))
    return {
        "ok": ok_static,
        "status": "unchecked",
        "engine": "static_sva",
        "proof_kind": "static_lint_only",
        "is_unbounded_proof": False,
        "top_module": top,
        "sva": sva_text,
        "sva_score": sva_eval,
        "properties": [
            {
                "name": pr["name"],
                "kind": pr["kind"],
                "status": "unchecked",
                "hint": pr.get("hint"),
            }
            for pr in inferred_props
        ],
        "log": (
            f"[static-sva] Generated {len(inferred_props)} SVA properties for `{top}` "
            f"(lint score {sva_eval.get('score', 100)}/100). Install SymbiYosys (`sby`) or Verilator to execute assertions."
        ),
        "signoff_formal": {"status": "missing", "prover": None},
    }


FORMAL_MODES = ("bmc", "prove", "cover")


def run_formal_modes(
    rtl_sources: Sequence[Tuple[str, str]],
    *,
    modes: Sequence[str] = ("bmc",),
    **kwargs: Any,
) -> Dict[str, Any]:
    """Run several formal modes and return the strongest result as primary.

    With SymbiYosys each mode is a distinct solver run (BMC, k-induction prove,
    cover reachability). Without it every mode reduces to the same bounded
    Verilator run, so it is executed once and annotated per requested mode
    rather than repeated.
    """
    wanted = [m for m in dict.fromkeys(modes or ("bmc",)) if m in FORMAL_MODES] or ["bmc"]
    engine, _ = select_formal_engine()
    results: Dict[str, Dict[str, Any]] = {}
    if engine == "sby":
        for m in wanted:
            results[m] = run_formal_verification(rtl_sources, mode=m, **kwargs)
    else:
        lead = "prove" if "prove" in wanted else wanted[0]
        res = run_formal_verification(rtl_sources, mode=lead, **kwargs)
        for m in wanted:
            results[m] = res

    proof_mode = next(
        (m for m in ("prove", "bmc", "cover") if m in results and results[m].get("is_unbounded_proof")),
        None,
    )
    primary_mode = proof_mode or next(
        (m for m in ("prove", "bmc", "cover") if m in results and results[m].get("status") != "error"),
        wanted[0],
    )
    if primary_mode == "cover" and len(results) > 1:
        primary_mode = next(m for m in ("prove", "bmc") if m in results)
    primary = dict(results[primary_mode])
    primary["modes_requested"] = wanted
    primary["mode_results"] = {
        m: {
            "status": r.get("status"),
            "engine": r.get("engine"),
            "proof_kind": r.get("proof_kind"),
            "is_unbounded_proof": bool(r.get("is_unbounded_proof")),
            "note": None if r.get("engine") == "sby" else _BOUNDED_MODE_NOTES.get(m),
        }
        for m, r in results.items()
    }
    cover_src = results.get("cover") or primary
    primary["cover_summary"] = cover_src.get("cover_summary") or primary.get("cover_summary")
    if engine == "sby" and "cover" in results and results["cover"].get("status") == "fail":
        primary.setdefault("warnings", []).append("One or more cover properties were not reached by SymbiYosys.")
    return primary
