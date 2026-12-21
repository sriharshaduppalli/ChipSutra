"""Bench assembler: contract, interface agents, oracle and named tests in, a
bench plan out. `render_sv` and `render_uvm` turn the plan into a Pure SV
layered bench or a UVM bench from the same model, scoreboard and test text.

Each test prints `TEST <name> PASS|FAIL`, and each test's tags are the spec
vocabulary it exercises, so the spec trace maps verification items to tests
for every family with a model, not only UART.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from dv.interfaces.base import Binding, indent
from dv.interfaces.bench import prefix_for
from dv.interfaces.registry import InterfaceMap, bind_interfaces
from dv.oracle.base import Model, NamedTest
from dv.oracle.select import select_oracle

METHODOLOGIES = ("sv", "uvm")
RESET_CYCLES = 4


@dataclass(frozen=True)
class BenchPlan:
    module: dict
    imap: InterfaceMap
    model: Model
    tests: Tuple[NamedTest, ...]
    clock: str
    reset: str
    reset_active_low: bool
    seed: int = 1

    @property
    def dut(self) -> str:
        return self.module.get("name") or "dut"

    @property
    def if_name(self) -> str:
        return f"{self.dut}_if"

    def binding(self, name: str) -> Binding:
        return next(b for b in self.imap.bindings if b.name == name)

    def prefix(self, b: Binding) -> str:
        return prefix_for(self.module, b)

    @property
    def model_bindings(self) -> List[Binding]:
        names = [self.model.in_binding] + ([] if self.model.lockstep else [self.model.out_binding])
        return [self.binding(n) for n in names]

    def trace_tags(self) -> Dict[str, Tuple[str, ...]]:
        """Spec vocabulary per test, for `spec_trace.bench_tests`."""
        return {t.name: t.tags for t in self.tests}

    def reset_levels(self) -> Tuple[str, str]:
        return ("1'b0", "1'b1") if self.reset_active_low else ("1'b1", "1'b0")


def assemble(
    module: dict,
    *,
    imap: Optional[InterfaceMap] = None,
    model: Optional[Model] = None,
    seed: int = 1,
) -> Optional[BenchPlan]:
    """A bench plan, or None when no oracle applies to this design."""
    from tb_skeleton import classify_ports

    imap = imap or bind_interfaces(module)
    model = model or select_oracle(module, imap)
    if model is None:
        return None
    names = {b.name for b in imap.bindings}
    if model.in_binding not in names or model.out_binding not in names:
        raise ValueError(f"model {model.family} needs bindings {model.in_binding} and {model.out_binding}")
    roles = classify_ports(module.get("ports") or [])
    clk = (roles.get("clk") or {}).get("name") or ""
    if not clk:
        raise ValueError("assembled benches need a clock")
    rst = (roles.get("rst") or {}).get("name") or ""
    tests = tuple(t for t in model.tests if rst or not t.needs_reset)
    return BenchPlan(
        module=module,
        imap=imap,
        model=model,
        tests=tests,
        clock=clk,
        reset=rst,
        reset_active_low=bool(roles.get("active_low_reset", True)),
        seed=int(seed),
    )


def banner(plan: BenchPlan, methodology: str) -> str:
    m = plan.model
    kind = "Pure SV layered" if methodology == "sv" else "UVM"
    indep = "independent" if m.independent else "not independent"
    lines = [
        f"// ChipSutra assembled {kind} bench for {plan.dut}: interface-library agents, protocol",
        f"// checkers, the {m.family} model ({m.checker_source}, {indep}) and named tests.",
        f"// Model: {m.summary}",
        "// Simulation evidence, not a proof.",
    ]
    for note in list(m.notes) + [n for b in plan.imap.bindings for n in b.notes]:
        lines.append(f"// Note: {note}")
    return "\n".join(lines) + "\n"


def typedefs(plan: BenchPlan, txn_suffix: str) -> List[str]:
    from dv.oracle.base import model_type_names

    in_t, out_t, _, _ = model_type_names(plan.dut)
    pin = plan.prefix(plan.binding(plan.model.in_binding))
    pout = plan.prefix(plan.binding(plan.model.out_binding))
    return [f"typedef {pin}_{txn_suffix} {in_t};", f"typedef {pout}_{txn_suffix} {out_t};", ""]


def test_class_body(
    plan: BenchPlan,
    *,
    txn_suffix: str,
    send: Dict[str, List[str]],
    drv: Dict[str, str],
    mon: Dict[str, str],
    randomize: Optional[Dict[str, str]] = None,
) -> List[str]:
    """Members and tasks shared by the Pure SV and UVM test classes.

    `send[name]` is the body of `send_<name>(t)`, `drv[name]` the driver handle,
    `mon[name]` the monitor handle and `randomize[name]` the expression that
    randomizes `t` (default `t.randomize()`) for each binding, in the
    methodology's own terms. Everything else is identical text.
    """
    randomize = randomize or {}
    m = plan.model
    out: List[str] = []
    for b in plan.imap.bindings:
        out.append(f"  typedef {plan.prefix(b)}_{txn_suffix} {b.name}_t;")
    out += [
        "  int unsigned base_errors, tests_run, tests_failed;",
        "  function void fail(string what);",
        "    sb.fail(what);",
        "  endfunction",
        "  function int unsigned errors();",
        "    return sb.errors" + "".join(f" + {h}.timeouts" for h in drv.values()) + ";",
        "  endfunction",
        "  task cycles(int unsigned n);",
        "    repeat (n) @(posedge vif.clk);",
        "    #1;",
        "  endtask",
    ]
    for b in plan.imap.bindings:
        out += [
            f"  function {plan.prefix(b)}_monitor {b.name}_mon();",
            f"    return {mon[b.name]};",
            "  endfunction",
        ]
        if b.name in drv:
            out += [
                f"  function void rand_{b.name}({b.name}_t t);",
                f'    if (!{randomize.get(b.name, "t.randomize()")}) fail("randomize failed for {b.name}");',
                "  endfunction",
                f"  task send_{b.name}({b.name}_t t);",
                *indent(send[b.name], 4),
                "  endtask",
            ]
    idle = [f"{h}.idle();" for h in drv.values()]
    if plan.reset:
        on, off = plan.reset_levels()
        out += [
            "  task reset_dut(int unsigned n);",
            "    @(posedge vif.clk);",
            "    #1;",
            "    sb.in_reset = 1'b1;",
            "    sb.model.reset();",
            f"    vif.{plan.reset} = {on};",
            *indent(idle, 4),
            "    repeat (n) @(posedge vif.clk);",
            "    #1;",
            f"    vif.{plan.reset} = {off};",
            "    sb.in_reset = 1'b0;",
            "  endtask",
        ]
    if m.lockstep:
        settle = ["cycles(2);"]
    else:
        settle = [
            "int unsigned limit, waited;",
            f"limit = {m.settle_limit};",
            "waited = 0;",
            "while (sb.pending() != 0 && waited < limit) begin",
            "  cycles(1);",
            "  waited++;",
            "end",
            "if (sb.pending() != 0) begin",
            '  fail($sformatf("timeout: %0d expected output transaction(s) not observed", sb.pending()));',
            "  sb.model.exp_q.delete();",
            "end",
        ]
    out += ["  task settle();", *indent(settle, 4), "  endtask"]
    out += [
        "  function void begin_test(string name);",
        "    sb.test = name;",
        "    base_errors = errors();",
        "  endfunction",
        "  function void end_test();",
        "    tests_run++;",
        "    if (errors() == base_errors)",
        '      $display("TEST %s PASS", sb.test);',
        "    else begin",
        "      tests_failed++;",
        '      $display("TEST %s FAIL (%0d error(s))", sb.test, errors() - base_errors);',
        "    end",
        "  endfunction",
    ]
    for t in plan.tests:
        out += [f"  // {t.name}: {t.text}", f"  task test_{t.name}();", *indent(t.body, 4), "  endtask"]
    out += ["  task run_tests();"]
    for t in plan.tests:
        out += [f'    begin_test("{t.name}");', f"    test_{t.name}();", "    end_test();"]
    out += ["  endtask"]
    cov = []
    for c in m.covers:
        v = f"sb.model.cov_{c.name}"
        cov += [
            f"if ({v} != 0) begin",
            f'  $display("COVER {c.name} %0d ({c.text})", {v});',
            "  hit++;",
            "end else",
            f'  $display("COVER {c.name} 0 not hit ({c.text})");',
        ]
    out += [
        "  function void report_coverage();",
        "    int unsigned hit;",
        "    hit = 0;",
        *indent(cov, 4),
        f'    $display("COVERAGE %0d/{len(m.covers)} model coverage points hit", hit);',
        "  endfunction",
    ]
    return out


def verdict_lines(plan: BenchPlan, errors: str, tests: str, indent_by: int) -> List[str]:
    m = plan.model
    pad = " " * indent_by
    return [
        f"{pad}if ({errors} == 0)",
        f'{pad}  $display("PASS: {plan.dut}_tb %0d tests, %0d transactions checked against the {m.family} '
        f'model ({m.checker_source}); simulation, not a proof", {tests}.tests_run, {tests}.sb.compared);',
        f"{pad}else",
        f'{pad}  $display("FAIL: {plan.dut}_tb %0d error(s), %0d of %0d tests failed", {errors}, '
        f"{tests}.tests_failed, {tests}.tests_run);",
    ]


def unowned_inputs(plan: BenchPlan) -> List[str]:
    from tb_skeleton import classify_ports

    roles = classify_ports(plan.module.get("ports") or [])
    owned = {s.port for b in plan.imap.bindings for s in b.signals.values() if s.bench_drives}
    return [p["name"] for p in roles.get("inputs") or [] if p["name"] not in owned]
