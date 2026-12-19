"""Learning loops for the ChipSutra model — durable experience, not just scores.

Every testbench Generate leaves a record the model can learn from later:

  storage/learning/experience.jsonl   one row per generation (ports, protocol,
                                      claim, first draft, final bench, lint,
                                      Verilator, sim, mutation, rating)
  storage/learning/failfix_pairs.jsonl one row per repair: the broken bench, the
                                      tool evidence, and the fixed bench
                                      (mechanical, model, closed loop, or a
                                      human's corrected output)
  storage/learning/feedback.jsonl     thumbs + notes keyed by generation_id

These feed three loops:
  1. exemplar_memory  — proven benches from this workspace are retrieved into the
                        next prompt for the same DUT class (in-context learning,
                        live today, no GPU).
  2. export_lora_dataset --experience — SFT rows, repair rows, and preference
                        pairs (raw draft rejected / passing bench chosen) for the
                        QLoRA step described in models/chipsutra-vlsi/LORA.md.
  3. learning_status   — how far the dataset is from the fine-tune threshold,
                        so nobody trains on five examples.

All writes are best-effort appends and never raise into Generate.
"""
from __future__ import annotations

import json
import logging
import os
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional

_log = logging.getLogger("chipsutra.learning")

# Counters for the honest status surface (see learning_health).
_WRITE_ERRORS = 0
_LAST_WRITE_ERROR: Optional[str] = None

# ---- paths -----------------------------------------------------------------
_DEFAULT_DIR = Path(__file__).resolve().parent / "storage" / "learning"

# A QLoRA pass is worth starting at this many fail→fix pairs (LORA.md).
FINETUNE_MIN_PAIRS = 200
FINETUNE_MIN_EXPERIENCES = 300

# Keep rows reviewable: a bench is a few hundred lines at most.
_MAX_SV_CHARS = 24_000


def learning_dir() -> Path:
    raw = (os.environ.get("CHIPSUTRA_LEARNING_DIR") or "").strip()
    return Path(raw) if raw else _DEFAULT_DIR


def experience_path() -> Path:
    return learning_dir() / "experience.jsonl"


def failfix_pairs_path() -> Path:
    return learning_dir() / "failfix_pairs.jsonl"


def feedback_path() -> Path:
    return learning_dir() / "feedback.jsonl"


# ---- io --------------------------------------------------------------------
from core.timeutil import now_iso as _now


def _append(path: Path, record: Dict[str, Any]) -> Optional[Path]:
    """Append one JSONL row. Never raises into Generate, but never silent either.

    A swallow-and-return-None here would let the whole learning system die
    quietly while /learning/status still reported every loop as live. Failures
    are logged and counted so learning_health() can surface them.
    """
    global _WRITE_ERRORS, _LAST_WRITE_ERROR
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=True) + "\n")
        _LAST_WRITE_ERROR = None
        return path
    except Exception as exc:
        _WRITE_ERRORS += 1
        _LAST_WRITE_ERROR = f"{type(exc).__name__}: {exc}"[:200]
        _log.warning("learning row not written to %s: %s", path, _LAST_WRITE_ERROR)
        return None


def learning_health() -> Dict[str, Any]:
    """Is the learning store actually writable, and does it hold anything?

    Answers the question /learning/status must not get wrong: a loop is only
    'live' when writes succeed and rows exist.
    """
    d = learning_dir()
    rows = {
        "experience": sum(1 for _ in iter_jsonl(experience_path())),
        "failfix": sum(1 for _ in iter_jsonl(failfix_pairs_path())),
        "feedback": sum(1 for _ in iter_jsonl(feedback_path())),
    }
    try:
        d.mkdir(parents=True, exist_ok=True)
        probe = d / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        writable = True
        why = ""
    except Exception as exc:
        writable = False
        why = f"{type(exc).__name__}: {exc}"[:200]
    return {
        "dir": str(d),
        "writable": writable,
        "write_error": why or _LAST_WRITE_ERROR,
        "write_failures": _WRITE_ERRORS,
        "rows": rows,
        "has_data": any(v > 0 for v in rows.values()),
    }


def iter_jsonl(path: Path) -> Iterator[Dict[str, Any]]:
    if not path.is_file():
        return
    try:
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except Exception:
                    continue
    except Exception:
        return


def _clip(text: Optional[str], n: int = _MAX_SV_CHARS) -> str:
    t = text or ""
    return t if len(t) <= n else t[:n] + "\n// ... clipped by learning_loop ...\n"


def compact_ports(ports: Iterable[dict]) -> List[str]:
    """`i:clk:1` style, stable and tiny — enough to match a DUT class later."""
    out = []
    for p in ports or []:
        d = (p.get("direction") or "?")[:1]
        out.append(f"{d}:{p.get('name')}:{p.get('bits') or 1}")
    return out[:64]


def tenant_key(*, org_id: Optional[str] = None, user_id: Optional[str] = None) -> str:
    """Canonical tenant scope (`org:<id>` or `user:<id>`) so learning never crosses tenants."""
    oid = (org_id or "").strip()
    if oid:
        return f"org:{oid}"
    uid = (user_id or "").strip()
    if uid:
        return f"user:{uid}"
    return ""


# ---- loop 1: experience ----------------------------------------------------
def record_experience(
    *,
    generation_id: str,
    project_id: str = "",
    tenant_id: str = "",
    public_golden: bool = False,
    dut_name: str = "",
    ports: Optional[List[dict]] = None,
    protocol: str = "",
    methodology: str = "sv",
    gen_mode: str = "",
    model: str = "",
    engine: str = "",
    claim: Optional[Dict[str, Any]] = None,
    prompt: str = "",
    raw_draft: str = "",
    final_sv: str = "",
    learning: Optional[Dict[str, Any]] = None,
) -> Optional[Path]:
    """One row per testbench Generate. Called once, after the closed loop."""
    learn = learning or {}
    mut = learn.get("mutation") or {}
    row = {
        "kind": "experience",
        "generation_id": generation_id,
        "project_id": project_id,
        "tenant_id": (tenant_id or "").strip(),
        "public_golden": bool(public_golden),
        "created_at": _now(),
        "dut": dut_name,
        "ports": compact_ports(ports or []),
        "protocol": protocol or "generic",
        "methodology": methodology or "sv",
        "gen_mode": gen_mode,
        "model": model,
        "engine": engine,
        "claim": {k: v for k, v in (claim or {}).items() if k != "dut_stub_sv"},
        "prompt": (prompt or "")[:2000],
        "raw_draft": _clip(raw_draft) if raw_draft and raw_draft != final_sv else "",
        "final_sv": _clip(final_sv),
        "lint_ok": learn.get("lint_ok"),
        "lint_issues": list(learn.get("lint_issues") or [])[:12],
        "verify_ok": learn.get("verify_ok"),
        "verify_reason": learn.get("verify_reason"),
        "sim_pass": learn.get("sim_pass"),
        "repair_rounds": learn.get("repair_rounds") or 0,
        "skeleton_fallback": bool(learn.get("skeleton_fallback")),
        "kill_rate": mut.get("kill_rate", learn.get("kill_rate")),
        "auto_score": learn.get("auto_score"),
        "final_score": learn.get("final_score"),
        "debug_category": (learn.get("last_debug") or {}).get("top_category"),
    }
    return _append(experience_path(), row)


# ---- loop 1b: fail→fix pairs ------------------------------------------------
def record_failfix_pair(
    *,
    generation_id: str = "",
    tenant_id: str = "",
    dut_name: str = "",
    protocol: str = "",
    methodology: str = "sv",
    stage: str,
    before_sv: str,
    after_sv: str,
    errors: Optional[List[str]] = None,
    category: str = "",
    fixed_by: str = "model",
    verified: Optional[bool] = None,
) -> Optional[Path]:
    """A broken bench, the evidence, and the fixed bench.

    stage: compile_repair | sim_repair | mechanical | human
    fixed_by: model | mechanical | skeleton | human
    """
    b = (before_sv or "").strip()
    a = (after_sv or "").strip()
    if not b or not a or re.sub(r"\s+", "", b) == re.sub(r"\s+", "", a):
        return None
    row = {
        "kind": "failfix",
        "generation_id": generation_id,
        "tenant_id": (tenant_id or "").strip(),
        "created_at": _now(),
        "dut": dut_name,
        "protocol": protocol or "generic",
        "methodology": methodology or "sv",
        "stage": stage,
        "fixed_by": fixed_by,
        "verified": verified,
        "category": category or "",
        "errors": [str(e)[:300] for e in (errors or [])][:8],
        "before_sv": _clip(b),
        "after_sv": _clip(a),
    }
    return _append(failfix_pairs_path(), row)


# ---- loop 1c: feedback -------------------------------------------------------
def record_feedback(
    *,
    generation_id: str,
    rating: int,
    note: str = "",
    user_id: str = "",
    has_correction: bool = False,
) -> Optional[Path]:
    return _append(
        feedback_path(),
        {
            "kind": "feedback",
            "generation_id": generation_id,
            "created_at": _now(),
            "rating": int(rating),
            "note": (note or "")[:500],
            "user_id": user_id,
            "has_correction": bool(has_correction),
        },
    )


def feedback_by_generation() -> Dict[str, Dict[str, Any]]:
    """Latest thumbs per generation_id."""
    out: Dict[str, Dict[str, Any]] = {}
    for row in iter_jsonl(feedback_path()):
        gid = row.get("generation_id")
        if gid:
            out[gid] = row
    return out


# ---- loop 3: status ----------------------------------------------------------
def learning_status() -> Dict[str, Any]:
    """Counts, readiness, and what the next fine-tune would be built from."""
    exps = list(iter_jsonl(experience_path()))
    pairs = list(iter_jsonl(failfix_pairs_path()))
    fb = feedback_by_generation()

    proven = [
        e
        for e in exps
        if e.get("sim_pass") is True
        and (e.get("claim") or {}).get("label") == "golden"
        and not (e.get("claim") or {}).get("vip_required")
    ]
    rated_up = [e for e in exps if (fb.get(e.get("generation_id")) or {}).get("rating") == 1]
    rated_down = [e for e in exps if (fb.get(e.get("generation_id")) or {}).get("rating") == -1]
    pref_pairs = [
        e for e in exps if e.get("raw_draft") and e.get("final_sv") and e.get("sim_pass") is True
    ]
    human_pairs = [p for p in pairs if p.get("fixed_by") == "human"]
    verified_pairs = [p for p in pairs if p.get("verified") is True]

    by_protocol = Counter((e.get("protocol") or "generic") for e in exps)
    exemplar_protocols = Counter((e.get("protocol") or "generic") for e in proven + rated_up)
    fail_categories = Counter(
        (p.get("category") or p.get("stage") or "unknown") for p in pairs
    )

    pair_total = len(pairs) + len(pref_pairs)
    ready = pair_total >= FINETUNE_MIN_PAIRS and len(exps) >= FINETUNE_MIN_EXPERIENCES
    return {
        "dir": str(learning_dir()),
        "experiences": len(exps),
        "proven_benches": len(proven),
        "rated_up": len(rated_up),
        "rated_down": len(rated_down),
        "failfix_pairs": len(pairs),
        "failfix_verified": len(verified_pairs),
        "failfix_human": len(human_pairs),
        "preference_pairs": len(pref_pairs),
        "by_protocol": dict(by_protocol.most_common(12)),
        "exemplar_protocols": dict(exemplar_protocols.most_common(12)),
        "fail_categories": dict(fail_categories.most_common(8)),
        "finetune": {
            "ready": ready,
            "pairs": pair_total,
            "pairs_needed": FINETUNE_MIN_PAIRS,
            "experiences_needed": FINETUNE_MIN_EXPERIENCES,
            "note": (
                "Enough fail→fix evidence for a QLoRA pass (see models/chipsutra-vlsi/LORA.md)."
                if ready
                else f"Collecting: {pair_total}/{FINETUNE_MIN_PAIRS} fail→fix pairs, "
                f"{len(exps)}/{FINETUNE_MIN_EXPERIENCES} experiences. Exemplar memory is live meanwhile."
            ),
        },
        "last_experience_at": exps[-1].get("created_at") if exps else None,
    }
