"""Bench assembler (M3): interface agents, protocol checkers, an oracle model
and named tests, rendered as a Pure SV layered bench or a UVM bench.

See docs/SPEC2TB_RTL2TB_ARCHITECTURE.md section 2.4.
"""
from typing import Optional

from dv.bench.assemble import METHODOLOGIES, BenchPlan, assemble
from dv.bench.render_sv import render_sv
from dv.bench.render_uvm import render_uvm


def render_bench(plan: BenchPlan, methodology: str = "sv") -> str:
    if methodology not in METHODOLOGIES:
        raise ValueError(f"methodology must be one of {METHODOLOGIES}")
    return render_sv(plan) if methodology == "sv" else render_uvm(plan)


def assemble_bench(module: dict, methodology: str = "sv", *, seed: int = 1) -> Optional[str]:
    """Assembled bench text, or None when no oracle applies to this design."""
    plan = assemble(module, seed=seed)
    return render_bench(plan, methodology) if plan else None


from dv.bench.route import ENGINE, ROUTE_ENV, RoutedBench, route_bench, route_enabled  # noqa: E402

__all__ = [
    "ENGINE",
    "METHODOLOGIES",
    "ROUTE_ENV",
    "BenchPlan",
    "RoutedBench",
    "assemble",
    "assemble_bench",
    "render_bench",
    "render_sv",
    "render_uvm",
    "route_bench",
    "route_enabled",
]
