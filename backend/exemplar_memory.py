"""Exemplar memory: the model learns from this workspace's proven benches today.

Before a testbench prompt is sent, look up past generations for the same DUT
class that *earned* trust — sim PASS with a golden claim, a mutant killed, or a
thumbs-up from an engineer — and put one of them in the prompt as the pattern to
follow. Also surface the failure categories that keep recurring for this
protocol so the model is told what not to do.

Selection is deliberately strict: nothing unproven, nothing that needs user VIP,
nothing from a skeleton fallback. The exemplar is an excerpt (scoreboard +
driver), not a whole bench, so it guides without being copied blindly.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence

from learning_loop import feedback_by_generation, iter_jsonl, experience_path, failfix_pairs_path

_MAX_EXEMPLAR_CHARS = 2600
_MAX_ANTI_PATTERNS = 4


def _port_set(ports: Sequence[str]) -> set:
    out = set()
    for p in ports or []:
        parts = str(p).split(":")
        if len(parts) >= 2:
            out.add(parts[1].lower())
    return out


def _similarity(a: Sequence[str], b: Sequence[str]) -> float:
    sa, sb = _port_set(a), _port_set(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def _trust(row: Dict[str, Any], fb: Dict[str, Dict[str, Any]]) -> float:
    """Higher is more trustworthy. Zero means never use."""
    claim = row.get("claim") or {}
    if claim.get("vip_required") or row.get("skeleton_fallback"):
        return 0.0
    rating = (fb.get(row.get("generation_id")) or {}).get("rating")
    if rating == -1:
        return 0.0
    score = 0.0
    if row.get("sim_pass") is True:
        score += 2.0
    if claim.get("label") == "golden":
        score += 2.0
    kr = row.get("kill_rate")
    if isinstance(kr, (int, float)) and kr > 0:
        score += 1.0 + min(float(kr), 1.0)
    if rating == 1:
        score += 2.0
    if row.get("lint_ok") is True:
        score += 0.5
    # unproven benches only count when a human vouched for them
    if claim.get("label") != "golden" and rating != 1:
        return 0.0
    return score


def _excerpt(sv: str, max_chars: int = _MAX_EXEMPLAR_CHARS) -> str:
    """Scoreboard + driver classes first; they carry the checking pattern."""
    if not sv:
        return ""
    picks: List[str] = []
    for cls in ("scoreboard", "driver", "monitor"):
        m = re.search(rf"class\s+\w*{cls}\w*;.*?endclass", sv, re.S | re.I)
        if m:
            picks.append(m.group(0))
    text = "\n\n".join(picks) if picks else sv
    text = re.sub(r"^//.*\n", "", text, flags=re.M).strip()
    if len(text) > max_chars:
        text = text[:max_chars].rstrip() + "\n// ... (exemplar truncated)"
    return text


def _row_visible_to_tenant(row: Dict[str, Any], tenant_id: Optional[str]) -> bool:
    """Enforce strict tenant isolation on prompt-injected exemplars and error snippets.

    - When `tenant_id` is supplied (every authenticated API call), only rows owned
      by that exact `tenant_id` or explicitly marked `public_golden=True` may be
      surfaced. Legacy untagged rows and foreign tenant rows are strictly excluded.
    - When `tenant_id is None` (local offline CLI / unit tests without tenant context),
      only untagged local rows or `public_golden=True` rows are visible — tagged
      tenant rows remain isolated.
    """
    if row.get("public_golden") is True:
        return True
    row_tenant = (row.get("tenant_id") or "").strip()
    if tenant_id is None:
        return row_tenant == ""
    clean = tenant_id.strip()
    return bool(clean) and row_tenant == clean


def find_exemplars(
    *,
    protocol: str,
    ports: Sequence[dict],
    methodology: str = "sv",
    k: int = 1,
    exclude_generation_id: str = "",
    tenant_id: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Best past benches for this DUT class, most trusted + most similar first."""
    want_ports = [f"{(p.get('direction') or '?')[:1]}:{p.get('name')}:{p.get('bits') or 1}" for p in ports or []]
    fb = feedback_by_generation()
    cands = []
    for row in iter_jsonl(experience_path()):
        if not _row_visible_to_tenant(row, tenant_id):
            continue
        if row.get("generation_id") == exclude_generation_id:
            continue
        if (row.get("methodology") or "sv") != (methodology or "sv"):
            continue
        if not row.get("final_sv"):
            continue
        trust = _trust(row, fb)
        if trust <= 0:
            continue
        same_proto = (row.get("protocol") or "generic") == (protocol or "generic")
        sim = _similarity(row.get("ports") or [], want_ports)
        if not same_proto and sim < 0.5:
            continue
        cands.append((trust + (1.5 if same_proto else 0.0) + sim, row))
    cands.sort(key=lambda t: t[0], reverse=True)
    out = []
    for score, row in cands[: max(k, 0)]:
        out.append(
            {
                "generation_id": row.get("generation_id"),
                "dut": row.get("dut"),
                "protocol": row.get("protocol"),
                "score": round(score, 2),
                "sim_pass": row.get("sim_pass"),
                "kill_rate": row.get("kill_rate"),
                "rated": (fb.get(row.get("generation_id")) or {}).get("rating"),
                "excerpt": _excerpt(row.get("final_sv") or ""),
            }
        )
    return out


def recurring_failures(
    *,
    protocol: str,
    limit: int = _MAX_ANTI_PATTERNS,
    tenant_id: Optional[str] = None,
) -> List[str]:
    """What has gone wrong before on this protocol (from fail→fix evidence)."""
    counts: Counter = Counter()
    sample: Dict[str, str] = {}
    for row in iter_jsonl(failfix_pairs_path()):
        if not _row_visible_to_tenant(row, tenant_id):
            continue
        if (row.get("protocol") or "generic") != (protocol or "generic"):
            continue
        key = row.get("category") or row.get("stage") or "unknown"
        counts[key] += 1
        if key not in sample:
            errs = row.get("errors") or []
            sample[key] = str(errs[0])[:140] if errs else ""
    out = []
    for key, n in counts.most_common(limit):
        hint = f" — e.g. {sample[key]}" if sample.get(key) else ""
        out.append(f"{key} (seen {n}x){hint}")
    return out


def exemplar_prompt_block(
    *,
    protocol: str,
    ports: Sequence[dict],
    methodology: str = "sv",
    exclude_generation_id: str = "",
    tenant_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Prompt text + a compact learning record of what was injected."""
    ex = find_exemplars(
        protocol=protocol,
        ports=ports,
        methodology=methodology,
        k=1,
        exclude_generation_id=exclude_generation_id,
        tenant_id=tenant_id,
    )
    anti = recurring_failures(protocol=protocol, tenant_id=tenant_id)
    if not ex and not anti:
        return {"text": "", "used": None, "anti_patterns": []}
    lines = ["--- Learned from this workspace (proven; RTL and analysis still override) ---"]
    if ex:
        e = ex[0]
        why = []
        if e.get("sim_pass") is True:
            why.append("sim PASS")
        if e.get("kill_rate") is not None:
            why.append(f"mutant kill rate {e['kill_rate']}")
        if e.get("rated") == 1:
            why.append("engineer approved")
        lines.append(
            f"Exemplar from `{e.get('dut')}` ({e.get('protocol')}; {', '.join(why) or 'verified'}). "
            "Follow its scoreboard/driver pattern; use THIS DUT's port names."
        )
        lines.append(e["excerpt"])
    if anti:
        lines.append("Recurring failures on this protocol — do not repeat:")
        lines.extend(f"  - {a}" for a in anti)
    return {
        "text": "\n".join(lines),
        "used": (
            {k: ex[0].get(k) for k in ("generation_id", "dut", "protocol", "score", "sim_pass", "kill_rate", "rated")}
            if ex
            else None
        ),
        "anti_patterns": anti,
    }
