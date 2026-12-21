"""Oracle layer (M3): transaction-level SystemVerilog models and their scoreboard.

See docs/SPEC2TB_RTL2TB_ARCHITECTURE.md section 2.3.
"""
from dv.oracle.base import (
    CHECKER_SOURCES,
    INDEPENDENT_SOURCES,
    Compare,
    Cover,
    Model,
    NamedTest,
    model_type_names,
    render_model,
    render_scoreboard,
)
from dv.oracle.golden import GOLDEN_BUILDERS, counter_model, fifo_model, uart_tx_model
from dv.oracle.select import select_oracle

__all__ = [
    "CHECKER_SOURCES",
    "GOLDEN_BUILDERS",
    "INDEPENDENT_SOURCES",
    "Compare",
    "Cover",
    "Model",
    "NamedTest",
    "counter_model",
    "fifo_model",
    "model_type_names",
    "render_model",
    "render_scoreboard",
    "select_oracle",
    "uart_tx_model",
]
