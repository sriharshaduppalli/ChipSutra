"""APB (AMBA 3/4) with the DUT as completer.

A transfer is a one-cycle setup phase (PSEL high, PENABLE low) followed by an
access phase (PSEL and PENABLE high) that completes on the rising edge where
PREADY is high. Address, direction and write data hold from setup to
completion, and PENABLE drops after completion.
"""
from __future__ import annotations

from typing import Any, Dict, List, Set

from dv.interfaces.base import HANDSHAKE_LIMIT, Agent, Binding, Field, Rule, clock_reset, pick, signal

_REQUIRED = (
    ("psel", "input"),
    ("penable", "input"),
    ("pwrite", "input"),
    ("paddr", "input"),
    ("pwdata", "input"),
    ("prdata", "output"),
    ("pready", "output"),
)
_OPTIONAL = (("pslverr", "output"), ("pstrb", "input"), ("pprot", "input"))


class ApbAgent(Agent):
    family = "apb"
    summary = "APB requester driving a completer DUT; setup, access and wait-state rules."

    def bind(self, module: dict, roles: Dict[str, Any], claimed: Set[str]) -> List[Binding]:
        clk, rst, active_low = clock_reset(roles)
        if not clk:
            return []
        pools = {"input": roles.get("inputs") or [], "output": roles.get("outputs") or []}
        sigs = {}
        for role, d in _REQUIRED:
            p = pick(pools[d], claimed, role)
            if not p:
                return []
            sigs[role] = signal(p, role)
        if any(sigs[r].bits != 1 for r in ("psel", "penable", "pwrite", "pready")):
            return []
        for role, d in _OPTIONAL:
            p = pick(pools[d], claimed, role)
            if p:
                sigs[role] = signal(p, role)
        b = Binding(self.family, "apb", "completer", sigs, clk, rst, active_low)
        claimed.update(b.ports())
        return [b]

    def fields(self, b: Binding) -> List[Field]:
        return [
            Field("write", 1, rand=True),
            Field("addr", b.bits("paddr"), rand=True),
            Field("wdata", b.bits("pwdata"), rand=True),
            Field("rdata", b.bits("prdata")),
            Field("slverr", 1),
        ]

    def constraints(self, b: Binding) -> List[str]:
        return ["addr[1:0] == 2'b00;"] if b.bits("paddr") >= 3 else []

    def idle(self, b: Binding) -> List[str]:
        return [f"vif.{s.port} = '0;" for s in b.signals.values() if s.bench_drives]

    def helpers(self, b: Binding) -> List[str]:
        sel, en, wr, ad, wd = (b.port(r) for r in ("psel", "penable", "pwrite", "paddr", "pwdata"))
        rdy, rd = b.port("pready"), b.port("prdata")
        err = f"vif.{b.port('pslverr')}" if b.has("pslverr") else "1'b0"
        extra = []
        if b.has("pstrb"):
            extra.append(f"  vif.{b.port('pstrb')} = write ? '1 : '0;")
        if b.has("pprot"):
            extra.append(f"  vif.{b.port('pprot')} = '0;")
        return [
            f"task transfer(input bit write, input {_t(b.bits('paddr'))} addr, input {_t(b.bits('pwdata'))} wdata,",
            f"              output {_t(b.bits('prdata'))} rdata, output bit slverr);",
            "  int timeout;",
            "  logic done;",
            f"  vif.{ad} = addr;",
            f"  vif.{wr} = write;",
            f"  vif.{wd} = write ? wdata : '0;",
            *extra,
            f"  vif.{sel} = 1'b1;",
            f"  vif.{en} = 1'b0;",
            "  @(posedge vif.clk);",
            "  #1;",
            f"  vif.{en} = 1'b1;",
            "  timeout = 0;",
            "  done = 1'b0;",
            "  while (!done) begin",
            "    @(negedge vif.clk);",
            f"    done = vif.{rdy};",
            f"    rdata = vif.{rd};",
            f"    slverr = {err};",
            "    @(posedge vif.clk);",
            "    #1;",
            "    if (!done) begin",
            "      timeout++;",
            f"      if (timeout >= {HANDSHAKE_LIMIT}) begin timeouts++; break; end",
            "    end",
            "  end",
            f"  vif.{sel} = 1'b0;",
            f"  vif.{en} = 1'b0;",
            "endtask",
        ]

    def drive(self, b: Binding) -> List[str]:
        return [
            f"{_t(b.bits('prdata'))} rd;",
            "bit err;",
            "transfer(t.write, t.addr, t.wdata, rd, err);",
            "t.rdata = rd;",
            "t.slverr = err;",
        ]

    def observe(self, b: Binding) -> List[str]:
        err = f"vif.{b.port('pslverr')}" if b.has("pslverr") else "1'b0"
        return [
            "logic s, e, r;",
            "s = 1'b0;",
            "e = 1'b0;",
            "r = 1'b0;",
            "while (!(s && e && r)) begin",
            "  @(negedge vif.clk);",
            f"  s = vif.{b.port('psel')};",
            f"  e = vif.{b.port('penable')};",
            f"  r = vif.{b.port('pready')};",
            "end",
            f"t.write = vif.{b.port('pwrite')};",
            f"t.addr = vif.{b.port('paddr')};",
            f"t.wdata = vif.{b.port('pwdata')};",
            f"t.rdata = vif.{b.port('prdata')};",
            f"t.slverr = {err};",
        ]

    def rules(self, b: Binding) -> List[Rule]:
        known = "$isunknown(pready)"
        if b.has("pslverr"):
            known += " || $isunknown(pslverr)"
        return [
            Rule(
                "A1",
                "PENABLE rises only in the cycle after a setup phase",
                (
                    "if (penable && !p_penable && !(p_psel && psel))",
                    '  report_violation("A1", "PENABLE rose without a setup phase");',
                ),
            ),
            Rule(
                "A2",
                "a setup phase is followed by an access phase with address, direction and write data unchanged",
                (
                    "if (p_psel && !p_penable) begin",
                    "  if (!(psel && penable))",
                    '    report_violation("A2", "setup phase not followed by an access phase");',
                    "  else if (paddr !== p_paddr || pwrite !== p_pwrite || (pwrite && pwdata !== p_pwdata))",
                    '    report_violation("A2", "address, direction or write data changed between setup and access");',
                    "end",
                ),
            ),
            Rule(
                "A3",
                "wait states hold PSEL, PENABLE, address, direction and write data",
                (
                    "if (p_psel && p_penable && !p_pready) begin",
                    "  if (!(psel && penable))",
                    '    report_violation("A3", "transfer abandoned during a wait state");',
                    "  else if (paddr !== p_paddr || pwrite !== p_pwrite || (pwrite && pwdata !== p_pwdata))",
                    '    report_violation("A3", "address, direction or write data changed during a wait state");',
                    "end",
                ),
            ),
            Rule(
                "A4",
                "PENABLE drops after the transfer completes",
                (
                    "if (p_psel && p_penable && p_pready && penable)",
                    '  report_violation("A4", "PENABLE stayed high after the transfer completed");',
                ),
            ),
            Rule(
                "A5",
                "completer outputs are known when they are used",
                (
                    f"if (psel && penable && ({known}))",
                    '  report_violation("A5", "PREADY or PSLVERR is X/Z during an access phase");',
                    "if (psel && penable && pready && !pwrite && $isunknown(prdata))",
                    '  report_violation("A5", "PRDATA is X/Z when a read completes");',
                ),
                four_state_only=True,
            ),
        ]

    def drain_cycles(self, b: Binding) -> int:
        return 4


def _t(bits: int) -> str:
    return "logic" if bits <= 1 else f"logic [{bits - 1}:0]"
