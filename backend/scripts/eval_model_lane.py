"""4-DUT model-quality lane (not the skeleton gate).

Scores whether chipsutra-vlsi compiled a first-pass TB. Known DUTs still skip
the model on Generate; this script calls the model on purpose.

  python scripts/eval_model_lane.py            # prompt plan only (no Ollama)
  python scripts/eval_model_lane.py --live     # stream + Verilator compile

Writes eval_suite/reports/model_lane.json.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.layout import EVAL_SUITE_DIR  # noqa: E402

from bench_claim import admit_tb_source  # noqa: E402
from generation_rules import default_user_prompt, rules_for_module, use_slim_tb_rules  # noqa: E402
from rtl_ports import extract_modules  # noqa: E402

SUITE = EVAL_SUITE_DIR
DUTS = SUITE / "duts"
NEG = SUITE / "negatives"
REPORTS = SUITE / "reports"

LANE = (
    ("counter_en", DUTS / "counter_en.sv"),
    ("sync_fifo8", DUTS / "sync_fifo8.sv"),
    ("unknown_box", NEG / "unknown_box.sv"),
    ("axi_lite_slave", DUTS / "axi_lite_slave.sv"),
)

LAYERED_NEEDLES = (
    "interface ",
    "class ",
    "_generator",
    "_driver",
    "_monitor",
    "_scoreboard",
    "_env",
    "_test",
)


def plan_case(stem: str, path: Path) -> Dict[str, Any]:
    rtl = path.read_text(encoding="utf-8")
    claim = admit_tb_source(rtl)
    mods = [m for m in extract_modules(rtl) if m.get("ports")]
    mod = claim.get("module") or (mods[0] if mods else {})
    proto = str(claim.get("protocol") or "generic")
    label = str(claim.get("label") or "")
    slim = use_slim_tb_rules(proto, claim_label=label)
    sys_p = rules_for_module(
        "testbench",
        has_ports=True,
        protocol=proto,
        claim_label=label,
        ports_module=mod,
    )
    user = default_user_prompt(
        "testbench", dut_hint=f"module {mod.get('name') or stem}\n{rtl[:1600]}"
    )
    return {
        "design": stem,
        "path": str(path),
        "label": label,
        "protocol": proto,
        "slim": slim,
        "system_chars": len(sys_p),
        "user_chars": len(user),
        "system": sys_p,
        "user": user,
        "rtl": rtl,
        "module": mod,
    }


def layered_ok(sv: str) -> bool:
    low = sv or ""
    return all(n in low for n in LAYERED_NEEDLES)


def score_text(sv: str, case: Dict[str, Any]) -> Dict[str, Any]:
    from tb_lint import extract_sv

    text = extract_sv(sv or "") or (sv or "")
    out = {
        "chars": len(text),
        "layered": layered_ok(text),
        "has_endmodule": "endmodule" in text,
        "invented_expected": bool(
            re.search(r"\bexpected\s*(?:<=|=)\s*(?:vif\.)?(?:count|q|y|out)\b", text, re.I)
        ),
    }
    if case.get("label") == "unproven":
        from tb_staged import assert_driver_covers_scenarios

        gate = assert_driver_covers_scenarios(text, case.get("module") or {})
        out["scenarios_ok"] = gate["ok"]
        out["scenarios_missing"] = gate["missing"]
    return out


def compile_tb(rtl: str, tb: str, stem: str) -> Dict[str, Any]:
    from dv_verify import verify_testbench

    r = verify_testbench(
        [(f"{stem}.sv", rtl)],
        tb,
        tb_name=f"{stem}_tb.sv",
        mode="lint",
        timeout_s=90.0,
    )
    return {
        "compile_ok": bool(r.get("ok") or r.get("sim_pass") is not None)
        and r.get("reason") != "verilator_failed",
        "reason": r.get("reason"),
        "errors": (r.get("errors") or [])[:3],
    }


def run_live(case: Dict[str, Any]) -> Dict[str, Any]:
    import asyncio

    from llm_provider import stream_chat
    from llm_router import resolve_model

    route = resolve_model(provider="ollama", requested_model="", model_tier="7b")
    provider, model = route.get("provider") or "ollama", route.get("model") or ""

    async def _run() -> tuple[str, float, float]:
        chunks: List[str] = []
        t0 = time.perf_counter()
        first: Optional[float] = None
        from generation_rules import num_predict_for_module

        proto = str(case.get("protocol") or "generic")
        async for delta in stream_chat(
            provider,
            model,
            case["system"],
            case["user"],
            module="testbench",
            num_predict=num_predict_for_module("testbench", protocol=proto),
        ):
            if first is None:
                first = time.perf_counter() - t0
            chunks.append(delta)
        return "".join(chunks), first if first is not None else 0.0, time.perf_counter() - t0

    try:
        text, first, total = asyncio.run(_run())
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:240], "engine": "model"}
    scored = score_text(text, case)
    compiled = compile_tb(case["rtl"], text, case["design"])
    return {
        "ok": bool(compiled.get("compile_ok") and scored.get("layered") and scored.get("has_endmodule")),
        "engine": "model",
        "model": model,
        "first_token_s": round(first, 3),
        "seconds": round(total, 3),
        **scored,
        **compiled,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true", help="call Ollama and Verilator")
    args = ap.parse_args()
    rows = []
    for stem, path in LANE:
        case = plan_case(stem, path)
        row = {
            "design": stem,
            "label": case["label"],
            "protocol": case["protocol"],
            "slim": case["slim"],
            "system_chars": case["system_chars"],
            "ok": True,
        }
        if args.live:
            live = run_live(case)
            row.update(live)
        rows.append(row)
        extra = f" slim={row['slim']} sys={row['system_chars']}"
        if args.live:
            extra += f" compile={row.get('compile_ok')} layered={row.get('layered')} {row.get('seconds')}s"
        print(f"{'PASS' if row.get('ok') else 'FAIL'} {stem}: label={row['label']}{extra}", flush=True)

    REPORTS.mkdir(parents=True, exist_ok=True)
    report = {
        "live": bool(args.live),
        "rows": [{k: v for k, v in r.items() if k != "system"} for r in rows],
        "ok": all(r.get("ok") for r in rows),
    }
    out = REPORTS / "model_lane.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"wrote {out}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
