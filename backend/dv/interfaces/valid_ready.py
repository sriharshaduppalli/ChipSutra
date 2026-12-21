"""Valid/ready stream (AXI-Stream style).

A beat transfers on a rising edge where valid and ready are both high. Once
valid is high it stays high, with data unchanged, until that handshake. The
checker applies the rule to whichever side drives valid, so it checks the
bench when the DUT is the sink and the DUT when it is the source.
"""
from __future__ import annotations

from typing import Any, Dict, List, Set

from dv.interfaces.base import HANDSHAKE_LIMIT, Agent, Binding, Field, Rule, clock_reset, pick, pick_suffix, signal

_SINK_VALID = ("valid", "tvalid", "in_valid", "s_valid", "s_axis_tvalid", "i_valid", "din_valid")
_SINK_READY = ("ready", "tready", "in_ready", "s_ready", "s_axis_tready", "o_ready", "din_ready")
_SINK_DATA = ("data", "tdata", "in_data", "s_data", "s_axis_tdata", "i_data", "din")
_SINK_LAST = ("last", "tlast", "in_last", "s_last", "s_axis_tlast")
_SRC_VALID = ("m_valid", "out_valid", "valid_out", "o_valid", "m_axis_tvalid", "dout_valid")
_SRC_READY = ("m_ready", "out_ready", "ready_in", "i_ready", "m_axis_tready", "dout_ready")
_SRC_DATA = ("m_data", "out_data", "data_out", "o_data", "m_axis_tdata", "dout")
_SRC_LAST = ("m_last", "out_last", "last_out", "m_axis_tlast")


class ValidReadyAgent(Agent):
    family = "valid_ready"
    summary = "Valid/ready stream; beats transfer when both are high on a rising edge."

    def bind(self, module: dict, roles: Dict[str, Any], claimed: Set[str]) -> List[Binding]:
        clk, rst, active_low = clock_reset(roles)
        if not clk:
            return []
        ins, outs = roles.get("inputs") or [], roles.get("outputs") or []
        found: List[Binding] = []
        for role, vnames, rnames, dnames, lnames, v_pool, r_pool, name in (
            ("sink", _SINK_VALID, _SINK_READY, _SINK_DATA, _SINK_LAST, ins, outs, "stream_in"),
            ("source", _SRC_VALID, _SRC_READY, _SRC_DATA, _SRC_LAST, outs, ins, "stream_out"),
        ):
            valid = pick(v_pool, claimed, *vnames) or pick_suffix(v_pool, claimed, "tvalid")
            ready = pick(r_pool, claimed, *rnames) or pick_suffix(r_pool, claimed, "tready")
            data = pick(v_pool, claimed, *dnames) or pick_suffix(v_pool, claimed, "tdata")
            if not (valid and ready and data):
                continue
            if any(signal(p, "x").bits != 1 for p in (valid, ready)):
                continue
            sigs = {"valid": signal(valid, "valid"), "ready": signal(ready, "ready"), "data": signal(data, "data")}
            last = pick(v_pool, claimed, *lnames) or pick_suffix(v_pool, claimed, "tlast")
            if last and signal(last, "last").bits == 1:
                sigs["last"] = signal(last, "last")
            b = Binding(self.family, name, role, sigs, clk, rst, active_low)
            claimed.update(b.ports())
            found.append(b)
        return found

    def fields(self, b: Binding) -> List[Field]:
        sink = b.role == "sink"
        out = [Field("data", b.bits("data"), rand=sink)]
        if b.has("last"):
            out.append(Field("last", 1, rand=sink))
        out.append(Field("gap", 4, rand=True) if sink else Field("stall", 4, rand=True))
        return out

    def constraints(self, b: Binding) -> List[str]:
        return ["gap inside {[0:2]};"] if b.role == "sink" else ["stall inside {[0:3]};"]

    def drive(self, b: Binding) -> List[str]:
        v, r, d = b.port("valid"), b.port("ready"), b.port("data")
        if b.role == "source":
            return [
                "@(posedge vif.clk);",
                "#1;",
                f"vif.{r} = (t.stall == 0);",
            ]
        load = [f"vif.{d} = t.data;"] + ([f"vif.{b.port('last')} = t.last;"] if b.has("last") else [])
        return [
            "int timeout;",
            "bit hs;",
            f"vif.{v} = 1'b0;",
            "repeat (t.gap) begin @(posedge vif.clk); #1; end",
            *load,
            f"vif.{v} = 1'b1;",
            "timeout = 0;",
            "hs = 1'b0;",
            "while (!hs) begin",
            "  @(negedge vif.clk);",
            f"  hs = vif.{r};",
            "  @(posedge vif.clk);",
            "  #1;",
            "  if (!hs) begin",
            "    timeout++;",
            f"    if (timeout >= {HANDSHAKE_LIMIT}) begin timeouts++; break; end",
            "  end",
            "end",
            f"vif.{v} = 1'b0;",
        ]

    def observe(self, b: Binding) -> List[str]:
        lines = [
            "logic v, r;",
            "v = 1'b0;",
            "r = 1'b0;",
            "while (!(v && r)) begin",
            "  @(negedge vif.clk);",
            f"  v = vif.{b.port('valid')};",
            f"  r = vif.{b.port('ready')};",
            "end",
            f"t.data = vif.{b.port('data')};",
        ]
        if b.has("last"):
            lines.append(f"t.last = vif.{b.port('last')};")
        return lines

    def rules(self, b: Binding) -> List[Rule]:
        payload = "data !== p_data" + (" || last !== p_last" if b.has("last") else "")
        return [
            Rule(
                "VR1",
                "valid stays high until the handshake",
                ("if (p_valid && !p_ready && !valid)", '  report_violation("VR1", "valid dropped before ready");'),
            ),
            Rule(
                "VR2",
                "payload is stable while valid waits for ready",
                (
                    f"if (p_valid && !p_ready && valid && ({payload}))",
                    '  report_violation("VR2", "payload changed while valid waited for ready");',
                ),
            ),
            Rule(
                "VR3",
                "valid and ready are known out of reset",
                ("if ($isunknown(valid) || $isunknown(ready))", '  report_violation("VR3", "valid or ready is X/Z");'),
                four_state_only=True,
            ),
        ]

    def background(self, b: Binding) -> bool:
        return b.role == "source"
