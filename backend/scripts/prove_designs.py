"""Design gate: skeleton bench, Verilator PASS, one killed mutant.

Usage (from backend/):
  python scripts/prove_designs.py
  python scripts/prove_designs.py --names counter_en,alu4
  python scripts/prove_designs.py --negatives-only
  python scripts/prove_designs.py --styles-only      # RTL styles + spec inputs, no mutants

Three ladders:
  duts/      golden DUTs — compile, sim PASS, one mutant killed (Week 1).
  styles/    RTL in other styles (1995, params, typedefs, multi-clock, inout, FSM,
             wrapper, AXI burst) — must be admitted and the bench must compile and
             run; golden ones must also PASS. Unproven is a valid outcome here.
  specs/     specifications with a port list — must be admitted via the spec IR and
             the bench must compile against the generated port stub.
  negatives/ must carry the right label (unproven / first module / refuse + reason).

Writes eval_suite/reports/week1.json. Exit 1 on any miss.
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

from bench_claim import admit_tb_source, dut_stub_sv  # noqa: E402
from dv_mutation import generate_mutants  # noqa: E402
from dv_verify import verilator_bin, verify_testbench  # noqa: E402
from rtl_ports import extract_modules  # noqa: E402
from tb_skeleton import render_class_sv_tb  # noqa: E402

SUITE = EVAL_SUITE_DIR
DUTS = SUITE / "duts"
STYLES = SUITE / "styles"
SPECS = SUITE / "specs"
NEG = SUITE / "negatives"
OUT = SUITE / "chipsutra_out"
REPORTS = SUITE / "reports"

# What each negative must come back as.
NEGATIVE_EXPECT = {
    "unknown_box.sv": {"label": "unproven"},
    "two_mods.sv": {"benched_module": "alpha", "first_module_only": True},
    "no_ports.txt": {"action": "refuse", "reason": "no_port_list"},
    "spec_no_ports.md": {"action": "refuse", "reason": "no_port_list"},
    "vhdl_entity.vhd": {"action": "refuse", "reason": "vhdl_not_supported"},
    "interface_port.sv": {"action": "refuse", "reason": "interface_ports_unsupported"},
    "unpacked_port.sv": {"action": "refuse", "reason": "unsupported_port_type"},
}

# Styles that must come out golden (a known model matches their ports).
STYLE_GOLDEN = {"legacy_1995_counter", "sync_rst_counter_2001"}
# Styles that must be flagged as needing user VIP.
STYLE_VIP = {"axi4_burst_stub"}


def _one_kill(rtl: str, tb: str, rtl_name: str, tb_name: str) -> dict:
    tried = []
    for name, mutated in generate_mutants(rtl):
        tried.append(name)
        r = verify_testbench(
            [(rtl_name, mutated)], tb, tb_name=tb_name, mode="run", timeout_s=90.0
        )
        if r.get("reason") == "verilator_failed" and r.get("sim_pass") is None:
            continue
        if not r.get("ok"):
            return {"killed": True, "mutant": name, "tried": tried}
    return {"killed": False, "mutant": None, "tried": tried}


def prove_one(path: Path) -> dict:
    rtl = path.read_text(encoding="utf-8")
    claim = admit_tb_source(rtl)
    row = {
        "design": path.stem,
        "label": claim.get("label"),
        "benched_module": claim.get("benched_module"),
        "eval0": False,
        "eval1": False,
        "mutant_killed": False,
        "mutant": None,
    }
    if claim.get("action") != "bench":
        row["error"] = claim.get("reason")
        return row
    mod = extract_modules(rtl)[0]
    tb = render_class_sv_tb(mod, cycles=16, seed=1)
    OUT.mkdir(parents=True, exist_ok=True)
    tb_name = f"{path.stem}_tb.sv"
    (OUT / tb_name).write_text(tb, encoding="utf-8")
    base = verify_testbench(
        [(path.name, rtl)], tb, tb_name=tb_name, mode="run", timeout_s=90.0
    )
    row["eval0"] = base.get("reason") != "verilator_failed" or base.get("sim_pass") is not None
    # Compile succeeded when we reached simulation, or the run passed.
    if base.get("sim_pass") is not None or base.get("reason") == "sim_failed":
        row["eval0"] = True
    elif base.get("reason") == "verilator_failed":
        row["eval0"] = False
    row["eval1"] = bool(base.get("ok"))
    row["reason"] = base.get("reason")
    if not row["eval1"]:
        row["errors"] = (base.get("errors") or [])[:4]
        tail = (base.get("sim_log") or base.get("log") or "")[-300:]
        row["log_tail"] = tail
        return row
    kill = _one_kill(rtl, tb, path.name, tb_name)
    row["mutant_killed"] = bool(kill["killed"])
    row["mutant"] = kill.get("mutant")
    row["mutants_tried"] = kill.get("tried")
    return row


def prove_negatives() -> list:
    rows = []
    for fname, expect in NEGATIVE_EXPECT.items():
        path = NEG / fname
        if not path.is_file():
            rows.append({"design": path.stem, "expect": expect, "ok": False, "error": "missing file"})
            continue
        claim = admit_tb_source(path.read_text(encoding="utf-8"))
        got = {k: claim.get(k) for k in expect}
        row = {
            "design": path.stem,
            "expect": expect,
            "got": got,
            "label": claim.get("label"),
            "ok": all(claim.get(k) == v for k, v in expect.items()),
        }
        if fname == "unknown_box.sv" and claim.get("action") == "bench" and claim.get("module"):
            from tb_staged import assert_driver_covers_scenarios

            tb = render_class_sv_tb(claim["module"], cycles=8, seed=1)
            gate = assert_driver_covers_scenarios(tb, claim["module"])
            row["scenarios_ok"] = gate["ok"]
            row["scenarios_missing"] = gate["missing"]
            row["ok"] = bool(row["ok"] and gate["ok"])
        rows.append(row)
    return rows


def prove_style(path: Path) -> dict:
    """RTL in another style: admitted, bench compiles and runs; golden ones must PASS."""
    rtl = path.read_text(encoding="utf-8")
    claim = admit_tb_source(rtl)
    row = {
        "design": path.stem,
        "kind": "style",
        "label": claim.get("label"),
        "benched_module": claim.get("benched_module"),
        "vip_required": bool(claim.get("vip_required")),
        "protocol": claim.get("protocol"),
        "eval0": False,
        "eval1": None,
        "ok": False,
    }
    if claim.get("action") != "bench":
        row["error"] = claim.get("reason")
        return row
    mod = claim["module"]
    tb = render_class_sv_tb(mod, cycles=16, seed=1)
    OUT.mkdir(parents=True, exist_ok=True)
    tb_name = f"{path.stem}_tb.sv"
    (OUT / tb_name).write_text(tb, encoding="utf-8")
    res = verify_testbench([(path.name, rtl)], tb, tb_name=tb_name, mode="run", timeout_s=90.0)
    compiled = res.get("sim_pass") is not None or res.get("reason") == "sim_failed"
    row["eval0"] = bool(compiled)
    row["eval1"] = res.get("sim_pass")
    row["reason"] = res.get("reason")
    if not compiled:
        row["errors"] = (res.get("errors") or [])[:4]
    if compiled and res.get("sim_pass") is False:
        log = res.get("sim_log") or res.get("log") or ""
        row["fail_lines"] = [ln.strip() for ln in log.splitlines() if "error" in ln.lower() or "FAIL" in ln][:4]
    want_golden = path.stem in STYLE_GOLDEN
    want_vip = path.stem in STYLE_VIP
    row["ok"] = bool(
        compiled
        and (row["label"] == "golden") == want_golden
        and (not want_golden or res.get("sim_pass") is True)
        and row["vip_required"] == want_vip
    )
    if row["label"] == "unproven" and not row["vip_required"]:
        from tb_staged import assert_driver_covers_scenarios

        gate = assert_driver_covers_scenarios(tb, mod)
        row["scenarios_ok"] = gate["ok"]
        row["scenarios_missing"] = gate["missing"]
        row["independent_checker"] = gate["independent_checker"]
        row["ok"] = bool(row["ok"] and gate["ok"])
    return row


def prove_spec(path: Path) -> dict:
    """A specification with a port list: admitted via spec IR, bench compiles against the stub."""
    text = path.read_text(encoding="utf-8")
    claim = admit_tb_source(text)
    row = {
        "design": path.stem,
        "kind": "spec",
        "label": claim.get("label"),
        "source": claim.get("source"),
        "benched_module": claim.get("benched_module"),
        "port_count": claim.get("port_count"),
        "eval0": False,
        "ok": False,
    }
    if claim.get("action") != "bench" or claim.get("source") != "spec":
        row["error"] = claim.get("reason") or f"source={claim.get('source')}"
        return row
    mod = claim["module"]
    row["ports"] = [f"{p['direction'][0]}:{p['name']}:{p['bits']}" for p in mod["ports"]]
    tb = render_class_sv_tb(mod, cycles=8, seed=1)
    stub = dut_stub_sv(mod)
    OUT.mkdir(parents=True, exist_ok=True)
    tb_name = f"{path.stem}_spec_tb.sv"
    (OUT / tb_name).write_text(tb, encoding="utf-8")
    (OUT / f"{path.stem}_stub.sv").write_text(stub, encoding="utf-8")
    res = verify_testbench(
        [(f"{mod['name']}_stub.sv", stub)], tb, tb_name=tb_name, mode="lint", timeout_s=90.0
    )
    row["eval0"] = bool(res.get("ok"))
    row["reason"] = res.get("reason")
    if not res.get("ok"):
        row["errors"] = (res.get("errors") or [])[:4]
    row["ok"] = row["eval0"]
    return row


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--names", default="", help="comma-separated DUT stems")
    ap.add_argument("--negatives-only", action="store_true")
    ap.add_argument("--styles-only", action="store_true", help="styles + specs only")
    args = ap.parse_args()

    if not verilator_bin() and not args.negatives_only:
        print("verilator missing")
        return 2

    negatives = prove_negatives()
    for row in negatives:
        print(
            f"NEG {row['design']}: ok={row['ok']} "
            + " ".join(f"{k}={v}" for k, v in row.items() if k not in ("design", "ok"))
        )

    styles: list = []
    specs: list = []
    want = {n.strip() for n in args.names.split(",") if n.strip()} if args.names else set()
    if not args.negatives_only:
        t0 = time.perf_counter()
        for path in sorted(STYLES.glob("*.*v")):
            if want and path.stem not in want:
                continue
            row = prove_style(path)
            styles.append(row)
            print(
                f"{'PASS' if row['ok'] else 'FAIL'} style/{row['design']}: label={row['label']} "
                f"eval0={row['eval0']} sim={row['eval1']} vip={row['vip_required']} "
                f"({time.perf_counter() - t0:.0f}s)",
                flush=True,
            )
            for e in (row.get("errors") or []) + (row.get("fail_lines") or []):
                print("   ", e)
    if not args.negatives_only and not args.names:
        for path in sorted(SPECS.iterdir()):
            if not path.is_file():
                continue
            row = prove_spec(path)
            specs.append(row)
            print(
                f"{'PASS' if row['ok'] else 'FAIL'} spec/{row['design']}: label={row['label']} "
                f"module={row['benched_module']} ports={row.get('port_count')} compiled={row['eval0']} "
                f"({time.perf_counter() - t0:.0f}s)",
                flush=True,
            )
            for e in row.get("errors") or []:
                print("   ", e)

    designs = []
    if not args.negatives_only and not args.styles_only:
        paths = sorted(DUTS.glob("*.sv"))
        if args.names:
            want = {n.strip() for n in args.names.split(",") if n.strip()}
            paths = [p for p in paths if p.stem in want]
        t0 = time.perf_counter()
        for path in paths:
            row = prove_one(path)
            designs.append(row)
            flag = "PASS" if row["eval1"] and row["mutant_killed"] and row["label"] == "golden" else "FAIL"
            print(
                f"{flag} {row['design']}: label={row['label']} eval0={row['eval0']} "
                f"eval1={row['eval1']} mutant={row.get('mutant')} "
                f"({time.perf_counter() - t0:.0f}s)",
                flush=True,
            )
            if row.get("errors"):
                for e in row["errors"]:
                    print("   ", e)

    report_path = REPORTS / "week1.json"
    prev = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else {}
    if args.names:
        by = {r["design"]: r for r in prev.get("designs") or []}
        for row in designs:
            by[row["design"]] = row
        designs = [by[k] for k in sorted(by)]
        by_s = {r["design"]: r for r in prev.get("styles") or []}
        for row in styles:
            by_s[row["design"]] = row
        styles = [by_s[k] for k in sorted(by_s)]
        specs = prev.get("specs") or []
    if args.negatives_only:
        styles = prev.get("styles") or []
        specs = prev.get("specs") or []
    if args.styles_only or args.negatives_only:
        designs = prev.get("designs") or []
    report = {"designs": designs, "styles": styles, "specs": specs, "negatives": negatives}
    REPORTS.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    neg_bad = [r for r in negatives if not r["ok"]]
    dut_bad = [
        r
        for r in designs
        if not (r["label"] == "golden" and r["eval0"] and r["eval1"] and r["mutant_killed"])
    ]
    style_bad = [r for r in styles if not r.get("ok")]
    spec_bad = [r for r in specs if not r.get("ok")]
    print(
        f"designs {len(designs) - len(dut_bad)}/{len(designs)}  "
        f"styles {len(styles) - len(style_bad)}/{len(styles)}  "
        f"specs {len(specs) - len(spec_bad)}/{len(specs)}  "
        f"negatives {len(negatives) - len(neg_bad)}/{len(negatives)}"
    )
    return 1 if neg_bad or dut_bad or style_bad or spec_bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
