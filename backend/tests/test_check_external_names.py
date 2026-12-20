"""Third-party source names stay out of the repo; interoperability tool names are allowed."""
from __future__ import annotations

import codecs
import importlib.util
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "check_external_names", Path(__file__).resolve().parents[2] / "scripts" / "check_external_names.py"
)
guard = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(guard)

_NAME = codecs.decode("puvcirevsl", "rot13")


def _scan(files):
    return guard.find_violations(list(files), read=lambda p: files[p])


def test_flags_a_source_name_in_any_case():
    assert _scan({"a.txt": f"ok\n# map: {_NAME.upper()} intro"}) == [f"a.txt:2: {_NAME.upper()}"]


def test_interop_tool_names_are_allowed():
    assert _scan({"a.py": "verilator yosys questa vcs xcelium opentitan hjson verible slang"}) == []


def test_word_boundaries_avoid_false_hits():
    assert _scan({"a.sv": "logic svckx; // fast-tracked review"}) == []


def test_repository_is_clean():
    assert guard.find_violations(guard.tracked_files()) == []
