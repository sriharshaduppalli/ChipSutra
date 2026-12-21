"""Plain wires: no handshake. The bench applies one input vector per cycle and
samples every pin once per cycle.

Used only when no protocol family binds and the design is not a protocol the
library does not cover yet, so a bus is never mistaken for loose pins.
"""
from __future__ import annotations

from typing import Any, Dict, List, Set

from dv.interfaces.base import Agent, Binding, Field, Rule, clock_reset, free, signal


class WiresAgent(Agent):
    family = "wires"
    summary = "One input vector per cycle; every pin sampled once per cycle."

    def bind(self, module: dict, roles: Dict[str, Any], claimed: Set[str]) -> List[Binding]:
        clk, rst, active_low = clock_reset(roles)
        ins = free(roles.get("inputs") or [], claimed)
        outs = free(roles.get("outputs") or [], claimed)
        if not outs:
            return []
        sigs = {}
        for p in ins:
            sigs[f"i_{p['name'].lower()}"] = signal(p, f"i_{p['name'].lower()}")
        for p in outs:
            sigs[f"o_{p['name'].lower()}"] = signal(p, f"o_{p['name'].lower()}")
        return [
            Binding(
                family=self.family,
                name="pins",
                role="clocked" if clk else "combinational",
                signals=sigs,
                clock=clk,
                reset=rst,
                reset_active_low=active_low,
            )
        ]

    def fields(self, b: Binding) -> List[Field]:
        return [Field(s.port, s.bits, rand=s.bench_drives) for s in b.signals.values()]

    def drive(self, b: Binding) -> List[str]:
        lines = ["@(posedge vif.clk);", "#1;"]
        lines += [f"vif.{s.port} = t.{s.port};" for s in b.signals.values() if s.bench_drives]
        return lines

    def observe(self, b: Binding) -> List[str]:
        return ["@(negedge vif.clk);"] + [f"t.{s.port} = vif.{s.port};" for s in b.signals.values()]

    def rules(self, b: Binding) -> List[Rule]:
        ins = [r for r, s in b.signals.items() if s.bench_drives]
        outs = [r for r, s in b.signals.items() if not s.bench_drives]
        out_cat = "{" + ", ".join(outs) + "}"
        if b.role == "combinational" and ins:
            in_cat = "{" + ", ".join(ins) + "}"
            return [
                Rule(
                    "W1",
                    "outputs are known whenever every input is known",
                    (
                        f"if (!$isunknown({in_cat}) && $isunknown({out_cat}))",
                        '  report_violation("W1", "an output is X/Z while every input is known");',
                    ),
                    four_state_only=True,
                )
            ]
        return [
            Rule(
                "W1",
                "outputs are known out of reset",
                (f"if ($isunknown({out_cat}))", '  report_violation("W1", "an output is X/Z out of reset");'),
                four_state_only=True,
            )
        ]

    def drain_cycles(self, b: Binding) -> int:
        return 4
