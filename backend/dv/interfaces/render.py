"""Render a binding as Pure SV classes, as a UVM agent, and as a protocol
checker module that both methodologies instantiate unchanged."""
from __future__ import annotations

from typing import List

from dv.interfaces.base import Agent, Binding, indent, logic_type
from dv.interfaces.registry import agent_for

MAX_REPORTED_VIOLATIONS = 16


def _fields(a: Agent, b: Binding) -> List[str]:
    lines = [f"  {'rand ' if f.rand else ''}{logic_type(f.bits)} {f.name};" for f in a.fields(b)]
    cons = a.constraints(b)
    if cons:
        lines += ["  constraint legal_c {", *indent(cons, 4), "  }"]
    return lines


def _to_string(a: Agent, b: Binding) -> List[str]:
    fs = a.fields(b)
    fmt = " ".join(f"{f.name}=%0h" for f in fs)
    return [
        "  function string convert2string();",
        f'    return $sformatf("{fmt}", {", ".join(f.name for f in fs)});',
        "  endfunction",
    ]


def _driver_body(a: Agent, b: Binding, txn: str) -> List[str]:
    return [
        "  task idle();",
        *indent(a.idle(b) or [";"], 4),
        "  endtask",
        *indent(a.helpers(b), 2),
        f"  task drive({txn} t);",
        *indent(a.drive(b) or ["@(posedge vif.clk);"], 4),
        "  endtask",
    ]


def render_sv_classes(b: Binding, *, prefix: str, if_name: str) -> str:
    """Transaction, driver (when the bench drives any pin) and monitor classes."""
    a = agent_for(b.family)
    txn = f"{prefix}_txn"
    out = [
        f"// Interface library: {b.family} ({b.role}). {a.summary}",
        f"class {txn};",
        *_fields(a, b),
        *_to_string(a, b),
        "endclass",
        "",
    ]
    if b.active:
        out += [
            f"class {prefix}_driver;",
            f"  virtual {if_name} vif;",
            "  int unsigned timeouts;",
            f"  function new(virtual {if_name} vif);",
            "    this.vif = vif;",
            "    timeouts = 0;",
            "  endfunction",
            *_driver_body(a, b, txn),
            "endclass",
            "",
        ]
    out += [
        f"class {prefix}_monitor;",
        f"  virtual {if_name} vif;",
        f"  mailbox #({txn}) out;",
        "  int unsigned seen;",
        "  bit discard;",
        *indent(a.monitor_state(b), 2),
        f"  function new(virtual {if_name} vif, mailbox #({txn}) out);",
        "    this.vif = vif;",
        "    this.out = out;",
        "    seen = 0;",
        "  endfunction",
        f"  task observe({txn} t);",
        *indent(a.observe(b), 4),
        "  endtask",
        "  task run();",
        "    forever begin",
        f"      {txn} t;",
        "      t = new();",
        "      discard = 1'b0;",
        "      observe(t);",
        "      if (discard) continue;",
        "      seen++;",
        "      out.put(t);",
        "    end",
        "  endtask",
        "endclass",
        "",
    ]
    return "\n".join(out)


def render_uvm_agent(b: Binding, *, prefix: str, if_name: str) -> str:
    """Sequence item, sequencer, driver, monitor and agent for one binding."""
    a = agent_for(b.family)
    item = f"{prefix}_item"
    get_vif = [
        "  function void build_phase(uvm_phase phase);",
        "    super.build_phase(phase);",
        f"    if (!uvm_config_db#(virtual {if_name})::get(this, \"\", \"vif\", vif))",
        f'      `uvm_fatal("NOVIF", "{prefix}: no virtual interface in uvm_config_db")',
        "  endfunction",
    ]
    out = [
        f"// Interface library: {b.family} ({b.role}). {a.summary}",
        f"class {item} extends uvm_sequence_item;",
        f"  `uvm_object_utils({item})",
        *_fields(a, b),
        f'  function new(string name = "{item}");',
        "    super.new(name);",
        "  endfunction",
        *_to_string(a, b),
        "endclass",
        "",
    ]
    if b.active:
        out += [
            f"typedef uvm_sequencer #({item}) {prefix}_sequencer;",
            "",
            f"class {prefix}_driver extends uvm_driver #({item});",
            f"  `uvm_component_utils({prefix}_driver)",
            f"  virtual {if_name} vif;",
            "  int unsigned timeouts;",
            "  function new(string name, uvm_component parent);",
            "    super.new(name, parent);",
            "    timeouts = 0;",
            "  endfunction",
            *get_vif,
            *_driver_body(a, b, item),
            "  task run_phase(uvm_phase phase);",
            "    idle();",
            "    forever begin",
            "      seq_item_port.get_next_item(req);",
            "      drive(req);",
            "      seq_item_port.item_done();",
            "    end",
            "  endtask",
            "  function void report_phase(uvm_phase phase);",
            "    if (timeouts != 0)",
            '      `uvm_error("TIMEOUT", $sformatf("%0d handshake timeout(s)", timeouts))',
            "  endfunction",
            "endclass",
            "",
        ]
    out += [
        f"class {prefix}_monitor extends uvm_monitor;",
        f"  `uvm_component_utils({prefix}_monitor)",
        f"  virtual {if_name} vif;",
        f"  uvm_analysis_port #({item}) ap;",
        "  int unsigned seen;",
        "  bit discard;",
        *indent(a.monitor_state(b), 2),
        "  function new(string name, uvm_component parent);",
        "    super.new(name, parent);",
        '    ap = new("ap", this);',
        "    seen = 0;",
        "  endfunction",
        *get_vif,
        f"  task observe({item} t);",
        *indent(a.observe(b), 4),
        "  endtask",
        "  task run_phase(uvm_phase phase);",
        "    forever begin",
        f"      {item} t;",
        f'      t = {item}::type_id::create("t");',
        "      discard = 1'b0;",
        "      observe(t);",
        "      if (discard) continue;",
        "      seen++;",
        "      ap.write(t);",
        "    end",
        "  endtask",
        "endclass",
        "",
        f"class {prefix}_agent extends uvm_agent;",
        f"  `uvm_component_utils({prefix}_agent)",
        f"  {prefix}_monitor mon;",
    ]
    if b.active:
        out += [f"  {prefix}_driver drv;", f"  {prefix}_sequencer sqr;"]
    out += [
        "  function new(string name, uvm_component parent);",
        "    super.new(name, parent);",
        "  endfunction",
        "  function void build_phase(uvm_phase phase);",
        "    super.build_phase(phase);",
        f'    mon = {prefix}_monitor::type_id::create("mon", this);',
    ]
    if b.active:
        out += [
            "    if (get_is_active() == UVM_ACTIVE) begin",
            f'      drv = {prefix}_driver::type_id::create("drv", this);',
            f'      sqr = {prefix}_sequencer::type_id::create("sqr", this);',
            "    end",
            "  endfunction",
            "  function void connect_phase(uvm_phase phase);",
            "    super.connect_phase(phase);",
            "    if (get_is_active() == UVM_ACTIVE) drv.seq_item_port.connect(sqr.seq_item_export);",
        ]
    out += ["  endfunction", "endclass", ""]
    return "\n".join(out)


def checker_name(prefix: str) -> str:
    return f"{prefix}_protocol_checker"


def render_checker(b: Binding, *, prefix: str) -> str:
    """Protocol checker module. It reads pins only, never drives them, and
    prints FAIL at the end of simulation when any rule was broken."""
    a = agent_for(b.family)
    rules = a.rules(b)
    ports = [("clk", 1), ("rst_active", 1)] + [(r, s.bits) for r, s in b.signals.items()]
    header = [
        f"  input {logic_type(bits)} {name}{',' if i < len(ports) - 1 else ''}"
        for i, (name, bits) in enumerate(ports)
    ]
    doc = [f"// {r.id}: {r.text}" + (" (4-state simulators only)" if r.four_state_only else "") for r in rules]
    body: List[str] = []
    for r in rules:
        body += [f"// {r.id}", *r.body]
    track = [ln for r in rules for ln in r.track]
    on_reset = [ln for r in rules for ln in r.on_reset]
    lines = [
        f"// Protocol checker: {b.family} ({b.role}). Samples on the rising clock edge, as the DUT does.",
        *doc,
        f"module {checker_name(prefix)} (",
        *header,
        ");",
        "  int unsigned violations = 0;",
        "  bit primed = 1'b0;",
        *[f"  {logic_type(s.bits)} p_{r};" for r, s in b.signals.items()],
        *indent([d for r in rules for d in r.decls], 2),
        "  function void report_violation(string rule, string what);",
        "    violations++;",
        f"    if (violations <= {MAX_REPORTED_VIOLATIONS})",
        f'      $display("[%0t] PROTOCOL VIOLATION {b.family} %s: %s (%m)", $time, rule, what);',
        "  endfunction",
        "  always @(posedge clk) begin",
        "    if (rst_active) begin",
        "      primed = 1'b0;",
        *indent(on_reset, 6),
        "    end else begin",
        "      if (primed) begin",
        *indent(body or [";"], 8),
        "      end",
        *indent(track, 6),
        *[f"      p_{r} = {r};" for r in b.signals],
        "      primed = 1'b1;",
        "    end",
        "  end",
        "  final begin",
        "    if (violations != 0)",
        f'      $display("FAIL: %0d {b.family} protocol violation(s) in %m", violations);',
        "  end",
        "endmodule",
        "",
    ]
    return "\n".join(lines)


def checker_instance(b: Binding, *, prefix: str, vif: str = "vif") -> str:
    rst = "1'b0"
    if b.reset:
        rst = f"!{vif}.{b.reset}" if b.reset_active_low else f"{vif}.{b.reset}"
    conns = [f".clk({vif}.clk)", f".rst_active({rst})"] + [f".{r}({vif}.{s.port})" for r, s in b.signals.items()]
    body = ",\n".join(f"    {c}" for c in conns)
    return f"  {checker_name(prefix)} chk_{b.name} (\n{body}\n  );"
