"""UART serial line, 8N1: idle high, a low start bit, eight data bits LSB first,
a high stop bit, each `clks_per_bit` clocks long.

The decoder and the framing rules need the bit period. When it is unknown the
binding says so, the framing rules are left out and the monitor reports no
frames, rather than guessing a period.
"""
from __future__ import annotations

from typing import Any, Dict, List, Set

from core.pin_roles import UART_TX_LINE
from dv.interfaces.base import Agent, Binding, Field, Rule, clock_reset, pick, signal

UART_RX_LINE = ("rx", "rxd", "uart_rx", "uart_rxd", "rx_in", "rxd_in", "rx_i", "serial_in")
_CAN_NAMES = {"can_rx", "canrx", "can_tx", "cantx"}


def _bit_period(module: dict) -> tuple:
    from tb_dut_goldens import uart_bit_period

    return uart_bit_period(module)


class UartLineAgent(Agent):
    family = "uart_line"
    summary = "8N1 serial line; framing checked at mid-bit."

    def bind(self, module: dict, roles: Dict[str, Any], claimed: Set[str]) -> List[Binding]:
        clk, rst, active_low = clock_reset(roles)
        if not clk:
            return []
        names = {(p.get("name") or "").lower() for p in (module.get("ports") or [])}
        if names & _CAN_NAMES:
            return []
        period, source = _bit_period(module)
        found: List[Binding] = []
        for role, pool, aliases, name in (
            ("line_out", roles.get("outputs") or [], UART_TX_LINE, "tx_line"),
            ("line_in", roles.get("inputs") or [], UART_RX_LINE, "rx_line"),
        ):
            p = pick(pool, claimed, *aliases)
            if not p or signal(p, "line").bits != 1:
                continue
            notes = []
            if not period:
                notes.append(
                    "bit period unknown: the decoder and the framing rules are off; set CLKS_PER_BIT, "
                    "the spec clock and baud, or the uart_clks_per_bit knob"
                )
            b = Binding(
                self.family,
                name,
                role,
                {"line": signal(p, "line")},
                clk,
                rst,
                active_low,
                params={"clks_per_bit": int(period or 0), "clks_per_bit_source": source if period else ""},
                notes=notes,
            )
            claimed.add(p["name"])
            found.append(b)
        return found

    def fields(self, b: Binding) -> List[Field]:
        return [Field("data", 8, rand=b.role == "line_in"), Field("framing_ok", 1)]

    def idle(self, b: Binding) -> List[str]:
        return [f"vif.{b.port('line')} = 1'b1;"] if b.role == "line_in" else []

    def helpers(self, b: Binding) -> List[str]:
        if b.role != "line_in":
            return []
        return [
            "task hold_bits(int n);",
            f"  repeat (n * {self._p(b)}) @(posedge vif.clk);",
            "  #1;",
            "endtask",
        ]

    def drive(self, b: Binding) -> List[str]:
        if b.role != "line_in" or not self._p(b):
            return []
        ln = b.port("line")
        return [
            "@(posedge vif.clk);",
            "#1;",
            f"vif.{ln} = 1'b0;",
            "hold_bits(1);",
            "for (int i = 0; i < 8; i++) begin",
            f"  vif.{ln} = t.data[i];",
            "  hold_bits(1);",
            "end",
            f"vif.{ln} = 1'b1;",
            "hold_bits(1);",
            "t.framing_ok = 1'b1;",
        ]

    def observe(self, b: Binding) -> List[str]:
        p = self._p(b)
        if not p:
            return ["forever @(negedge vif.clk);"]
        ln = b.port("line")
        return [
            "logic v, prev;",
            "prev = 1'b0;",
            "v = 1'b1;",
            "while (!(prev === 1'b1 && v === 1'b0)) begin",
            "  prev = v;",
            "  @(negedge vif.clk);",
            f"  v = vif.{ln};",
            "end",
            f"repeat ({p // 2}) @(negedge vif.clk);",
            f"v = vif.{ln};",
            "t.framing_ok = (v === 1'b0);",
            "for (int i = 0; i < 8; i++) begin",
            f"  repeat ({p}) @(negedge vif.clk);",
            f"  t.data[i] = vif.{ln};",
            "end",
            f"repeat ({p}) @(negedge vif.clk);",
            f"v = vif.{ln};",
            "t.framing_ok = t.framing_ok && (v === 1'b1);",
        ]

    def rules(self, b: Binding) -> List[Rule]:
        rules = [
            Rule(
                "U1",
                "the line is known out of reset",
                ("if ($isunknown(line))", '  report_violation("U1", "serial line is X/Z");'),
                four_state_only=True,
            )
        ]
        p = self._p(b)
        if not p:
            return rules
        mid_start, mid_stop = p // 2, p // 2 + 9 * p
        rules.append(
            Rule(
                "U2",
                "a frame holds its start bit low to mid-bit and its stop bit high at mid-bit",
                (
                    "if (!in_frame) begin",
                    "  if (p_line === 1'b1 && line === 1'b0) begin in_frame = 1'b1; bit_clk = 0; end",
                    "end else begin",
                    "  bit_clk++;",
                    f"  if (bit_clk == {mid_start} && line !== 1'b0)",
                    '    report_violation("U2", "start bit did not stay low to mid-bit");',
                    f"  if (bit_clk == {mid_stop}) begin",
                    "    if (line !== 1'b1)",
                    '      report_violation("U2", "stop bit is not high at mid-bit (framing error)");',
                    "    in_frame = 1'b0;",
                    "  end",
                    "end",
                ),
                decls=("bit in_frame = 1'b0;", "int unsigned bit_clk = 0;"),
                on_reset=("in_frame = 1'b0;", "bit_clk = 0;"),
            )
        )
        return rules

    def drain_cycles(self, b: Binding) -> int:
        return 12 * max(1, self._p(b)) + 8

    @staticmethod
    def _p(b: Binding) -> int:
        return int(b.params.get("clks_per_bit") or 0)
