"""Bench claim vocabulary shared by every flow that labels or gates a testbench."""
from __future__ import annotations

# Intake emits golden/unproven/refuse. `promoted` (an LLM checker passed the
# clean DUT and killed a mutant) and `proven` (externally proven bench) are
# earned later from evidence, never at intake.
CLAIM_LABELS = ("golden", "promoted", "proven", "unproven", "refuse")
PASSING_CLAIM_LABELS = ("golden", "promoted", "proven")

# Expected-value sources that were not derived from the RTL under test.
INDEPENDENT_CHECKERS = frozenset(
    {"golden_class", "reference_rtl", "spec_derived", "spec_model_validated", "confirmed_intent"}
)


def checker_is_independent(checker_source: str) -> bool:
    """True when the expected-value model did not come from this RTL.

    model_from_rtl copies the implementation, so it cannot catch a spec bug; an
    unvalidated spec model has not shown it encodes the spec correctly.
    """
    return checker_source in INDEPENDENT_CHECKERS


def default_checker_source(label: str) -> str:
    """Checker source implied by an intake label when no fill replaced the checker."""
    return "golden_class" if (label or "").lower() == "golden" else "x_check_only"
