"""Rule and finding schema for ChipSutra + customer BYOL rule packs."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence

VALID_SEVERITIES = ("error", "warning", "info")
VALID_TARGETS = ("any", "rtl", "tb", "sva", "fcov")


@dataclass(frozen=True)
class RuleFinding:
    rule_id: str
    pack: str
    severity: str
    message: str
    line: Optional[int] = None
    doc_url: str = ""

    def to_dict(self) -> Dict[str, object]:
        return {
            "rule_id": self.rule_id,
            "pack": self.pack,
            "severity": self.severity,
            "message": self.message,
            "line": self.line,
            "doc_url": self.doc_url,
        }


CheckFn = Callable[[str], Sequence[Dict[str, object]]]


@dataclass(frozen=True)
class LintRule:
    id: str
    pack: str
    severity: str
    target: str
    summary: str
    check: CheckFn
    enabled: bool = True
    doc_url: str = ""
    tags: List[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.severity not in VALID_SEVERITIES:
            raise ValueError(f"Rule {self.id}: invalid severity '{self.severity}'")
        if self.target not in VALID_TARGETS:
            raise ValueError(f"Rule {self.id}: invalid target '{self.target}'")
