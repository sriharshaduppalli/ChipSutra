"""Interface library base: port bindings, protocol rules and the agent contract.

An agent knows one protocol family. Given a DUT's ports it returns bindings
(which port plays which protocol role). From a binding the renderers produce
Pure SV classes, a UVM agent and a protocol checker module.

Timing convention shared by every agent and checker:

- drivers change DUT inputs 1 ns after a rising clock edge;
- monitors sample on the falling edge;
- protocol checkers sample on the rising edge, as the DUT does.

For designs that only change state on the rising edge, the falling-edge sample
equals the value the DUT sees at the next rising edge. The convention keeps
benches free of scheduling races between the bench and the DUT.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Sequence, Set, Tuple

HANDSHAKE_LIMIT = 64
"""Cycles a driver waits for a handshake before it counts a timeout."""

_MAX_LISTED_PORTS = 64


def logic_type(bits: int) -> str:
    return "logic" if bits <= 1 else f"logic [{bits - 1}:0]"


def indent(lines: Iterable[str], n: int) -> List[str]:
    pad = " " * n
    return [pad + ln if ln.strip() else "" for ln in lines]


@dataclass(frozen=True)
class Signal:
    role: str
    port: str
    bits: int
    dut_dir: str

    @property
    def bench_drives(self) -> bool:
        return self.dut_dir == "input"


@dataclass(frozen=True)
class Field:
    """One transaction field. `rand` fields are stimulus; the rest are observed."""

    name: str
    bits: int
    rand: bool = False


@dataclass(frozen=True)
class Rule:
    """One protocol rule evaluated by the checker on every falling-edge sample.

    `body` runs only once a previous sample exists (`p_<role>` holds it).
    `track` runs on every sample out of reset, after all rule bodies.
    `four_state_only` rules look for X/Z and cannot fire in a 2-state simulator
    such as Verilator.
    """

    id: str
    text: str
    body: Tuple[str, ...]
    decls: Tuple[str, ...] = ()
    on_reset: Tuple[str, ...] = ()
    track: Tuple[str, ...] = ()
    four_state_only: bool = False


@dataclass
class Binding:
    family: str
    name: str
    role: str
    signals: Dict[str, Signal]
    clock: str = ""
    reset: str = ""
    reset_active_low: bool = True
    params: Dict[str, Any] = field(default_factory=dict)
    notes: List[str] = field(default_factory=list)

    def has(self, role: str) -> bool:
        return role in self.signals

    def port(self, role: str) -> str:
        return self.signals[role].port

    def bits(self, role: str) -> int:
        return self.signals[role].bits

    @property
    def active(self) -> bool:
        """True when the bench drives at least one of the bound DUT inputs."""
        return any(s.bench_drives for s in self.signals.values())

    def ports(self) -> List[str]:
        return [s.port for s in self.signals.values()]

    def to_row(self) -> Dict[str, Any]:
        """Entry for `Contract.interfaces`."""
        return {
            "name": self.name,
            "protocol": self.family,
            "role": self.role,
            "signals": {r: s.port for r, s in list(self.signals.items())[:_MAX_LISTED_PORTS]},
            "clock": self.clock,
            "reset": self.reset,
            "params": dict(self.params),
            "notes": list(self.notes),
        }


class Agent:
    """One protocol family. Subclasses fill in the hooks below.

    Driver, monitor and rule bodies refer to DUT pins as `vif.<port>` and to the
    transaction as `t`, so the same text works in a Pure SV class and in a UVM
    component. Monitor bodies copy pins into locals before comparing them, so
    a monitor never contains `vif.<x> =`. A monitor that sees reset cut a
    transaction short sets `discard` and returns; the partial transaction is
    dropped.
    """

    family = ""
    summary = ""

    def bind(self, module: dict, roles: Dict[str, Any], claimed: Set[str]) -> List[Binding]:
        raise NotImplementedError

    def fields(self, b: Binding) -> List[Field]:
        raise NotImplementedError

    def constraints(self, b: Binding) -> List[str]:
        return []

    def idle(self, b: Binding) -> List[str]:
        return [f"vif.{s.port} = '0;" for s in b.signals.values() if s.bench_drives]

    def helpers(self, b: Binding) -> List[str]:
        return []

    def drive(self, b: Binding) -> List[str]:
        return []

    def monitor_state(self, b: Binding) -> List[str]:
        """Member declarations the monitor keeps between transactions."""
        return []

    def observe(self, b: Binding) -> List[str]:
        raise NotImplementedError

    def rules(self, b: Binding) -> List[Rule]:
        return []

    def background(self, b: Binding) -> bool:
        """True when the driver runs for the whole test beside the main traffic."""
        return False

    def drain_cycles(self, b: Binding) -> int:
        return 8


def signal(port: dict, role: str) -> Signal:
    from core.sv import port_bits

    return Signal(
        role=role,
        port=port["name"],
        bits=max(1, port_bits(port)),
        dut_dir=(port.get("direction") or "").lower(),
    )


def free(ports: Sequence[dict], claimed: Set[str]) -> List[dict]:
    return [p for p in ports if p.get("name") and p["name"] not in claimed]


def pick(ports: Sequence[dict], claimed: Set[str], *names: str) -> Any:
    """First unclaimed port whose name matches one of `names` (case-insensitive)."""
    want = [n.lower() for n in names]
    pool = {(p.get("name") or "").lower(): p for p in free(ports, claimed)}
    for n in want:
        if n in pool:
            return pool[n]
    return None


def pick_suffix(ports: Sequence[dict], claimed: Set[str], *suffixes: str) -> Any:
    """First unclaimed port named `<anything>_<suffix>`."""
    for suf in suffixes:
        tail = "_" + suf.lower()
        for p in free(ports, claimed):
            if (p.get("name") or "").lower().endswith(tail):
                return p
    return None


def reset_active(b: Binding, vif: str = "vif") -> str:
    """SV expression that is true while the binding's reset is asserted ("" without a reset)."""
    if not b.reset:
        return ""
    return f"{vif}.{b.reset} === 1'b{0 if b.reset_active_low else 1}"


def clock_reset(roles: Dict[str, Any]) -> Tuple[str, str, bool]:
    clk = (roles.get("clk") or {}).get("name") or ""
    rst = (roles.get("rst") or {}).get("name") or ""
    return clk, rst, bool(roles.get("active_low_reset", True))
