"""One learning cycle for the ChipSutra model: gate → export → model card.

    python scripts/learning_cycle.py            # export + model card (no Verilator needed)
    python scripts/learning_cycle.py --gate     # also run prove_designs.py first; abort export if red
    python scripts/learning_cycle.py --messages # also write Modelfile MESSAGE candidates (human-reviewed)

Writes:
  storage/lora/chipsutra_exp_{sft,repair}.jsonl, chipsutra_pref.jsonl, experience_meta.json
  models/chipsutra-vlsi/learning/MODEL_CARD.md       what the model has learned, from what, and
                                                      whether a QLoRA pass is justified yet
  models/chipsutra-vlsi/learning/MESSAGES_candidate.txt  top exemplars as Modelfile few-shots (review
                                                      before pasting into Modelfile.*)

Nothing here trains weights. The fine-tune itself is the offline step in LORA.md and
only makes sense once experience_meta.ready is true and the skeleton gate is green.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
MODEL_DIR = REPO / "models" / "chipsutra-vlsi"
LEARN_DIR = MODEL_DIR / "learning"
sys.path.insert(0, str(ROOT))
from core.layout import EVAL_SUITE_DIR, storage_dir  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))


def run_gate() -> dict:
    """prove_designs.py as the judge; the report it writes is the truth."""
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "prove_designs.py")],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=3600,
    )
    rep_path = EVAL_SUITE_DIR / "reports" / "week1.json"
    report = {}
    if rep_path.is_file():
        try:
            report = json.loads(rep_path.read_text(encoding="utf-8"))
        except Exception:
            report = {}
    return {"exit": proc.returncode, "ok": proc.returncode == 0, "report": report, "tail": proc.stdout[-1500:]}


def _gate_summary(report: dict) -> str:
    if not report:
        return "no report"
    parts = []
    for key in ("designs", "styles", "specs", "negatives"):
        sec = report.get(key)
        if isinstance(sec, dict) and "passed" in sec and "total" in sec:
            parts.append(f"{key} {sec['passed']}/{sec['total']}")
        elif isinstance(sec, list):
            ok = sum(1 for r in sec if r.get("ok") or r.get("pass") or r.get("mutant_killed"))
            parts.append(f"{key} {ok}/{len(sec)}")
    return ", ".join(parts) or "see week1.json"


def write_messages_candidate(path: Path, k: int = 3) -> int:
    """Top proven benches as Modelfile MESSAGE few-shot candidates (never auto-applied)."""
    from exemplar_memory import find_exemplars
    from learning_loop import experience_path, iter_jsonl

    # Collect per-protocol best exemplars using the same trust rules as the live loop.
    protocols = {}
    for e in iter_jsonl(experience_path()):
        protocols.setdefault(e.get("protocol") or "generic", e.get("ports") or [])
    blocks = []
    for proto, ports in protocols.items():
        port_dicts = []
        for p in ports:
            bits = p.split(":")
            if len(bits) == 3:
                port_dicts.append({"direction": {"i": "input", "o": "output"}.get(bits[0], "inout"), "name": bits[1], "bits": bits[2]})
        for ex in find_exemplars(protocol=proto, ports=port_dicts, k=1):
            blocks.append((ex["score"], proto, ex))
    blocks.sort(key=lambda t: t[0], reverse=True)
    lines = [
        "# Candidate Modelfile MESSAGE few-shots from this workspace's proven benches.",
        "# Review each one, then paste into models/chipsutra-vlsi/Modelfile.* under the existing MESSAGE block.",
        f"# generated {datetime.now(timezone.utc).isoformat()}",
        "",
    ]
    for _s, proto, ex in blocks[:k]:
        lines.append(
            f'MESSAGE user """Generate a class-based Pure SV testbench (NO UVM) for DUT `{ex["dut"]}` '
            f'(protocol {proto}). Follow the proven scoreboard/driver pattern."""'
        )
        lines.append('MESSAGE assistant """' + ex["excerpt"].replace('"""', "'''") + '"""')
        lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return min(k, len(blocks))


def write_model_card(path: Path, *, exp_meta: dict, gate: dict | None, messages_written: int | None) -> None:
    st = exp_meta.get("status") or {}
    ft = st.get("finetune") or {}
    version = (MODEL_DIR / "VERSION").read_text(encoding="utf-8").strip() if (MODEL_DIR / "VERSION").is_file() else "?"
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    rows = [
        "# ChipSutra-VLSI model card (learning state)",
        "",
        f"Generated {now} by `scripts/learning_cycle.py`. Prompt/Modelfile version `{version}`.",
        "",
        "## What the model is",
        "",
        "`chipsutra-vlsi` = Qwen2.5-Coder (3b/7b) + ChipSutra Modelfile system prompt + baked few-shots.",
        "Known DUT classes are benched by Python skeletons; the model writes benches for the rest and",
        "repairs its own output from Verilator/sim evidence. The skeleton gate (`prove_designs.py`) is the judge.",
        "",
        "## Learning loops",
        "",
        "| Loop | State | Evidence |",
        "|---|---|---|",
        f"| Exemplar memory (in-context, per DUT class) | live | {st.get('proven_benches', 0)} proven benches, {st.get('rated_up', 0)} engineer-approved |",
        f"| Fail→fix pairs (Verilator/sim/human) | live | {st.get('failfix_pairs', 0)} pairs ({st.get('failfix_verified', 0)} verified, {st.get('failfix_human', 0)} human) |",
        f"| Preference pairs (raw draft vs passing final) | live | {st.get('preference_pairs', 0)} |",
        f"| Engineer feedback | live | +1: {st.get('rated_up', 0)}, -1: {st.get('rated_down', 0)} |",
        f"| QLoRA fine-tune | {'ready' if ft.get('ready') else 'collecting'} | {ft.get('pairs', 0)}/{ft.get('pairs_needed', '?')} pairs, {st.get('experiences', 0)}/{ft.get('experiences_needed', '?')} experiences |",
        "",
        "## Exported this cycle",
        "",
        f"- SFT rows: {exp_meta.get('sft', 0)}",
        f"- Repair rows: {exp_meta.get('repair', 0)}",
        f"- Preference pairs: {exp_meta.get('pref', 0)}",
        f"- Files: `{Path(exp_meta.get('files', {}).get('sft', '')).parent}`",
    ]
    if messages_written is not None:
        rows.append(f"- Modelfile MESSAGE candidates written: {messages_written} (review `MESSAGES_candidate.txt`)")
    rows += ["", "## Where experience comes from", ""]
    for proto, n in (st.get("by_protocol") or {}).items():
        rows.append(f"- {proto}: {n} generations, {(st.get('exemplar_protocols') or {}).get(proto, 0)} usable as exemplars")
    if st.get("fail_categories"):
        rows += ["", "## Recurring failure categories", ""]
        for cat, n in st["fail_categories"].items():
            rows.append(f"- {cat}: {n}")
    rows += ["", "## Gate", ""]
    if gate is None:
        rows.append("- Not run this cycle (`--gate` to include). Train only on a green gate.")
    else:
        rows.append(f"- prove_designs.py exit {gate.get('exit')}: {_gate_summary(gate.get('report') or {})}")
    rows += [
        "",
        "## Next step",
        "",
        ft.get("note") or "",
        "",
        "Fine-tune recipe: `models/chipsutra-vlsi/LORA.md`. Training stays on-prem; this repo never ships weights.",
        "",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(rows), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gate", action="store_true", help="run prove_designs.py first; skip export when red")
    ap.add_argument("--messages", action="store_true", help="write Modelfile MESSAGE candidates")
    ap.add_argument("--out", type=str, default=str(storage_dir() / "lora"))
    args = ap.parse_args()

    gate = None
    if args.gate:
        gate = run_gate()
        print(f"gate: exit={gate['exit']} {_gate_summary(gate.get('report') or {})}")
        if not gate["ok"]:
            print("gate red — not exporting training rows from this tree")
            return 2

    from export_lora_dataset import write_experience

    exp_meta = write_experience(Path(args.out))
    messages_written = None
    if args.messages:
        messages_written = write_messages_candidate(LEARN_DIR / "MESSAGES_candidate.txt")
    write_model_card(LEARN_DIR / "MODEL_CARD.md", exp_meta=exp_meta, gate=gate, messages_written=messages_written)
    print(
        json.dumps(
            {
                "sft": exp_meta["sft"],
                "repair": exp_meta["repair"],
                "pref": exp_meta["pref"],
                "ready": exp_meta["ready"],
                "model_card": str(LEARN_DIR / "MODEL_CARD.md"),
                "messages_candidate": messages_written,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
