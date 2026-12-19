"""Rule registry supporting built-in rules + customer BYOL JSON/YAML/Python rule packs.

Configuration (all zero-cost, env or API-driven):
- `CHIPSUTRA_RULE_PACKS`: path-list (`os.pathsep` or comma-separated) of `.json`/`.yaml`/`.py`
  files or directories containing customer rule packs.
- `CHIPSUTRA_RULES_OFF`: comma-separated list of rule IDs to disable (e.g. `CS-RTL-003,CUST-01`).
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set

from rules.builtin import BUILTIN_RULES
from rules.schema import LintRule, RuleFinding, VALID_SEVERITIES, VALID_TARGETS


def _regex_rule_from_dict(raw: Dict[str, object], default_pack: str) -> LintRule:
    rid = str(raw.get("id") or "").strip()
    if not rid:
        raise ValueError("Custom rule is missing 'id'")
    pattern = str(raw.get("pattern") or "")
    if not pattern:
        raise ValueError(f"Custom rule {rid} is missing regex 'pattern'")
    invert = bool(raw.get("must_match", False))
    flags = re.I if raw.get("ignore_case") else 0
    rx = re.compile(pattern, flags)
    msg = str(raw.get("message") or raw.get("summary") or f"Rule {rid} triggered")

    def _check(sv: str) -> List[Dict[str, object]]:
        text = sv or ""
        if invert:
            return [] if rx.search(text) else [{"message": msg, "line": 1}]
        out: List[Dict[str, object]] = []
        for m in rx.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            out.append({"message": msg, "line": line})
        return out

    sev = str(raw.get("severity") or "warning").lower()
    if sev not in VALID_SEVERITIES:
        sev = "warning"
    tgt = str(raw.get("target") or "any").lower()
    if tgt not in VALID_TARGETS:
        tgt = "any"
    return LintRule(
        id=rid,
        pack=str(raw.get("pack") or default_pack),
        severity=sev,
        target=tgt,
        summary=str(raw.get("summary") or msg),
        check=_check,
        enabled=bool(raw.get("enabled", True)),
        doc_url=str(raw.get("doc_url") or ""),
        tags=[str(t) for t in (raw.get("tags") or [])],
    )


def load_pack_file(path: Path) -> List[LintRule]:
    """Load rules from a `.json`, `.yaml`/`.yml`, or `.py` rule-pack file."""
    ext = path.suffix.lower()
    pack_name = f"custom.{path.stem}"
    if ext == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data.get("rules", data) if isinstance(data, dict) else data
        p_name = str(data.get("pack") or pack_name) if isinstance(data, dict) else pack_name
        return [_regex_rule_from_dict(r, p_name) for r in (items or []) if isinstance(r, dict)]
    if ext in (".yaml", ".yml"):
        import yaml  # PyYAML is in requirements-oss.txt

        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        items = data.get("rules", data) if isinstance(data, dict) else data
        p_name = str(data.get("pack") or pack_name) if isinstance(data, dict) else pack_name
        return [_regex_rule_from_dict(r, p_name) for r in (items or []) if isinstance(r, dict)]
    if ext == ".py":
        spec = importlib.util.spec_from_file_location(f"chipsutra_rulepack_{path.stem}", str(path))
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)  # type: ignore[union-attr]
            rules = getattr(mod, "RULES", None) or []
            return [r for r in rules if isinstance(r, LintRule)]
    return []


class RuleRegistry:
    def __init__(self, rules: Optional[Iterable[LintRule]] = None):
        self._rules: Dict[str, LintRule] = {}
        for r in rules or []:
            self.register(r)

    def register(self, rule: LintRule) -> None:
        self._rules[rule.id] = rule

    def list_rules(self, *, disabled_ids: Optional[Set[str]] = None) -> List[Dict[str, object]]:
        off = disabled_ids or set()
        out: List[Dict[str, object]] = []
        for r in sorted(self._rules.values(), key=lambda x: x.id):
            out.append(
                {
                    "id": r.id,
                    "pack": r.pack,
                    "severity": r.severity,
                    "target": r.target,
                    "enabled": bool(r.enabled and r.id not in off),
                    "summary": r.summary,
                    "doc_url": r.doc_url,
                    "tags": list(r.tags),
                }
            )
        return out

    def evaluate(
        self,
        sv_text: str,
        *,
        target: str = "any",
        disabled_ids: Optional[Set[str]] = None,
    ) -> List[RuleFinding]:
        off = disabled_ids or set()
        tgt = (target or "any").lower()
        findings: List[RuleFinding] = []
        for r in sorted(self._rules.values(), key=lambda x: x.id):
            if not r.enabled or r.id in off:
                continue
            if tgt != "any" and r.target not in ("any", tgt):
                continue
            for hit in r.check(sv_text or "") or []:
                findings.append(
                    RuleFinding(
                        rule_id=r.id,
                        pack=r.pack,
                        severity=str(hit.get("severity") or r.severity),
                        message=str(hit.get("message") or r.summary),
                        line=int(hit["line"]) if hit.get("line") is not None else None,
                        doc_url=r.doc_url,
                    )
                )
        return findings


def _disabled_from_env() -> Set[str]:
    raw = os.environ.get("CHIPSUTRA_RULES_OFF", "")
    return {s.strip() for s in raw.split(",") if s.strip()}


def _pack_paths_from_env() -> List[Path]:
    raw = (os.environ.get("CHIPSUTRA_RULE_PACKS") or "").strip()
    if not raw:
        return []
    sep = os.pathsep if os.pathsep in raw else ","
    paths: List[Path] = []
    for part in raw.split(sep):
        s = part.strip()
        if not s:
            continue
        p = Path(s)
        if p.is_file():
            paths.append(p)
        elif p.is_dir():
            for ext in ("*.json", "*.yaml", "*.yml", "*.py"):
                paths.extend(sorted(p.glob(ext)))
    return paths


def default_registry(*, extra_pack_paths: Optional[Sequence[Path]] = None) -> RuleRegistry:
    reg = RuleRegistry(BUILTIN_RULES)
    for p in list(_pack_paths_from_env()) + list(extra_pack_paths or []):
        for rule in load_pack_file(p):
            reg.register(rule)
    return reg


# Alias kept for callers / tests that used the earlier name.
build_default_registry = default_registry


def evaluate_rules(
    sv_text: str,
    *,
    target: str = "any",
    extra_pack_paths: Optional[Sequence[Path]] = None,
    disabled_ids: Optional[Set[str]] = None,
) -> List[Dict[str, object]]:
    reg = default_registry(extra_pack_paths=extra_pack_paths)
    off = _disabled_from_env() | set(disabled_ids or set())
    return [f.to_dict() for f in reg.evaluate(sv_text, target=target, disabled_ids=off)]


def render_rules_markdown(reg: Optional[RuleRegistry] = None) -> str:
    """Deterministic `docs/RULES.md` generator so published rule count never drifts."""
    r = reg or RuleRegistry(BUILTIN_RULES)
    items = r.list_rules()
    lines = [
        "# ChipSutra Lint Rules Catalogue",
        "",
        f"Published built-in rule count: **{len(items)}**.",
        "",
        "Customers can load additional BYOL JSON/YAML/Python rule packs at zero cost via",
        "`CHIPSUTRA_RULE_PACKS=/path/to/pack.json` and disable specific IDs via",
        "`CHIPSUTRA_RULES_OFF=CS-RTL-003`.",
        "",
        "| Rule ID | Pack | Severity | Target | Summary |",
        "|---|---|---|---|---|",
    ]
    for it in items:
        lines.append(
            f"| `{it['id']}` | `{it['pack']}` | `{it['severity']}` | `{it['target']}` | {it['summary']} |"
        )
    lines.append("")
    return "\n".join(lines)
