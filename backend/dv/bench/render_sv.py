"""Pure SV layered bench from a bench plan (runs on Verilator).

The top module comes first among the modules: the verify path takes the
first module in a bench as its top, so checker modules follow it.
"""
from __future__ import annotations

from typing import List

from dv.bench.assemble import BenchPlan, RESET_CYCLES, banner, test_class_body, typedefs, unowned_inputs, verdict_lines
from dv.interfaces.bench import dut_lines, interface_lines
from dv.interfaces.render import checker_instance, render_checker, render_sv_classes
from dv.oracle.base import model_type_names, render_model, render_scoreboard


def _generator(plan: BenchPlan) -> List[str]:
    out = [
        "// Generator: randomizes each stimulus transaction the tests send. Constraints",
        "// belong in the transaction classes, so every test sees them.",
        f"class {plan.dut}_generator;",
        "  int unsigned generated;",
        "  function new();",
        "    generated = 0;",
        "  endfunction",
    ]
    for b in plan.imap.bindings:
        if b.active:
            out += [
                f"  function bit next_{b.name}({plan.prefix(b)}_txn t);",
                "    generated++;",
                "    return t.randomize();",
                "  endfunction",
            ]
    return out + ["endclass", ""]


def _env(plan: BenchPlan) -> List[str]:
    in_t, out_t, _, sb_cls = model_type_names(plan.dut)
    m = plan.model
    decls, build, start, idle = [f"  {plan.dut}_generator gen;"], ["    gen = new();"], [], []
    for b in plan.imap.bindings:
        p, nm = plan.prefix(b), b.name
        decls += [f"  mailbox #({p}_txn) mb_{nm};", f"  {p}_monitor mon_{nm};"]
        build += [f"    mb_{nm} = new();", f"    mon_{nm} = new(vif, mb_{nm});"]
        start.append(f"      mon_{nm}.run();")
        if b.active:
            decls.append(f"  {p}_driver drv_{nm};")
            build.append(f"    drv_{nm} = new(vif);")
            idle.append(f"    drv_{nm}.idle();")
        if m.lockstep and nm == m.in_binding:
            sink = [f"{in_t} x;", f"mb_{nm}.get(x);", "sb.on_cycle(x);"]
        elif nm == m.in_binding:
            sink = [f"{in_t} x;", f"mb_{nm}.get(x);", "sb.on_in(x);"]
        elif nm == m.out_binding:
            sink = [f"{out_t} x;", f"mb_{nm}.get(x);", "sb.on_out(x);"]
        else:
            sink = [f"{p}_txn x;", f"mb_{nm}.get(x);"]
        start += ["      forever begin", *[f"        {s}" for s in sink], "      end"]
    return [
        f"class {plan.dut}_env;",
        f"  virtual {plan.if_name} vif;",
        f"  {sb_cls} sb;",
        *decls,
        f"  function new(virtual {plan.if_name} vif);",
        "    this.vif = vif;",
        "    sb = new();",
        *build,
        "  endfunction",
        "  task idle();",
        *(idle or ["    ;"]),
        "  endtask",
        "  task start();",
        "    fork",
        *start,
        "    join_none",
        "  endtask",
        "endclass",
        "",
    ]


def _test(plan: BenchPlan) -> List[str]:
    _, _, _, sb_cls = model_type_names(plan.dut)
    active = [b for b in plan.imap.bindings if b.active]
    body = test_class_body(
        plan,
        txn_suffix="txn",
        send={b.name: [f"env.drv_{b.name}.drive(t);"] for b in active},
        drv={b.name: f"env.drv_{b.name}" for b in active},
        mon={b.name: f"env.mon_{b.name}" for b in plan.imap.bindings},
        randomize={b.name: f"env.gen.next_{b.name}(t)" for b in active},
    )
    return [
        f"class {plan.dut}_test;",
        f"  virtual {plan.if_name} vif;",
        f"  {plan.dut}_env env;",
        f"  {sb_cls} sb;",
        *body,
        f"  function new(virtual {plan.if_name} vif);",
        "    this.vif = vif;",
        "    env = new(vif);",
        "    sb = env.sb;",
        "    base_errors = 0;",
        "    tests_run = 0;",
        "    tests_failed = 0;",
        "  endfunction",
        "endclass",
        "",
    ]


def render_sv(plan: BenchPlan) -> str:
    dut = plan.dut
    parts = [banner(plan, "sv") + "`timescale 1ns / 1ps\n", *interface_lines(plan.module, plan.clock)]
    for b in plan.imap.bindings:
        parts.append(render_sv_classes(b, prefix=plan.prefix(b), if_name=plan.if_name))
    parts.append("\n".join(typedefs(plan, "txn")))
    parts.append(render_model(plan.model, dut))
    parts.append(render_scoreboard(plan.model, dut))
    parts.append("\n".join(_generator(plan)))
    parts.append("\n".join(_env(plan)))
    parts.append("\n".join(_test(plan)))

    pre = [f"    vif.{n} = '0;" for n in unowned_inputs(plan)]
    release = [f"    repeat ({RESET_CYCLES}) @(posedge clk);", "    #1;"]
    if plan.reset:
        on, off = plan.reset_levels()
        pre.append(f"    vif.{plan.reset} = {on};")
        release.append(f"    vif.{plan.reset} = {off};")
    errors = ["    errors = test.errors();"]
    errors += [f"    errors += chk_{b.name}.violations;" for b in plan.imap.bindings]
    errors += [
        "    if (test.sb.compared == 0) begin",
        '      $display("FAIL: no transaction was checked against the model");',
        "      errors++;",
        "    end",
    ]
    for b in plan.model_bindings:
        errors += [
            f"    if (test.env.mon_{b.name}.seen == 0) begin",
            f'      $display("FAIL: no {b.name} transaction observed");',
            "      errors++;",
            "    end",
        ]
    top = [
        f"module {dut}_tb;",
        "  logic clk = 1'b0;",
        f"  {plan.if_name} vif(clk);",
        *dut_lines(plan.module, plan.clock),
        *[checker_instance(b, prefix=plan.prefix(b)) for b in plan.imap.bindings],
        "  always #5 clk = ~clk;",
        "",
        "  initial begin",
        f"    {dut}_test test;",
        "    int unsigned errors;",
        f'    $dumpfile("{dut}_tb.vcd");',
        f"    $dumpvars(0, {dut}_tb);",
        f"    void'($urandom({plan.seed}));",
        *pre,
        "    test = new(vif);",
        "    test.env.idle();",
        "    test.env.start();",
        *release,
        "    test.sb.in_reset = 1'b0;",
        "    test.run_tests();",
        "    test.settle();",
        "    test.sb.final_check();",
        "    test.report_coverage();",
        *errors,
        *verdict_lines(plan, "errors", "test", 4),
        "    $finish;",
        "  end",
        "endmodule",
        "",
    ]
    checkers = [render_checker(b, prefix=plan.prefix(b)) for b in plan.imap.bindings]
    return "\n".join(parts + top + checkers)
