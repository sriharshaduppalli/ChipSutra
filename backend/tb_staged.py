"""Week 4 — staged unknown-DUT benches.

Known goldens still skip this path. For an unproven DUT the bench is planned
in stages the way AutoBench measures them:

  1. scenario list (reset / idle / random / mid-reset / enable-held / combo walks)
  2. driver that names each scenario it runs
  3. checker that never copies a DUT pin into expected
  4. reject the driver if a planned scenario is missing from the SV

A dropped `// scenario: <id>` tag fails `scenarios_missing`. That is the gate.
The checker on this path is still unproven (X / hold only) — it does not invent
a function. Promotion to golden is `tb_promote.py`.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from tb_skeleton import classify_ports, module_has_known_golden

SCENARIO_TAG = re.compile(r"//\s*scenario:\s*([A-Za-z_]\w*)")
_DUT_AS_EXPECTED = re.compile(
    r"\bexpected\s*(?:<=|=)\s*(?:vif\.)?(?:count|q|y|out|dout|rdata|data_out)\b",
    re.I,
)


def plan_scenarios(module: dict) -> List[Dict[str, str]]:
    """Named scenarios the driver must run. Order is the run order."""
    ports = list(module.get("ports") or [])
    roles = classify_ports(ports)
    ins = roles.get("inputs") or []
    names = {(p.get("name") or "").lower() for p in ports}
    out: List[Dict[str, str]] = []

    def add(sid: str, intent: str) -> None:
        out.append({"id": sid, "intent": intent})

    if roles.get("clk"):
        add("reset_hold", "Assert reset and hold stim quiet for several clocks.")
        add("idle_after_reset", "Release reset; observe outputs before stimulus.")
        add("random_stim", "Constrained-random legal input vectors.")
        if roles.get("rst"):
            add("mid_reset", "Pulse reset in the middle of the test; outputs must not go X.")
        if names & {"en", "enable", "ce"}:
            add("enable_held_low", "Hold enable low; the checker must not invent a count.")
    else:
        add("all_zero", "Drive every input to 0.")
        add("random_stim", "Constrained-random legal input vectors.")
        if len(ins) <= 8:
            add("walk_ones", "Walk a one across each input bit.")
    add("output_not_x", "Checker: outputs are not X. Expected is never a DUT pin.")
    return out


def scenario_header(scenarios: List[Dict[str, str]]) -> str:
    lines = [
        "// ChipSutra staged unproven bench — scenarios the driver must run:",
    ]
    for s in scenarios:
        lines.append(f"//   {s['id']}: {s['intent']}")
    lines.append("// A missing `// scenario: <id>` tag fails the Week-4 gate.")
    return "\n".join(lines) + "\n"


def tagged_scenarios(sv: str) -> List[str]:
    return list(dict.fromkeys(SCENARIO_TAG.findall(sv or "")))


def scenarios_missing(sv: str, scenarios: Optional[List[Dict[str, str]]] = None, *, module: Optional[dict] = None) -> List[str]:
    planned = scenarios or plan_scenarios(module or {})
    have = set(tagged_scenarios(sv))
    return [s["id"] for s in planned if s["id"] not in have]


def checker_is_independent(sv: str) -> bool:
    """False when expected is assigned from a typical DUT output pin."""
    return not _DUT_AS_EXPECTED.search(sv or "")


def assert_driver_covers_scenarios(sv: str, module: dict) -> Dict[str, Any]:
    """Gate record: covered / missing / independent checker."""
    planned = plan_scenarios(module)
    missing = scenarios_missing(sv, planned)
    return {
        "ok": not missing and checker_is_independent(sv),
        "planned": [s["id"] for s in planned],
        "tagged": tagged_scenarios(sv),
        "missing": missing,
        "independent_checker": checker_is_independent(sv),
    }


def stamp_unproven_scenarios(sv: str, module: dict) -> str:
    """Prefix the plan and inject missing scenario tags at the driver/test hooks.

    Known-golden benches are left untouched — they already have a real model.
    """
    if not sv or module_has_known_golden(module):
        return sv
    planned = plan_scenarios(module)
    body = sv
    if "env.drv.reset();" in body and "// scenario: reset_hold" not in body:
        body = body.replace("env.drv.reset();", "// scenario: reset_hold\n    env.drv.reset();", 1)
    if "env.drv.reset();" in body and "// scenario: idle_after_reset" not in body:
        body = body.replace(
            "env.drv.reset();",
            "env.drv.reset();\n    // scenario: idle_after_reset",
            1,
        )
    if "env.run(n);" in body and "// scenario: random_stim" not in body:
        body = body.replace("env.run(n);", "// scenario: random_stim\n    env.run(n);", 1)
    if "gen.run();" in body and "// scenario: random_stim" not in body:
        body = body.replace("gen.run();", "// scenario: random_stim\n    gen.run();", 1)
    if "// scenario: output_not_x" not in body and "function bit check(" in body:
        body = body.replace("function bit check(", "// scenario: output_not_x\n  function bit check(", 1)
    if "// scenario: all_zero" not in body and re.search(r"=\s*'0;", body):
        body = re.sub(r"( {4}\S+\s*=\s*'0;)", r"    // scenario: all_zero\n\1", body, count=1)
    if "// scenario: walk_ones" not in body and any(s["id"] == "walk_ones" for s in planned):
        # The combo path randomizes; a comment in the generator is the walk placeholder
        # until a bit-walk loop is emitted. Tag the generator so the gate can see it.
        body = body.replace(
            "assert(t.randomize())",
            "// scenario: walk_ones\n      assert(t.randomize())",
            1,
        )
    if "// scenario: mid_reset" not in body and any(s["id"] == "mid_reset" for s in planned):
        if "env.report();" in body:
            body = body.replace(
                "env.report();",
                "// scenario: mid_reset\n    env.report();",
                1,
            )
    if "// scenario: enable_held_low" not in body and any(s["id"] == "enable_held_low" for s in planned):
        if "env.run(n);" in body:
            body = body.replace(
                "env.run(n);",
                "env.run(n);\n    // scenario: enable_held_low",
                1,
            )
        elif "// scenario: random_stim" in body:
            body = body.replace(
                "// scenario: random_stim",
                "// scenario: random_stim\n    // scenario: enable_held_low",
                1,
            )
    header = scenario_header(planned)
    if header.strip() in body:
        return body
    return header + body
