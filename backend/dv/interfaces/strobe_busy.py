"""Strobe with busy: a one-cycle start strobe carries data in while busy is low.

A command is accepted on a rising edge where start is high and busy is low.
busy may only rise shortly after an accepted command; a strobe while busy is
legal stimulus and must be ignored by the DUT (checked by the functional
oracle, not here).
"""
from __future__ import annotations

from typing import Any, Dict, List, Set

from core.pin_roles import UART_TX_BUSY, UART_TX_DATA, UART_TX_START
from dv.interfaces.base import Agent, Binding, Field, Rule, clock_reset, pick, signal

ACCEPT_LATENCY = 2
"""Samples after an accepted strobe within which busy may rise."""

BUSY_LIMIT = 1 << 20
"""Cycles the driver waits for busy to drop before counting a timeout."""


class StrobeBusyAgent(Agent):
    family = "strobe_busy"
    summary = "One-cycle start strobe with data, accepted while busy is low."

    def bind(self, module: dict, roles: Dict[str, Any], claimed: Set[str]) -> List[Binding]:
        clk, rst, active_low = clock_reset(roles)
        if not clk:
            return []
        ins, outs = roles.get("inputs") or [], roles.get("outputs") or []
        start = pick(ins, claimed, *UART_TX_START)
        data = pick(ins, claimed, *UART_TX_DATA)
        busy = pick(outs, claimed, *UART_TX_BUSY)
        if not (start and data and busy):
            return []
        if signal(start, "start").bits != 1 or signal(busy, "busy").bits != 1:
            return []
        b = Binding(
            self.family,
            "cmd",
            "command_in",
            {"start": signal(start, "start"), "data": signal(data, "data"), "busy": signal(busy, "busy")},
            clk,
            rst,
            active_low,
            params={"accept_latency": ACCEPT_LATENCY},
        )
        claimed.update(b.ports())
        return [b]

    def fields(self, b: Binding) -> List[Field]:
        return [Field("data", b.bits("data"), rand=True)]

    def drive(self, b: Binding) -> List[str]:
        s, d, y = b.port("start"), b.port("data"), b.port("busy")
        return [
            "int timeout;",
            "logic busy_v;",
            "timeout = 0;",
            "@(negedge vif.clk);",
            f"busy_v = vif.{y};",
            f"while (busy_v !== 1'b0 && timeout < {BUSY_LIMIT}) begin",
            "  @(negedge vif.clk);",
            f"  busy_v = vif.{y};",
            "  timeout++;",
            "end",
            "if (busy_v !== 1'b0) timeouts++;",
            "@(posedge vif.clk);",
            "#1;",
            f"vif.{d} = t.data;",
            f"vif.{s} = 1'b1;",
            "@(posedge vif.clk);",
            "#1;",
            f"vif.{s} = 1'b0;",
        ]

    def observe(self, b: Binding) -> List[str]:
        return [
            "logic s, y;",
            "s = 1'b0;",
            "y = 1'b1;",
            "while (!(s === 1'b1 && y === 1'b0)) begin",
            "  @(negedge vif.clk);",
            f"  s = vif.{b.port('start')};",
            f"  y = vif.{b.port('busy')};",
            "end",
            f"t.data = vif.{b.port('data')};",
        ]

    def rules(self, b: Binding) -> List[Rule]:
        lat = int(b.params.get("accept_latency") or ACCEPT_LATENCY)
        return [
            Rule(
                "SB1",
                f"busy rises only within {lat} cycle(s) of an accepted strobe",
                (
                    f"if (busy === 1'b1 && p_busy === 1'b0 && since_accept > {lat})",
                    '  report_violation("SB1", "busy rose without an accepted start strobe");',
                ),
                decls=("int unsigned since_accept = 32'hFFFF_FFFF;",),
                on_reset=("since_accept = 32'hFFFF_FFFF;",),
                track=(
                    "if (start === 1'b1 && busy === 1'b0) since_accept = 0;",
                    "else if (since_accept != 32'hFFFF_FFFF) since_accept++;",
                ),
            ),
            Rule(
                "SB2",
                "start and busy are known out of reset",
                ("if ($isunknown(start) || $isunknown(busy))", '  report_violation("SB2", "start or busy is X/Z");'),
                four_state_only=True,
            ),
        ]
