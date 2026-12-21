"""AXI4-Lite with the DUT as subordinate.

Five channels (AW, W, B, AR, R), each a valid/ready handshake. Once a VALID is
high it stays high, with its payload unchanged, until READY. A write response
follows both the AW and the W handshake; a read response follows an AR
handshake. The driver lets AW and W complete in either order.
"""
from __future__ import annotations

from typing import Any, Dict, List, Set

from dv.interfaces.base import HANDSHAKE_LIMIT, Agent, Binding, Field, Rule, clock_reset, pick, signal

_REQUIRED = (
    ("awaddr", "input"), ("awvalid", "input"), ("awready", "output"),
    ("wdata", "input"), ("wvalid", "input"), ("wready", "output"),
    ("bresp", "output"), ("bvalid", "output"), ("bready", "input"),
    ("araddr", "input"), ("arvalid", "input"), ("arready", "output"),
    ("rdata", "output"), ("rresp", "output"), ("rvalid", "output"), ("rready", "input"),
)
_OPTIONAL = (("wstrb", "input"), ("awprot", "input"), ("arprot", "input"))
_PREFIXES = ("s_axi_", "s_axil_", "axi_", "")
_CHANNELS = (
    ("aw", "awvalid", "awready", ("awaddr", "awprot")),
    ("w", "wvalid", "wready", ("wdata", "wstrb")),
    ("b", "bvalid", "bready", ("bresp",)),
    ("ar", "arvalid", "arready", ("araddr", "arprot")),
    ("r", "rvalid", "rready", ("rdata", "rresp")),
)


class AxiLiteAgent(Agent):
    family = "axi_lite"
    summary = "AXI4-Lite manager driving a subordinate DUT; five-channel handshake rules."

    def bind(self, module: dict, roles: Dict[str, Any], claimed: Set[str]) -> List[Binding]:
        clk, rst, active_low = clock_reset(roles)
        if not clk:
            return []
        names = {(p.get("name") or "").lower() for p in module.get("ports") or []}
        if names & {"awlen", "s_axi_awlen", "arlen", "s_axi_arlen"}:
            return []
        pools = {"input": roles.get("inputs") or [], "output": roles.get("outputs") or []}
        for prefix in _PREFIXES:
            sigs = {}
            for role, d in _REQUIRED:
                p = pick(pools[d], claimed, prefix + role)
                if not p:
                    break
                sigs[role] = signal(p, role)
            if len(sigs) != len(_REQUIRED):
                continue
            if any(s.bits != 1 for r, s in sigs.items() if r.endswith(("valid", "ready"))):
                return []
            for role, d in _OPTIONAL:
                p = pick(pools[d], claimed, prefix + role)
                if p:
                    sigs[role] = signal(p, role)
            b = Binding(self.family, "axil", "subordinate", sigs, clk, rst, active_low)
            claimed.update(b.ports())
            return [b]
        return []

    def fields(self, b: Binding) -> List[Field]:
        out = [
            Field("write", 1, rand=True),
            Field("addr", max(b.bits("awaddr"), b.bits("araddr")), rand=True),
            Field("data", b.bits("wdata"), rand=True),
        ]
        if b.has("wstrb"):
            out.append(Field("strb", b.bits("wstrb"), rand=True))
        out += [Field("rdata", b.bits("rdata")), Field("resp", 2)]
        return out

    def constraints(self, b: Binding) -> List[str]:
        out = []
        if max(b.bits("awaddr"), b.bits("araddr")) >= 3:
            out.append("addr[1:0] == 2'b00;")
        if b.has("wstrb"):
            out.append("strb != 0;")
        return out

    def helpers(self, b: Binding) -> List[str]:
        p = b.port
        aw_extra = [f"  vif.{p('awprot')} = '0;"] if b.has("awprot") else []
        ar_extra = [f"  vif.{p('arprot')} = '0;"] if b.has("arprot") else []
        strb = [f"  vif.{p('wstrb')} = strb;"] if b.has("wstrb") else []
        strb_arg = f", input {_t(b.bits('wstrb'))} strb" if b.has("wstrb") else ""
        addr_t = _t(max(b.bits("awaddr"), b.bits("araddr")))
        wait = [
            "    if (!(aw && w)) begin",
            "      timeout++;",
            f"      if (timeout >= {HANDSHAKE_LIMIT}) begin timeouts++; break; end",
            "    end",
        ]
        return [
            f"task write_txn(input {addr_t} addr, input {_t(b.bits('wdata'))} data{strb_arg}, output logic [1:0] resp);",
            "  int timeout;",
            "  bit aw, w, aw_hs, w_hs, done;",
            f"  vif.{p('awaddr')} = addr;",
            *aw_extra,
            f"  vif.{p('wdata')} = data;",
            *strb,
            f"  vif.{p('awvalid')} = 1'b1;",
            f"  vif.{p('wvalid')} = 1'b1;",
            "  aw = 1'b0;",
            "  w = 1'b0;",
            "  timeout = 0;",
            "  while (!(aw && w)) begin",
            "    @(negedge vif.clk);",
            f"    aw_hs = !aw && vif.{p('awready')};",
            f"    w_hs = !w && vif.{p('wready')};",
            "    @(posedge vif.clk);",
            "    #1;",
            f"    if (aw_hs) begin aw = 1'b1; vif.{p('awvalid')} = 1'b0; end",
            f"    if (w_hs) begin w = 1'b1; vif.{p('wvalid')} = 1'b0; end",
            *wait,
            "  end",
            f"  vif.{p('awvalid')} = 1'b0;",
            f"  vif.{p('wvalid')} = 1'b0;",
            f"  vif.{p('bready')} = 1'b1;",
            "  timeout = 0;",
            "  done = 1'b0;",
            "  resp = 2'b11;",
            "  while (!done) begin",
            "    @(negedge vif.clk);",
            f"    done = vif.{p('bvalid')};",
            f"    resp = vif.{p('bresp')};",
            "    @(posedge vif.clk);",
            "    #1;",
            "    if (!done) begin",
            "      timeout++;",
            f"      if (timeout >= {HANDSHAKE_LIMIT}) begin timeouts++; break; end",
            "    end",
            "  end",
            f"  vif.{p('bready')} = 1'b0;",
            "endtask",
            "",
            f"task read_txn(input {addr_t} addr, output {_t(b.bits('rdata'))} rdata, output logic [1:0] resp);",
            "  int timeout;",
            "  bit hs, done;",
            f"  vif.{p('araddr')} = addr;",
            *ar_extra,
            f"  vif.{p('arvalid')} = 1'b1;",
            "  timeout = 0;",
            "  hs = 1'b0;",
            "  while (!hs) begin",
            "    @(negedge vif.clk);",
            f"    hs = vif.{p('arready')};",
            "    @(posedge vif.clk);",
            "    #1;",
            "    if (!hs) begin",
            "      timeout++;",
            f"      if (timeout >= {HANDSHAKE_LIMIT}) begin timeouts++; break; end",
            "    end",
            "  end",
            f"  vif.{p('arvalid')} = 1'b0;",
            f"  vif.{p('rready')} = 1'b1;",
            "  timeout = 0;",
            "  done = 1'b0;",
            "  rdata = '0;",
            "  resp = 2'b11;",
            "  while (!done) begin",
            "    @(negedge vif.clk);",
            f"    done = vif.{p('rvalid')};",
            f"    rdata = vif.{p('rdata')};",
            f"    resp = vif.{p('rresp')};",
            "    @(posedge vif.clk);",
            "    #1;",
            "    if (!done) begin",
            "      timeout++;",
            f"      if (timeout >= {HANDSHAKE_LIMIT}) begin timeouts++; break; end",
            "    end",
            "  end",
            f"  vif.{p('rready')} = 1'b0;",
            "endtask",
        ]

    def drive(self, b: Binding) -> List[str]:
        strb = ", t.strb" if b.has("wstrb") else ""
        return [
            f"{_t(b.bits('rdata'))} rd;",
            "logic [1:0] resp;",
            f"if (t.write) write_txn(t.addr, t.data{strb}, resp);",
            "else begin",
            "  read_txn(t.addr, rd, resp);",
            "  t.rdata = rd;",
            "end",
            "t.resp = resp;",
        ]

    def observe(self, b: Binding) -> List[str]:
        p = b.port
        return [
            "logic awv, awr, wv, wr, bv, br, arv, arr, rv, rr;",
            "bit got;",
            "got = 1'b0;",
            "while (!got) begin",
            "  @(negedge vif.clk);",
            f"  awv = vif.{p('awvalid')}; awr = vif.{p('awready')};",
            f"  wv = vif.{p('wvalid')}; wr = vif.{p('wready')};",
            f"  bv = vif.{p('bvalid')}; br = vif.{p('bready')};",
            f"  arv = vif.{p('arvalid')}; arr = vif.{p('arready')};",
            f"  rv = vif.{p('rvalid')}; rr = vif.{p('rready')};",
            f"  if (awv && awr) aw_q.push_back(vif.{p('awaddr')});",
            f"  if (wv && wr) w_q.push_back(vif.{p('wdata')});",
            f"  if (arv && arr) ar_q.push_back(vif.{p('araddr')});",
            "  if (bv && br) begin",
            "    t.write = 1'b1;",
            "    t.addr = aw_q.size() ? aw_q.pop_front() : '0;",
            "    t.data = w_q.size() ? w_q.pop_front() : '0;",
            f"    t.resp = vif.{p('bresp')};",
            "    got = 1'b1;",
            "  end else if (rv && rr) begin",
            "    t.write = 1'b0;",
            "    t.addr = ar_q.size() ? ar_q.pop_front() : '0;",
            f"    t.rdata = vif.{p('rdata')};",
            f"    t.resp = vif.{p('rresp')};",
            "    got = 1'b1;",
            "  end",
            "end",
        ]

    def monitor_state(self, b: Binding) -> List[str]:
        addr_t = _t(max(b.bits("awaddr"), b.bits("araddr")))
        return [
            f"{addr_t} aw_q[$];",
            f"{_t(b.bits('wdata'))} w_q[$];",
            f"{addr_t} ar_q[$];",
        ]

    def rules(self, b: Binding) -> List[Rule]:
        rules: List[Rule] = []
        stable: List[str] = []
        for ch, v, r, payload in _CHANNELS:
            ch_up = ch.upper()
            stable_terms = [f"{x} !== p_{x}" for x in payload if b.has(x)]
            rules.append(
                Rule(
                    f"X1_{ch_up}",
                    f"{ch_up}VALID stays high until {ch_up}READY",
                    (f"if (p_{v} && !p_{r} && !{v})", f'  report_violation("X1", "{ch_up}VALID dropped before {ch_up}READY");'),
                )
            )
            if stable_terms:
                stable += [
                    f"if (p_{v} && !p_{r} && {v} && ({' || '.join(stable_terms)}))",
                    f'  report_violation("X2", "{ch_up} payload changed while {ch_up}VALID waited for {ch_up}READY");',
                ]
        rules.append(Rule("X2", "payload is stable while VALID waits for READY", tuple(stable)))
        rules.append(
            Rule(
                "X3",
                "a write response follows both the AW and the W handshake; a read response follows an AR handshake",
                (
                    "if (bvalid && !(p_bvalid && !p_bready) && !(aw_hs > b_hs && w_hs > b_hs))",
                    '  report_violation("X3", "BVALID asserted before both the AW and W handshakes");',
                    "if (rvalid && !(p_rvalid && !p_rready) && !(ar_hs > r_hs))",
                    '  report_violation("X3", "RVALID asserted without an outstanding AR handshake");',
                ),
                decls=(
                    "int unsigned aw_hs = 0, w_hs = 0, b_hs = 0, ar_hs = 0, r_hs = 0;",
                ),
                on_reset=("aw_hs = 0; w_hs = 0; b_hs = 0; ar_hs = 0; r_hs = 0;",),
                track=(
                    "if (awvalid && awready) aw_hs++;",
                    "if (wvalid && wready) w_hs++;",
                    "if (bvalid && bready) b_hs++;",
                    "if (arvalid && arready) ar_hs++;",
                    "if (rvalid && rready) r_hs++;",
                ),
            )
        )
        rules.append(
            Rule(
                "X4",
                "VALID and READY signals are known out of reset",
                (
                    "if ($isunknown({awvalid, awready, wvalid, wready, bvalid, bready, arvalid, arready, rvalid, rready}))",
                    '  report_violation("X4", "a VALID or READY signal is X/Z");',
                ),
                four_state_only=True,
            )
        )
        return rules

    def drain_cycles(self, b: Binding) -> int:
        return 4


def _t(bits: int) -> str:
    return "logic" if bits <= 1 else f"logic [{bits - 1}:0]"
