"""What goes in MongoDB and what goes in object storage.

MongoDB holds small, queryable metadata. Anything large lives in object storage and is
referenced by `storage_path`. Putting a 10 MB waveform inside a Mongo document evicts hot
data from the WiredTiger cache, nears the 16 MB BSON document limit, and burns Atlas quota.

Pure functions, no I/O, so the rules are unit-testable.
"""
from __future__ import annotations

import os
from typing import Optional

_WAVEFORM_EXTS = frozenset({"vcd", "fst", "ghw", "wlf", "vpd"})


def _int_env(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, default)))
    except ValueError:
        return default


def inline_max_bytes() -> int:
    """Largest text body kept inside the Mongo document (CHIPSUTRA_INLINE_MAX_KB, default 256)."""
    return _int_env("CHIPSUTRA_INLINE_MAX_KB", 256) * 1024


def max_waveform_bytes() -> int:
    """Largest simulation waveform that is stored at all (CHIPSUTRA_MAX_WAVEFORM_MB, default 64)."""
    return _int_env("CHIPSUTRA_MAX_WAVEFORM_MB", 64) * 1024 * 1024


def is_waveform_ext(ext: str) -> bool:
    return (ext or "").lower().lstrip(".") in _WAVEFORM_EXTS


def inline_text_for(ext: str, text: Optional[str], *, stored: bool) -> Optional[str]:
    """Return `text` if it belongs inside the Mongo document, else None.

    - Small RTL/spec text stays inline: Generate must keep working when the storage path
      differs between a Docker and a native host.
    - Waveforms are never inline when they were stored.
    - If object storage failed (`stored` is False) the text is kept inline whatever its
      size, because otherwise the upload would be lost.
    """
    if text is None:
        return None
    if not stored:
        return text
    if is_waveform_ext(ext):
        return None
    if len(text.encode("utf-8", errors="ignore")) <= inline_max_bytes():
        return text
    return None


def waveform_too_large(size_bytes: int) -> bool:
    cap = max_waveform_bytes()
    return cap > 0 and size_bytes > cap


# Collections that hold one document per run and grow without bound.
RUN_COLLECTIONS = (
    "simulations",
    "regressions",
    "coverage_runs",
    "synth_runs",
    "formal_runs",
    "cdc_runs",
    "sta_runs",
    "cocotb_runs",
    "lab_runs",
)
