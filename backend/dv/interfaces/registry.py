"""Bind a DUT's ports to interface-library agents (wave v1)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from dv.interfaces.apb import ApbAgent
from dv.interfaces.axi_lite import AxiLiteAgent
from dv.interfaces.base import Agent, Binding
from dv.interfaces.strobe_busy import StrobeBusyAgent
from dv.interfaces.uart_line import UartLineAgent
from dv.interfaces.valid_ready import ValidReadyAgent
from dv.interfaces.wires import WiresAgent
from tb_skeleton import classify_ports

# Bus families first so their pins are claimed before looser name matches run.
AGENTS: Tuple[Agent, ...] = (
    AxiLiteAgent(),
    ApbAgent(),
    UartLineAgent(),
    StrobeBusyAgent(),
    ValidReadyAgent(),
)
WIRES = WiresAgent()
V1_FAMILIES: Tuple[str, ...] = tuple(a.family for a in AGENTS) + (WIRES.family,)
_BY_FAMILY: Dict[str, Agent] = {a.family: a for a in (*AGENTS, WIRES)}


def agent_for(family: str) -> Agent:
    try:
        return _BY_FAMILY[family]
    except KeyError:
        raise ValueError(f"no interface-library agent for {family!r}") from None


@dataclass
class InterfaceMap:
    bindings: List[Binding] = field(default_factory=list)
    unbound: List[str] = field(default_factory=list)
    uncovered: str = ""

    def rows(self) -> List[Dict[str, Any]]:
        return [b.to_row() for b in self.bindings]


def uncovered_protocol(module: dict, roles: Optional[Dict[str, Any]] = None) -> str:
    """A protocol this wave does not cover (wave v2 or user VIP), or ''."""
    try:
        from tb_vip_stub import needs_user_vip

        need, cls = needs_user_vip(module)
        if need:
            return str((cls or {}).get("protocol") or "user_vip")
    except Exception:
        pass
    roles = roles if roles is not None else classify_ports(module.get("ports") or [])
    from tb_dut_goldens import (
        detect_ahb_model,
        detect_avalon_model,
        detect_can_model,
        detect_i2c_master_model,
        detect_i2c_model,
        detect_spi_model,
        detect_wishbone_model,
    )

    for name, fn in (
        ("ahb", detect_ahb_model),
        ("wishbone", detect_wishbone_model),
        ("avalon", detect_avalon_model),
        ("can", detect_can_model),
        ("spi", detect_spi_model),
        ("i2c", detect_i2c_model),
        ("i2c", detect_i2c_master_model),
    ):
        if fn(roles):
            return name
    return ""


def bind_interfaces(module: dict, *, clks_per_bit: Optional[int] = None) -> InterfaceMap:
    """Bindings for every v1 interface found on the module's ports.

    `clks_per_bit` (for example from a spec contract) is used for a UART line
    when no user knob sets it, ahead of RTL header parameters.
    """
    ports = [p for p in module.get("ports") or [] if p.get("name")]
    roles = classify_ports(ports)
    mod = module
    if clks_per_bit and clks_per_bit > 0 and not (module.get("spec_timing") or {}).get("clks_per_bit"):
        mod = {**module, "spec_timing": {**(module.get("spec_timing") or {}), "clks_per_bit": int(clks_per_bit)}}
    claimed = {p["name"] for p in (roles.get("clk"), roles.get("rst")) if p}
    bindings: List[Binding] = []
    for agent in AGENTS:
        bindings += agent.bind(mod, roles, claimed)
    uncovered = uncovered_protocol(mod, roles)
    if not bindings and not uncovered:
        for b in WIRES.bind(mod, roles, claimed):
            claimed.update(b.ports())
            bindings.append(b)
    unbound = [p["name"] for p in ports if p["name"] not in claimed]
    return InterfaceMap(bindings=bindings, unbound=unbound, uncovered=uncovered)
