"""Pure-stdlib complexity scorer and tiered model router for spec2rtl.

Keeps simple blocks on the 0-token template path (Tier 0) or the fast local
model (Tier 1), and transparently escalates complex specs or failed Tier-1
lint rounds to a stronger model (Tier 2) when one is configured.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from dv.contract.schema import Contract

_FSM_RE = re.compile(
    r"\b(?:fsm|state\s+machine|onehot|one-hot|IDLE|LOAD|SHIFT|DONE)\b",
    re.I,
)
_CDC_RE = re.compile(
    r"\b(?:cdc|synchronizer|synchroniser|[23]-?(?:ff|flip[- ]?flop)|"
    r"multi[- ]?clock|clock\s+domain\s+crossing|gray[- ]?code|async\s+fifo)\b",
    re.I,
)
_COMPLEX_PROTOCOLS = frozenset(
    {
        "spi",
        "uart",
        "i2c",
        "i3c",
        "axi",
        "axi_lite",
        "axi3",
        "axi4",
        "ahb",
        "apb",
        "wishbone",
        "can",
        "ethernet",
        "eth",
        "mac",
        "rgmii",
        "gmii",
        "sgmii",
        "pcie",
        "usb",
        "ddr",
        "lpddr",
        "hbm",
    }
)
_ETHERNET_MAC_RE = re.compile(r"\b(?:ethernet|rgmii|gmii|sgmii|mdio|eth_mac|mac_rx|mac_tx)\b", re.I)
_ETHERNET_SUBBLOCKS = ["tx_mac_crc32", "rx_mac_crc32", "async_cdc_fifo", "rgmii_bridge", "csr_irq"]


def _is_axi3_contract(spec: Contract) -> bool:
    """Distinguish AXI3 (WID or 4-bit AWLEN/ARLEN) from AXI4."""
    ports = {p.name.lower(): p for p in spec.ports}
    if any(k == "wid" or k.endswith("_wid") for k in ports):
        return True
    for k, p in ports.items():
        if k in {"awlen", "arlen"} or k.endswith(("_awlen", "_arlen")):
            if isinstance(p.bits, int) and p.bits == 4:
                return True
            if (p.width or "").replace(" ", "") == "[3:0]":
                return True
    return False
_PASSING_LABELS = frozenset({"lint_clean", "synth_clean", "pass", "verified"})


@dataclass
class ComplexityReport:
    score: int
    tier: int
    reasons: List[str] = field(default_factory=list)
    recommended_model_tier: str = "fast"
    decompose_suggested: bool = False
    suggested_subblocks: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "score": self.score,
            "tier": self.tier,
            "reasons": list(self.reasons),
            "recommended_model_tier": self.recommended_model_tier,
            "decompose_suggested": self.decompose_suggested,
            "suggested_subblocks": list(self.suggested_subblocks),
        }


def score_spec_complexity(spec: Optional[Contract], spec_text: str = "") -> ComplexityReport:
    """Score a parsed `Contract` + raw spec text for Tier 1 vs Tier 2 routing."""
    if spec is None:
        return ComplexityReport(score=0, tier=1, reasons=[], recommended_model_tier="fast")

    reasons: List[str] = []
    req_blob = " ".join([spec_text or "", *(r.text or "" for r in spec.requirements)])
    n_ports = len(spec.ports)
    if n_ports > 6:
        reasons.append(f"many_ports:{n_ports}")

    has_fsm = bool(_FSM_RE.search(req_blob))
    if has_fsm:
        reasons.append("fsm")

    has_cdc = len(spec.clocks) > 1 or bool(_CDC_RE.search(req_blob))
    if has_cdc:
        reasons.append("cdc")

    if any(a.blocking for a in spec.ambiguities):
        reasons.append("blocking_ambiguity")

    proto = (spec.design.protocol or "").strip().lower()
    if proto in {"axi", "axi4", "generic", ""} and _is_axi3_contract(spec):
        proto = "axi3"
    if proto in _COMPLEX_PROTOCOLS:
        reasons.append(f"protocol:{proto}")

    port_blob = " ".join(p.name for p in spec.ports)
    is_eth_mac = proto in {"ethernet", "eth", "mac", "rgmii", "gmii", "sgmii"} or bool(
        _ETHERNET_MAC_RE.search(f"{req_blob} {port_blob}")
    )
    suggested_subblocks: List[str] = []
    if is_eth_mac:
        if f"protocol:{proto}" not in reasons:
            reasons.append("protocol:ethernet")
        reasons.append("multi_block:ethernet_mac")
        suggested_subblocks = list(_ETHERNET_SUBBLOCKS)

    score = len(reasons)
    tier = 2 if score >= 2 or is_eth_mac else 1
    decompose_suggested = score >= 3 or (has_fsm and has_cdc) or n_ports >= 10 or is_eth_mac
    return ComplexityReport(
        score=score,
        tier=tier,
        reasons=reasons,
        recommended_model_tier="default" if tier >= 2 else "fast",
        decompose_suggested=decompose_suggested,
        suggested_subblocks=suggested_subblocks,
    )


def should_escalate_after_round(rtl_summary: Optional[Dict[str, Any]]) -> bool:
    """Return True when a Tier-1 RTL attempt did not clear lint/contract gates."""
    if not rtl_summary:
        return True
    label = str(rtl_summary.get("label") or "").strip().lower()
    return label not in _PASSING_LABELS
