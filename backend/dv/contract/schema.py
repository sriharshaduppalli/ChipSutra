"""Verification contract: the one description of a design that spec2tb and
rtl2tb both produce and every later stage reads.

Every entry carries `src`, the place it came from (`spec:L12`,
`rtl:uart_tx.sv:L5`, `user`, `llm`), so a test, check or finding can be traced
to the line that asked for it. `interfaces` holds the interface-library
bindings (`dv.interfaces`); `transactions`, `behaviour`, `checks` and
`coverage` stay empty until the oracle layer fills them.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

CONTRACT_VERSION = "1.0"
ORIGINS = ("spec", "rtl", "merged")
DESIGN_KINDS = ("combinational", "sequential_transaction", "fsm", "pipeline", "bridge", "unknown")
DIRECTIONS = ("input", "output", "inout")
PORT_ROLES = ("", "clock", "reset")
RESET_STYLES = ("", "sync", "async", "mixed")
RESET_LEVELS = ("", "low", "high")
REQUIREMENT_KINDS = ("functional", "timing", "power", "area", "verification", "reset", "other")
NON_FUNCTIONAL_KINDS = ("power", "area", "frequency")
FINDING_STATUSES = ("match", "mismatch", "unbound")

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_$]{0,127}\Z")


@dataclass
class Design:
    name: str = "dut"
    kind: str = "unknown"
    protocol: str = "generic"


@dataclass
class Port:
    name: str
    direction: str
    width: str = ""
    bits: Optional[int] = 1
    role: str = ""
    src: str = ""


@dataclass
class Clock:
    name: str
    freq_hz: Optional[float] = None
    src: str = ""


@dataclass
class Reset:
    name: str
    active: str = ""
    style: str = ""
    src: str = ""


@dataclass
class Requirement:
    id: str
    kind: str
    text: str
    src: str = ""


@dataclass
class VerificationItem:
    id: str
    text: str
    tests: List[str] = field(default_factory=list)
    covers: List[str] = field(default_factory=list)
    src: str = ""


@dataclass
class NonFunctional:
    id: str
    kind: str
    text: str
    verifiable_in_sim: bool = False
    src: str = ""


@dataclass
class Ambiguity:
    id: str
    question: str
    default: str = ""
    blocking: bool = False
    src: str = ""


@dataclass
class Timing:
    clk_hz: Optional[float] = None
    baud: Optional[int] = None
    clks_per_bit: Optional[int] = None
    clks_per_bit_source: str = ""
    note: str = ""


@dataclass
class Finding:
    check: str
    status: str
    detail: str


@dataclass
class Contract:
    origin: str
    design: Design = field(default_factory=Design)
    ports: List[Port] = field(default_factory=list)
    parameters: Dict[str, Any] = field(default_factory=dict)
    clocks: List[Clock] = field(default_factory=list)
    resets: List[Reset] = field(default_factory=list)
    requirements: List[Requirement] = field(default_factory=list)
    verification_items: List[VerificationItem] = field(default_factory=list)
    non_functional: List[NonFunctional] = field(default_factory=list)
    ambiguities: List[Ambiguity] = field(default_factory=list)
    timing: Timing = field(default_factory=Timing)
    interfaces: List[Dict[str, Any]] = field(default_factory=list)
    transactions: List[Dict[str, Any]] = field(default_factory=list)
    behaviour: List[Dict[str, Any]] = field(default_factory=list)
    checks: List[Dict[str, Any]] = field(default_factory=list)
    coverage: List[Dict[str, Any]] = field(default_factory=list)
    findings: List[Finding] = field(default_factory=list)
    provenance: Dict[str, str] = field(default_factory=dict)
    version: str = CONTRACT_VERSION

    def port(self, name: str) -> Optional[Port]:
        low = (name or "").lower()
        return next((p for p in self.ports if p.name.lower() == low), None)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Contract":
        """Inverse of `to_dict`. Raises TypeError/KeyError on malformed input."""
        if not isinstance(d, dict):
            raise TypeError("contract must be an object")
        return cls(
            origin=d["origin"],
            design=Design(**(d.get("design") or {})),
            ports=[Port(**p) for p in d.get("ports") or []],
            parameters=dict(d.get("parameters") or {}),
            clocks=[Clock(**c) for c in d.get("clocks") or []],
            resets=[Reset(**r) for r in d.get("resets") or []],
            requirements=[Requirement(**r) for r in d.get("requirements") or []],
            verification_items=[VerificationItem(**v) for v in d.get("verification_items") or []],
            non_functional=[NonFunctional(**n) for n in d.get("non_functional") or []],
            ambiguities=[Ambiguity(**a) for a in d.get("ambiguities") or []],
            timing=Timing(**(d.get("timing") or {})),
            interfaces=list(d.get("interfaces") or []),
            transactions=list(d.get("transactions") or []),
            behaviour=list(d.get("behaviour") or []),
            checks=list(d.get("checks") or []),
            coverage=list(d.get("coverage") or []),
            findings=[Finding(**f) for f in d.get("findings") or []],
            provenance=dict(d.get("provenance") or {}),
            version=d.get("version") or CONTRACT_VERSION,
        )

    def validate(self) -> List[str]:
        """Structural problems; an empty list means the contract is usable."""
        problems: List[str] = []
        if self.version != CONTRACT_VERSION:
            problems.append(f"version {self.version!r} is not {CONTRACT_VERSION}")
        if self.origin not in ORIGINS:
            problems.append(f"origin {self.origin!r} not in {ORIGINS}")
        if self.design.kind not in DESIGN_KINDS:
            problems.append(f"design.kind {self.design.kind!r} not in {DESIGN_KINDS}")
        if not _IDENT.match(self.design.name or ""):
            problems.append(f"design.name {self.design.name!r} is not an identifier")

        seen: set = set()
        for p in self.ports:
            low = (p.name or "").lower()
            if not _IDENT.match(p.name or ""):
                problems.append(f"port {p.name!r} is not an identifier")
            if low in seen:
                problems.append(f"port {p.name!r} is declared twice")
            seen.add(low)
            if p.direction not in DIRECTIONS:
                problems.append(f"port {p.name!r}: direction {p.direction!r} not in {DIRECTIONS}")
            if p.role not in PORT_ROLES:
                problems.append(f"port {p.name!r}: role {p.role!r} not in {PORT_ROLES}")
            if p.bits is not None and (not isinstance(p.bits, int) or p.bits < 1):
                problems.append(f"port {p.name!r}: bits must be a positive integer or null")

        for kind, rows in (("clock", self.clocks), ("reset", self.resets)):
            names = [r.name for r in rows]
            if len({n.lower() for n in names}) != len(names):
                problems.append(f"{kind} names are not unique")
            for n in names:
                if self.ports and not self.port(n):
                    problems.append(f"{kind} {n!r} is not a port")
        for r in self.resets:
            if r.active not in RESET_LEVELS:
                problems.append(f"reset {r.name!r}: active {r.active!r} not in {RESET_LEVELS}")
            if r.style not in RESET_STYLES:
                problems.append(f"reset {r.name!r}: style {r.style!r} not in {RESET_STYLES}")

        for label, rows in (
            ("requirement", self.requirements),
            ("verification item", self.verification_items),
            ("non-functional", self.non_functional),
            ("ambiguity", self.ambiguities),
        ):
            ids = [r.id for r in rows]
            if any(not i for i in ids):
                problems.append(f"{label} without an id")
            if len(set(ids)) != len(ids):
                problems.append(f"{label} ids are not unique")
        for r in self.requirements:
            if r.kind not in REQUIREMENT_KINDS:
                problems.append(f"requirement {r.id}: kind {r.kind!r} not in {REQUIREMENT_KINDS}")
        for n in self.non_functional:
            if n.kind not in NON_FUNCTIONAL_KINDS:
                problems.append(f"non-functional {n.id}: kind {n.kind!r} not in {NON_FUNCTIONAL_KINDS}")

        known = {r.id for r in self.requirements}
        for rows in (self.behaviour, self.checks, self.coverage):
            known.update(str(r.get("id")) for r in rows if isinstance(r, dict) and r.get("id"))
        for v in self.verification_items:
            for ref in v.covers:
                if ref not in known:
                    problems.append(f"verification item {v.id} covers unknown id {ref!r}")

        for row in self.interfaces:
            if not isinstance(row, dict) or not row.get("name") or not row.get("protocol"):
                problems.append("interface without a name or protocol")
                continue
            signals = row.get("signals") or {}
            if not isinstance(signals, dict):
                problems.append(f"interface {row['name']}: signals must be an object")
                continue
            for role, port in signals.items():
                if self.ports and not self.port(str(port)):
                    problems.append(f"interface {row['name']}: {role} -> {port!r} is not a port")

        for key in ("clk_hz", "baud", "clks_per_bit"):
            val = getattr(self.timing, key)
            if val is not None and (not isinstance(val, (int, float)) or val <= 0):
                problems.append(f"timing.{key} must be positive")
        for f in self.findings:
            if f.status not in FINDING_STATUSES:
                problems.append(f"finding {f.check}: status {f.status!r} not in {FINDING_STATUSES}")
        return problems

    def summary(self) -> Dict[str, Any]:
        """Compact view for the UI, learning records and pipeline results."""
        kinds: Dict[str, int] = {}
        for r in self.requirements:
            kinds[r.kind] = kinds.get(r.kind, 0) + 1
        return {
            "version": self.version,
            "origin": self.origin,
            "design": asdict(self.design),
            "ports": len(self.ports),
            "inputs": sum(1 for p in self.ports if p.direction in ("input", "inout")),
            "outputs": sum(1 for p in self.ports if p.direction in ("output", "inout")),
            "clocks": [c.name for c in self.clocks],
            "resets": [asdict(r) for r in self.resets],
            "requirements": kinds,
            "verification_items": len(self.verification_items),
            "non_functional": [asdict(n) for n in self.non_functional],
            "ambiguities": [asdict(a) for a in self.ambiguities],
            "timing": {k: v for k, v in asdict(self.timing).items() if v not in (None, "")},
            "interfaces": [
                {k: row.get(k, "") for k in ("name", "protocol", "role")}
                for row in self.interfaces
                if isinstance(row, dict)
            ],
            "findings": [asdict(f) for f in self.findings],
            "provenance": dict(self.provenance),
        }


def validate_contract_dict(d: Any) -> List[str]:
    """Problems in an untrusted contract (for example LLM output)."""
    try:
        contract = Contract.from_dict(d)
    except (TypeError, KeyError, ValueError) as exc:
        return [f"malformed contract: {type(exc).__name__}"]
    return contract.validate()


def text_digest(text: str) -> str:
    """SHA-256 of text with line endings normalised, for provenance."""
    norm = (text or "").replace("\r\n", "\n").strip()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def line_ref(lines: List[str], needle: str, prefix: str) -> str:
    """`<prefix>:L<n>` for the first line naming `needle` as a word, else `prefix`."""
    if not needle:
        return prefix
    word = re.compile(r"(?<![\w$])" + re.escape(needle) + r"(?![\w$])")
    for i, line in enumerate(lines, start=1):
        if word.search(line):
            return f"{prefix}:L{i}"
    return prefix
