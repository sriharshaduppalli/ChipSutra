"""Golden models: curated, independent oracles for known design families.

Each builder returns a `Model` when the design's ports and interface bindings
match the family, else None. The models are written from the family's
contract (what a counter, a show-ahead FIFO or an 8N1 transmitter must do),
never from the design's RTL, so they count as independent checkers.
"""
from __future__ import annotations

from typing import List, Optional, Tuple

from dv.interfaces.base import Binding, logic_type
from dv.interfaces.registry import InterfaceMap
from dv.oracle.base import Compare, Cover, Model, NamedTest

MAX_DIRECTED_CYCLES = 4096
_UNKNOWN_PERIOD_LIMIT = 1 << 16


def _binding(imap: InterfaceMap, family: str, name: str) -> Optional[Binding]:
    return next((b for b in imap.bindings if b.family == family and b.name == name), None)


def _port_field(b: Binding, port: dict) -> Optional[str]:
    """The binding's transaction field for a DUT port (wires fields are port names)."""
    name = port.get("name") if port else None
    return name if name and name in b.ports() else None


def _drives_only(b: Binding, ports: List[str]) -> bool:
    """True when the bench drives exactly `ports`; a model that ignores an input cannot be trusted."""
    return sorted(s.port for s in b.signals.values() if s.bench_drives) == sorted(ports)


def _unchecked(b: Binding, checked: List[str]) -> Tuple[str, ...]:
    rest = [s.port for s in b.signals.values() if not s.bench_drives and s.port not in checked]
    return (f"outputs not checked by this model: {', '.join(rest)}",) if rest else ()


def _send(field_values: List[Tuple[str, str]]) -> List[str]:
    return ["t = new();", *[f"t.{f} = {v};" for f, v in field_values], "send_pins(t);"]


def counter_model(module: dict, imap: InterfaceMap, roles: dict) -> Optional[Model]:
    from tb_skeleton import detect_counter_model

    det = detect_counter_model(roles)
    pins = _binding(imap, "wires", "pins")
    if not det or not pins or pins.role != "clocked" or not pins.reset:
        return None
    en_p, cnt_p = det
    cnt = _port_field(pins, cnt_p)
    en = _port_field(pins, en_p) if en_p else None
    if not cnt or (en_p and not en) or not _drives_only(pins, [en] if en else []):
        return None
    width = pins.signals[f"o_{cnt.lower()}"].bits
    wrap_cycles = min((1 << width) + 2, MAX_DIRECTED_CYCLES)
    step = [
        "if (value == '1) cov_wrap++;",
        "value = value + 1'b1;",
        "cov_counted++;",
    ]
    if en:
        on_input = [f"if (t.{en} === 1'b1) begin", *["  " + s for s in step], "end else cov_held++;"]
    else:
        on_input = list(step)
    expect = ["e = new();", f"e.{cnt} = value;", "exp_q.push_back(e);"]
    idle = [(en, "1'b0")] if en else []
    run = [(en, "1'b1")] if en else []
    tests = [
        NamedTest(
            "reset_value",
            f"{cnt} is 0 after reset",
            ("reset value", "after reset", "initial", "reset to 0", "reset to zero", "clears"),
            ("pins_t t;", "reset_dut(4);", *(_send(idle) if en else []), "cycles(2);"),
            needs_reset=True,
        ),
        NamedTest(
            "count_enabled",
            f"{cnt} increments by one per enabled cycle and wraps",
            ("increment", "count up", "counts up", "wrap", "roll over", "rollover", "overflow", "by one"),
            ("pins_t t;", *(_send(run) if en else []), f"cycles({wrap_cycles});"),
        ),
    ]
    if en:
        tests.append(
            NamedTest(
                "hold_when_disabled",
                f"{cnt} holds while {en} is low",
                ("hold", "disabled", "enable low", "deasserted", "stall", "pause", "retain"),
                ("pins_t t;", *_send(idle), "cycles(8);"),
            )
        )
    tests += [
        NamedTest(
            "random_enable",
            "random enable, every cycle checked",
            ("random",),
            ("pins_t t;", "repeat (64) begin", "  t = new();", "  rand_pins(t);", "  send_pins(t);", "end"),
        )
        if en
        else NamedTest("free_running", "64 more cycles, every cycle checked", ("free-running", "free running"), ("cycles(64);",)),
        NamedTest(
            "reset_mid_count",
            "reset in the middle of counting returns to 0",
            ("reset", "asynchronous reset", "synchronous reset"),
            (
                "pins_t t;",
                *(_send(run) if en else []),
                "cycles(5);",
                "reset_dut(2);",
                *(_send(run) if en else []),
                "cycles(4);",
            ),
            needs_reset=True,
        ),
    ]
    return Model(
        family="counter",
        summary=f"{cnt} counts {'enabled cycles' if en else 'every cycle'} from 0 after reset and wraps.",
        checker_source="golden_class",
        in_binding="pins",
        out_binding="pins",
        compare=(Compare(cnt),),
        members=(f"{logic_type(width)} value;",),
        reset_body=("value = '0;", *expect),
        on_input_body=(*on_input, *expect),
        covers=(
            Cover("counted", "the counter advanced"),
            Cover("wrap", "the counter wrapped from all-ones to 0"),
            *((Cover("held", "the counter held with enable low"),) if en else ()),
        ),
        tests=tuple(tests),
        notes=_unchecked(pins, [cnt]),
    )


def fifo_model(module: dict, imap: InterfaceMap, roles: dict) -> Optional[Model]:
    from tb_skeleton import detect_fifo_model

    det = detect_fifo_model(roles, module.get("parameters"))
    pins = _binding(imap, "wires", "pins")
    if not det or not pins or pins.role != "clocked" or not pins.reset:
        return None
    names = {k: _port_field(pins, det[k]) for k in ("wr_en", "wr_data", "rd_en", "rd_data", "full", "empty")}
    if not all(names.values()):
        return None
    cnt = _port_field(pins, det["count"]) if det.get("count") else None
    wr, wd, rd, rdd, full, empty = (names[k] for k in ("wr_en", "wr_data", "rd_en", "rd_data", "full", "empty"))
    if not _drives_only(pins, [wr, wd, rd]):
        return None
    depth = max(1, int(det.get("depth") or 8))
    width = pins.signals[f"i_{wd.lower()}"].bits
    expect = [
        "e = new();",
        f"e.{empty} = (q.size() == 0);",
        f"e.{full} = (q.size() >= depth);",
        *([f"e.{cnt} = q.size();"] if cnt else []),
        f"if (q.size() != 0) e.{rdd} = q[0];",
        "exp_q.push_back(e);",
    ]
    on_input = [
        "bit do_rd, do_wr;",
        f"do_rd = (t.{rd} === 1'b1) && (q.size() != 0);",
        f"do_wr = (t.{wr} === 1'b1) && (q.size() < depth);",
        f"if (t.{wr} === 1'b1 && !do_wr) cov_write_when_full++;",
        f"if (t.{rd} === 1'b1 && !do_rd) cov_read_when_empty++;",
        "if (do_rd && do_wr) cov_read_write_same_cycle++;",
        "if (do_rd) void'(q.pop_front());",
        f"if (do_wr) q.push_back(t.{wd});",
        "if (q.size() == depth) cov_full++;",
        "if (do_rd && q.size() == 0) cov_drained++;",
        *expect,
    ]

    def drive(w: str, r: str) -> List[str]:
        return ["t = new();", "rand_pins(t);", f"t.{wr} = {w};", f"t.{rd} = {r};", "send_pins(t);"]

    n = depth + 2
    tests = (
        NamedTest(
            "reset_state",
            f"{empty} is 1 and {full} is 0 after reset",
            ("reset", "after reset", "initial", "empty after reset"),
            ("pins_t t;", "reset_dut(4);", *drive("1'b0", "1'b0"), "cycles(2);"),
            needs_reset=True,
        ),
        NamedTest(
            "fill_to_full",
            f"{depth} writes fill the FIFO, {full} rises and further writes are ignored",
            ("full", "fill", "overflow", "write when full", "writes are ignored", "capacity", "depth"),
            ("pins_t t;", f"repeat ({n}) begin", *["  " + s for s in drive("1'b1", "1'b0")], "end", *drive("1'b0", "1'b0")),
        ),
        NamedTest(
            "drain_to_empty",
            f"reads return data in write order, {empty} rises and further reads are ignored",
            ("empty", "drain", "underflow", "read when empty", "order", "first-in", "fifo order", "reads return"),
            ("pins_t t;", f"repeat ({n}) begin", *["  " + s for s in drive("1'b0", "1'b1")], "end", *drive("1'b0", "1'b0")),
        ),
        NamedTest(
            "simultaneous_read_write",
            "a read and a write in the same cycle, when empty, part full and full",
            ("simultaneous", "same cycle", "concurrent", "read and write"),
            (
                "pins_t t;",
                *drive("1'b1", "1'b1"),
                f"repeat ({depth // 2}) begin",
                *["  " + s for s in drive("1'b1", "1'b0")],
                "end",
                f"repeat ({depth}) begin",
                *["  " + s for s in drive("1'b1", "1'b1")],
                "end",
                f"repeat ({depth}) begin",
                *["  " + s for s in drive("1'b1", "1'b0")],
                "end",
                *drive("1'b1", "1'b1"),
                *drive("1'b0", "1'b0"),
            ),
        ),
        NamedTest(
            "random_traffic",
            "random reads and writes, every cycle checked",
            ("random",),
            ("pins_t t;", "repeat (96) begin", "  t = new();", "  rand_pins(t);", "  send_pins(t);", "end", *drive("1'b0", "1'b0")),
        ),
        NamedTest(
            "reset_mid_traffic",
            "reset with data stored empties the FIFO",
            ("reset", "flush", "clears"),
            (
                "pins_t t;",
                "repeat (3) begin",
                *["  " + s for s in drive("1'b1", "1'b0")],
                "end",
                "reset_dut(2);",
                *drive("1'b0", "1'b1"),
                *drive("1'b0", "1'b0"),
                "cycles(2);",
            ),
            needs_reset=True,
        ),
    )
    checked = [empty, full, rdd] + ([cnt] if cnt else [])
    return Model(
        family="fifo",
        summary=(
            f"Show-ahead FIFO of depth {depth}: {rdd} shows the oldest entry, {rd} pops it, "
            "writes when full and reads when empty are ignored."
        ),
        checker_source="golden_class",
        in_binding="pins",
        out_binding="pins",
        compare=(
            Compare(empty),
            Compare(full),
            *((Compare(cnt),) if cnt else ()),
            Compare(rdd, when=f"e.{empty} == 1'b0"),
        ),
        members=(f"{logic_type(width)} q[$];", f"int unsigned depth = {depth};"),
        reset_body=("q.delete();", *expect),
        on_input_body=tuple(on_input),
        covers=(
            Cover("full", "the FIFO reached full"),
            Cover("drained", "a read emptied the FIFO"),
            Cover("write_when_full", "a write was attempted while full"),
            Cover("read_when_empty", "a read was attempted while empty"),
            Cover("read_write_same_cycle", "a read and a write completed in the same cycle"),
        ),
        tests=tests,
        notes=_unchecked(pins, checked),
    )


def uart_tx_model(module: dict, imap: InterfaceMap, roles: dict) -> Optional[Model]:
    cmd = _binding(imap, "strobe_busy", "cmd")
    line = _binding(imap, "uart_line", "tx_line")
    if not cmd or not line or line.role != "line_out":
        return None
    period = int(line.params.get("clks_per_bit") or 0)
    start, din = cmd.port("start"), cmd.port("data")

    def send(byte: str) -> List[str]:
        return ["t = new();", f"t.data = {byte};", "send_cmd(t);"]

    def poke(byte: str) -> List[str]:
        return [f"vif.{din} = {byte};", f"vif.{start} = 1'b1;", "cycles(1);", f"vif.{start} = 1'b0;"]

    tests: List[NamedTest] = []
    if not period:
        tests.append(
            NamedTest(
                "calibrate_bit_period",
                "measure the bit period from the start bit of a 0x55 frame",
                (),
                ("cmd_t t;", *send("8'h55"), "settle();"),
            )
        )
    tests += [
        NamedTest(
            "idle_line",
            "the line stays idle (high) with no command",
            ("idle", "mark"),
            ("int p;", "p = tx_line_mon().bit_p;", "cycles(3 * p + 8);"),
        ),
        NamedTest(
            "data_patterns",
            "0x00, 0xFF, 0x55, 0xAA, 0x01 and 0x80 arrive LSB first with valid framing",
            ("pattern", "0x00", "0xff", "8'h00", "8'hff", "lsb", "framing", "8n1", "data bit"),
            ("cmd_t t;", *[s for b in ("8'h00", "8'hFF", "8'h55", "8'hAA", "8'h01", "8'h80") for s in send(b)], "settle();"),
        ),
        NamedTest(
            "random_bytes",
            "random bytes arrive in order",
            ("random",),
            ("cmd_t t;", "repeat (6) begin", "  t = new();", "  rand_cmd(t);", "  send_cmd(t);", "end", "settle();"),
        ),
        NamedTest(
            "back_to_back",
            "a new byte sent as soon as busy drops",
            ("back-to-back", "back to back", "consecutive", "successive", "burst"),
            ("cmd_t t;", *[s for b in ("8'h3C", "8'hC3", "8'h81") for s in send(b)], "settle();"),
        ),
        NamedTest(
            "start_while_busy_ignored",
            "start strobes while busy do not start a frame",
            ("mid-frame", "while busy", "reject", "ignore", "ignored"),
            (
                "int p;",
                "cmd_t t;",
                "p = tx_line_mon().bit_p;",
                *send("8'h96"),
                "cycles(p / 2 + 1);",
                *poke("8'h11"),
                "cycles(4 * p);",
                *poke("8'h22"),
                "cycles(4 * p);",
                *poke("8'h33"),
                "settle();",
            ),
        ),
    ]
    if cmd.reset:
        tests.append(
            NamedTest(
                "reset_mid_frame",
                "reset during a frame returns the line to idle and the next byte is sent cleanly",
                ("reset",),
                (
                    "int p;",
                    "cmd_t t;",
                    "p = tx_line_mon().bit_p;",
                    *send("8'hE7"),
                    "cycles(3 * p + p / 3);",
                    "reset_dut(2);",
                    "cycles(2 * p + 4);",
                    *send("8'h42"),
                    "settle();",
                ),
                needs_reset=True,
            )
        )
    limit = (
        f"(tx_line_mon().bit_p == 0 ? {_UNKNOWN_PERIOD_LIMIT} : 12 * tx_line_mon().bit_p) * (sb.pending() + 1) + 64"
    )
    notes = []
    if not period:
        notes.append("bit period measured by the line monitor from the 0x55 calibration frame")
    return Model(
        family="uart_tx",
        summary=(
            "Every command accepted on the strobe interface (start while busy is low) appears on the "
            "line as one 8N1 frame with the same byte, in order; nothing else appears."
        ),
        checker_source="golden_class",
        in_binding="cmd",
        out_binding="tx_line",
        compare=(Compare("data"), Compare("framing_ok")),
        members=(),
        reset_body=(),
        on_input_body=(
            "e = new();",
            "e.data = t.data;",
            "e.framing_ok = 1'b1;",
            "exp_q.push_back(e);",
            "cov_accepted++;",
            "if (t.data == 8'h00) cov_byte_00++;",
            "if (t.data == 8'hFF) cov_byte_ff++;",
        ),
        covers=(
            Cover("accepted", "a command was accepted"),
            Cover("byte_00", "byte 0x00 was sent"),
            Cover("byte_ff", "byte 0xFF was sent"),
        ),
        tests=tuple(tests),
        notes=tuple(notes),
        settle_limit=limit,
    )


GOLDEN_BUILDERS = (uart_tx_model, fifo_model, counter_model)
