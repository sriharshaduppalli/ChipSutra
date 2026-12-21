"""Protocol benches built only from interface-library agents and checkers.

These benches have no functional oracle. A PASS means every agent moved
traffic, no driver timed out and no protocol rule was broken; it says nothing
about whether the design computes the right values.
"""
from __future__ import annotations

from typing import List, Optional

from dv.interfaces.base import Binding, logic_type
from dv.interfaces.registry import InterfaceMap, agent_for, bind_interfaces
from dv.interfaces.render import checker_instance, render_checker, render_sv_classes, render_uvm_agent
from tb_skeleton import classify_ports

METHODOLOGIES = ("sv", "uvm")
_BANNER = (
    "// Protocol bench from the ChipSutra interface library: drivers, monitors and\n"
    "// protocol checkers only. No functional oracle: a PASS means the protocol rules\n"
    "// held and traffic moved, not that the design computes the right values.\n"
)


def prefix_for(module: dict, b: Binding) -> str:
    return f"{module.get('name') or 'dut'}_{b.name}"


def interface_lines(module: dict, clk: str) -> List[str]:
    from core.sv import port_bits

    name = module.get("name") or "dut"
    sigs = [
        f"  {logic_type(port_bits(p))} {p['name']};"
        for p in module.get("ports") or []
        if p.get("name") and p["name"] != clk
    ]
    return [f"interface {name}_if(input logic clk);", *sigs, "endinterface", ""]


def dut_lines(module: dict, clk: str) -> List[str]:
    """DUT instance. Outputs reach the interface through a copy 4 ns after each
    rising edge, ahead of the falling-edge sample. Verilator 5.032 re-runs
    every reader of an interface on any write to it, so a combinational path
    from an interface input to an interface output never converges."""
    from core.sv import port_bits

    conns, nets, copies = [], [], []
    for p in module.get("ports") or []:
        n = p.get("name")
        if not n:
            continue
        if n == clk:
            conns.append(f"    .{n}(clk)")
        elif (p.get("direction") or "").lower() == "output":
            nets.append(f"  {logic_type(port_bits(p))} dut_{n};")
            conns.append(f"    .{n}(dut_{n})")
            copies.append(f"    vif.{n} = dut_{n};")
        else:
            conns.append(f"    .{n}(vif.{n})")
    lines = [*nets, f"  {module.get('name') or 'dut'} dut (", ",\n".join(conns), "  );"]
    if copies:
        lines += ["  always @(posedge clk) begin", "    #4;", *copies, "  end"]
    return lines


def _reset_lines(module: dict, imap: InterfaceMap, vif: str, indent: str) -> tuple:
    """(pre-reset lines, release lines) shared by both methodologies."""
    roles = classify_ports(module.get("ports") or [])
    clk = (roles.get("clk") or {}).get("name") or ""
    rst = (roles.get("rst") or {}).get("name") or ""
    owned_inputs = {s.port for b in imap.bindings for s in b.signals.values() if s.bench_drives}
    pre = [
        f"{indent}{vif}.{p['name']} = '0;"
        for p in roles.get("inputs") or []
        if p["name"] not in owned_inputs and p["name"] != clk
    ]
    release: List[str] = []
    if rst:
        on, off = ("1'b0", "1'b1") if roles.get("active_low_reset", True) else ("1'b1", "1'b0")
        pre.append(f"{indent}{vif}.{rst} = {on};")
        release = [f"{indent}repeat (4) @(posedge {vif}.clk);", f"{indent}{vif}.{rst} = {off};"]
    return pre, release


def _drain(imap: InterfaceMap) -> int:
    return max([agent_for(b.family).drain_cycles(b) for b in imap.bindings] or [8])


def render_protocol_bench(
    module: dict,
    imap: Optional[InterfaceMap] = None,
    *,
    methodology: str = "sv",
    transactions: int = 8,
    seed: int = 1,
) -> str:
    """A protocol-only bench for `module` in Pure SV or UVM."""
    if methodology not in METHODOLOGIES:
        raise ValueError(f"methodology must be one of {METHODOLOGIES}")
    imap = imap or bind_interfaces(module)
    if not imap.bindings:
        raise ValueError("no interface-library binding for this module")
    n = max(1, min(int(transactions), 4096))
    if methodology == "uvm":
        return _render_uvm(module, imap, n)
    return _render_sv(module, imap, n, int(seed))


def _render_sv(module: dict, imap: InterfaceMap, n: int, seed: int) -> str:
    name = module.get("name") or "dut"
    roles = classify_ports(module.get("ports") or [])
    clk = (roles.get("clk") or {}).get("name") or ""
    if_name = f"{name}_if"
    parts = [_BANNER + "`timescale 1ns / 1ps\n", *interface_lines(module, clk)]
    for b in imap.bindings:
        parts.append(render_sv_classes(b, prefix=prefix_for(module, b), if_name=if_name))
    for b in imap.bindings:
        parts.append(render_checker(b, prefix=prefix_for(module, b)))

    decls, build, idle, start, background, primary, report = [], [], [], [], [], [], []
    for b in imap.bindings:
        p, nm = prefix_for(module, b), b.name
        decls += [f"    mailbox #({p}_txn) mb_{nm};", f"    {p}_monitor mon_{nm};"]
        build += [f"    mb_{nm} = new();", f"    mon_{nm} = new(vif, mb_{nm});"]
        start.append(f"      mon_{nm}.run();")
        report += [
            f"    errors += chk_{nm}.violations;",
            f"    if (mon_{nm}.seen == 0) begin",
            f'      $display("FAIL: no {nm} transaction observed");',
            "      errors++;",
            "    end",
        ]
        if not b.active:
            continue
        decls.append(f"    {p}_driver drv_{nm};")
        build.append(f"    drv_{nm} = new(vif);")
        idle.append(f"    drv_{nm}.idle();")
        report.append(f"    errors += drv_{nm}.timeouts;")
        loop = "forever" if agent_for(b.family).background(b) else f"repeat ({n})"
        block = [
            "      begin",
            f"        {p}_txn t;",
            f"        {loop} begin",
            "          t = new();",
            "          if (!t.randomize()) errors++;",
            f"          drv_{nm}.drive(t);",
            "        end",
            "      end",
        ]
        (background if loop == "forever" else primary).extend(block)

    pre, release = _reset_lines(module, imap, "vif", "    ")
    top = [
        f"module {name}_protocol_tb;",
        "  logic clk = 1'b0;",
        f"  {if_name} vif(clk);",
        *dut_lines(module, clk),
        *[checker_instance(b, prefix=prefix_for(module, b)) for b in imap.bindings],
        "  always #5 clk = ~clk;",
        "",
        "  initial begin",
        "    int errors;",
        *decls,
        "    errors = 0;",
        f"    void'($urandom({seed}));",
        *pre,
        *build,
        *idle,
        *release,
        "    @(posedge clk);",
        "    #1;",
        "    fork",
        *start,
        "    join_none",
    ]
    if background:
        top += ["    fork", *background, "    join_none"]
    if primary:
        top += ["    fork", *primary, "    join"]
    top += [
        f"    repeat ({_drain(imap)}) @(posedge clk);",
        *report,
        "    if (errors == 0)",
        f'      $display("PASS: {name}_protocol_tb protocol rules held on {len(imap.bindings)} interface(s); no functional oracle");',
        "    else",
        f'      $display("FAIL: {name}_protocol_tb - %0d error(s)", errors);',
        "    $finish;",
        "  end",
        "endmodule",
        "",
    ]
    return "\n".join(parts + top)


def _render_uvm(module: dict, imap: InterfaceMap, n: int) -> str:
    name = module.get("name") or "dut"
    roles = classify_ports(module.get("ports") or [])
    clk = (roles.get("clk") or {}).get("name") or ""
    if_name = f"{name}_if"
    env, test = f"{name}_protocol_env", f"{name}_protocol_test"
    parts = [
        _BANNER + "`timescale 1ns / 1ps\nimport uvm_pkg::*;\n`include \"uvm_macros.svh\"\n",
        *interface_lines(module, clk),
    ]
    for b in imap.bindings:
        p = prefix_for(module, b)
        parts.append(render_uvm_agent(b, prefix=p, if_name=if_name))
        if b.active:
            parts.append(
                "\n".join(
                    [
                        f"class {p}_seq extends uvm_sequence #({p}_item);",
                        f"  `uvm_object_utils({p}_seq)",
                        f"  int unsigned count = {n};",
                        f'  function new(string name = "{p}_seq");',
                        "    super.new(name);",
                        "  endfunction",
                        "  task body();",
                        "    repeat (count) begin",
                        f"      {p}_item tr;",
                        f'      tr = {p}_item::type_id::create("tr");',
                        "      start_item(tr);",
                        '      if (!tr.randomize()) `uvm_error("RAND", "randomize failed")',
                        "      finish_item(tr);",
                        "    end",
                        "  endtask",
                        "endclass",
                        "",
                    ]
                )
            )
    for b in imap.bindings:
        parts.append(render_checker(b, prefix=prefix_for(module, b)))

    agents = [(b, prefix_for(module, b)) for b in imap.bindings]
    parts.append(
        "\n".join(
            [
                f"class {env} extends uvm_env;",
                f"  `uvm_component_utils({env})",
                *[f"  {p}_agent ag_{b.name};" for b, p in agents],
                "  function new(string name, uvm_component parent);",
                "    super.new(name, parent);",
                "  endfunction",
                "  function void build_phase(uvm_phase phase);",
                "    super.build_phase(phase);",
                *[f'    ag_{b.name} = {p}_agent::type_id::create("ag_{b.name}", this);' for b, p in agents],
                "  endfunction",
                "endclass",
                "",
            ]
        )
    )

    seq_decls, background, primary, report = [], [], [], []
    for b, p in agents:
        report += [
            f"    if (env.ag_{b.name}.mon.seen == 0)",
            f'      `uvm_error("PROTOCOL", "no {b.name} transaction observed")',
        ]
        if not b.active:
            continue
        seq_decls.append(f"    {p}_seq s_{b.name};")
        create = [
            f'        s_{b.name} = {p}_seq::type_id::create("s_{b.name}");',
        ]
        if agent_for(b.family).background(b):
            background += [
                "      begin",
                *create,
                f"        s_{b.name}.count = 32'hFFFF_FFFF;",
                f"        s_{b.name}.start(env.ag_{b.name}.sqr);",
                "      end",
            ]
        else:
            primary += ["      begin", *create, f"        s_{b.name}.start(env.ag_{b.name}.sqr);", "      end"]

    pre, release = _reset_lines(module, imap, "vif", "    ")
    run = [
        "  task run_phase(uvm_phase phase);",
        *seq_decls,
        "    phase.raise_objection(this);",
        *pre,
        *release,
        "    @(posedge vif.clk);",
        "    #1;",
    ]
    if background:
        run += ["    fork", *background, "    join_none"]
    if primary:
        run += ["    fork", *primary, "    join"]
    run += [f"    repeat ({_drain(imap)}) @(posedge vif.clk);", "    phase.drop_objection(this);", "  endtask"]
    parts.append(
        "\n".join(
            [
                f"class {test} extends uvm_test;",
                f"  `uvm_component_utils({test})",
                f"  {env} env;",
                f"  virtual {if_name} vif;",
                "  function new(string name, uvm_component parent);",
                "    super.new(name, parent);",
                "  endfunction",
                "  function void build_phase(uvm_phase phase);",
                "    super.build_phase(phase);",
                f'    env = {env}::type_id::create("env", this);',
                f"    if (!uvm_config_db#(virtual {if_name})::get(this, \"\", \"vif\", vif))",
                f'      `uvm_fatal("NOVIF", "{test}: no virtual interface in uvm_config_db")',
                "  endfunction",
                *run,
                "  function void report_phase(uvm_phase phase);",
                *report,
                "  endfunction",
                "endclass",
                "",
            ]
        )
    )
    parts.append(
        "\n".join(
            [
                f"module {name}_protocol_tb;",
                "  logic clk = 1'b0;",
                f"  {if_name} vif(clk);",
                *dut_lines(module, clk),
                *[checker_instance(b, prefix=p) for b, p in agents],
                "  always #5 clk = ~clk;",
                "  initial begin",
                f'    uvm_config_db#(virtual {if_name})::set(null, "*", "vif", vif);',
                f'    run_test("{test}");',
                "  end",
                "endmodule",
                "",
            ]
        )
    )
    return "\n".join(parts)


def attach_protocol_checkers(
    tb_sv: str, module: dict, bindings: List[Binding], *, vif: str = "vif"
) -> str:
    """Add protocol checkers to an existing bench whose last module is the top.

    The bench must have a virtual-interface instance `vif` with a `clk` port
    and every bound DUT pin as a member, as the class benches do.
    """
    if not bindings:
        return tb_sv
    end = tb_sv.rfind("endmodule")
    if end < 0:
        raise ValueError("bench has no module to attach checkers to")
    insts = "\n".join(checker_instance(b, prefix=prefix_for(module, b), vif=vif) for b in bindings)
    mods = "\n".join(render_checker(b, prefix=prefix_for(module, b)) for b in bindings)
    return tb_sv[:end] + insts + "\n" + tb_sv[end:].rstrip("\n") + "\n\n" + mods
