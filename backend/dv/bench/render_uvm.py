"""UVM bench from a bench plan, for a commercial simulator.

Verilator does not run UVM here, so this bench is never reported as a local
pass; the Pure SV bench rendered from the same plan carries the evidence. The
model class, the shared scoreboard class and every test body are the same
text in both outputs; only agents, sequences and the env differ.
"""
from __future__ import annotations

from typing import List

from dv.bench.assemble import BenchPlan, RESET_CYCLES, banner, test_class_body, typedefs, unowned_inputs
from dv.interfaces.bench import dut_lines, interface_lines
from dv.interfaces.render import checker_instance, render_checker, render_uvm_agent
from dv.oracle.base import model_type_names, render_model, render_scoreboard

_PREAMBLE = "`timescale 1ns / 1ps\nimport uvm_pkg::*;\n`include \"uvm_macros.svh\"\n"


def _one_seq(p: str) -> str:
    return "\n".join(
        [
            f"class {p}_one_seq extends uvm_sequence #({p}_item);",
            f"  `uvm_object_utils({p}_one_seq)",
            f"  {p}_item item;",
            f'  function new(string name = "{p}_one_seq");',
            "    super.new(name);",
            "  endfunction",
            "  task body();",
            "    start_item(item);",
            "    finish_item(item);",
            "  endtask",
            "endclass",
            "",
        ]
    )


def _uvm_scoreboard(plan: BenchPlan) -> List[str]:
    in_t, out_t, _, sb_cls = model_type_names(plan.dut)
    cls = f"{plan.dut}_uvm_scoreboard"
    m = plan.model
    head: List[str] = []
    if m.lockstep:
        imps = [f"  uvm_analysis_imp #({in_t}, {cls}) cycle_imp;"]
        news = ['    cycle_imp = new("cycle_imp", this);']
        writes = [f"  function void write({in_t} t);", "    sb.on_cycle(t);", "  endfunction"]
    else:
        head = ["`uvm_analysis_imp_decl(_in)", "`uvm_analysis_imp_decl(_out)", ""]
        imps = [
            f"  uvm_analysis_imp_in #({in_t}, {cls}) in_imp;",
            f"  uvm_analysis_imp_out #({out_t}, {cls}) out_imp;",
        ]
        news = ['    in_imp = new("in_imp", this);', '    out_imp = new("out_imp", this);']
        writes = [
            f"  function void write_in({in_t} t);",
            "    sb.on_in(t);",
            "  endfunction",
            f"  function void write_out({out_t} t);",
            "    sb.on_out(t);",
            "  endfunction",
        ]
    return head + [
        f"class {cls} extends uvm_scoreboard;",
        f"  `uvm_component_utils({cls})",
        *imps,
        f"  {sb_cls} sb;",
        "  function new(string name, uvm_component parent);",
        "    super.new(name, parent);",
        *news,
        "    sb = new();",
        "  endfunction",
        *writes,
        "  function void check_phase(uvm_phase phase);",
        "    sb.final_check();",
        "  endfunction",
        "  function void report_phase(uvm_phase phase);",
        "    if (sb.errors != 0)",
        '      `uvm_error("SCOREBOARD", $sformatf("%0d error(s); %0d transaction(s) checked", sb.errors, sb.compared))',
        "  endfunction",
        "endclass",
        "",
    ]


def _env(plan: BenchPlan) -> List[str]:
    m = plan.model
    env = f"{plan.dut}_env"
    agents = [(b, plan.prefix(b)) for b in plan.imap.bindings]
    if m.lockstep:
        conns = [f"    ag_{m.in_binding}.mon.ap.connect(scb.cycle_imp);"]
    else:
        conns = [f"    ag_{m.in_binding}.mon.ap.connect(scb.in_imp);", f"    ag_{m.out_binding}.mon.ap.connect(scb.out_imp);"]
    return [
        f"class {env} extends uvm_env;",
        f"  `uvm_component_utils({env})",
        *[f"  {p}_agent ag_{b.name};" for b, p in agents],
        f"  {plan.dut}_uvm_scoreboard scb;",
        "  function new(string name, uvm_component parent);",
        "    super.new(name, parent);",
        "  endfunction",
        "  function void build_phase(uvm_phase phase);",
        "    super.build_phase(phase);",
        *[f'    ag_{b.name} = {p}_agent::type_id::create("ag_{b.name}", this);' for b, p in agents],
        f'    scb = {plan.dut}_uvm_scoreboard::type_id::create("scb", this);',
        "  endfunction",
        "  function void connect_phase(uvm_phase phase);",
        "    super.connect_phase(phase);",
        *conns,
        "  endfunction",
        "endclass",
        "",
    ]


def _test(plan: BenchPlan) -> List[str]:
    _, _, _, sb_cls = model_type_names(plan.dut)
    test, env = f"{plan.dut}_test", f"{plan.dut}_env"
    active = [b for b in plan.imap.bindings if b.active]
    send = {
        b.name: [
            f"{plan.prefix(b)}_one_seq s;",
            f's = {plan.prefix(b)}_one_seq::type_id::create("s");',
            "s.item = t;",
            f"s.start(env.ag_{b.name}.sqr);",
        ]
        for b in active
    }
    body = test_class_body(
        plan,
        txn_suffix="item",
        send=send,
        drv={b.name: f"env.ag_{b.name}.drv" for b in active},
        mon={b.name: f"env.ag_{b.name}.mon" for b in plan.imap.bindings},
    )
    pre = [f"    vif.{n} = '0;" for n in unowned_inputs(plan)]
    pre += [f"    env.ag_{b.name}.drv.idle();" for b in active]
    release = [f"    repeat ({RESET_CYCLES}) @(posedge vif.clk);", "    #1;"]
    if plan.reset:
        on, off = plan.reset_levels()
        pre.insert(0, f"    vif.{plan.reset} = {on};")
        release.append(f"    vif.{plan.reset} = {off};")
    seen = ["    if (sb.compared == 0)", '      `uvm_error("SCOREBOARD", "no transaction was checked against the model")']
    for b in plan.model_bindings:
        seen += [
            f"    if (env.ag_{b.name}.mon.seen == 0)",
            f'      `uvm_error("TRAFFIC", "no {b.name} transaction observed")',
        ]
    return [
        f"class {test} extends uvm_test;",
        f"  `uvm_component_utils({test})",
        f"  {env} env;",
        f"  virtual {plan.if_name} vif;",
        f"  {sb_cls} sb;",
        *body,
        "  function new(string name, uvm_component parent);",
        "    super.new(name, parent);",
        "    base_errors = 0;",
        "    tests_run = 0;",
        "    tests_failed = 0;",
        "  endfunction",
        "  function void build_phase(uvm_phase phase);",
        "    super.build_phase(phase);",
        f'    env = {env}::type_id::create("env", this);',
        f"    if (!uvm_config_db#(virtual {plan.if_name})::get(this, \"\", \"vif\", vif))",
        f'      `uvm_fatal("NOVIF", "{test}: no virtual interface in uvm_config_db")',
        "  endfunction",
        "  function void connect_phase(uvm_phase phase);",
        "    super.connect_phase(phase);",
        "    sb = env.scb.sb;",
        "  endfunction",
        "  task run_phase(uvm_phase phase);",
        "    phase.raise_objection(this);",
        *pre,
        *release,
        "    sb.in_reset = 1'b0;",
        "    run_tests();",
        "    settle();",
        "    phase.drop_objection(this);",
        "  endtask",
        "  function void report_phase(uvm_phase phase);",
        "    report_coverage();",
        *seen,
        "    if (tests_failed != 0)",
        '      `uvm_error("TESTS", $sformatf("%0d of %0d tests failed", tests_failed, tests_run))',
        "  endfunction",
        "endclass",
        "",
    ]


def render_uvm(plan: BenchPlan) -> str:
    dut = plan.dut
    parts = [banner(plan, "uvm") + _PREAMBLE, *interface_lines(plan.module, plan.clock)]
    for b in plan.imap.bindings:
        parts.append(render_uvm_agent(b, prefix=plan.prefix(b), if_name=plan.if_name))
        if b.active:
            parts.append(_one_seq(plan.prefix(b)))
    parts.append("\n".join(typedefs(plan, "item")))
    parts.append(render_model(plan.model, dut))
    parts.append(render_scoreboard(plan.model, dut))
    parts.append("\n".join(_uvm_scoreboard(plan)))
    parts.append("\n".join(_env(plan)))
    parts.append("\n".join(_test(plan)))
    top = [
        f"module {dut}_tb;",
        "  logic clk = 1'b0;",
        f"  {plan.if_name} vif(clk);",
        *dut_lines(plan.module, plan.clock),
        *[checker_instance(b, prefix=plan.prefix(b)) for b in plan.imap.bindings],
        "  always #5 clk = ~clk;",
        "  initial begin",
        f'    uvm_config_db#(virtual {plan.if_name})::set(null, "*", "vif", vif);',
        f'    run_test("{dut}_test");',
        "  end",
        "endmodule",
        "",
    ]
    checkers = [render_checker(b, prefix=plan.prefix(b)) for b in plan.imap.bindings]
    return "\n".join(parts + top + checkers)
