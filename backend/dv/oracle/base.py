"""Oracle layer: the model that says what a design should do.

A model is one SystemVerilog class with the same interface in both output
methodologies:

    class <dut>_model;
      function void reset();
      function void on_input(<dut>_in_t t);
      function bit  has_expect();
      function <dut>_out_t pop_expect();
    endclass

`<dut>_in_t` and `<dut>_out_t` are typedefs of interface-library transaction
types, so the model text is identical under the Pure SV classes and inside the
UVM scoreboard. The scoreboard class that compares observed transactions with
the model's expectations is shared the same way.

Two shapes of model exist:

- lockstep: input and output come from one cycle-level binding (plain
  wires). Every sample is first compared with the expectation for this cycle,
  then fed to the model, which pushes the expectation for the next cycle;
- transactional: inputs and outputs come from different bindings (for example
  a command interface and a serial line). Every input may push expected output
  transactions, and every observed output must match the oldest one.

Model bodies use `t` for the input transaction, `e` for an expectation they
build, `exp_q.push_back(e)` to expect it, and `cov_<name>++` for coverage.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Tuple

from dv.interfaces.base import indent

CHECKER_SOURCES = (
    "golden_class",
    "reference_rtl",
    "spec_model_validated",
    "confirmed_intent",
    "spec_model_unvalidated",
    "model_from_rtl",
    "x_check_only",
)
INDEPENDENT_SOURCES = frozenset({"golden_class", "reference_rtl", "spec_model_validated", "confirmed_intent"})
MAX_REPORTED_ERRORS = 16


@dataclass(frozen=True)
class Compare:
    """One output field the scoreboard checks; `when` is an SV condition over
    the expectation `e` (empty means always)."""

    field: str
    when: str = ""


@dataclass(frozen=True)
class Cover:
    name: str
    text: str


@dataclass(frozen=True)
class NamedTest:
    """A named test. `tags` is the spec vocabulary it exercises (spec trace).

    The body is SV that runs inside the test class of either methodology. It
    may use `<binding>_t` transaction types, `send_<binding>(t)`,
    `rand_<binding>(t)`, `<binding>_mon()`, `cycles(n)`, `reset_dut(n)`,
    `settle()`, `fail(msg)` and `vif.<port>`. Declarations come first.
    """

    name: str
    text: str
    tags: Tuple[str, ...]
    body: Tuple[str, ...]
    needs_reset: bool = False


@dataclass(frozen=True)
class Model:
    family: str
    summary: str
    checker_source: str
    in_binding: str
    out_binding: str
    compare: Tuple[Compare, ...]
    members: Tuple[str, ...]
    reset_body: Tuple[str, ...]
    on_input_body: Tuple[str, ...]
    covers: Tuple[Cover, ...] = ()
    tests: Tuple[NamedTest, ...] = ()
    notes: Tuple[str, ...] = ()
    settle_limit: str = "1024"
    """SV expression: cycles `settle()` waits for outstanding expectations."""

    def __post_init__(self) -> None:
        if self.checker_source not in CHECKER_SOURCES:
            raise ValueError(f"unknown checker_source {self.checker_source!r}")
        names = [t.name for t in self.tests]
        if len(names) != len(set(names)):
            raise ValueError("test names must be unique")

    @property
    def lockstep(self) -> bool:
        return self.in_binding == self.out_binding

    @property
    def independent(self) -> bool:
        return self.checker_source in INDEPENDENT_SOURCES

    def test_tags(self) -> dict:
        return {t.name: t.tags for t in self.tests}


def model_type_names(dut: str) -> Tuple[str, str, str, str]:
    """(input typedef, output typedef, model class, scoreboard class)."""
    return f"{dut}_in_t", f"{dut}_out_t", f"{dut}_model", f"{dut}_scoreboard"


def render_model(m: Model, dut: str) -> str:
    in_t, out_t, cls, _ = model_type_names(dut)
    cov = [f"  int unsigned cov_{c.name};" for c in m.covers]
    cov_init = [f"    cov_{c.name} = 0;" for c in m.covers]
    lines = [
        f"// Model: {m.family} ({m.checker_source}). {m.summary}",
        f"class {cls};",
        f"  {out_t} exp_q[$];",
        *indent(m.members, 2),
        *cov,
        "  function new();",
        *cov_init,
        "    exp_q.delete();",
        "  endfunction",
        "  function void reset();",
        f"    {out_t} e;",
        "    exp_q.delete();",
        *indent(m.reset_body, 4),
        "  endfunction",
        f"  function void on_input({in_t} t);",
        f"    {out_t} e;",
        *indent(m.on_input_body, 4),
        "  endfunction",
        "  function bit has_expect();",
        "    return exp_q.size() != 0;",
        "  endfunction",
        f"  function {out_t} pop_expect();",
        "    return exp_q.pop_front();",
        "  endfunction",
        "endclass",
        "",
    ]
    return "\n".join(lines)


def _compare_lines(m: Model) -> List[str]:
    out: List[str] = []
    for c in m.compare:
        cond = f"got.{c.field} !== e.{c.field}"
        if c.when:
            cond = f"({c.when}) && {cond}"
        out += [
            f"if ({cond}) begin",
            "  ok = 1'b0;",
            f'  why = {{why, $sformatf(" {c.field}=%0h (expected %0h)", got.{c.field}, e.{c.field})}};',
            "end",
        ]
    return out


def render_scoreboard(m: Model, dut: str) -> str:
    """Scoreboard class shared by both methodologies (UVM wraps it)."""
    in_t, out_t, model_cls, cls = model_type_names(dut)
    lines = [
        f"class {cls};",
        f"  {model_cls} model;",
        "  int unsigned errors, compared, unexpected;",
        "  bit in_reset;",
        "  string test;",
        "  function new();",
        "    model = new();",
        "    errors = 0;",
        "    compared = 0;",
        "    unexpected = 0;",
        "    in_reset = 1'b1;",
        '    test = "reset";',
        "  endfunction",
        "  function void fail(string what);",
        "    errors++;",
        f"    if (errors <= {MAX_REPORTED_ERRORS}) $display(\"[%0t] FAIL (%s): %s\", $time, test, what);",
        "  endfunction",
        "  function int unsigned pending();",
        "    return model.exp_q.size();",
        "  endfunction",
        f"  function void check({out_t} got);",
        f"    {out_t} e;",
        "    bit ok;",
        "    string why;",
        "    e = model.pop_expect();",
        "    ok = 1'b1;",
        '    why = "";',
        "    compared++;",
        *indent(_compare_lines(m), 4),
        "    if (!ok) fail({\"observed\", why});",
        "  endfunction",
    ]
    if m.lockstep:
        lines += [
            f"  function void on_cycle({in_t} t);",
            "    if (in_reset) begin",
            "      model.reset();",
            "      return;",
            "    end",
            "    if (model.has_expect()) check(t);",
            "    model.on_input(t);",
            "  endfunction",
            "  function void final_check();",
            "  endfunction",
        ]
    else:
        lines += [
            f"  function void on_in({in_t} t);",
            "    if (!in_reset) model.on_input(t);",
            "  endfunction",
            f"  function void on_out({out_t} t);",
            "    if (in_reset) return;",
            "    if (!model.has_expect()) begin",
            "      unexpected++;",
            '      fail({"unexpected output transaction: ", t.convert2string()});',
            "      return;",
            "    end",
            "    check(t);",
            "  endfunction",
            "  function void final_check();",
            "    if (model.has_expect())",
            '      fail($sformatf("%0d expected output transaction(s) never observed", model.exp_q.size()));',
            "  endfunction",
        ]
    lines += ["endclass", ""]
    return "\n".join(lines)
