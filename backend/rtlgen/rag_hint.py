"""Compact, token-capped RAG protocol hint helper for Tier-1/Tier-2 spec2rtl."""
from __future__ import annotations

from typing import Optional

DEFAULT_MAX_CHARS = 420


def rag_spec2rtl_hint(
    spec_text: str,
    *,
    protocol: str = "",
    max_chars: int = DEFAULT_MAX_CHARS,
    min_score: float = 0.0,
) -> str:
    """Return one compact protocol/knowledge snippet for novel spec2rtl designs.

    Returns ``""`` when no relevant chunk exists or RAG is unavailable so
    3B/7B prefill stays fast and never fails on missing knowledge files.
    """
    query = (spec_text or "").split("\n\nVERIFIED SUB-BLOCKS", 1)[0].strip()
    if not query:
        return ""
    try:
        import rag

        hits = rag.retrieve(
            query[:600],
            module="rtl",
            protocol=(protocol or "").strip(),
            top_k=1,
        )
    except Exception:
        return ""
    if not hits:
        return ""
    top = hits[0] or {}
    try:
        score = float(top.get("score") or 0.0)
    except (TypeError, ValueError):
        score = 0.0
    if score <= min_score:
        return ""
    title = str(top.get("title") or top.get("source") or "protocol").strip()
    body = " ".join(str(top.get("body") or "").split())
    if not body:
        return ""
    cap = max(80, int(max_chars))
    if len(body) > cap:
        body = body[: cap - 3].rstrip() + "..."
    return f"PROTOCOL REFERENCE ({title}):\n{body}"
