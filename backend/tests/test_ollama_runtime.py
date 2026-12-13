"""Ollama runtime options — optional num_thread / num_gpu / Week-3 ctx."""
import pytest

from llm_provider import (
    ollama_num_ctx_for_module,
    ollama_repeat_penalty,
    ollama_runtime_options,
    ollama_stop_sequences,
)


def test_ollama_options_default_omits_thread(monkeypatch):
    monkeypatch.delenv("OLLAMA_NUM_THREAD", raising=False)
    monkeypatch.delenv("OLLAMA_NUM_GPU", raising=False)
    opts = ollama_runtime_options(num_predict=700)
    assert opts["num_predict"] == 700
    assert "num_thread" not in opts
    assert "num_gpu" not in opts


def test_ollama_options_thread_and_cpu_only(monkeypatch):
    monkeypatch.setenv("OLLAMA_NUM_THREAD", "8")
    monkeypatch.setenv("OLLAMA_NUM_GPU", "0")
    opts = ollama_runtime_options(num_predict=1100, extra={"temperature": 0.08})
    assert opts["num_thread"] == 8
    assert opts["num_gpu"] == 0
    assert opts["num_predict"] == 1100
    assert opts["temperature"] == 0.08


def test_ollama_options_ignores_junk_thread(monkeypatch):
    monkeypatch.setenv("OLLAMA_NUM_THREAD", "all")
    opts = ollama_runtime_options()
    assert "num_thread" not in opts


def test_week3_testbench_ctx_and_repeat_penalty(monkeypatch):
    monkeypatch.delenv("OLLAMA_NUM_CTX_TB", raising=False)
    monkeypatch.delenv("OLLAMA_NUM_CTX", raising=False)
    monkeypatch.delenv("OLLAMA_REPEAT_PENALTY", raising=False)
    assert ollama_num_ctx_for_module("testbench") == 4096
    assert ollama_num_ctx_for_module("assertions") == 8192
    assert ollama_repeat_penalty() == pytest.approx(1.05)
    monkeypatch.setenv("OLLAMA_NUM_CTX_TB", "2048")
    assert ollama_num_ctx_for_module("testbench") == 2048


# ---- stop sequences must never kill a leading answer ----------------------
#
# Regression: the default list used to contain bare openers ("Certainly!",
# "Here is"). The 3B begins every reply with "Certainly! Below is…", so the
# stream stopped at token 2 and the user got zero characters. Measured on
# 12 Dec 2026: 3B with the old stops -> 0 chars, eval_count=2; without stops
# -> 435 chars of correct SystemVerilog.

# Phrasings models actually open with. A stop string matching any of these
# truncates the answer to nothing.
_LEADING_OPENERS = (
    "Certainly! Below is the SystemVerilog class:",
    "Certainly! Here is a layered testbench:",
    "Sure! Here you go:",
    "Here is the testbench you asked for:",
    "Sure, here's the code:",
    "Below is the scoreboard class:",
)


def test_default_stops_are_trailing_only(monkeypatch):
    monkeypatch.delenv("OLLAMA_STOP", raising=False)
    stops = ollama_stop_sequences()
    assert stops, "stop list must not be empty"
    for s in stops:
        assert s.startswith("\n"), (
            f"stop {s!r} must start with a newline — a leading phrase can match "
            "the first tokens of a valid answer and return zero output"
        )


def test_no_default_stop_matches_a_typical_opener(monkeypatch):
    monkeypatch.delenv("OLLAMA_STOP", raising=False)
    stops = ollama_stop_sequences()
    for opener in _LEADING_OPENERS:
        for s in stops:
            assert s.lower() not in opener.lower(), (
                f"stop {s!r} appears in a typical opening line {opener!r} — "
                "this would truncate the answer to nothing"
            )


def test_stop_env_override_still_honoured(monkeypatch):
    # Env override splits on newlines and is taken literally, so an operator can
    # deliberately (or accidentally) supply a non-trailing stop. Documented.
    monkeypatch.setenv("OLLAMA_STOP", "\nHope this helps\nThanks")
    assert ollama_stop_sequences() == ["Hope this helps", "Thanks"]


def test_empty_stop_env_means_no_stops(monkeypatch):
    # Explicit empty string is a deliberate "emit to num_predict" choice.
    monkeypatch.setenv("OLLAMA_STOP", "")
    assert ollama_stop_sequences() == []
