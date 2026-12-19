"""Shared identifier / port / comment helpers in backend/core."""
from __future__ import annotations

import pytest

from core.names import safe_basename, safe_source_name, sv_ident
from core.sv import (
    module_port_names,
    port_names,
    range_bits,
    raw_decl,
    strip_sv_comments,
    sv_field,
    width_bits,
)


@pytest.mark.parametrize(
    "name,kw,want",
    [
        ("apb_regs", {}, "apb_regs"),
        ("", {"fallback": "hole"}, "hole"),
        ("   ", {"fallback": "dut"}, "dut"),
        ("4apb", {}, "dut_4apb"),
        ("4apb", {"digit_prefix": "d_"}, "d_4apb"),
        ("9lives", {"fallback": "hole", "digit_prefix": "h_"}, "h_9lives"),
        ("apb-regs.v", {}, "apb_regs_v"),
        ("cp-α", {}, "cp__"),
        ("x" * 80, {"max_len": 48}, "x" * 48),
    ],
)
def test_sv_ident_variants(name, kw, want):
    assert sv_ident(name, **kw) == want


def test_sv_ident_is_always_legal_ascii():
    import re

    for raw in ("", "0", "_", "a b", "ü", "1-2-3", "$x"):
        out = sv_ident(raw, "f0")
        assert re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", out), (raw, out)


def test_basenames_strip_both_separators():
    assert safe_basename("dir\\sub\\a.sv") == "a.sv"
    assert safe_basename("dir/a b.sv") == "a_b.sv"
    assert safe_basename("", 3, stem="src_") == "src_3.sv"
    assert safe_source_name("C:\\x\\top") == "top.sv"


def test_width_and_fields():
    assert range_bits("[7:0]") == 8 and range_bits("[0:3]") == 4 and range_bits("[W-1:0]") == 1
    assert width_bits("[7:0]", {"bits": 16}) == 16
    assert sv_field("a", 1, rand=True) == "  rand bit a;"
    assert sv_field("a", 8, rand=True) == "  rand logic [7:0] a;"
    assert sv_field("a", 8, vec="bit", rand=True) == "  rand bit [7:0] a;"
    assert sv_field("y", 4) == "  logic [3:0] y;"
    assert raw_decl({"name": "d", "width": "[WIDTH-1:0]"}) == "logic [WIDTH-1:0] d"
    assert raw_decl({"name": "c"}) == "logic c"


def test_port_names_skip_empty_and_keep_order():
    ports = [{"name": " clk "}, {"name": ""}, {}, "junk", {"name": "Din"}]
    assert port_names(ports) == ["clk", "Din"]
    assert port_names(ports, lower=True) == ["clk", "din"]
    assert module_port_names([{"ports": ports}, {"ports": [{"name": "q"}]}]) == ["clk", "Din", "q"]


def test_strip_comments_modes():
    sv = "a; // c1\n/* b\n c */ d;"
    kept = strip_sv_comments(sv)
    assert kept.count("\n") == sv.count("\n") and "c1" not in kept and "b" not in kept
    flat = strip_sv_comments(sv, keep_lines=False)
    assert flat == "a;  \n  d;"
