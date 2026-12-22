"""Tests for bounded LRU caching of validated spec_fill outputs."""
import tb_spec_fill
from tb_spec_fill import (
    get_cached_spec_fill,
    put_cached_spec_fill,
    spec_fill_cache_key,
)


def _mod(name="cnt", width="8"):
    return {
        "name": name,
        "ports": [
            {"direction": "input", "name": "clk", "width": "1"},
            {"direction": "output", "name": "q", "width": width},
        ],
    }


def test_cache_key_changes_with_ports_reqs_and_protocol():
    k1 = spec_fill_cache_key(_mod("cnt", "8"), ["REQ-1: count up"], "generic")
    k2 = spec_fill_cache_key(_mod("cnt", "16"), ["REQ-1: count up"], "generic")
    k3 = spec_fill_cache_key(_mod("cnt", "8"), ["REQ-1: count down"], "generic")
    k4 = spec_fill_cache_key(_mod("cnt", "8"), ["REQ-1: count up"], "apb")
    assert len({k1, k2, k3, k4}) == 4


def test_cache_roundtrip_and_skips_empty_values():
    tb_spec_fill._SPEC_FILL_CACHE.clear()
    key = spec_fill_cache_key(_mod(), ["REQ-1: q increments"], "generic")
    assert get_cached_spec_fill(key) is None

    put_cached_spec_fill(key, {"predict_fn": "", "check_fn": ""})
    assert get_cached_spec_fill(key) is None

    val = {
        "predict_fn": "function automatic void predict(); endfunction",
        "check_fn": "function automatic void check(); endfunction",
        "requirements_total": 1,
        "requirements_mapped": ["REQ-1"],
        "requirements_unmapped": [],
        "coverage_ratio": 1.0,
    }
    put_cached_spec_fill(key, val)
    hit = get_cached_spec_fill(key)
    assert hit is not None
    assert hit["predict_fn"] == val["predict_fn"]
    assert hit["coverage_ratio"] == 1.0


def test_cache_evicts_oldest_when_over_limit(monkeypatch):
    tb_spec_fill._SPEC_FILL_CACHE.clear()
    monkeypatch.setattr(tb_spec_fill, "_SPEC_FILL_CACHE_MAX", 2)
    for i in range(3):
        put_cached_spec_fill(
            f"k{i}",
            {"predict_fn": f"p{i}", "check_fn": f"c{i}"},
        )
    assert get_cached_spec_fill("k0") is None
    assert get_cached_spec_fill("k1") is not None
    assert get_cached_spec_fill("k2") is not None
