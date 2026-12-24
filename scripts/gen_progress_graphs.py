#!/usr/bin/env python3
"""Generate self-contained SVG progress & accuracy graphs for the GitHub repo.

Inputs (all real, repo-tracked data; zero external Python dependencies):
  - benchmarks/history.json
  - backend/knowledge/kg/kg_*.json
  - backend/knowledge/sva/*.sv

Outputs:
  - docs/assets/chipsutra-latency.svg
  - docs/assets/chipsutra-accuracy.svg
  - docs/assets/chipsutra-knowledge.svg
"""
from __future__ import annotations

import json
import math
from html import escape
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
HISTORY_PATH = ROOT / "benchmarks" / "history.json"
KG_DIR = ROOT / "backend" / "knowledge" / "kg"
SVA_DIR = ROOT / "backend" / "knowledge" / "sva"
OUT_DIR = ROOT / "docs" / "assets"

BG = "#0d1117"
PANEL = "#161b22"
BORDER = "#30363d"
TEXT = "#e6edf3"
MUTED = "#8b949e"
GRID = "#21262d"

STAGE_COLORS = ["#8b949e", "#58a6ff", "#f0883e", "#3fb950", "#a371f7"]
STATUS_COLORS = {
    "pass": "#3fb950",
    "partial": "#d29922",
    "fail": "#f85149",
}
KG_BAR_COLOR = "#58a6ff"
SVA_BAR_COLOR = "#3fb950"


def _svg_header(width: int, height: int, title: str) -> List[str]:
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" aria-label="{escape(title)}">',
        f"<title>{escape(title)}</title>",
        f'<rect width="{width}" height="{height}" rx="12" fill="{BG}" stroke="{BORDER}"/>',
        "<style>",
        f"  text {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif; fill: {TEXT}; }}",
        f"  .muted {{ fill: {MUTED}; font-size: 12px; }}",
        f"  .label {{ fill: {TEXT}; font-size: 12px; }}",
        f"  .val {{ fill: {TEXT}; font-size: 11px; font-weight: 600; }}",
        f"  .title {{ fill: {TEXT}; font-size: 16px; font-weight: 600; }}",
        "</style>",
    ]


def gen_latency_svg(history: Dict[str, Any]) -> str:
    stages = history.get("core_latency_stages") or []
    if not stages:
        return ""
    scenarios = list((stages[-1].get("secs") or {}).keys())
    w, h = 820, 360
    ml, mr, mt, mb = 64, 28, 76, 56
    pw, ph = w - ml - mr, h - mt - mb

    raw_max = max(float(s["secs"].get(k, 0.0)) for s in stages for k in scenarios)
    y_max = max(50.0, math.ceil(raw_max / 50.0) * 50.0)

    def y_pos(val: float) -> float:
        return mt + ph - (val / y_max) * ph

    out = _svg_header(w, h, "ChipSutra Core Latency Progression (seconds)")
    out.append(f'<text class="title" x="{ml}" y="32">Core latency progression across live Cloud Run upgrades</text>')
    out.append(f'<text class="muted" x="{ml}" y="52">Wall-clock seconds (lower is faster; measured runs from benchmarks/history.json)</text>')

    lx = w - mr
    for idx in range(len(stages) - 1, -1, -1):
        lbl = stages[idx]["label"]
        est_w = len(lbl) * 6.8 + 20
        lx -= est_w
        col = STAGE_COLORS[idx % len(STAGE_COLORS)]
        out.append(f'<rect x="{lx:.1f}" y="22" width="10" height="10" rx="2" fill="{col}"/>')
        out.append(f'<text class="muted" x="{lx + 14:.1f}" y="31">{escape(lbl)}</text>')
        lx -= 12

    for i in range(6):
        tv = (y_max / 5.0) * i
        yp = y_pos(tv)
        out.append(f'<line x1="{ml}" y1="{yp:.1f}" x2="{w - mr}" y2="{yp:.1f}" stroke="{GRID}" stroke-width="1"/>')
        out.append(f'<text class="muted" x="{ml - 8}" y="{yp + 4:.1f}" text-anchor="end">{tv:.0f}</text>')

    band_w = pw / max(1, len(scenarios))
    n_s = len(stages)
    gap = 4.0
    cluster_w = min(66.0, band_w * 0.72)
    bw = (cluster_w - gap * (n_s - 1)) / n_s

    for si, sc in enumerate(scenarios):
        cx = ml + si * band_w + (band_w - cluster_w) / 2.0
        for st_i, st in enumerate(stages):
            val = float(st["secs"].get(sc, 0.0))
            yt = y_pos(val)
            bh = max(2.0, (mt + ph) - yt)
            bx = cx + st_i * (bw + gap)
            col = STAGE_COLORS[st_i % len(STAGE_COLORS)]
            out.append(
                f'<rect x="{bx:.1f}" y="{yt:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="2" fill="{col}">'
                f"<title>{escape(sc)} | {escape(st['label'])}: {val:.1f} s</title></rect>"
            )
        out.append(f'<text class="label" x="{ml + si * band_w + band_w / 2.0:.1f}" y="{mt + ph + 22}" text-anchor="middle">{escape(sc)}</text>')

    out.append(f'<text class="muted" x="{w / 2:.1f}" y="{h - 14}" text-anchor="middle">Scenario (core suite)</text>')
    out.append("</svg>\n")
    return "\n".join(out)


def gen_accuracy_svg(history: Dict[str, Any]) -> str:
    rows = history.get("scenario_accuracy") or []
    w = 820
    row_h = 32
    ml, mr, mt, mb = 210, 64, 76, 40
    h = mt + mb + len(rows) * row_h
    pw = w - ml - mr

    out = _svg_header(w, h, "ChipSutra Verification Accuracy & Honesty (10 live scenarios)")
    out.append(f'<text class="title" x="28" y="32">Verification accuracy and honesty score</text>')
    out.append(f'<text class="muted" x="28" y="52">Applicable gates satisfied per live Cloud Run scenario (sim, lint, contract, mutation kill rate)</text>')

    legend = [("Pass / golden", STATUS_COLORS["pass"]), ("Draft / unproven", STATUS_COLORS["partial"]), ("Failing (honest)", STATUS_COLORS["fail"])]
    lx = w - mr
    for lbl, col in reversed(legend):
        est_w = len(lbl) * 6.8 + 18
        lx -= est_w
        out.append(f'<rect x="{lx:.1f}" y="22" width="10" height="10" rx="2" fill="{col}"/>')
        out.append(f'<text class="muted" x="{lx + 14:.1f}" y="31">{escape(lbl)}</text>')
        lx -= 12

    for pct in (0, 25, 50, 75, 100):
        xp = ml + (pct / 100.0) * pw
        out.append(f'<line x1="{xp:.1f}" y1="{mt - 6}" x2="{xp:.1f}" y2="{mt + len(rows) * row_h}" stroke="{GRID}" stroke-width="1"/>')
        out.append(f'<text class="muted" x="{xp:.1f}" y="{mt + len(rows) * row_h + 18}" text-anchor="middle">{pct}%</text>')

    for idx, r in enumerate(rows):
        y = mt + idx * row_h
        score = max(0.0, min(100.0, float(r.get("score", 0.0))))
        col = STATUS_COLORS.get(r.get("status", "partial"), STATUS_COLORS["partial"])
        bw = max(3.0, (score / 100.0) * pw)
        out.append(f'<text class="label" x="{ml - 12}" y="{y + 16}" text-anchor="end">{escape(r["name"])}</text>')
        out.append(
            f'<rect x="{ml}" y="{y + 4}" width="{bw:.1f}" height="18" rx="3" fill="{col}">'
            f"<title>{escape(r['name'])}: {score:.0f}% — {escape(r.get('detail', ''))}</title></rect>"
        )
        out.append(f'<text class="val" x="{ml + bw + 8:.1f}" y="{y + 17}">{score:.0f}%</text>')

    out.append("</svg>\n")
    return "\n".join(out)


def gen_knowledge_svg() -> str:
    rows: List[Dict[str, Any]] = []
    for path in sorted(KG_DIR.glob("kg_*.json")):
        if path.name == "kg_cross_level.json":
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        nodes = len(data.get("nodes") or [])
        edges = len(data.get("edges") or [])
        label = path.stem.replace("kg_", "").replace("_", " / ")
        if label == "ip":
            label = "IP"
        elif label == "soc":
            label = "SoC"
        else:
            label = label.title()
        rows.append({"label": label, "count": nodes, "sub": f"{nodes} nodes, {edges} edges", "color": KG_BAR_COLOR})

    rows.sort(key=lambda r: (-r["count"], r["label"]))
    sva_count = len(list(SVA_DIR.glob("*.sv")))
    rows.append({"label": "IP SVA Checkers (.sv)", "count": sva_count, "sub": f"{sva_count} Verilator-linted modules", "color": SVA_BAR_COLOR})

    w = 820
    row_h = 34
    ml, mr, mt, mb = 210, 140, 72, 36
    h = mt + mb + len(rows) * row_h
    pw = w - ml - mr
    x_max = max(10, max(r["count"] for r in rows) + 3)

    out = _svg_header(w, h, "ChipSutra Knowledge Base & SVA Coverage")
    out.append(f'<text class="title" x="28" y="32">Knowledge graph and SVA checker growth</text>')
    out.append(f'<text class="muted" x="28" y="52">Auto-counted from backend/knowledge/kg/kg_*.json and backend/knowledge/sva/*.sv</text>')

    for idx, r in enumerate(rows):
        y = mt + idx * row_h
        bw = max(4.0, (r["count"] / x_max) * pw)
        out.append(f'<text class="label" x="{ml - 12}" y="{y + 18}" text-anchor="end">{escape(r["label"])}</text>')
        out.append(
            f'<rect x="{ml}" y="{y + 5}" width="{bw:.1f}" height="20" rx="3" fill="{r["color"]}">'
            f"<title>{escape(r['label'])}: {escape(r['sub'])}</title></rect>"
        )
        out.append(f'<text class="val" x="{ml + bw + 8:.1f}" y="{y + 19}">{escape(r["sub"])}</text>')

    out.append("</svg>\n")
    return "\n".join(out)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    history = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
    outputs = {
        "chipsutra-latency.svg": gen_latency_svg(history),
        "chipsutra-accuracy.svg": gen_accuracy_svg(history),
        "chipsutra-knowledge.svg": gen_knowledge_svg(),
    }
    for fname, content in outputs.items():
        if not content:
            continue
        target = OUT_DIR / fname
        target.write_text(content, encoding="utf-8", newline="\n")
        print(f"Wrote {target.relative_to(ROOT)} ({len(content)} bytes)")


if __name__ == "__main__":
    main()
