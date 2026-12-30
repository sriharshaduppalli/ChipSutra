"""Export all backend/knowledge/ docs + verified LoRA rows into one curriculum JSONL.

Produces `backend/storage/lora/chipsutra_full_curriculum.jsonl` (never committed
to git) plus `curriculum_meta.json` summarizing counts per hierarchy level:
Block -> IP/Protocol -> Subsystem -> SoC -> Chiplet -> Formal/Sign-off -> UVM.
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Dict, List

try:
    from core.layout import BACKEND_DIR, REPO_DIR as REPO_ROOT
except ModuleNotFoundError:
    import os

    BACKEND_DIR = Path(os.environ.get("CHIPSUTRA_BACKEND_DIR") or Path.cwd())
    REPO_ROOT = BACKEND_DIR.parent
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))

import rag  # noqa: E402

SYSTEM_PROMPT = (
    "You are ChipSutra-VLSI, a principal SystemVerilog RTL, DV, formal, and "
    "chiplet/SoC verification engineer. Give accurate, synthesizable, "
    "Verilator -Wall clean guidance grounded in protocol rules and honest "
    "verification gates (is_tool_of_record=false for OSS EDA)."
)


def classify_hierarchy(source: str) -> str:
    s = (source or "").lower()
    if any(k in s for k in ("chiplet", "interchiplet", "d2d")):
        return "chiplet"
    if any(k in s for k in ("soc_", "vlsi_soc_dft_power")):
        return "soc"
    if "subsystem_" in s:
        return "subsystem"
    if any(k in s for k in ("protocol_vip_", "ip_protocol", "ip_extended", "ip_sva", "vlsi_protocols_compact")):
        return "ip_protocol"
    if any(k in s for k in ("formal", "sva_", "covergroup", "verification_stages", "verification_techniques", "oss_eda")):
        return "formal_signoff"
    if any(k in s for k in ("uvm_", "ovm_vmm")):
        return "uvm"
    if any(k in s for k in ("llm_policy", "sim_debug", "fpga_lint", "icarus_notes")):
        return "policy_debug"
    return "block_sv"


def prompt_for_chunk(hierarchy: str, source: str, title: str) -> str:
    topic = (title or Path(source).stem).replace("_", " ").strip()
    if hierarchy == "chiplet":
        return f"Explain the chiplet / die-to-die architecture, verification checks, and SystemVerilog patterns for: {topic}."
    if hierarchy == "soc":
        return f"Provide SoC-level integration, DFT/power, and verification sign-off guidance for: {topic}."
    if hierarchy == "subsystem":
        return f"Provide subsystem-level integration, bus connectivity, and verification guidance for: {topic}."
    if hierarchy == "ip_protocol":
        return f"Provide protocol rules, handshake requirements, and synthesizable SystemVerilog / SVA patterns for: {topic}."
    if hierarchy == "formal_signoff":
        return f"Provide formal verification, SVA assertion, coverage, and sign-off guidance for: {topic}."
    if hierarchy == "uvm":
        return f"Explain the UVM verification methodology, component structure, and SystemVerilog usage for: {topic}."
    if hierarchy == "policy_debug":
        return f"Explain the ChipSutra engineering policy or debug workflow for: {topic}."
    return f"Provide synthesizable SystemVerilog and block-level verification guidance for: {topic}."


def export_curriculum(out_path: Path | None = None) -> Dict:
    out_dir = BACKEND_DIR / "storage" / "lora"
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_path or (out_dir / "chipsutra_full_curriculum.jsonl")

    seen = set()
    rows: List[Dict] = []
    counts: Counter = Counter()

    def _add(tag: str, hierarchy: str, source: str, messages: List[Dict]) -> None:
        if not messages:
            return
        key = json.dumps(messages, sort_keys=True, ensure_ascii=True)
        if key in seen:
            return
        seen.add(key)
        rows.append({"tag": tag, "hierarchy": hierarchy, "source": source, "messages": messages})
        counts[hierarchy] += 1

    # 1) All curated backend/knowledge/ chunks via rag.load_chunks()
    chunks = rag.load_chunks()
    for ch in chunks:
        src = str(ch.get("source") or "").strip()
        title = str(ch.get("title") or "").strip()
        body = str(ch.get("body") or "").strip()
        if len(body) < 80:
            continue
        hier = classify_hierarchy(src)
        user_msg = prompt_for_chunk(hier, src, title)
        _add(
            "knowledge",
            hier,
            src,
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_msg},
                {"role": "assistant", "content": body},
            ],
        )

    # 2) Existing verified JSONL datasets (if present locally)
    extra_sources = [
        ("verified_dv", "verified_examples", out_dir / "chipsutra_dv.jsonl"),
        ("verified_ip", "ip_protocol", REPO_ROOT / "models" / "chipsutra-vlsi" / "learning" / "ip_verified_patterns.jsonl"),
        ("focus_policy", "policy_debug", REPO_ROOT / "models" / "chipsutra-vlsi" / "learning" / "chipsutra_focus.jsonl"),
        ("exp_repair", "verified_repair", out_dir / "chipsutra_exp_repair.jsonl"),
        ("exp_sft", "verified_sft", out_dir / "chipsutra_exp_sft.jsonl"),
    ]
    for tag, hier, fp in extra_sources:
        if not fp.is_file():
            continue
        for line in fp.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            msgs = rec.get("messages")
            if isinstance(msgs, list) and msgs:
                _add(tag, hier, fp.name, msgs)

    with dest.open("w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=True) + "\n")

    meta = {
        "total_rows": len(rows),
        "knowledge_chunks_seen": len(chunks),
        "out": str(dest.relative_to(REPO_ROOT)).replace("\\", "/"),
        "by_hierarchy": dict(sorted(counts.items())),
        "size_mb": round(dest.stat().st_size / (1024 * 1024), 2),
    }
    meta_path = out_dir / "curriculum_meta.json"
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return meta


if __name__ == "__main__":
    print(json.dumps(export_curriculum(), indent=2))
