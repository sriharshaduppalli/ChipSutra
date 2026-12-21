"""Interface library (wave v1): protocol agents bound to DUT ports.

Families: plain wires, valid/ready stream, strobe with busy, APB, AXI4-Lite and
the UART 8N1 line. Each binding renders as Pure SV classes, as a UVM agent and
as a protocol checker module shared by both. See
docs/SPEC2TB_RTL2TB_ARCHITECTURE.md section 2.2.
"""
from dv.interfaces.base import HANDSHAKE_LIMIT, Agent, Binding, Field, Rule, Signal
from dv.interfaces.bench import METHODOLOGIES, attach_protocol_checkers, prefix_for, render_protocol_bench
from dv.interfaces.registry import AGENTS, V1_FAMILIES, InterfaceMap, agent_for, bind_interfaces, uncovered_protocol
from dv.interfaces.render import checker_instance, checker_name, render_checker, render_sv_classes, render_uvm_agent

__all__ = [
    "AGENTS",
    "HANDSHAKE_LIMIT",
    "METHODOLOGIES",
    "V1_FAMILIES",
    "Agent",
    "Binding",
    "Field",
    "InterfaceMap",
    "Rule",
    "Signal",
    "agent_for",
    "attach_protocol_checkers",
    "bind_interfaces",
    "checker_instance",
    "checker_name",
    "prefix_for",
    "render_checker",
    "render_protocol_bench",
    "render_sv_classes",
    "render_uvm_agent",
    "uncovered_protocol",
]
