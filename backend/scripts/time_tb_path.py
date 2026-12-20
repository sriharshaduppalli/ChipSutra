"""Week 3 — time skeleton TB render vs an optional live model call.

Default is skeleton-only (no Ollama). Writes eval_suite/reports/week3_timing.json.

  python scripts/time_tb_path.py
  python scripts/time_tb_path.py --names counter_en,unknown_box
  python scripts/time_tb_path.py --model          # live chipsutra-vlsi:3b (slow)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.layout import EVAL_SUITE_DIR  # noqa: E402

from rtl_ports import extract_modules  # noqa: E402
from tb_skeleton import module_has_known_golden, render_class_sv_tb  # noqa: E402

SUITE = EVAL_SUITE_DIR
DUTS = SUITE / "duts"
NEG = SUITE / "negatives"
REPORTS = SUITE / "reports"


def _paths(names: set[str]) -> list[Path]:
    out = []
    for folder in (DUTS, NEG):
        for path in sorted(folder.glob("*.sv")):
            if names and path.stem not in names:
                continue
            out.append(path)
    return out


def time_skeleton(path: Path) -> dict:
    rtl = path.read_text(encoding="utf-8")
    mods = [m for m in extract_modules(rtl) if m.get("ports")]
    if not mods:
        return {"design": path.stem, "ok": False, "error": "no_port_list"}
    mod = mods[0]
    t0 = time.perf_counter()
    sv = render_class_sv_tb(mod, cycles=16, seed=1)
    dt = time.perf_counter() - t0
    return {
        "design": path.stem,
        "ok": bool(sv),
        "engine": "skeleton",
        "golden": module_has_known_golden(mod),
        "seconds": round(dt, 4),
        "chars": len(sv or ""),
    }


def time_model(path: Path) -> dict:
    """One streamed testbench call. Requires a running Ollama tag."""
    import asyncio

    from generation_rules import default_user_prompt, rules_for_module
    from llm_provider import stream_chat
    from llm_router import resolve_model

    rtl = path.read_text(encoding="utf-8")
    mods = [m for m in extract_modules(rtl) if m.get("ports")]
    if not mods:
        return {"design": path.stem, "ok": False, "error": "no_port_list"}
    name = mods[0].get("name") or path.stem
    sys_p = rules_for_module("testbench", has_ports=True)
    user = default_user_prompt("testbench", dut_hint=f"module {name}\n{rtl[:2000]}")
    route = resolve_model(provider="ollama", requested_model="", model_tier="7b")
    provider, model = route.get("provider") or "ollama", route.get("model") or ""

    async def _run() -> tuple[str, float]:
        chunks: list[str] = []
        t0 = time.perf_counter()
        first = None
        async for delta in stream_chat(
            provider, model, sys_p, user, module="testbench"
        ):
            if first is None:
                first = time.perf_counter() - t0
            chunks.append(delta)
        return "".join(chunks), first if first is not None else time.perf_counter() - t0

    t0 = time.perf_counter()
    try:
        text, first = asyncio.run(_run())
    except Exception as exc:
        return {
            "design": path.stem,
            "ok": False,
            "engine": "model",
            "error": str(exc)[:200],
            "seconds": round(time.perf_counter() - t0, 4),
        }
    return {
        "design": path.stem,
        "ok": bool(text.strip()),
        "engine": "model",
        "seconds": round(time.perf_counter() - t0, 4),
        "first_token_s": round(first, 4),
        "chars": len(text),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--names", default="", help="comma-separated stems")
    ap.add_argument("--model", action="store_true", help="also time a live Ollama call")
    args = ap.parse_args()
    names = {n.strip() for n in args.names.split(",") if n.strip()}
    rows = []
    for path in _paths(names):
        row = time_skeleton(path)
        if args.model:
            row["model"] = time_model(path)
        rows.append(row)
        extra = ""
        if row.get("model"):
            extra = f"  model={row['model'].get('seconds')}s first={row['model'].get('first_token_s')}"
        print(
            f"{row['design']}: skeleton={row.get('seconds')}s golden={row.get('golden')}{extra}",
            flush=True,
        )
    REPORTS.mkdir(parents=True, exist_ok=True)
    report = {
        "rows": rows,
        "skeleton_s": round(sum(r.get("seconds") or 0 for r in rows), 4),
        "known": sum(1 for r in rows if r.get("golden")),
        "unknown": sum(1 for r in rows if r.get("ok") and not r.get("golden")),
    }
    out = REPORTS / "week3_timing.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"wrote {out}  skeleton_total={report['skeleton_s']}s  known={report['known']}")
    return 0 if all(r.get("ok") for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
