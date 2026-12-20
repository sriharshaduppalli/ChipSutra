"""Shared low-level primitives used across ChipSutra backend modules."""
from core.names import safe_basename, safe_source_name, sv_ident
from core.numbers import as_int
from core.sv import (
    module_port_names,
    port_bits,
    port_names,
    ports_brief,
    range_bits,
    raw_decl,
    strip_sv_comments,
    sub_block_comments,
    sv_field,
    sv_type,
    width_bits,
)
from core.timeutil import now_iso

__all__ = [
    "as_int",
    "module_port_names",
    "now_iso",
    "port_bits",
    "port_names",
    "ports_brief",
    "range_bits",
    "raw_decl",
    "safe_basename",
    "safe_source_name",
    "strip_sv_comments",
    "sub_block_comments",
    "sv_field",
    "sv_ident",
    "sv_type",
    "width_bits",
]
