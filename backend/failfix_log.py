"""Append fail→fix pairs for later LoRA (JSONL, local disk)."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

from core.layout import failfix_log_path


def failfix_path() -> Path:
    return failfix_log_path()


def append_failfix(record: Dict[str, Any], *, path: Optional[Path] = None) -> Optional[Path]:
    """Best-effort append. Never raises into generate."""
    dest = path or failfix_path()
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        rec = dict(record)
        rec.setdefault("created_at", datetime.now(timezone.utc).isoformat())
        rec.setdefault("source", "chipsutra_closed_loop")
        with dest.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=True) + "\n")
        return dest
    except Exception:
        return None


def retrieve_failfix_hint(
    error_codes: Sequence[str],
    *,
    path: Optional[Path] = None,
    max_chars: int = 320,
) -> Optional[str]:
    """Return one compact, tool-verified fix snippet matching ``error_codes``.

    Never returns unverified rows (``verified`` must be strictly ``True``).
    """
    wanted = {str(c).strip().upper() for c in (error_codes or []) if str(c).strip()}
    if not wanted:
        return None
    src = path or failfix_path()
    if not src.is_file():
        return None
    try:
        lines = src.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return None
    for raw in reversed(lines[-200:]):
        raw = raw.strip()
        if not raw:
            continue
        try:
            rec = json.loads(raw)
        except Exception:
            continue
        if rec.get("verified") is not True:
            continue
        err_blob = str(rec.get("error_code") or rec.get("error") or "").upper()
        fix = str(rec.get("fix_summary") or rec.get("fix") or "").strip()
        if fix and any(code in err_blob for code in wanted):
            return fix[:max_chars]
    return None
