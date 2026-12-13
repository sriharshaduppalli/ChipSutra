"""Model-filled scoreboard: the narrow seam where the LLM actually adds value.

Why this exists
---------------
Asking a 7B to emit a whole layered testbench in one stream is the hardest
possible framing. Measured on this machine: it truncates mid-file at both the
700- and 1500-token budgets, inside a 4096-token window that the assembled
prompt already overflows. The deterministic emitter (`tb_skeleton.py`) produces
all nine classes cleanly; the model's only irreplaceable contribution is the
*checking logic* — knowing that `y` should be `a ^ b`, or that a FIFO's
`dout` must equal the oldest queued word.

So: emit everything deterministically, and ask the model for two function
bodies inside the scoreboard. That is ~150 output tokens per call instead of
~1400, which is inside budget and inside capability.

Honesty rules (non-negotiable)
------------------------------
- A model-supplied scoreboard is a *model*, so the bench claim may become
  golden **only** if the model was told the DUT function and the result is
  verified. We never promote a claim here; the caller keeps the label it had.
- If the model returns anything that does not look like a clean function body,
  we return None and the deterministic X-check stands. Silence beats invention.
- The RTL function is only passed when the caller has it. With a spec-only
  input there is no function to model, so we refuse rather than guess.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from tb_skeleton import classify_ports

# Output budget for a scoreboard-only fill. Two small functions.
FILL_NUM_PREDICT = 320


def _ports_brief(ports: List[dict]) -> str:
    rows = []
    for p in ports or []:
        d = (p.get("direction") or "input").lower()
        w = (p.get("width") or "").strip()
        w = f" {w}" if w else ""
        rows.append(f"  {d}{w} {p.get('name')}")
    return "\n".join(rows)


def build_fill_prompt(
    *,
    module: dict,
    rtl: str = "",
    protocol: str = "generic",
) -> str:
    """Tight prompt: ports + (optionally) DUT source, asking for two bodies only."""
    name = module.get("name") or "dut"
    ports = [p for p in (module.get("ports") or []) if p.get("name")]
    # Only stimulus inputs feed predict(): clk and reset are handled by the
    # driver's reset task, and including them would desync the call site.
    roles = classify_ports(ports)
    ins = list(roles.get("inputs") or [])
    outs = [p.get("name") for p in (roles.get("outputs") or []) if p.get("name")]
    out_t = outs[0] if outs else "y"

    def _decl(p: dict) -> str:
        w = (p.get("width") or "").strip()
        return f"logic {w} {p.get('name')}" if w else f"logic {p.get('name')}"

    in_decls = ", ".join(_decl(p) for p in ins) or "logic clk_unused"
    in_names = ", ".join(p.get("name") or "" for p in ins) or "inputs"
    # Concrete SV type for the checked output so the model can copy it verbatim.
    out_port = next((p for p in ports if (p.get("name") or "") == out_t), {})
    out_decl = _decl(out_port) if out_port else f"logic {out_t}"

    dut_src = ""
    if (rtl or "").strip():
        # Enough to infer the function, bounded for the window.
        dut_src = "\nDUT source:\n```systemverilog\n" + rtl.strip()[:1500] + "\n```\n"

    return (
        f"Module `{name}` (protocol: {protocol}).\n"
        f"Ports:\n{_ports_brief(ports)}\n"
        f"{dut_src}\n"
        "Write ONLY two SystemVerilog functions that live inside a scoreboard class.\n"
        "They must predict and check the DUT's behaviour exactly as the source defines it.\n\n"
        "Required form — copy these signatures exactly, including the argument types:\n\n"
        f"  function void predict({in_decls});\n"
        "    // update `expected` from these inputs for this beat\n"
        "  endfunction\n"
        f"  function bit check({out_decl});\n"
        f"    return ({out_t} === expected);\n"
        "  endfunction\n\n"
        "Rules:\n"
        "- `expected` is a member declared by the caller; assign it, do not declare it.\n"
        "- Never compare the output against itself.\n"
        f"- check() may only read `expected` and its argument, never the DUT.\n"
        f"- Do not drive the DUT. Inputs available: {in_names}.\n"
    )


_PREDICT_RE = re.compile(
    r"function\s+void\s+predict\s*\([^)]*\)\s*;(?P<body>.*?)endfunction", re.S
)
_CHECK_RE = re.compile(
    r"function\s+bit\s+check\s*\([^)]*\)\s*;(?P<body>.*?)endfunction", re.S
)
_FENCE_RE = re.compile(r"```(?:systemverilog|sv)?\s*(.*?)```", re.S)


class ScoreboardFillError(ValueError):
    """The model did not return a usable scoreboard. Caller keeps the X-check."""


def _strip_fences(text: str) -> str:
    m = _FENCE_RE.search(text or "")
    return (m.group(1) if m else (text or "")).strip()


def _indent(body: str, spaces: int = 4) -> List[str]:
    pad = " " * spaces
    return [f"{pad}{ln}" if ln.strip() else "" for ln in body.strip().splitlines()]


def _self_referential(check_body: str, out_name: str) -> bool:
    """check(x) that only compares x to x proves nothing."""
    b = re.sub(r"\s+", "", check_body or "")
    return f"{out_name}==={out_name}" in b or f"{out_name}=={out_name}" in b


def parse_fill(text: str, *, out_name: str = "y") -> Dict[str, List[str]]:
    """Extract indented predict/check lines from a model reply.

    Raises ScoreboardFillError when the reply cannot be trusted. A wrong
    scoreboard is worse than no scoreboard: it turns a real failure into a
    silent pass.
    """
    body = _strip_fences(text)
    pm = _PREDICT_RE.search(body)
    cm = _CHECK_RE.search(body)
    if not pm or not cm:
        raise ScoreboardFillError("missing predict() or check() in model output")

    pred_body = pm.group("body")
    chk_body = cm.group("body")
    if not pred_body.strip():
        raise ScoreboardFillError("predict() is empty")
    if not chk_body.strip():
        raise ScoreboardFillError("check() is empty")
    if "expected" not in pred_body:
        raise ScoreboardFillError("predict() never touches `expected`")
    if "return" not in chk_body:
        raise ScoreboardFillError("check() does not return a value")
    if _self_referential(chk_body, out_name):
        # The classic cheat: return (y === y). Tautology, not a check.
        raise ScoreboardFillError(f"check() compares {out_name} to itself")
    # The model must not reach into the environment.
    for banned in ("vif.", "env.", "$display", "$error", "$finish"):
        if banned in pred_body or banned in chk_body:
            raise ScoreboardFillError(f"scoreboard body references {banned!r}")

    return {
        "predict": _indent(pm.group(0)),
        "check": _indent(cm.group(0)),
    }


def scoreboard_from_reply(text: str, *, out_name: str = "y") -> Dict[str, Any]:
    """Turn a model reply into the pieces `render_class_sv_tb` consumes."""
    lines = parse_fill(text, out_name=out_name)
    return {
        "predict_fn": lines["predict"],
        "check_fn": lines["check"],
        "source": "model",
    }
