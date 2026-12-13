"""Coverage must measure the design, not Verilator's own runtime.

Two failures this pins against, both measured on real runs:

1. `verilator_coverage --write-info` emitted ONLY `verilated_std.sv` and dropped
   every counter_en entry, so the lcov path reported zero sources while the .dat
   held 52 design lines. Trusting lcov meant reporting coverage of Verilator's
   own runtime — worse than reporting nothing.
2. The .dat key block is control-character delimited
   (`\\x01f\\x02dut.sv\\x01l\\x0210`), so a regex expecting plain `f..l..n..page`
   matched a synthetic fixture but never a real file.
"""
import pytest

from coverage_parse import parse_verilator_dat


def _entry(file, line, col, page, obj, count, scope="tb.dut"):
    """Build one coverage.dat line in Verilator's real on-disk format."""
    key = (
        f"\x01f\x02{file}\x01l\x02{line}\x01n\x02{col}"
        f"\x01page\x02{page}\x01o\x02{obj}\x01h\x02{scope}"
    )
    return f"C '{key}' {count}"


HEADER = "# SystemC::Coverage-3"


# ---------------- real format ----------------
def test_parses_real_control_char_format():
    dat = "\n".join([
        HEADER,
        _entry("counter_en.sv", 2, 21, "v_toggle/counter_en", "clk", 41),
        _entry("counter_en.sv", 3, 21, "v_toggle/counter_en", "rst_n", 1),
        _entry("counter_en.sv", 4, 21, "v_toggle/counter_en", "enable", 9),
    ])
    out = parse_verilator_dat(dat)
    assert out["count"] == 1
    assert out["metrics"][0]["name"] == "counter_en.sv"
    assert out["points"] == 3


def test_hit_and_miss_are_counted_per_point():
    dat = "\n".join([
        _entry("dut.sv", 10, 5, "v_line/blocks", "a", 5),
        _entry("dut.sv", 11, 5, "v_line/blocks", "a", 0),
    ])
    out = parse_verilator_dat(dat)
    m = out["metrics"][0]
    assert m["hit"] == 1 and m["miss"] == 1
    assert m["pct"] == pytest.approx(50.0)


def test_zero_coverage_is_zero_not_none():
    """'measured 0%' and 'not measured' are different claims."""
    dat = _entry("dut.sv", 10, 5, "v_line/blocks", "a", 0)
    out = parse_verilator_dat(dat)
    assert out["count"] == 1
    assert out["overall"] == 0.0
    assert out["points"] == 1


# ---------------- stdlib exclusion ----------------
def test_verilator_runtime_is_excluded_by_default():
    """Otherwise the percentage describes Verilator, not the customer's design."""
    dat = "\n".join([
        _entry("/usr/share/verilator/include/verilated_std.sv", 102, 21, "v_line/semaphore", "x", 0),
        _entry("dut.sv", 10, 5, "v_line/blocks", "a", 5),
    ])
    out = parse_verilator_dat(dat)
    assert out["count"] == 1
    assert out["metrics"][0]["name"] == "dut.sv"


def test_stdlib_can_be_included_explicitly():
    dat = "\n".join([
        _entry("/usr/share/verilator/include/verilated_std.sv", 102, 21, "v_line/semaphore", "x", 0),
        _entry("dut.sv", 10, 5, "v_line/blocks", "a", 5),
    ])
    out = parse_verilator_dat(dat, include_stdlib=True)
    assert out["count"] == 2


# ---------------- line vs toggle ----------------
def test_line_and_toggle_are_reported_separately():
    """'statement executed' and 'bit toggled' answer different questions."""
    dat = "\n".join([
        _entry("dut.sv", 10, 5, "v_line/blocks", "a", 1),
        _entry("dut.sv", 10, 5, "v_toggle/sig", "a[0]", 1),
        _entry("dut.sv", 10, 5, "v_toggle/sig", "a[1]", 0),
    ])
    out = parse_verilator_dat(dat)
    assert out["groups"]["line"] == pytest.approx(100.0)
    assert out["groups"]["toggle"] == pytest.approx(50.0)
    assert out["group_points"]["toggle"] == 2


def test_same_line_with_different_objects_is_not_merged():
    dat = "\n".join([
        _entry("dut.sv", 10, 5, "v_toggle/sig", "a[0]", 1),
        _entry("dut.sv", 10, 5, "v_toggle/sig", "a[1]", 0),
    ])
    out = parse_verilator_dat(dat)
    assert out["points"] == 2


# ---------------- robustness ----------------
def test_empty_input_is_not_an_error():
    out = parse_verilator_dat("")
    assert out["count"] == 0 and out["overall"] == 0.0


def test_junk_lines_are_ignored():
    out = parse_verilator_dat("# header\nnot a coverage line\nC 'garbage' x\n")
    assert out["count"] == 0


def test_holes_are_the_under_90_percent_files():
    dat = "\n".join([
        _entry("good.sv", 1, 1, "v_line/b", "a", 5),
        _entry("bad.sv", 1, 1, "v_line/b", "a", 0),
    ])
    out = parse_verilator_dat(dat)
    assert [h["name"] for h in out["holes"]] == ["bad.sv"]


def test_missing_fields_do_not_crash():
    out = parse_verilator_dat("C '\x01l\x0210\x01page\x02v_line/x' 5\n")
    assert out["count"] == 0
