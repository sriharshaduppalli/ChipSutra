"""UART serial line, 8N1: idle high, a low start bit, eight data bits LSB first,
a high stop bit, each `clks_per_bit` clocks long.

The framing rules need the bit period at elaboration. When it is unknown the
binding says so and the rules are left out. The monitor then measures the
period from the first start bit it sees, which is only right when that
frame's first data bit is 1; a bench that relies on it must send such a byte
first (0x55) and the monitor prints the measured value.
"""
from __future__ import annotations

from typing import Any, Dict, List, Set

from core.pin_roles import UART_TX_LINE
from dv.interfaces.base import Agent, Binding, Field, Rule, clock_reset, pick, reset_active, signal
from dv.interfaces.base import indent as indent_lines

MAX_MEASURED_PERIOD = 1 << 16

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
                    "bit period unknown: the framing rules are off and the monitor measures the period "
                    "from the first start bit; set CLKS_PER_BIT, the spec clock and baud, or the "
                    "uart_clks_per_bit knob"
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

    def monitor_state(self, b: Binding) -> List[str]:
        return [f"int unsigned bit_p = {self._p(b)};"]

    def observe(self, b: Binding) -> List[str]:
        ln = b.port("line")
        rst = reset_active(b)
        abort = [f"  if ({rst}) begin discard = 1'b1; return; end"] if rst else []

        def wait(n: str, var: str) -> List[str]:
            return [f"for (int {var} = 0; {var} < {n}; {var}++) begin", "  @(negedge vif.clk);", *abort, "end"]

        return [
            "logic v, prev;",
            "int unsigned n;",
            "prev = 1'b0;",
            "v = 1'b1;",
            "while (!(prev === 1'b1 && v === 1'b0)) begin",
            "  prev = v;",
            "  @(negedge vif.clk);",
            f"  v = vif.{ln};",
            *([f"  if ({rst}) begin prev = 1'b0; v = 1'b0; end"] if rst else []),
            "end",
            "if (bit_p == 0) begin",
            "  n = 1;",
            f"  while (n < {MAX_MEASURED_PERIOD}) begin",
            "    @(negedge vif.clk);",
            *indent_lines(abort, 2),
            f"    if (vif.{ln} !== 1'b0) break;",
            "    n++;",
            "  end",
            "  bit_p = n;",
            '  $display("[%0t] %m: bit period measured from the start bit: %0d clocks", $time, bit_p);',
            "  t.framing_ok = 1'b1;",
            *indent_lines(wait("bit_p / 2", "c0"), 2),
            "end else begin",
            *indent_lines(wait("bit_p / 2", "c1"), 2),
            f"  t.framing_ok = (vif.{ln} === 1'b0);",
            *indent_lines(wait("bit_p", "c2"), 2),
            "end",
            f"t.data[0] = vif.{ln};",
            "for (int i = 1; i < 8; i++) begin",
            *indent_lines(wait("bit_p", "c3"), 2),
            f"  t.data[i] = vif.{ln};",
            "end",
            *wait("bit_p", "c4"),
            f"t.framing_ok = t.framing_ok && (vif.{ln} === 1'b1);",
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
