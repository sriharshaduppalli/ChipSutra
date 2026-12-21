"""Production routing to the assembled bench (M3b).

Generate and Auto-Verify ask `route_bench` first. It returns an assembled
bench only for a design that already holds a golden claim and that a golden
model covers exactly; anything else returns None, and the caller keeps its
legacy path. `CHIPSUTRA_ASSEMBLED_BENCH=0` turns the route off.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any, Dict, Optional

from dv.bench.assemble import METHODOLOGIES, BenchPlan, assemble

logger = logging.getLogger(__name__)

ROUTE_ENV = "CHIPSUTRA_ASSEMBLED_BENCH"
ENGINE = "assembled"


def route_enabled() -> bool:
    return os.environ.get(ROUTE_ENV, "true").strip().lower() not in ("0", "false", "no", "off")


@dataclass(frozen=True)
class RoutedBench:
    tb: str
    plan: BenchPlan
    methodology: str

    def summary(self) -> Dict[str, Any]:
        m = self.plan.model
        return {
            "engine": ENGINE,
            "methodology": self.methodology,
            "family": m.family,
            "checker_source": m.checker_source,
            "independent": m.independent,
            "tests": [t.name for t in self.plan.tests],
            "coverage_points": [c.name for c in m.covers],
            "interfaces": [b.family for b in self.plan.imap.bindings],
            "notes": list(m.notes),
        }

    def message(self) -> str:
        m = self.plan.model
        kind = "Pure SV" if self.methodology == "sv" else "UVM"
        return (
            f"Assembled {kind} bench: {m.family} golden model ({m.checker_source}, "
            f"{'independent' if m.independent else 'not independent'}), {len(self.plan.tests)} named tests, "
            f"{len(m.covers)} coverage points"
        )


def route_bench(module: dict, methodology: str = "sv", *, seed: int = 1) -> Optional[RoutedBench]:
    """The assembled bench for `module`, or None to keep the legacy path."""
    from tb_skeleton import module_has_known_golden

    if not route_enabled() or methodology not in METHODOLOGIES:
        return None
    if not module or not module_has_known_golden(module):
        return None
    try:
        plan = assemble(module, seed=seed)
        if plan is None or not plan.model.independent:
            return None
        from dv.bench import render_bench

        return RoutedBench(tb=render_bench(plan, methodology), plan=plan, methodology=methodology)
    except Exception:
        logger.warning("bench assembly failed for %s; keeping the legacy bench", module.get("name"), exc_info=True)
        return None
