"""spec2rtl: contract-driven RTL generation (docs/SPEC2RTL_ARCHITECTURE.md).

The module header comes from the spec contract, the model writes the logic,
and every claim about the result is earned by a gate in `gates`.
"""
from rtlgen.decompose import (
    DecompPlan,
    SubBlock,
    plan_decomposition,
    render_cdc_sync_sv,
    render_clk_div_sv,
    render_fsm_skeleton_sv,
    render_shift_reg_sv,
    synthesize_sub_blocks,
)
from rtlgen.gates import RTL_LABELS, check_rtl, rtl_summary
from rtlgen.loop import refine_rtl, repair_prompt, spec2rtl_repair_rounds
from rtlgen.router import ComplexityReport, score_spec_complexity, should_escalate_after_round
from rtlgen.shell import restore_header, rtl_header, shell_prompt_block
from rtlgen.templates import match_block_rtl_template

__all__ = [
    "ComplexityReport",
    "DecompPlan",
    "RTL_LABELS",
    "SubBlock",
    "check_rtl",
    "match_block_rtl_template",
    "plan_decomposition",
    "refine_rtl",
    "render_cdc_sync_sv",
    "render_clk_div_sv",
    "repair_prompt",
    "score_spec_complexity",
    "should_escalate_after_round",
    "spec2rtl_repair_rounds",
    "synthesize_sub_blocks",
    "restore_header",
    "rtl_header",
    "rtl_summary",
    "shell_prompt_block",
]
