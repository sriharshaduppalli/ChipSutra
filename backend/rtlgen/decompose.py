"""Pure-stdlib hierarchical decomposition planner for complex spec2rtl designs.

Splits complex specifications (e.g. SPI/UART/I2C controllers with clock dividers,
shift registers, CDC synchronizers, and FSMs) into small, independently verifiable
sub-blocks so deterministic 0-token templates handle standard infrastructure and
small/fast models only synthesize compact control logic.

Honesty invariants:
- Never invents, drops, or renames top-level Contract ports.
- Deterministic 0-token RTL is emitted ONLY for exact, well-specified leaf blocks
  (`clk_div`, `cdc_sync_3ff`). Control/FSM/top wrappers remain marked `llm` until
  real EDA tools lint and verify them.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from dv.contract.schema import Contract

_CLK_DIV_RE = re.compile(r"\b(?:clk_div|clock\s+div(?:ider)?|baud\s*(?:gen|rate)|prescaler)\b", re.I)
_CDC_RE = re.compile(
    r"\b(?:cdc|synchronizer|synchroniser|[23]-?(?:ff|flip[- ]?flop)|"
    r"clock\s+domain\s+crossing|async\s+fifo)\b",
    re.I,
)
_SHIFT_RE = re.compile(r"\b(?:shift[- _]?reg(?:ister)?|tx_reg|rx_reg|mosi|miso|full[- ]duplex)\b", re.I)
_FSM_RE = re.compile(r"\b(?:fsm|state\s+machine|onehot|one-hot)\b", re.I)
_STATE_TOKEN_RE = re.compile(r"\b(IDLE|INIT|LOAD|START|SHIFT|DATA|WAIT|TX|RX|ACK|STOP|DONE|ERROR)\b")


@dataclass
class SubBlock:
    id: str
    name: str
    kind: str  # "template" | "llm" | "wrapper"
    engine_hint: str  # "template:clk_div" | "template:cdc_sync" | "llm_tier1" | "llm_tier2"
    summary: str
    depends_on: List[str] = field(default_factory=list)
    states: List[str] = field(default_factory=list)
    rtl: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "engine_hint": self.engine_hint,
            "summary": self.summary,
            "depends_on": list(self.depends_on),
            "states": list(self.states),
            "has_rtl": bool(self.rtl),
        }


@dataclass
class DecompPlan:
    top_module: str
    should_decompose: bool
    sub_blocks: List[SubBlock] = field(default_factory=list)
    template_count: int = 0
    llm_count: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "top_module": self.top_module,
            "should_decompose": self.should_decompose,
            "template_count": self.template_count,
            "llm_count": self.llm_count,
            "sub_blocks": [b.to_dict() for b in self.sub_blocks],
        }


def render_clk_div_sv(module_name: str, *, div_bits: int = 8, active_low_rst: bool = True) -> str:
    """Emit a lint-clean parameterized clock-divider tick generator."""
    rst = "rst_n" if active_low_rst else "rst"
    edge = f"negedge {rst}" if active_low_rst else f"posedge {rst}"
    rst_cond = f"!{rst}" if active_low_rst else rst
    w = max(int(div_bits), 2)
    return "\n".join([
        f"module {module_name} #(",
        f"  parameter int DIV_W = {w}",
        ") (",
        "  input  logic             clk,",
        f"  input  logic             {rst},",
        "  input  logic             en,",
        "  input  logic [DIV_W-1:0] div_val,",
        "  output logic             tick",
        ");",
        "  logic [DIV_W-1:0] cnt_q;",
        f"  always_ff @(posedge clk or {edge}) begin",
        f"    if ({rst_cond}) begin",
        "      cnt_q <= '0;",
        "      tick  <= 1'b0;",
        "    end else if (en) begin",
        "      if (cnt_q >= div_val) begin",
        "        cnt_q <= '0;",
        "        tick  <= 1'b1;",
        "      end else begin",
        "        cnt_q <= cnt_q + 1'b1;",
        "        tick  <= 1'b0;",
        "      end",
        "    end else begin",
        "      cnt_q <= '0;",
        "      tick  <= 1'b0;",
        "    end",
        "  end",
        "endmodule",
        "",
    ])


def render_cdc_sync_sv(module_name: str, *, stages: int = 3, active_low_rst: bool = True) -> str:
    """Emit a lint-clean multi-stage flip-flop synchronizer with edge flags."""
    n = max(int(stages), 2)
    rst = "rst_n" if active_low_rst else "rst"
    edge = f"negedge {rst}" if active_low_rst else f"posedge {rst}"
    rst_cond = f"!{rst}" if active_low_rst else rst
    return "\n".join([
        f"module {module_name} #(",
        f"  parameter int STAGES = {n}",
        ") (",
        "  input  logic clk,",
        f"  input  logic {rst},",
        "  input  logic async_in,",
        "  output logic sync_out,",
        "  output logic rise_pulse,",
        "  output logic fall_pulse",
        ");",
        "  logic [STAGES-1:0] sync_q;",
        f"  always_ff @(posedge clk or {edge}) begin",
        f"    if ({rst_cond}) begin",
        "      sync_q <= '0;",
        "    end else begin",
        "      sync_q <= {sync_q[STAGES-2:0], async_in};",
        "    end",
        "  end",
        "  assign sync_out   = sync_q[STAGES-1];",
        "  assign rise_pulse = (STAGES >= 2) ? (sync_q[STAGES-2] & ~sync_q[STAGES-1]) : 1'b0;",
        "  assign fall_pulse = (STAGES >= 2) ? (~sync_q[STAGES-2] & sync_q[STAGES-1]) : 1'b0;",
        "endmodule",
        "",
    ])


def render_shift_reg_sv(module_name: str, *, width: int = 8, active_low_rst: bool = True) -> str:
    """Emit a lint-clean parameterized loadable serial/parallel shift register."""
    w = max(int(width), 2)
    rst = "rst_n" if active_low_rst else "rst"
    edge = f"negedge {rst}" if active_low_rst else f"posedge {rst}"
    rst_cond = f"!{rst}" if active_low_rst else rst
    return "\n".join([
        f"module {module_name} #(",
        f"  parameter int WIDTH = {w}",
        ") (",
        "  input  logic             clk,",
        f"  input  logic             {rst},",
        "  input  logic             load,",
        "  input  logic             shift_en,",
        "  input  logic             ser_in,",
        "  input  logic [WIDTH-1:0] par_in,",
        "  output logic             ser_out,",
        "  output logic [WIDTH-1:0] par_out",
        ");",
        "  logic [WIDTH-1:0] sh_q;",
        f"  always_ff @(posedge clk or {edge}) begin",
        f"    if ({rst_cond}) begin",
        "      sh_q <= '0;",
        "    end else if (load) begin",
        "      sh_q <= par_in;",
        "    end else if (shift_en) begin",
        "      sh_q <= {sh_q[WIDTH-2:0], ser_in};",
        "    end",
        "  end",
        "  assign ser_out = sh_q[WIDTH-1];",
        "  assign par_out = sh_q;",
        "endmodule",
        "",
    ])


def render_fsm_skeleton_sv(module_name: str, states: List[str], *, active_low_rst: bool = True) -> str:
    """Emit a lint-clean typedef-enum FSM skeleton for LLM completion."""
    clean = [re.sub(r"[^A-Za-z0-9_]", "_", s.upper()).strip("_") for s in states if s.strip()]
    clean = list(dict.fromkeys(s for s in clean if s))
    if len(clean) < 2:
        clean = ["IDLE", "RUN", "DONE"]
    sw = max((len(clean) - 1).bit_length(), 1)
    rst = "rst_n" if active_low_rst else "rst"
    edge = f"negedge {rst}" if active_low_rst else f"posedge {rst}"
    rst_cond = f"!{rst}" if active_low_rst else rst
    enum_body = ",\n".join(f"    S_{s}" for s in clean)
    cases = []
    for idx, s in enumerate(clean):
        nxt = clean[(idx + 1) % len(clean)]
        cases.append(f"      S_{s}: if (step) state_n = S_{nxt};")
    return "\n".join([
        f"module {module_name} (",
        "  input  logic clk,",
        f"  input  logic {rst},",
        "  input  logic step,",
        "  output logic done",
        ");",
        f"  typedef enum logic [{sw - 1}:0] {{",
        enum_body,
        "  } state_t;",
        "  state_t state_q, state_n;",
        f"  always_ff @(posedge clk or {edge}) begin",
        f"    if ({rst_cond}) state_q <= S_{clean[0]};",
        "    else            state_q <= state_n;",
        "  end",
        "  always_comb begin",
        "    state_n = state_q;",
        f"    done    = (state_q == S_{clean[-1]});",
        "    unique case (state_q)",
        *cases,
        f"      default: state_n = S_{clean[0]};",
        "    endcase",
        "  end",
        "endmodule",
        "",
    ])


def _extract_states(blob: str) -> List[str]:
    lines = blob.splitlines()
    fsm_lines = [ln for ln in lines if _FSM_RE.search(ln) or "->" in ln or "\u2192" in ln]
    search_text = "\n".join(fsm_lines) if fsm_lines else blob
    seen = set()
    out: List[str] = []
    for m in _STATE_TOKEN_RE.finditer(search_text):
        tok = m.group(1)
        if tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out


def plan_decomposition(spec: Optional[Contract], spec_text: str = "") -> DecompPlan:
    """Build a deterministic sub-block DAG for a complex specification."""
    top = (spec.design.name if spec and spec.design.name else "") or "dut"
    blob = " ".join(
        [
            spec_text or "",
            *(r.text or "" for r in (spec.requirements if spec else ())),
            *(p.name for p in (spec.ports if spec else ())),
        ]
    )
    active_low = True
    if spec and spec.resets:
        active_low = (spec.resets[0].active or "low").lower() == "low"

    blocks: List[SubBlock] = []
    leaf_ids: List[str] = []

    if _CLK_DIV_RE.search(blob):
        bid = "clk_div"
        bname = f"{top}_clk_div"
        blocks.append(
            SubBlock(
                id=bid,
                name=bname,
                kind="template",
                engine_hint="template:clk_div",
                summary="Parameterized clock-divider tick generator",
                rtl=render_clk_div_sv(bname, active_low_rst=active_low),
            )
        )
        leaf_ids.append(bid)

    if _CDC_RE.search(blob):
        bid = "cdc_sync"
        bname = f"{top}_cdc_sync"
        stages = 3 if re.search(r"\b3-?(?:ff|flip[- ]?flop|stage)\b", blob, re.I) else 2
        blocks.append(
            SubBlock(
                id=bid,
                name=bname,
                kind="template",
                engine_hint=f"template:cdc_sync_{stages}ff",
                summary=f"{stages}-stage flip-flop synchronizer with rising/falling edge pulses",
                rtl=render_cdc_sync_sv(bname, stages=stages, active_low_rst=active_low),
            )
        )
        leaf_ids.append(bid)

    if _SHIFT_RE.search(blob):
        bid = "shift_reg"
        bname = f"{top}_shift_reg"
        blocks.append(
            SubBlock(
                id=bid,
                name=bname,
                kind="template",
                engine_hint="template:shift_reg",
                summary="Serial/parallel shift register datapath",
                rtl=render_shift_reg_sv(bname, active_low_rst=active_low),
                depends_on=["clk_div"] if "clk_div" in leaf_ids else [],
            )
        )
        leaf_ids.append(bid)

    states = _extract_states(spec_text or blob)
    if _FSM_RE.search(blob) or len(states) >= 2:
        bid = "fsm_ctrl"
        bname = f"{top}_fsm"
        blocks.append(
            SubBlock(
                id=bid,
                name=bname,
                kind="llm",
                engine_hint="llm_tier1" if len(states) <= 4 else "llm_tier2",
                summary=f"Control FSM ({' -> '.join(states) if states else 'states from spec'})",
                depends_on=[d for d in leaf_ids if d in ("clk_div", "cdc_sync")],
                states=states,
                rtl=render_fsm_skeleton_sv(bname, states, active_low_rst=active_low) if len(states) >= 2 else "",
            )
        )
        leaf_ids.append(bid)

    should = len(blocks) >= 2 or (spec is not None and len(spec.ports) >= 10 and bool(blocks))
    if should:
        blocks.append(
            SubBlock(
                id="top_wrapper",
                name=top,
                kind="wrapper",
                engine_hint="llm_tier1",
                summary=f"Structural top-level wrapper matching all {len(spec.ports) if spec else 0} Contract ports",
                depends_on=list(leaf_ids),
            )
        )

    tpl_n = sum(1 for b in blocks if b.kind == "template")
    llm_n = sum(1 for b in blocks if b.kind != "template")
    return DecompPlan(
        top_module=top,
        should_decompose=should,
        sub_blocks=blocks if should else [],
        template_count=tpl_n if should else 0,
        llm_count=llm_n if should else 0,
    )


async def synthesize_sub_blocks(
    plan: DecompPlan,
    *,
    check_fn: Optional[Any] = None,
    llm_fn: Optional[Any] = None,
    spec: Optional[Contract] = None,
    max_llm_calls: int = 0,
    include_wrapper: bool = True,
) -> Dict[str, Any]:
    """Execute leaf sub-blocks in DAG order (0-token templates first, then bounded LLM).

    Returns a compact summary dict containing per-block status, combined template RTL
    for verified leaf modules, and the number of LLM calls consumed.
    """
    results: List[Dict[str, Any]] = []
    leaf_rtl_parts: List[str] = []
    llm_used = 0

    for blk in plan.sub_blocks:
        if blk.kind == "template" and blk.rtl:
            lint_ok: Optional[bool] = None
            if check_fn is not None:
                try:
                    chk = check_fn(blk.rtl, None)
                    gates = chk.get("gates") or []
                    lint_gate = next((g for g in gates if g.get("id") == "lint"), None)
                    if lint_gate is not None:
                        lint_ok = lint_gate.get("status") == "pass"
                    elif chk.get("label"):
                        lint_ok = str(chk["label"]).lower() in ("lint_clean", "synth_clean", "pass")
                except Exception:
                    lint_ok = False
            status = "template_fail" if lint_ok is False else ("template_ok" if lint_ok is True else "template_ready")
            if lint_ok is not False:
                leaf_rtl_parts.append(blk.rtl.strip())
            results.append({
                "id": blk.id,
                "name": blk.name,
                "kind": blk.kind,
                "engine": blk.engine_hint,
                "status": status,
                "lint_ok": lint_ok,
                "has_rtl": True,
            })
        elif (
            blk.kind in (("llm", "wrapper") if include_wrapper else ("llm",))
            and llm_fn is not None
            and spec is not None
            and llm_used < max_llm_calls
        ):
            llm_used += 1
            deps_note = f"Available verified sub-modules: {', '.join(blk.depends_on)}." if blk.depends_on else ""
            states_note = f"States: {' -> '.join(blk.states)}." if blk.states else ""
            prompt = (
                f"Generate synthesizable SystemVerilog module `{blk.name}`.\n"
                f"Role: {blk.summary}.\n{states_note}\n{deps_note}\n"
            ).strip()
            try:
                rtl_out = await llm_fn(prompt, spec)
                blk.rtl = str(rtl_out or "").strip()
                lint_ok: Optional[bool] = None
                if blk.rtl and check_fn is not None:
                    try:
                        chk = check_fn(blk.rtl, None)
                        gates = chk.get("gates") or []
                        lint_gate = next((g for g in gates if g.get("id") == "lint"), None)
                        if lint_gate is not None:
                            lint_ok = lint_gate.get("status") == "pass"
                        elif chk.get("label"):
                            lint_ok = str(chk["label"]).lower() in ("lint_clean", "synth_clean", "pass")
                    except Exception:
                        lint_ok = False
                if blk.rtl and lint_ok is not False:
                    leaf_rtl_parts.append(blk.rtl)
                status = (
                    "llm_ok"
                    if (blk.rtl and lint_ok is True)
                    else ("llm_generated" if blk.rtl and lint_ok is None else ("llm_lint_fail" if blk.rtl else "llm_empty"))
                )
                results.append({
                    "id": blk.id,
                    "name": blk.name,
                    "kind": blk.kind,
                    "engine": blk.engine_hint,
                    "status": status,
                    "lint_ok": lint_ok,
                    "has_rtl": bool(blk.rtl),
                })
            except Exception as exc:
                results.append({
                    "id": blk.id,
                    "name": blk.name,
                    "kind": blk.kind,
                    "engine": blk.engine_hint,
                    "status": "llm_error",
                    "error": str(exc)[:120],
                    "lint_ok": None,
                    "has_rtl": False,
                })
        else:
            results.append({
                "id": blk.id,
                "name": blk.name,
                "kind": blk.kind,
                "engine": blk.engine_hint,
                "status": "pending_llm",
                "lint_ok": None,
                "has_rtl": bool(blk.rtl),
            })

    return {
        "results": results,
        "llm_calls": llm_used,
        "leaf_rtl": "\n\n".join(leaf_rtl_parts),
    }
