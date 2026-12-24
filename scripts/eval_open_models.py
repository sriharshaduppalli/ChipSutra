#!/usr/bin/env python3
"""3-stage open-model comparison harness for ChipSutra (real measurements only).

Compares ChipSutra Agentic against any raw Ollama or OpenAI-compatible open model
strictly across:
  1. Spec Parsing  (contract ports, clock/reset honesty, Spec-KG, invariants, latency)
  2. RTL Generation (Verilator -Wall lint pass, warnings, contract match, latency, LLM calls)
  3. TB Generation  (oracle isolation, self-checking scoreboard, latency, LLM calls)

Honesty rules:
  - Never fabricates or estimates scores.
  - Unreachable models are recorded as `status: "skipped"`.
  - Uses pure stdlib; auto-detects native `verilator` or `wsl verilator`.

Examples:
  # Measure ChipSutra baseline only (0 LLM tokens):
  python scripts/eval_open_models.py

  # Compare ChipSutra vs. local Ollama open models:
  python scripts/eval_open_models.py \
    --ollama-url http://localhost:11434 \
    --models chipsutra-vlsi:3b,qwen2.5-coder:7b,deepseek-coder:6.7b \
    --out benchmarks/open_models_latest.json
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from dv.contract import contract_from_spec
from rtlgen import check_rtl, match_block_rtl_template
from spec_kg import build_spec_kg, spec_kg_summary
from tb_lint import extract_sv
from tb_skeleton import render_class_sv_tb
from tb_spec_fill import detect_spec_invariants, render_spec_invariant_sva

# Standard 3-stage comparison corpus (mix of known templates + novel blocks)
SPECS: List[Dict[str, str]] = [
    {
        "id": "counter_en",
        "kind": "template",
        "text": (
            "# counter_en: 4-bit enabled synchronous counter\n"
            "Ports:\n"
            "- clk: input, 1-bit clock\n"
            "- rst_n: input, 1-bit active-low synchronous reset\n"
            "- enable: input, 1-bit\n"
            "- count: output, 4-bit\n"
            "Requirements:\n"
            "1. count is 0 after reset (rst_n == 0).\n"
            "2. On each rising edge of clk when enable == 1, count increments by 1.\n"
        ),
    },
    {
        "id": "sat_add",
        "kind": "template",
        "text": (
            "# sat_add: 8-bit combinational saturating adder\n"
            "Ports:\n"
            "- a: input, 8-bit\n"
            "- b: input, 8-bit\n"
            "- sum: output, 8-bit\n"
            "- sat: output, 1-bit\n"
            "Requirements:\n"
            "1. Combinational saturating adder: clamp sum to 8'hFF on unsigned overflow.\n"
            "2. sat is 1 when a + b overflows 8 bits, else 0.\n"
        ),
    },
    {
        "id": "mux2",
        "kind": "template",
        "text": (
            "# mux2: 8-bit combinational 2:1 multiplexer\n"
            "Ports:\n"
            "- a: input, 8-bit\n"
            "- b: input, 8-bit\n"
            "- sel: input, 1-bit\n"
            "- y: output, 8-bit\n"
            "Requirements:\n"
            "1. 2:1 mux: y = sel ? b : a.\n"
        ),
    },
    {
        "id": "fsm_onehot_ctrl",
        "kind": "novel",
        "text": (
            "# fsm_onehot_ctrl: 4-state one-hot FSM controller\n"
            "Ports:\n"
            "- clk: input, 1-bit clock\n"
            "- rst_n: input, 1-bit active-low synchronous reset\n"
            "- start: input, 1-bit\n"
            "- state: output, 4-bit\n"
            "Requirements:\n"
            "1. State encoding is one-hot across 4 states.\n"
            "2. On reset, state returns to 4'b0001.\n"
        ),
    },
    {
        "id": "crc8_gen",
        "kind": "novel",
        "text": (
            "# crc8_gen: CRC-8 generator with polynomial 0x07\n"
            "Ports:\n"
            "- clk: input, 1-bit clock\n"
            "- rst_n: input, 1-bit active-low synchronous reset\n"
            "- data_in: input, 8-bit\n"
            "- valid_out: output, 1-bit\n"
            "- crc_out: output, 8-bit\n"
            "Requirements:\n"
            "1. Compute CRC-8 with polynomial 0x07.\n"
            "2. Assert valid_out when crc_out is valid.\n"
        ),
    },
]


def _detect_verilator() -> Optional[Tuple[List[str], bool]]:
    """Return (command_prefix, use_wsl) or None if Verilator is unavailable."""
    if shutil.which("verilator"):
        return (["verilator"], False)
    if os.name == "nt" and shutil.which("wsl"):
        try:
            r = subprocess.run(["wsl", "which", "verilator"], capture_output=True, text=True, timeout=5)
            if r.returncode == 0 and r.stdout.strip():
                return (["wsl", "verilator"], True)
        except Exception:
            pass
    return None


def _to_wsl(p: str) -> str:
    p = p.replace("\\", "/")
    if len(p) >= 2 and p[1] == ":":
        return f"/mnt/{p[0].lower()}{p[2:]}"
    return p


def _lint_sv(sv_text: str, name: str, verilator_cfg: Optional[Tuple[List[str], bool]]) -> Dict[str, Any]:
    if not verilator_cfg:
        return {"ok": None, "skipped": True, "errors": [], "warnings": []}
    cmd_prefix, use_wsl = verilator_cfg
    with tempfile.TemporaryDirectory() as td:
        p = pathlib.Path(td) / f"{name}.sv"
        p.write_text(sv_text, encoding="utf-8", newline="\n")
        target = _to_wsl(str(p)) if use_wsl else str(p)
        try:
            r = subprocess.run(
                cmd_prefix + ["--lint-only", "-Wall", target],
                capture_output=True,
                text=True,
                timeout=30,
            )
            lines = (r.stderr or "").splitlines()
            errs = [ln for ln in lines if "%Error" in ln]
            warns = [ln for ln in lines if "%Warning" in ln]
            return {"ok": r.returncode == 0, "skipped": False, "errors": errs[:5], "warnings": warns[:5]}
        except Exception as exc:
            return {"ok": False, "skipped": False, "errors": [str(exc)[:120]], "warnings": []}


def _ollama_generate(base_url: str, model: str, prompt: str, timeout_s: float = 120.0) -> Tuple[Optional[str], float, Optional[str]]:
    url = f"{base_url.rstrip('/')}/api/generate"
    body = json.dumps({"model": model, "prompt": prompt, "stream": False}).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        dt = round((time.perf_counter() - t0) * 1000, 2)
        return str(data.get("response") or ""), dt, None
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        dt = round((time.perf_counter() - t0) * 1000, 2)
        return None, dt, str(exc)[:160]


def _eval_chipsutra(item: Dict[str, str], verilator_cfg: Optional[Tuple[List[str], bool]]) -> Dict[str, Any]:
    spec_text = item["text"]
    # Stage 1: Spec parsing (Contract + Spec-KG + invariants)
    t0 = time.perf_counter()
    spec = contract_from_spec(spec_text)
    top = spec.design.name or item["id"]
    mod = {
        "name": top,
        "ports": [
            {"name": p.name, "direction": p.direction, "width": p.width or ""}
            for p in spec.ports
        ],
    }
    reqs = [{"id": r.id, "kind": r.kind, "text": r.text} for r in spec.requirements]
    kg = spec_kg_summary(build_spec_kg({"ports": mod["ports"], "requirements": reqs, "clocks": [c.name for c in spec.clocks], "resets": [r.name for r in spec.resets]}, spec_text, module_name=top))
    invs = detect_spec_invariants(mod, reqs)
    sva = render_spec_invariant_sva(mod, reqs)
    parse_ms = round((time.perf_counter() - t0) * 1000, 2)

    # Stage 2: RTL generation (0-token template fast path)
    t1 = time.perf_counter()
    tpl = match_block_rtl_template(spec)
    if tpl is not None:
        rtl_sv = tpl["rtl"]
        chk = check_rtl(rtl_sv, spec, lint_fn=lambda a, b: _lint_sv(a, top, verilator_cfg), synth_fn=lambda a, b: {"skipped": True})
        lint_gate = next((g for g in chk.get("gates", []) if g["id"] == "lint"), {})
        rtl_stage = {
            "status": "ok",
            "engine": f"template:{tpl['template']}",
            "lint_ok": (lint_gate.get("status") == "pass") if lint_gate else None,
            "warnings": len(chk.get("warnings") or []),
            "contract_match": all(f.get("status") == "match" for f in (chk.get("findings") or [])),
            "llm_calls": 0,
            "latency_ms": round((time.perf_counter() - t1) * 1000, 2),
        }
    else:
        rtl_stage = {
            "status": "needs_llm",
            "engine": "llm_lane",
            "lint_ok": None,
            "warnings": None,
            "contract_match": None,
            "llm_calls": 0,
            "latency_ms": round((time.perf_counter() - t1) * 1000, 2),
        }

    # Stage 3: Independent spec2tb generation (NEVER sees RTL)
    t2 = time.perf_counter()
    tb_sv = render_class_sv_tb(mod, cycles=16, seed=1)
    tb_ms = round((time.perf_counter() - t2) * 1000, 2)
    has_sb = any(tok in tb_sv for tok in ("SB mismatch", "mux mismatch", "sat_add mismatch", "adder mismatch", "expected"))
    tb_stage = {
        "status": "ok",
        "oracle_isolated": True,
        "has_scoreboard": has_sb,
        "lines": len(tb_sv.splitlines()),
        "llm_calls": 0,
        "latency_ms": tb_ms,
    }

    return {
        "spec_id": item["id"],
        "kind": item["kind"],
        "runner": "chipsutra_agentic",
        "parse": {
            "status": "ok",
            "ports": len(spec.ports),
            "clocks": len(spec.clocks),
            "resets": len(spec.resets),
            "kg_nodes": kg.get("node_count", 0),
            "kg_edges": kg.get("edge_count", 0),
            "invariants": [i.get("kind") for i in invs],
            "sva_count": len(sva),
            "llm_calls": 0,
            "latency_ms": parse_ms,
        },
        "rtl": rtl_stage,
        "tb": tb_stage,
    }


def _eval_raw_ollama(
    item: Dict[str, str],
    model: str,
    base_url: str,
    verilator_cfg: Optional[Tuple[List[str], bool]],
    timeout_s: float,
) -> Dict[str, Any]:
    spec_text = item["text"]
    rtl_prompt = (
        "Write ONLY a synthesizable SystemVerilog module matching this spec. No explanation.\n\n"
        f"{spec_text}"
    )
    raw_rtl, rtl_ms, err = _ollama_generate(base_url, model, rtl_prompt, timeout_s=timeout_s)
    if err is not None or raw_rtl is None:
        return {
            "spec_id": item["id"],
            "kind": item["kind"],
            "runner": f"raw:{model}",
            "status": "skipped",
            "error": err,
        }
    sv_rtl = extract_sv(raw_rtl) or raw_rtl
    lint_res = _lint_sv(sv_rtl, item["id"], verilator_cfg)

    tb_prompt = (
        "Write ONLY a self-checking SystemVerilog testbench for this spec. No explanation.\n\n"
        f"{spec_text}"
    )
    raw_tb, tb_ms, tb_err = _ollama_generate(base_url, model, tb_prompt, timeout_s=timeout_s)
    sv_tb = (extract_sv(raw_tb) or raw_tb) if raw_tb else ""

    return {
        "spec_id": item["id"],
        "kind": item["kind"],
        "runner": f"raw:{model}",
        "parse": {
            "status": "implicit",
            "ports": None,
            "invariants": [],
            "sva_count": 0,
            "llm_calls": 0,
            "latency_ms": 0.0,
        },
        "rtl": {
            "status": "ok",
            "engine": f"raw:{model}",
            "lint_ok": lint_res.get("ok"),
            "warnings": len(lint_res.get("warnings") or []),
            "contract_match": None,
            "llm_calls": 1,
            "latency_ms": rtl_ms,
        },
        "tb": {
            "status": "ok" if not tb_err else "error",
            "oracle_isolated": True,
            "has_scoreboard": ("mismatch" in sv_tb.lower() or "expected" in sv_tb.lower()),
            "lines": len(sv_tb.splitlines()),
            "llm_calls": 1,
            "latency_ms": tb_ms,
            "error": tb_err,
        },
    }


def _print_table(rows: List[Dict[str, Any]]) -> None:
    hdr = f"{'SPEC':<17} {'RUNNER':<24} {'PARSE_MS':>8} {'INV':>3} {'RTL_ENG':<20} {'LINT':<6} {'RTL_MS':>8} {'TB_SB':<5} {'TB_MS':>7} {'LLM':>3}"
    print(hdr)
    print("-" * len(hdr))
    for r in rows:
        if r.get("status") == "skipped":
            print(f"{r['spec_id']:<17} {r['runner']:<24} {'SKIPPED':>8} ({r.get('error')})")
            continue
        p = r["parse"]
        rt = r["rtl"]
        tb = r["tb"]
        lint_s = "pass" if rt.get("lint_ok") is True else ("fail" if rt.get("lint_ok") is False else "-")
        llm = p.get("llm_calls", 0) + rt.get("llm_calls", 0) + tb.get("llm_calls", 0)
        print(
            f"{r['spec_id']:<17} {r['runner']:<24} {p['latency_ms']:>8.2f} {len(p.get('invariants') or []):>3} "
            f"{str(rt.get('engine') or '-'):<20} {lint_s:<6} {rt['latency_ms']:>8.2f} "
            f"{('yes' if tb.get('has_scoreboard') else 'no'):<5} {tb['latency_ms']:>7.2f} {llm:>3}"
        )


def main() -> int:
    ap = argparse.ArgumentParser(description="3-stage open-model comparison harness for ChipSutra")
    ap.add_argument("--ollama-url", default="", help="Ollama base URL (e.g. http://localhost:11434)")
    ap.add_argument("--models", default="", help="Comma-separated Ollama models to compare raw")
    ap.add_argument("--timeout", type=float, default=120.0, help="Per-call LLM timeout in seconds")
    ap.add_argument("--out", default="", help="Optional path to write structured JSON report")
    args = ap.parse_args()

    verilator_cfg = _detect_verilator()
    models = [m.strip() for m in args.models.split(",") if m.strip()]

    rows: List[Dict[str, Any]] = []
    for item in SPECS:
        rows.append(_eval_chipsutra(item, verilator_cfg))
        if args.ollama_url and models:
            for m in models:
                rows.append(_eval_raw_ollama(item, m, args.ollama_url, verilator_cfg, args.timeout))

    _print_table(rows)
    if args.out:
        out_p = pathlib.Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": 1,
            "stages": ["parse_spec", "spec2rtl", "spec2tb"],
            "verilator_available": verilator_cfg is not None,
            "models": models,
            "results": rows,
        }
        out_p.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        print(f"\nWrote {out_p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
