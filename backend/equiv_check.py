"""RTL-vs-RTL equivalence checking (ECO, refactor, re-pipelining review).

Engines in priority order, each labeled with exactly what it proves:

1. ``eqy`` (Yosys EQY): partition-based formal LEC. A proof.
2. ``yosys_sat``: flattened miter + SAT. Combinational: complete proof.
   Sequential: temporal induction from an all-zero initial state; a proof only
   when induction closes, otherwise reported as bounded/inconclusive.
3. ``verilator_exhaustive``: combinational designs with a small input space;
   every vector compared between the two designs. A proof for that space.
4. ``verilator_lockstep``: both designs simulated side by side on shared
   random stimulus across seeds. Finds divergence; never claims equivalence.

The revised design's modules are renamed with a suffix so both copies can be
elaborated in one simulation. None of these engines is a commercial LEC tool of
record (Formality / Conformal); results say so.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.errors import public_error
from core.sv import port_bits, sv_type
from core.toolchain import find_tool
from dv_verify import verilator_bin, verify_sv_sources
from exhaustive_tb import DEFAULT_MAX_BITS, exhaustive_applicability, run_exhaustive, with_timescale
from rtl_ports import extract_modules
from tb_skeleton import classify_ports
from yosys_flow import eqy_config, parse_eqy_log, quote_ys

REV_SUFFIX = "__rev"
_MODULE_RE = re.compile(r"^\s*module\s+(?:automatic\s+|static\s+)?([A-Za-z_]\w*)", re.M)
_DIVERGE_RE = re.compile(r"FAIL: (?:equivalence divergence|exhaustive vector)[^\n]*")
_SEQ_RE = re.compile(r"\b(posedge|negedge)\b")
_PRINT_LIMIT = 8


def module_names(text: str) -> List[str]:
    return _MODULE_RE.findall(text or "")


def rename_modules(
    sources: Sequence[Tuple[str, str]], suffix: str = REV_SUFFIX
) -> Tuple[List[Tuple[str, str]], Dict[str, str]]:
    """Rename every module declared in `sources` (and its instantiations)."""
    names: List[str] = []
    for _n, body in sources:
        for m in module_names(body):
            if m not in names:
                names.append(m)
    mapping = {n: f"{n}{suffix}" for n in names}
    if not mapping:
        return list(sources), mapping
    pat = re.compile(r"\b(" + "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True)) + r")\b")
    out = [
        (f"{os.path.splitext(os.path.basename(n))[0]}{suffix}.sv", pat.sub(lambda m: mapping[m.group(1)], body))
        for n, body in sources
    ]
    return out, mapping


def _find_module(sources: Sequence[Tuple[str, str]], top: Optional[str]) -> Optional[dict]:
    mods = extract_modules("\n\n".join(b for _, b in sources))
    if not mods:
        return None
    if top:
        for m in mods:
            if m.get("name") == top:
                return m
        return None
    return mods[0]


def compare_interfaces(gold: dict, gate: dict) -> Dict[str, Any]:
    """Ports must match by name, direction and width for outputs to be comparable."""
    gp = {p["name"]: p for p in (gold.get("ports") or []) if p.get("name")}
    rp = {p["name"]: p for p in (gate.get("ports") or []) if p.get("name")}
    issues: List[str] = []
    for n in gp:
        if n not in rp:
            issues.append(f"port `{n}` missing in revised design")
            continue
        gd = (gp[n].get("direction") or "").lower()
        rd = (rp[n].get("direction") or "").lower()
        if gd != rd:
            issues.append(f"port `{n}` direction {gd} vs {rd}")
        if port_bits(gp[n]) != port_bits(rp[n]):
            issues.append(f"port `{n}` width {port_bits(gp[n])} vs {port_bits(rp[n])}")
    for n in rp:
        if n not in gp:
            issues.append(f"port `{n}` only in revised design")
    return {"ok": not issues, "issues": issues}


def yosys_miter_script(
    top: str,
    gold_files: Sequence[str],
    gate_files: Sequence[str],
    *,
    sequential: bool,
    depth: int = 20,
) -> str:
    gold = " ".join(quote_ys(f) for f in gold_files)
    gate = " ".join(quote_ys(f) for f in gate_files)
    if sequential:
        sat = (
            f"sat -verify -prove trigger 0 -tempinduct -set-init-zero "
            f"-maxsteps {max(1, int(depth))} -show-ports miter"
        )
    else:
        sat = "sat -verify -prove trigger 0 -show-ports miter"
    return "\n".join(
        [
            f"read_verilog -sv {gold}",
            f"hierarchy -check -top {top}",
            "proc; flatten; opt_clean",
            f"rename {top} gold",
            "design -stash gold",
            f"read_verilog -sv {gate}",
            f"hierarchy -check -top {top}",
            "proc; flatten; opt_clean",
            f"rename {top} gate",
            "design -stash gate",
            "design -copy-from gold -as gold gold",
            "design -copy-from gate -as gate gate",
            "miter -equiv -flatten -make_outputs -ignore_gold_x gold gate miter",
            "hierarchy -top miter",
            sat,
        ]
    ) + "\n"


def parse_yosys_sat_log(log: str, *, sequential: bool) -> Dict[str, Any]:
    low = (log or "").lower()
    if "error:" in low and "sat" not in low:
        return {"status": "error", "is_proof": False}
    if sequential:
        if "induction step proven" in low or ("success!" in low and "failed" not in low):
            return {"status": "equivalent", "is_proof": True}
        if "base case" in low and "fail" in low:
            return {"status": "not_equivalent", "is_proof": False}
        if "maximum number of time steps" in low or "induction" in low:
            return {"status": "no_divergence_found", "is_proof": False}
    else:
        if "success!" in low:
            return {"status": "equivalent", "is_proof": True}
        if "model found" in low and "fail" in low:
            return {"status": "not_equivalent", "is_proof": False}
    return {"status": "error", "is_proof": False}


def _rand_expr(bits: int) -> str:
    if bits <= 32:
        return f"{bits}'($urandom())"
    words = (bits + 31) // 32
    return f"{bits}'({{{', '.join(['$urandom()'] * words)}}})"


def render_lockstep_harness(
    gold: dict,
    *,
    rev_top: str,
    cycles: int = 256,
    seed: int = 1,
) -> str:
    """Shared-stimulus side-by-side harness comparing every output each cycle."""
    top = gold.get("name") or "dut"
    ports = [p for p in (gold.get("ports") or []) if p.get("name")]
    roles = classify_ports(ports)
    clk, rst = roles["clk"], roles["rst"]
    stim = [p for p in roles["inputs"] if p.get("name")]
    outs = [p for p in roles["outputs"] if p.get("name")]
    lines: List[str] = [
        "// ChipSutra equivalence lockstep harness (shared stimulus, compares every output)",
        "`timescale 1ns / 1ps",
        f"module {top}_equiv_tb;",
    ]
    for p in ([clk] if clk else []) + ([rst] if rst else []) + stim:
        lines.append(f"  {sv_type(p.get('width') or '', p)} {p['name']};")
    for p in outs:
        t = sv_type(p.get("width") or "", p)
        lines.append(f"  {t} g_{p['name']};")
        lines.append(f"  {t} r_{p['name']};")
    lines += ["  int unsigned errors = 0;", "  int unsigned compared = 0;", "  bit cmp_en = 1'b0;"]

    def _inst(mod_name: str, inst: str, pre: str) -> str:
        conns = ",\n".join(
            f"    .{p['name']}({pre + p['name'] if p in outs else p['name']})" for p in ports
        )
        return f"  {mod_name} {inst} (\n{conns}\n  );"

    lines.append(_inst(top, "u_gold", "g_"))
    lines.append(_inst(rev_top, "u_rev", "r_"))
    g_cat = "{" + ", ".join("g_" + p["name"] for p in outs) + "}"
    r_cat = "{" + ", ".join("r_" + p["name"] for p in outs) + "}"
    drive = [f"      {p['name']} = {_rand_expr(max(1, port_bits(p)))};" for p in stim]
    compare = [
        f"      if (cmp_en && ({g_cat} !== {r_cat})) begin",
        "        errors++;",
        f"        if (errors <= {_PRINT_LIMIT}) $display(\"FAIL: equivalence divergence at step %0d: gold=%0h rev=%0h\", compared, {g_cat}, {r_cat});",
        "      end",
        "      if (cmp_en) compared++;",
    ]
    if clk:
        lines.append(f"  always #5 {clk['name']} = ~{clk['name']};")
    lines += ["", "  initial begin", f"    void'($urandom({int(seed)}));"]
    lines += [f"    {p['name']} = '0;" for p in stim]
    half = max(4, cycles // 2)
    if clk:
        c = clk["name"]
        lines.append(f"    {c} = 1'b0;")
        if rst:
            r = rst["name"]
            on, off = ("1'b0", "1'b1") if roles["active_low_reset"] else ("1'b1", "1'b0")
            lines += [f"    {r} = {on};", f"    repeat (4) @(negedge {c});", f"    {r} = {off};"]
        lines += [f"    @(negedge {c});", "    cmp_en = 1'b1;"]
        body = [f"      @(negedge {c});"] + compare + drive
        lines += [f"    repeat ({half}) begin"] + body + ["    end"]
        if rst:
            lines += [
                "    cmp_en = 1'b0;",
                f"    {r} = {on};",
                f"    repeat (2) @(negedge {c});",
                f"    {r} = {off};",
                f"    @(negedge {c});",
                "    cmp_en = 1'b1;",
            ]
        lines += [f"    repeat ({half}) begin"] + body + ["    end"]
    else:
        lines += ["    cmp_en = 1'b1;", f"    repeat ({cycles}) begin"] + drive + ["      #1;"] + compare + ["    end"]
    lines += [
        "    if (errors == 0)",
        "      $display(\"PASS: lockstep %0d steps, outputs identical\", compared);",
        "    else",
        "      $display(\"FAIL: equivalence %0d divergent steps of %0d\", errors, compared);",
        "    $finish;",
        "  end",
        "endmodule",
        "",
    ]
    return "\n".join(lines)


def select_equiv_engine() -> Tuple[str, Optional[str]]:
    eqy, yosys = find_tool("eqy"), find_tool("yosys")
    if eqy and yosys:
        return "eqy", eqy
    if yosys:
        return "yosys_sat", yosys
    vbin = verilator_bin()
    if vbin:
        return "verilator", vbin
    return "none", None


def _write(tmp: str, sub: str, sources: Sequence[Tuple[str, str]]) -> List[str]:
    os.makedirs(os.path.join(tmp, sub), exist_ok=True)
    rels: List[str] = []
    for i, (n, body) in enumerate(sources):
        base = os.path.basename(n or f"src_{i}.sv") or f"src_{i}.sv"
        rel = f"{sub}/{base}"
        with open(os.path.join(tmp, rel), "w", encoding="utf-8") as fh:
            fh.write(body)
        rels.append(rel)
    return rels


def _run_tool(cmd: List[str], cwd: str, timeout_s: float) -> Tuple[int, str]:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout_s)
    return proc.returncode, ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()


def run_equivalence(
    gold_sources: Sequence[Tuple[str, str]],
    gate_sources: Sequence[Tuple[str, str]],
    *,
    top: Optional[str] = None,
    depth: int = 20,
    cycles: int = 256,
    seeds: Sequence[int] = (1, 7, 13),
    max_exhaustive_bits: int = DEFAULT_MAX_BITS,
    timeout_s: float = 120.0,
    engine: Optional[str] = None,
) -> Dict[str, Any]:
    """Compare golden vs revised RTL (synchronous; call via `asyncio.to_thread`)."""
    gold_src = [(n or f"gold_{i}.sv", b) for i, (n, b) in enumerate(gold_sources or []) if (b or "").strip()]
    gate_src = [(n or f"gate_{i}.sv", b) for i, (n, b) in enumerate(gate_sources or []) if (b or "").strip()]
    base: Dict[str, Any] = {
        "engine": "none",
        "proof_kind": "none",
        "is_proof": False,
        "is_tool_of_record": False,
        "counterexample": [],
        "log": "",
    }
    if not gold_src or not gate_src:
        return {**base, "ok": False, "status": "error", "log": "Both golden and revised RTL are required."}

    gold_mod = _find_module(gold_src, top)
    gate_mod = _find_module(gate_src, top or (gold_mod or {}).get("name"))
    if not gold_mod or not gate_mod:
        return {
            **base,
            "ok": False,
            "status": "error",
            "log": f"Top module `{top or '?'}` not found in both designs.",
        }
    top_name = gold_mod.get("name") or "dut"
    iface = compare_interfaces(gold_mod, gate_mod)
    base.update({"top": top_name, "interface": iface})
    if not iface["ok"]:
        return {
            **base,
            "ok": False,
            "status": "interface_mismatch",
            "log": "Interfaces differ; outputs cannot be compared:\n" + "\n".join(iface["issues"]),
        }

    gold_blob = "\n".join(b for _, b in gold_src)
    gate_blob = "\n".join(b for _, b in gate_src)
    roles = classify_ports(gold_mod.get("ports") or [])
    sequential = roles["clk"] is not None or bool(_SEQ_RE.search(gold_blob + gate_blob))
    base["sequential"] = sequential

    if engine:
        eng = engine
        bin_path = {
            "eqy": find_tool("eqy") if find_tool("yosys") else None,
            "yosys_sat": find_tool("yosys"),
            "verilator": verilator_bin(),
        }.get(engine)
    else:
        eng, bin_path = select_equiv_engine()

    if eng == "eqy" and bin_path:
        with tempfile.TemporaryDirectory(prefix="chipsutra_eqy_", ignore_cleanup_errors=True) as tmp:
            g_rel = _write(tmp, "gold", gold_src)
            r_rel = _write(tmp, "gate", gate_src)
            with open(os.path.join(tmp, "chipsutra.eqy"), "w", encoding="utf-8") as fh:
                fh.write(eqy_config(top_name, g_rel, r_rel))
            try:
                rc, log = _run_tool([bin_path, "-f", "chipsutra.eqy"], tmp, timeout_s)
            except Exception as exc:
                return {**base, "ok": False, "status": "error", "engine": "eqy", "log": public_error(exc, "eqy")}
        parsed = parse_eqy_log(log)
        equiv = rc == 0 and parsed.get("equivalence") == "pass"
        return {
            **base,
            "ok": equiv,
            "status": "equivalent" if equiv else "not_equivalent",
            "engine": "eqy",
            "proof_kind": "formal_lec_partitioned",
            "is_proof": equiv,
            "log": log[-6000:],
        }

    if eng == "yosys_sat" and bin_path:
        with tempfile.TemporaryDirectory(prefix="chipsutra_yeq_", ignore_cleanup_errors=True) as tmp:
            g_rel = _write(tmp, "gold", gold_src)
            r_rel = _write(tmp, "gate", gate_src)
            script = yosys_miter_script(top_name, g_rel, r_rel, sequential=sequential, depth=depth)
            with open(os.path.join(tmp, "miter.ys"), "w", encoding="utf-8") as fh:
                fh.write(script)
            try:
                rc, log = _run_tool([bin_path, "-q", "-l", "miter.log", "-s", "miter.ys"], tmp, timeout_s)
                log_path = os.path.join(tmp, "miter.log")
                if os.path.exists(log_path):
                    with open(log_path, encoding="utf-8", errors="replace") as fh:
                        log = fh.read() + "\n" + log
            except Exception as exc:
                return {**base, "ok": False, "status": "error", "engine": "yosys_sat", "log": public_error(exc, "Yosys")}
        parsed = parse_yosys_sat_log(log, sequential=sequential)
        status = parsed["status"]
        if rc != 0 and status == "equivalent":
            status = "error"
        return {
            **base,
            "ok": status in ("equivalent", "no_divergence_found"),
            "status": status,
            "engine": "yosys_sat",
            "proof_kind": "sat_temporal_induction" if sequential else "sat_combinational",
            "is_proof": status == "equivalent",
            "bound": {"max_steps": int(depth), "initial_state": "all_zero"} if sequential else None,
            "log": log[-6000:],
        }

    if eng != "verilator" or not bin_path:
        return {**base, "ok": None, "status": "skipped", "log": "No equivalence engine (eqy, Yosys or Verilator) on PATH."}

    rev_sources, mapping = rename_modules(gate_src)
    rev_top = mapping.get(top_name, f"{top_name}{REV_SUFFIX}")

    exh = exhaustive_applicability(gold_mod, rtl_text=gold_blob + gate_blob, max_bits=max_exhaustive_bits)
    if exh["applicable"]:
        res = run_exhaustive(
            gold_src,
            gold_mod,
            reference_sources=rev_sources,
            reference_top=rev_top,
            max_bits=max_exhaustive_bits,
            timeout_s=timeout_s,
        )
        status = (
            "equivalent" if res.get("ok")
            else "not_equivalent" if res.get("status") == "fail"
            else "error"
        )
        return {
            **base,
            "ok": bool(res.get("ok")),
            "status": status,
            "engine": "verilator_exhaustive",
            "proof_kind": "exhaustive_input_enumeration",
            "is_proof": bool(res.get("ok")),
            "bound": {"vectors": exh["vectors"], "input_bits": exh["input_bits"]},
            "counterexample": res.get("failures") or [],
            "log": res.get("log") or "",
        }

    no_reset = sequential and roles["rst"] is None
    logs: List[str] = []
    divergences: List[str] = []
    runs = 0
    status = "no_divergence_found"
    for sd in list(seeds or (1,))[:6]:
        harness = render_lockstep_harness(gold_mod, rev_top=rev_top, cycles=int(cycles), seed=int(sd))
        srcs = with_timescale(list(gold_src) + rev_sources) + [(f"{top_name}_equiv_tb.sv", harness)]
        r = verify_sv_sources(
            srcs, top_module=f"{top_name}_equiv_tb", mode="run", timeout_s=timeout_s, zero_init=no_reset
        )
        runs += 1
        out_log = ((r.get("sim_log") or "") + "\n" + (r.get("log") or "")).strip()
        found = _DIVERGE_RE.findall(out_log)
        if r.get("ok"):
            logs.append(f"[lockstep seed={sd}] PASS: {cycles} steps, outputs identical")
            continue
        if found:
            status = "not_equivalent"
            divergences = found[:_PRINT_LIMIT]
            logs.append(f"[lockstep seed={sd}] FAIL: divergence found")
            logs.append(out_log[-1500:])
            break
        status = "error"
        logs.append(f"[lockstep seed={sd}] build/sim error")
        logs.append(out_log[-1500:])
        break
    note = (
        "Bounded random lockstep simulation: no divergence was observed, which is evidence, not a proof of equivalence."
        if status == "no_divergence_found"
        else ""
    )
    if no_reset:
        note = (note + " Design has no reset; both copies started from all-zero register state.").strip()
    return {
        **base,
        "ok": status == "no_divergence_found",
        "status": status,
        "engine": "verilator_lockstep",
        "proof_kind": "random_lockstep_simulation",
        "is_proof": False,
        "bound": {"seeds": runs, "steps_per_seed": int(cycles)},
        "counterexample": divergences,
        "note": note,
        "log": "\n".join(logs)[-6000:],
    }
