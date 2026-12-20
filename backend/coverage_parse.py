"""Coverage report parsers (regex .rpt + Verilator annotate / lcov-ish)."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional

from core.errors import public_error
from core.toolchain import find_tool


_PCT = re.compile(r"([A-Za-z][A-Za-z _\-]{2,40})\s*[:=]\s*([0-9]{1,3}(?:\.[0-9]+)?)\s*%")

# Verilator's coverage.dat entry (measured, byte-exact):
#
#   C '\x01f\x02counter_en.sv\x01l\x022\x01n\x0221\x01page\x02v_toggle/counter_en\x01o\x02clk\x01h\x02counter_en_tb.dut' 41
#
# The key block is a sequence of \x01<name>\x02<value> pairs, so it is parsed as
# structure rather than regexed as text. A regex over this fails: the fields are
# separated by control characters, not letters, which is why an f..l..n..page
# pattern matched a synthetic fixture but never a real file.
_DAT_ENTRY = re.compile(r"^C\s+'(?P<key>.*)'\s+(?P<count>-?\d+)\s*$")
_FIELD = "\x01"
_VALUE = "\x02"

# Verilator instruments its own runtime package; it is not the user's design and
# would otherwise dominate the percentage (measured: it was the ONLY file the
# lcov conversion emitted, while the DUT was silently dropped).
_STDLIB_MARKERS = ("verilator/include", "verilated_std", "verilated.cpp")


def _is_stdlib(path: str) -> bool:
    p = (path or "").replace("\\", "/").lower()
    return any(m in p for m in _STDLIB_MARKERS)


def _parse_dat_fields(key: str) -> Dict[str, str]:
    """`\\x01f\\x02dut.sv\\x01l\\x0212` -> {"f": "dut.sv", "l": "12"}."""
    out: Dict[str, str] = {}
    for chunk in key.split(_FIELD):
        if not chunk or _VALUE not in chunk:
            continue
        name, _, value = chunk.partition(_VALUE)
        name = name.strip()
        if name:
            out[name] = value
    return out


def parse_verilator_dat(text: str, *, include_stdlib: bool = False) -> dict:
    """Parse Verilator's coverage.dat directly.

    Why not the lcov conversion: `verilator_coverage --write-info` on a real
    block-level run emitted only `verilated_std.sv` and dropped every counter_en
    entry, so the lcov path reported zero sources while the .dat held 52 design
    lines. Parsing the .dat is the only way to see the design under test.

    Line and toggle coverage are counted separately because they answer different
    questions: "was this statement executed" vs "did this bit ever change".
    """
    # (kind_group, file, line, object) -> best count seen
    points: Dict[tuple, int] = {}

    for raw in (text or "").splitlines():
        m = _DAT_ENTRY.match(raw.strip())
        if not m:
            continue
        try:
            count = int(m.group("count"))
        except ValueError:
            continue
        fields = _parse_dat_fields(m.group("key"))
        fname = fields.get("f") or ""
        if not fname:
            continue
        if not include_stdlib and _is_stdlib(fname):
            continue
        kind_raw = fields.get("page") or ""
        kind = kind_raw.split("/")[0].strip() or "unknown"
        # Group: line coverage is per line; toggle coverage is per bit.
        group = "line" if kind.startswith("v_line") else ("toggle" if kind.startswith("v_toggle") else kind)
        obj = fields.get("o") or ""
        point = (group, fname, fields.get("l") or "", obj)
        points[point] = max(points.get(point, 0), count)

    by_file: Dict[str, Dict[str, int]] = {}
    by_group: Dict[str, Dict[str, int]] = {}
    for (group, fname, _line, _obj), count in points.items():
        hit = 1 if count > 0 else 0
        for bucket, k in ((by_file, fname), (by_group, group)):
            slot = bucket.setdefault(k, {"hit": 0, "total": 0})
            slot["hit"] += hit
            slot["total"] += 1

    metrics: List[dict] = []
    total_hit = total_pts = 0
    for fname, s in sorted(by_file.items()):
        if not s["total"]:
            continue
        pct = round(100.0 * s["hit"] / s["total"], 1)
        metrics.append(
            {
                "name": Path(fname).name or fname,
                "path": fname,
                "pct": pct,
                "hit": s["hit"],
                "miss": s["total"] - s["hit"],
            }
        )
        total_hit += s["hit"]
        total_pts += s["total"]

    overall = round(100.0 * total_hit / total_pts, 1) if total_pts else 0.0
    holes = [m for m in metrics if m["pct"] < 90.0]
    groups = {
        k: round(100.0 * v["hit"] / v["total"], 1) if v["total"] else 0.0
        for k, v in by_group.items()
    }
    return {
        "overall": overall,
        "metrics": metrics[:80],
        "holes": sorted(holes, key=lambda x: x["pct"])[:40],
        "count": len(metrics),
        "source": "coverage.dat",
        "points": total_pts,
        "groups": groups,
        "group_points": {k: v["total"] for k, v in by_group.items()},
    }


def parse_text_report(text: str) -> dict:
    metrics: List[dict] = []
    for line in (text or "").splitlines():
        for m in _PCT.finditer(line):
            try:
                pct = float(m.group(2))
            except Exception:
                continue
            if 0 <= pct <= 100:
                metrics.append({"name": m.group(1).strip(), "pct": pct})
    seen: Dict[str, dict] = {}
    for m in metrics:
        seen[m["name"].lower()] = m
    metrics = list(seen.values())[:80]
    holes = [m for m in metrics if m["pct"] < 90]
    overall = round(sum(m["pct"] for m in metrics) / len(metrics), 1) if metrics else 0.0
    return {
        "overall": overall,
        "metrics": metrics,
        "holes": sorted(holes, key=lambda x: x["pct"]),
        "count": len(metrics),
        "source": "text_report",
    }


def parse_verilator_annotate(annotate_dir: str | Path) -> dict:
    """Summarize Verilator --annotate output (*.txt with Line Coverage headers)."""
    root = Path(annotate_dir)
    if not root.is_dir():
        return parse_text_report("")
    metrics: List[dict] = []
    total_hit = total_lines = 0
    for path in sorted(root.rglob("*.txt")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        hit = miss = 0
        for line in text.splitlines():
            # Annotate lines often start with count or %000000 for uncovered
            if re.match(r"^%0+", line) or re.match(r"^0\s+", line):
                miss += 1
            elif re.match(r"^[1-9]\d*\s+", line):
                hit += 1
        lines = hit + miss
        if lines == 0:
            continue
        pct = round(100.0 * hit / lines, 1)
        metrics.append({"name": path.name, "pct": pct, "hit": hit, "miss": miss})
        total_hit += hit
        total_lines += lines
    overall = round(100.0 * total_hit / total_lines, 1) if total_lines else 0.0
    if not metrics and total_lines == 0:
        # Fallback: look for coverage.info style
        info = root / "coverage.info"
        if info.is_file():
            return parse_lcov_info(info.read_text(encoding="utf-8", errors="ignore"))
    holes = [m for m in metrics if m["pct"] < 90]
    return {
        "overall": overall,
        "metrics": metrics[:80],
        "holes": sorted(holes, key=lambda x: x["pct"])[:40],
        "count": len(metrics),
        "source": "verilator_annotate",
        "lines_hit": total_hit,
        "lines_total": total_lines,
    }


def parse_lcov_info(text: str) -> dict:
    metrics: List[dict] = []
    cur = None
    lh = lf = 0
    for line in (text or "").splitlines():
        if line.startswith("SF:"):
            cur = line[3:].strip().split("/")[-1]
            lh = lf = 0
        elif line.startswith("LH:"):
            try:
                lh = int(line[3:])
            except Exception:
                pass
        elif line.startswith("LF:"):
            try:
                lf = int(line[3:])
            except Exception:
                pass
        elif line.startswith("end_of_record") and cur and lf:
            pct = round(100.0 * lh / lf, 1)
            metrics.append({"name": cur, "pct": pct, "hit": lh, "miss": max(0, lf - lh)})
            cur = None
    overall = round(sum(m["pct"] for m in metrics) / len(metrics), 1) if metrics else 0.0
    holes = [m for m in metrics if m["pct"] < 90]
    return {
        "overall": overall,
        "metrics": metrics[:80],
        "holes": sorted(holes, key=lambda x: x["pct"])[:40],
        "count": len(metrics),
        "source": "lcov",
    }


def collect_coverage(work_dir: str | Path, *, sandbox: Optional[str] = None) -> Optional[dict]:
    """Collect Verilator coverage from a finished build/sim directory.

    Verilator writes `coverage.dat` during a `--coverage-line --coverage-toggle`
    run; that file holds the real per-point counts.

    Why this parses the .dat instead of the lcov conversion: measured on a real
    block-level run, `verilator_coverage --write-info` emitted only
    `verilated_std.sv` (Verilator's own runtime) and dropped all 156 counter_en
    entries, so the lcov path reported 0 sources. Direct parsing is the only way
    to see the design under test.

    Returns None when no data was produced, so callers can distinguish "no
    coverage collected" from "0% coverage" — those are not the same claim.
    """
    from pathlib import Path as _P

    root = _P(work_dir)
    dat = root / "coverage.dat"
    if not dat.is_file():
        cands = sorted(root.rglob("coverage.dat"))
        if not cands:
            return None
        dat = cands[0]

    try:
        text = dat.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return None

    summary = parse_verilator_dat(text)
    if not summary.get("count"):
        # Nothing user-side instrumented. Fall back to the annotate directory in
        # case the caller ran Verilator's own annotation step.
        alt = summarize_coverage_dat(root)
        if alt and not alt.get("note") and alt.get("count"):
            return alt
        # Coverage was enabled but produced no design points: distinguish this
        # from "not collected" so the gate can say why it has no number.
        summary["note"] = "coverage enabled but no design points were instrumented"
        return summary
    return summary


def summarize_coverage_dat(work_dir: str | Path) -> Optional[dict]:
    """If coverage.dat exists, try annotate into work_dir/cov_ann and parse."""
    import subprocess

    root = Path(work_dir)
    dat = root / "coverage.dat"
    if not dat.is_file():
        # Verilator sometimes writes under obj_dir
        cands = list(root.rglob("coverage.dat"))
        if not cands:
            return None
        dat = cands[0]
    exe = find_tool("verilator_coverage")
    if not exe:
        return {"overall": 0.0, "metrics": [], "holes": [], "count": 0, "source": "coverage.dat", "note": "verilator_coverage not installed"}
    ann = root / "cov_ann"
    ann.mkdir(exist_ok=True)
    try:
        subprocess.run(
            [exe, "--annotate", str(ann), str(dat)],
            capture_output=True,
            text=True,
            timeout=60,
            cwd=str(root),
        )
    except Exception as e:
        return {
            "overall": 0.0, "metrics": [], "holes": [], "count": 0, "source": "coverage.dat",
            "note": public_error(e, "verilator_coverage annotate"),
        }
    return parse_verilator_annotate(ann)


def trend_points(runs: List[dict], *, limit: int = 30) -> dict:
    """Build a compact coverage trend series from coverage_runs docs."""
    pts = []
    for r in runs[:limit]:
        pts.append(
            {
                "id": r.get("id"),
                "created_at": r.get("created_at"),
                "overall": r.get("overall"),
                "source": r.get("source"),
                "simulation_id": r.get("simulation_id"),
                "filename": r.get("filename"),
            }
        )
    overalls = [p["overall"] for p in pts if isinstance(p.get("overall"), (int, float))]
    delta = None
    if len(overalls) >= 2:
        delta = round(overalls[0] - overalls[-1], 1)
    return {
        "points": list(reversed(pts)),
        "latest": overalls[0] if overalls else None,
        "delta_vs_oldest": delta,
        "count": len(pts),
    }


def merge_metric_lists(runs: List[dict]) -> dict:
    """Average overlapping metric names across coverage run summaries (simple merge)."""
    buckets: Dict[str, List[float]] = {}
    for r in runs:
        for m in r.get("metrics") or []:
            name = str(m.get("name") or "").strip()
            pct = m.get("pct")
            if not name or not isinstance(pct, (int, float)):
                continue
            buckets.setdefault(name, []).append(float(pct))
    metrics = [
        {"name": name, "pct": round(sum(vals) / len(vals), 1), "samples": len(vals)}
        for name, vals in sorted(buckets.items())
    ][:80]
    overall = round(sum(m["pct"] for m in metrics) / len(metrics), 1) if metrics else 0.0
    holes = [m for m in metrics if m["pct"] < 90]
    return {
        "overall": overall,
        "metrics": metrics,
        "holes": sorted(holes, key=lambda x: x["pct"])[:40],
        "count": len(metrics),
        "source": "merged_runs",
        "merged_from": len(runs),
    }
