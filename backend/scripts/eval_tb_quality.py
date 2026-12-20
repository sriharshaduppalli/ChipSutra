"""Generate ChipSutra benches and score them (claim, lint, layered, sim, mutant).

Default is the product skeleton path (what Generate uses for known DUTs).
  python scripts/eval_tb_quality.py
  python scripts/eval_tb_quality.py --live unknown_box,counter_en
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.layout import EVAL_SUITE_DIR  # noqa: E402

from bench_claim import admit_tb_source  # noqa: E402
from dv_mutation import generate_mutants  # noqa: E402
from dv_verify import verify_testbench  # noqa: E402
from generation_rules import default_user_prompt, rules_for_module  # noqa: E402
from rtl_ports import extract_modules  # noqa: E402
from tb_class_lint import lint_class_sv_tb, score_class_sv_competitive  # noqa: E402
from tb_lint import extract_sv  # noqa: E402
from tb_skeleton import module_has_known_golden, render_class_sv_tb  # noqa: E402
from tb_staged import assert_driver_covers_scenarios  # noqa: E402

SUITE = EVAL_SUITE_DIR
OUT = SUITE / "chipsutra_out"
REPORTS = SUITE / "reports"

LAYERED = (
    "interface ",
    "_generator",
    "_driver",
    "_monitor",
    "_scoreboard",
    "_env",
    "_test",
)

CASES = (
    ("counter_en", SUITE / "duts" / "counter_en.sv"),
    ("sync_fifo8", SUITE / "duts" / "sync_fifo8.sv"),
    ("alu4", SUITE / "duts" / "alu4.sv"),
    ("mux2_8", SUITE / "duts" / "mux2_8.sv"),
    ("axi_lite_slave", SUITE / "duts" / "axi_lite_slave.sv"),
    ("unknown_box", SUITE / "negatives" / "unknown_box.sv"),
)


def _layered(sv: str) -> bool:
    return all(n in sv for n in LAYERED)


def _circular(sv: str) -> bool:
    return bool(re.search(r"\bexpected\s*(?:<=|=)\s*(?:vif\.)?(?:count|q|y|out)\b", sv, re.I))


def _one_kill(rtl: str, tb: str, rtl_name: str, tb_name: str) -> dict:
    tried = []
    for name, mutated in generate_mutants(rtl):
        tried.append(name)
        r = verify_testbench([(rtl_name, mutated)], tb, tb_name=tb_name, mode="run", timeout_s=90.0)
        if r.get("reason") == "verilator_failed" and r.get("sim_pass") is None:
            continue
        if not r.get("ok"):
            return {"killed": True, "mutant": name, "tried": tried}
    return {"killed": False, "mutant": None, "tried": tried}


def score_sv(sv: str, rtl: str, stem: str, *, engine: str) -> dict:
    claim = admit_tb_source(rtl)
    mods = [m for m in extract_modules(rtl) if m.get("ports")]
    mod = claim.get("module") or (mods[0] if mods else {})
    ports = [p.get("name") for p in (mod.get("ports") or []) if p.get("name")]
    outs = [
        p.get("name")
        for p in (mod.get("ports") or [])
        if (p.get("direction") or "").lower() in ("output", "inout") and p.get("name")
    ]
    proto = str(claim.get("protocol") or "generic")
    lint_ok, issues = lint_class_sv_tb(
        sv,
        dut_name=mod.get("name"),
        required_ports=ports,
        dut_outputs=outs,
        protocol=proto,
        port_specs=mod.get("ports"),
    )
    comp = score_class_sv_competitive(
        sv, required_ports=ports, dut_outputs=outs, protocol=proto, port_specs=mod.get("ports")
    )
    gate = assert_driver_covers_scenarios(sv, mod) if claim.get("label") == "unproven" else None
    OUT.mkdir(parents=True, exist_ok=True)
    tb_name = f"{stem}_{engine}_tb.sv"
    (OUT / tb_name).write_text(sv, encoding="utf-8")
    t0 = time.perf_counter()
    run = verify_testbench([(f"{stem}.sv", rtl)], sv, tb_name=tb_name, mode="run", timeout_s=90.0)
    sim_s = round(time.perf_counter() - t0, 2)
    compiled = run.get("sim_pass") is not None or run.get("reason") == "sim_failed"
    kill = None
    if claim.get("label") == "golden" and run.get("ok"):
        kill = _one_kill(rtl, sv, f"{stem}.sv", tb_name)
    row = {
        "design": stem,
        "engine": engine,
        "claim": claim.get("label"),
        "protocol": proto,
        "golden_detector": module_has_known_golden(mod),
        "layered": _layered(sv),
        "circular_expected": _circular(sv),
        "lint_ok": lint_ok,
        "lint_issues": issues[:6],
        "score": (comp or {}).get("score"),
        "eval0": bool(compiled),
        "eval1": run.get("sim_pass"),
        "sim_reason": run.get("reason"),
        "sim_s": sim_s,
        "chars": len(sv),
    }
    if gate is not None:
        row["scenarios_ok"] = gate["ok"]
        row["scenarios_missing"] = gate["missing"]
    if kill is not None:
        row["mutant_killed"] = kill["killed"]
        row["mutant"] = kill["mutant"]
    errs = (run.get("errors") or [])[:3]
    if errs:
        row["errors"] = errs
    row["quality_ok"] = bool(
        row["layered"]
        and not row["circular_expected"]
        and row["lint_ok"]
        and row["eval0"]
        and (row["claim"] != "golden" or row.get("eval1") is True)
        and (row["claim"] != "golden" or row.get("mutant_killed") is True)
        and (row["claim"] != "unproven" or row.get("scenarios_ok") is True)
    )
    return row


def gen_skeleton(path: Path) -> str:
    rtl = path.read_text(encoding="utf-8")
    mod = extract_modules(rtl)[0]
    return render_class_sv_tb(mod, cycles=16, seed=1)


async def _llm(rtl: str, stem: str, claim: dict) -> str:
    from generation_rules import num_predict_for_module
    from llm_provider import stream_chat
    from llm_router import resolve_model

    mod = claim.get("module") or extract_modules(rtl)[0]
    proto = str(claim.get("protocol") or "generic")
    sys_p = rules_for_module(
        "testbench",
        has_ports=True,
        protocol=proto,
        claim_label=str(claim.get("label") or ""),
        ports_module=mod,
    )
    user = default_user_prompt("testbench", dut_hint=f"module {mod.get('name') or stem}\n{rtl[:1800]}")
    route = resolve_model(provider="ollama", requested_model="", model_tier="7b")
    provider, model = route.get("provider") or "ollama", route.get("model") or ""
    chunks = []
    async for delta in stream_chat(
        provider,
        model,
        sys_p,
        user,
        module="testbench",
        num_predict=num_predict_for_module("testbench", protocol=proto),
    ):
        chunks.append(delta)
    return extract_sv("".join(chunks)) or "".join(chunks)


def gen_model(path: Path) -> str:
    rtl = path.read_text(encoding="utf-8")
    claim = admit_tb_source(rtl)
    return asyncio.run(_llm(rtl, path.stem, claim))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", default="", help="comma stems to also generate with Ollama")
    args = ap.parse_args()
    live = {s.strip() for s in args.live.split(",") if s.strip()}
    rows = []
    for stem, path in CASES:
        rtl = path.read_text(encoding="utf-8")
        print(f"== skeleton {stem}", flush=True)
        t0 = time.perf_counter()
        sv = gen_skeleton(path)
        row = score_sv(sv, rtl, stem, engine="skeleton")
        row["gen_s"] = round(time.perf_counter() - t0, 3)
        rows.append(row)
        print(
            f"   claim={row['claim']} lint={row['lint_ok']} sim={row['eval1']} "
            f"layered={row['layered']} ok={row['quality_ok']} ({row['sim_s']}s)",
            flush=True,
        )
        if stem in live:
            print(f"== model {stem}", flush=True)
            t1 = time.perf_counter()
            try:
                msv = gen_model(path)
                mrow = score_sv(msv, rtl, stem, engine="model")
                mrow["gen_s"] = round(time.perf_counter() - t1, 3)
            except Exception as exc:
                mrow = {
                    "design": stem,
                    "engine": "model",
                    "quality_ok": False,
                    "error": str(exc)[:240],
                    "gen_s": round(time.perf_counter() - t1, 3),
                }
            rows.append(mrow)
            print(
                f"   claim={mrow.get('claim')} lint={mrow.get('lint_ok')} "
                f"sim={mrow.get('eval1')} ok={mrow.get('quality_ok')} ({mrow.get('gen_s')}s)",
                flush=True,
            )
    REPORTS.mkdir(parents=True, exist_ok=True)
    out = REPORTS / "tb_quality.json"
    out.write_text(json.dumps({"rows": rows}, indent=2), encoding="utf-8")
    ok = sum(1 for r in rows if r.get("quality_ok"))
    print(f"quality {ok}/{len(rows)}  wrote {out}")
    return 0 if ok == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
