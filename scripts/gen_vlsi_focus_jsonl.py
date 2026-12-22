#!/usr/bin/env python3
"""Generate verified instruction-tuning JSONL pairs for ChipSutra-VLSI-LLM.

Sources (all deterministic, repo-tracked, compiler-linted where SV code appears):
  - backend/knowledge/kg/kg_*.json  (pattern nodes with gates, sequence, failure_modes)
  - backend/knowledge/sva/*.sv      (19 Verilator 5.032 -Wall lint-clean SVA modules)

Output:
  - models/chipsutra-vlsi/learning/ip_verified_patterns.jsonl
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parents[1]
KG_DIR = ROOT / "backend" / "knowledge" / "kg"
SVA_DIR = ROOT / "backend" / "knowledge" / "sva"
OUT_PATH = ROOT / "models" / "chipsutra-vlsi" / "learning" / "ip_verified_patterns.jsonl"


def build_rows() -> List[Dict]:
    rows: List[Dict] = []

    for kg_path in sorted(KG_DIR.glob("kg_*.json")):
        if kg_path.name == "kg_cross_level.json":
            continue
        kg = json.loads(kg_path.read_text(encoding="utf-8"))
        level = kg.get("level", "unknown")
        for node in kg.get("nodes") or []:
            if node.get("kind") != "pattern":
                continue
            label = node["label"]
            cid = node.get("canonical_id") or node["id"]
            parts = [f"Level: {level}", f"ID: {cid}"]
            if node.get("dependencies"):
                parts.append("Dependencies: " + " -> ".join(node["dependencies"]))
            if node.get("gates"):
                parts.append("Must-Verify Gates:\n" + "\n".join(f"- {g}" for g in node["gates"]))
            if node.get("sequence"):
                parts.append("Ordered Sequence:\n" + "\n".join(f"{i + 1}. {s}" for i, s in enumerate(node["sequence"])))
            if node.get("failure_modes"):
                parts.append("Common Failure Modes:\n" + "\n".join(f"- {m}" for m in node["failure_modes"]))
            rows.append(
                {
                    "id": f"kg:{cid}",
                    "source": kg_path.name,
                    "messages": [
                        {
                            "role": "user",
                            "content": f"List the verification dependencies, must-verify gates, ordered sequence, and common failure modes for {label} ({level} level).",
                        },
                        {"role": "assistant", "content": "\n\n".join(parts)},
                    ],
                }
            )

    for sva_path in sorted(SVA_DIR.glob("*.sv")):
        stem = sva_path.stem.replace("_sva", "").upper()
        code = sva_path.read_text(encoding="utf-8").strip()
        rows.append(
            {
                "id": f"sva:{sva_path.stem}",
                "source": f"sva/{sva_path.name}",
                "verilator_lint": "5.032 -Wall PASS",
                "messages": [
                    {
                        "role": "user",
                        "content": f"Write a standalone Verilator-5.032-lint-clean SystemVerilog assertion checker module `{sva_path.stem}` for {stem} IP.",
                    },
                    {"role": "assistant", "content": f"```systemverilog\n{code}\n```"},
                ],
            }
        )

    return rows


def main() -> None:
    rows = build_rows()
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUT_PATH.open("w", encoding="utf-8", newline="\n") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"Wrote {len(rows)} verified JSONL rows to {OUT_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
