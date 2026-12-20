"""Export (broken → repaired) / golden pairs for ChipSutra QLoRA fine-tuning (G8).

Sources:
  - eval_suite/chipsutra_out/*_raw.txt  (LLM first draft)
  - eval_suite/chipsutra_out/*_tb.sv    (post lint/repair)
  - knowledge/golden/*_tb.sv / *_class_sv_tb.sv
  - eval_suite/premium_refs/*_tb.sv

Writes JSONL ready for Unsloth / Axolotl / llama.cpp finetune:
  {"messages":[{"role":"system",...},{"role":"user",...},{"role":"assistant",...}]}

Usage:
  python scripts/export_lora_dataset.py
  python scripts/export_lora_dataset.py --out storage/lora/chipsutra_dv.jsonl
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.layout import EVAL_SUITE_DIR, GOLDEN_DIR, KNOWLEDGE_DIR, shown_path, storage_dir  # noqa: E402

SUITE = EVAL_SUITE_DIR
GOLDEN = GOLDEN_DIR

SYSTEM = (
    "You are ChipSutra-VLSI. Output ONLY SystemVerilog for a Pure SV testbench "
    "(class-based unless the DUT is a bus protocol smoke). Declare every DUT port, "
    "independent golden, always #5 clk=~clk, $dumpfile/$dumpvars/$finish."
)


_MODULE_RE = re.compile(r"^\s*module\s+([A-Za-z_]\w*)", re.M)
_INSTANCE_RE = re.compile(r"^\s*([A-Za-z_]\w*)\s*(?:#\s*\([^;]*?\)\s*)?[A-Za-z_]\w*\s*\(", re.M)


def _rtl_by_module() -> dict:
    """Module name -> RTL text for every eval-suite and golden DUT (eval suite wins)."""
    index: dict = {}
    for folder in (GOLDEN, SUITE / "duts"):
        if not folder.is_dir():
            continue
        for p in sorted(folder.glob("*.sv")):
            if p.stem.endswith("_tb"):
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            for name in _MODULE_RE.findall(text):
                index[name] = text
    return index


def _instantiated_rtl(tb_text: str, rtl_index: dict) -> str | None:
    """RTL of the first known DUT module the testbench instantiates, if any."""
    for name in _INSTANCE_RE.findall(tb_text):
        if name in rtl_index:
            return rtl_index[name]
    return None


def _pair(user: str, assistant: str, tag: str) -> dict:
    return {
        "tag": tag,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": user.strip()},
            {"role": "assistant", "content": assistant.strip()},
        ],
    }


def _focus_system() -> str:
    return (
        "You are ChipSutra-VLSI. Known port shapes are scored by a Python skeleton, not by you. "
        "Answer with skip, unproven, user VIP, or refuse. Do not invent pins, register maps, or burst engines. "
        "A scoreboard updates expected from its own state, never from the DUT output pin."
    )


_PREDICT = {
    "counter": "expected increments when enable is set. Do not read the count pin to compute expected.",
    "fifo": "A queue predicts empty, full, count, and the head word.",
    "mux": "The output follows sel among the data inputs.",
    "alu": "expected is add, sub, and, or of the driven operands.",
    "parity": "expected parity is the XOR of data when valid is set.",
    "apb": "A shadow register: write a word, then read it back. No burst.",
    "axi_lite": "A shadow register on the write and read data channels. No awlen.",
    "ahb": "A shadow memory: write, then read.",
    "axis": "An accepted beat updates the last data. A traffic counter is not the golden.",
    "uart": "The captured byte matches the byte that was applied. Not a full bit-time decode.",
    "spi": "The received byte matches the byte that was shifted in.",
    "i2c": "The latched byte matches the bits that were strobed.",
    "pwm": "A local counter predicts the pulse from duty.",
    "gray": "Each binary bit is the XOR of gray from the MSB down to that bit.",
    "edge": "rise and fall come from the previous din, not from the DUT outputs.",
    "debounce": "clean changes only after noisy has held for the settle count.",
    "shifter": "dout is din shifted by shamt.",
    "cdc": "q is d delayed by two clocks.",
    "wishbone": "A shadow memory on cyc, stb, and we.",
    "avalon": "A shadow memory on address, write, and writedata.",
    "can": "Idle-bus smoke only. Not a full CAN frame scoreboard.",
}


def _policy_rows() -> list:
    path = KNOWLEDGE_DIR / "llm_policy_cards.txt"
    text = path.read_text(encoding="utf-8")
    rows = []
    system = _focus_system()
    for sec in re.split(r"(?m)^##\s+", text)[1:]:
        title, _, body = sec.partition("\n")
        body = body.strip()
        if len(body) < 20:
            continue
        rows.append(
            {
                "tag": f"policy:{title.strip()[:40]}",
                "messages": [
                    {"role": "system", "content": system},
                    {
                        "role": "user",
                        "content": f"ChipSutra rule: {title.strip()}. What should the model do?",
                    },
                    {"role": "assistant", "content": body},
                ],
            }
        )
    return rows


def _predict_rule(protocol: str, mod: dict) -> str:
    ports = mod.get("ports") or []
    names = {str(p.get("name") or "").lower() for p in ports}
    outs = {
        str(p.get("name") or "").lower()
        for p in ports
        if str(p.get("direction") or "").lower() in ("output", "out", "inout")
    }
    if protocol == "gray" and "gray" in outs:
        return "gray is bin XOR (bin shifted right by 1)."
    if protocol == "counter" and not (names & {"enable", "en", "ce"}):
        return "Do not invent an enable pin. Predict only from ports that exist."
    return _PREDICT.get(protocol, "Use the Python detector. Do not copy DUT outputs.")


def _decision_rows() -> list:
    import sys

    sys.path.insert(0, str(ROOT))
    from bench_claim import admit_tb_source
    from dv_planner import classify_dut
    from rtl_ports import extract_modules

    system = _focus_system()
    rows = []
    suite = SUITE
    files = sorted((suite / "duts").glob("*.sv"))
    files += sorted((suite / "negatives").glob("*"))
    axi_burst = """
module axi_burst (
  input wire aclk, input wire aresetn,
  input wire [3:0] awlen, input wire awvalid,
  output wire awready
);
endmodule
"""
    extras = [("axi_burst_example", axi_burst)]
    items = [(p.stem, p.read_text(encoding="utf-8")) for p in files] + extras
    for name, rtl in items:
        claim = admit_tb_source(rtl)
        mods = extract_modules(rtl)
        plan = classify_dut(mods, rtl_text=rtl) if mods else {}
        protocol = plan.get("protocol") or "none"
        tags = plan.get("tags") or []
        if claim.get("action") == "refuse":
            answer = (
                "refuse. No port list, so there is no bench. "
                "Do not invent a module or pins."
            )
            label = "refuse"
        elif "require_user_vip" in tags:
            answer = (
                f"user VIP. protocol={protocol}. Do not generate a pin-level golden "
                "or a burst engine. The user attaches VIP."
            )
            label = "user_vip"
        elif claim.get("label") == "golden":
            rule = _predict_rule(protocol, mods[0] if mods else {})
            only = ""
            if claim.get("first_module_only"):
                only = f" Only {claim.get('benched_module')} is benched."
            answer = (
                f"skip the model. protocol={protocol}. label=golden. "
                f"benched_module={claim.get('benched_module')}.{only} {rule}"
            )
            label = "golden"
        else:
            extra = ""
            if claim.get("first_module_only"):
                extra = f" Only {claim.get('benched_module')} is benched."
            answer = (
                f"unproven. protocol={protocol}. A sim PASS is not functional proof "
                f"until a mutant fails.{extra}"
            )
            label = "unproven"
        rows.append(
            {
                "tag": f"decision:{label}:{name}",
                "messages": [
                    {"role": "system", "content": system},
                    {
                        "role": "user",
                        "content": (
                            "Classify this source for ChipSutra testbench generation. "
                            "Do not write the testbench.\n\n"
                            + rtl.strip()
                        ),
                    },
                    {"role": "assistant", "content": answer},
                ],
            }
        )
    return rows


def write_focus(out: Path) -> int:
    rows = _policy_rows() + _decision_rows()
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    meta = {
        "count": len(rows),
        "out": shown_path(out),
        "purpose": "Policy and classify rows for ChipSutra-VLSI. Not a full testbench corpus. Do not train until the focus set is reviewed and the skeleton gate is still green.",
        "tags": sorted({r["tag"].split(":")[0] for r in rows}),
    }
    (out.parent / "focus_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(json.dumps(meta, indent=2))
    return 0


def _experience_prompt(row: dict) -> str:
    ports = ", ".join(row.get("ports") or [])
    proto = row.get("protocol") or "generic"
    prompt = (row.get("prompt") or "").strip()
    head = (
        f"Generate a Pure SV testbench (NO UVM) for DUT `{row.get('dut') or 'dut'}` "
        f"(protocol {proto}; ports {ports})."
    )
    return head + (f"\n\nUser request: {prompt[:800]}" if prompt else "")


def write_experience(out_dir: Path, *, min_pairs: int | None = None) -> dict:
    """Rows the model earned from real use (storage/learning), three files:

      chipsutra_exp_sft.jsonl   proven finals (sim PASS + golden, or engineer +1)
      chipsutra_exp_repair.jsonl broken→fixed with the tool evidence that drove the fix
      chipsutra_pref.jsonl      {prompt, chosen, rejected}: raw draft vs passing final
    """
    import sys

    sys.path.insert(0, str(ROOT))
    from learning_loop import (
        FINETUNE_MIN_PAIRS,
        experience_path,
        failfix_pairs_path,
        feedback_by_generation,
        iter_jsonl,
        learning_status,
    )

    fb = feedback_by_generation()
    sft: list[dict] = []
    repair: list[dict] = []
    pref: list[dict] = []

    for e in iter_jsonl(experience_path()):
        final = (e.get("final_sv") or "").strip()
        if not final:
            continue
        claim = e.get("claim") or {}
        rating = (fb.get(e.get("generation_id")) or {}).get("rating")
        if rating == -1 or claim.get("vip_required") or e.get("skeleton_fallback"):
            continue
        proven = (e.get("sim_pass") is True and claim.get("label") == "golden") or rating == 1
        user = _experience_prompt(e)
        if proven:
            sft.append(_pair(user, final[:6000], f"exp_final:{e.get('dut')}"))
        raw = (e.get("raw_draft") or "").strip()
        if raw and e.get("sim_pass") is True and re.sub(r"\s+", "", raw) != re.sub(r"\s+", "", final):
            pref.append(
                {
                    "tag": f"pref:{e.get('dut')}",
                    "prompt": user,
                    "chosen": final[:6000],
                    "rejected": raw[:6000],
                    "why": "chosen passed Verilator sim" + (" and mutation" if e.get("kill_rate") else ""),
                }
            )

    for p in iter_jsonl(failfix_pairs_path()):
        before = (p.get("before_sv") or "").strip()
        after = (p.get("after_sv") or "").strip()
        if not before or not after:
            continue
        if p.get("verified") is False:
            continue
        evidence = "\n".join(f"- {x}" for x in (p.get("errors") or [])[:6])
        user = (
            f"Repair this Pure SV testbench for DUT `{p.get('dut') or 'dut'}` "
            f"(protocol {p.get('protocol') or 'generic'}). Tool evidence:\n{evidence or '- (see bench)'}\n\n"
            f"Broken bench:\n{before[:3500]}"
        )
        repair.append(
            _pair(user, after[:6000], f"exp_repair:{p.get('stage')}:{p.get('fixed_by')}:{p.get('dut')}")
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "sft": out_dir / "chipsutra_exp_sft.jsonl",
        "repair": out_dir / "chipsutra_exp_repair.jsonl",
        "pref": out_dir / "chipsutra_pref.jsonl",
    }
    for key, rows in (("sft", sft), ("repair", repair), ("pref", pref)):
        with files[key].open("w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    need = FINETUNE_MIN_PAIRS if min_pairs is None else min_pairs
    pairs = len(repair) + len(pref)
    meta = {
        "sft": len(sft),
        "repair": len(repair),
        "pref": len(pref),
        "pairs": pairs,
        "pairs_needed": need,
        "ready": pairs >= need,
        "dir": shown_path(out_dir),
        "files": {k: shown_path(v) for k, v in files.items()},
        "status": learning_status(),
        "purpose": (
            "Experience rows from real ChipSutra use. Train only when ready=true and "
            "scripts/prove_designs.py is green; keep the skeleton gate as the judge."
        ),
    }
    (out_dir / "experience_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--out",
        type=str,
        default=str(storage_dir() / "lora" / "chipsutra_dv.jsonl"),
    )
    ap.add_argument(
        "--focus",
        action="store_true",
        help="Write policy + classify rows only (the set the model is allowed to learn first)",
    )
    ap.add_argument(
        "--experience",
        action="store_true",
        help="Write SFT/repair/preference rows from storage/learning (what the model earned in real use)",
    )
    args = ap.parse_args()
    if args.experience:
        default_out = str(storage_dir() / "lora" / "chipsutra_dv.jsonl")
        exp_dir = storage_dir() / "lora" if args.out == default_out else Path(args.out)
        meta = write_experience(exp_dir)
        print(json.dumps({k: v for k, v in meta.items() if k != "status"}, indent=2))
        return 0
    if args.focus:
        default_out = str(storage_dir() / "lora" / "chipsutra_dv.jsonl")
        focus_out = (
            ROOT.parent / "models" / "chipsutra-vlsi" / "learning" / "chipsutra_focus.jsonl"
            if args.out == default_out
            else Path(args.out)
        )
        return write_focus(focus_out)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    rows: list[dict] = []

    # 1) raw → repaired pairs from eval suite
    out_dir = SUITE / "chipsutra_out"
    duts = SUITE / "duts"
    if out_dir.is_dir():
        for tb_path in sorted(out_dir.glob("*_tb.sv")):
            name = tb_path.name.replace("_tb.sv", "")
            raw_path = out_dir / f"{name}_raw.txt"
            dut_path = duts / f"{name}.sv"
            if not dut_path.exists():
                continue
            repaired = tb_path.read_text(encoding="utf-8", errors="replace")
            rtl = dut_path.read_text(encoding="utf-8", errors="replace")
            user = f"Generate a Pure SV testbench (NO UVM) for this DUT:\n\n{rtl}"
            if raw_path.exists():
                raw = raw_path.read_text(encoding="utf-8", errors="replace")
                # Only keep pairs where repair changed something material
                if re.sub(r"\s+", "", raw) != re.sub(r"\s+", "", repaired):
                    rows.append(
                        _pair(
                            user + "\n\nRepair this draft into a correct TB:\n" + raw[:3500],
                            repaired[:6000],
                            f"repair:{name}",
                        )
                    )
            rows.append(_pair(user, repaired[:6000], f"final:{name}"))

    # 2) golden + premium refs as clean targets, each paired with the DUT it instantiates
    rtl_index = _rtl_by_module()
    seen_refs: set = set()
    for folder, tag_prefix in ((GOLDEN, "golden"), (SUITE / "premium_refs", "premium")):
        if not folder.is_dir():
            continue
        for p in sorted(folder.glob("*tb*.sv")):
            text = p.read_text(encoding="utf-8", errors="replace")
            key = text.replace("\r\n", "\n").strip()
            if key in seen_refs:
                continue
            seen_refs.add(key)
            stem = p.stem.replace("_tb", "").replace("_smoke_sv", "").replace("_class_sv", "")
            dut = _instantiated_rtl(text, rtl_index)
            user = (
                f"Generate a Pure SV testbench matching this gold style for:\n\n{dut}"
                if dut
                else f"Generate the gold Pure SV testbench for design '{stem}'."
            )
            rows.append(_pair(user, text[:6000], f"{tag_prefix}:{p.name}"))

    # 2b) Ad-hoc repair pairs from storage/sim_* (e.g. mux_4to1 noop SB)
    sim_root = storage_dir()
    if sim_root.is_dir():
        for broken in sorted(sim_root.glob("sim_*/**/*_broken_tb.sv")):
            fixed_path = broken.parent / broken.name.replace("_broken_tb.sv", "_tb.sv")
            dut_path = next(
                (
                    p
                    for p in [
                        SUITE / "duts" / (broken.parent.name.replace("sim_", "") + ".sv"),
                        broken.parent / (broken.parent.name.replace("sim_", "") + ".sv"),
                    ]
                    if p.exists()
                ),
                None,
            )
            if not fixed_path.exists() or not dut_path:
                continue
            raw = broken.read_text(encoding="utf-8", errors="replace")
            fixed = fixed_path.read_text(encoding="utf-8", errors="replace")
            rtl = dut_path.read_text(encoding="utf-8", errors="replace")
            tag = broken.parent.name.replace("sim_", "")
            user = f"Generate a Pure SV testbench (NO UVM) for this DUT:\n\n{rtl}"
            rows.append(
                _pair(
                    user + "\n\nRepair this draft into a correct TB:\n" + raw[:3500],
                    fixed[:6000],
                    f"repair:{tag}",
                )
            )
            rows.append(_pair(user, fixed[:6000], f"final:{tag}"))

    # 3) Fundamentals teaching pairs (must-know SV pillars + layered roles)
    for fund_name, tag_prefix in (
        ("sv_fundamentals_must_know.txt", "fundamentals"),
        ("layered_tb_components.txt", "layered"),
        ("sv_advanced_features_patterns.txt", "advanced"),
        ("sv_plusargs_patterns.txt", "plusargs"),
        ("sv_file_ops_patterns.txt", "fileops"),
        ("sv_tb_example_reg_ctrl.txt", "tb_example"),
        ("sv_tb_example_switch.txt", "tb_example"),
        ("sv_tb_example_adder.txt", "tb_example"),
        ("sv_functions_patterns.txt", "functions"),
        ("oss_eda_lab_flow.txt", "oss_lab"),
        ("sv_quick_refresher.txt", "refresher"),
        ("uvm_basics_intro.txt", "uvm_basics"),
        ("uvm_class_hierarchy.txt", "uvm_hierarchy"),
        ("uvm_installation.txt", "uvm_install"),
        ("uvm_hello.txt", "uvm_hello"),
        ("uvm_class_library.txt", "uvm_lib"),
        ("uvm_first_tb_dut.txt", "uvm_first_tb"),
        ("uvm_object.txt", "uvm_object"),
        ("uvm_transaction.txt", "uvm_txn"),
        ("uvm_component.txt", "uvm_comp"),
        ("uvm_driver.txt", "uvm_driver"),
        ("uvm_monitor.txt", "uvm_monitor"),
        ("uvm_subscriber.txt", "uvm_sub"),
        ("uvm_sequencer.txt", "uvm_sqr"),
        ("uvm_sequence.txt", "uvm_seq"),
        ("uvm_sequence_usage.txt", "uvm_seq_use"),
        ("uvm_scoreboard.txt", "uvm_sb"),
        ("uvm_agent.txt", "uvm_agent"),
        ("uvm_env.txt", "uvm_env"),
        ("uvm_test.txt", "uvm_test"),
        ("uvm_tb_top.txt", "uvm_top"),
        ("uvm_base_classes.txt", "uvm_base"),
        ("uvm_root.txt", "uvm_root"),
        ("uvm_object_pack.txt", "uvm_pack"),
        ("uvm_object_compare.txt", "uvm_compare"),
        ("uvm_object_print.txt", "uvm_print"),
        ("uvm_object_copy.txt", "uvm_copy"),
        ("uvm_utility_field_macros.txt", "uvm_utils"),
        ("uvm_field_macros.txt", "uvm_fields"),
        ("uvm_phases.txt", "uvm_phases"),
        ("uvm_objection.txt", "uvm_objection"),
        ("uvm_user_phases.txt", "uvm_user_phase"),
        ("uvm_factory_override.txt", "uvm_factory"),
        ("uvm_configure_components.txt", "uvm_configure"),
        ("uvm_resource_db.txt", "uvm_resource"),
        ("uvm_config_db.txt", "uvm_config_db"),
        ("uvm_config_db_examples.txt", "uvm_config_ex"),
        ("uvm_tlm.txt", "uvm_tlm"),
        ("uvm_tlm_blocking_put.txt", "uvm_tlm_put"),
        ("uvm_tlm_blocking_get.txt", "uvm_tlm_get"),
        ("uvm_tlm_fifo.txt", "uvm_tlm_fifo"),
        ("uvm_tlm_example.txt", "uvm_tlm_ex"),
        ("uvm_tlm_analysis.txt", "uvm_tlm_ap"),
        ("uvm_tlm_sockets.txt", "uvm_tlm_sock"),
        ("uvm_tlm_decl.txt", "uvm_tlm_decl"),
        ("uvm_tlm_nonblocking_put.txt", "uvm_tlm_nb_put"),
        ("uvm_tlm_port_export_imp.txt", "uvm_tlm_chain"),
        ("uvm_tlm_nonblocking_get.txt", "uvm_tlm_nb_get"),
        ("uvm_sequence_start.txt", "uvm_seq_start"),
        ("uvm_sequence_macros.txt", "uvm_seq_macros"),
        ("uvm_do.txt", "uvm_do"),
        ("uvm_send.txt", "uvm_send"),
        ("uvm_virtual_sequence.txt", "uvm_vseq"),
        ("uvm_virtual_sequencer.txt", "uvm_vseqr"),
        ("uvm_sequence_library.txt", "uvm_seq_lib"),
        ("uvm_sequence_arbitration.txt", "uvm_seq_arb"),
        ("uvm_reporting_classes.txt", "uvm_report"),
        ("uvm_reporting_functions.txt", "uvm_report_fn"),
        ("uvm_printer.txt", "uvm_printer"),
        ("uvm_comparer.txt", "uvm_comparer"),
        ("uvm_callback.txt", "uvm_callback"),
        ("uvm_event.txt", "uvm_event"),
        ("uvm_event_pool.txt", "uvm_event_pool"),
        ("uvm_ral.txt", "uvm_ral"),
        ("uvm_ral_classes.txt", "uvm_ral_cls"),
        ("uvm_ral_env.txt", "uvm_ral_env"),
        ("uvm_ral_connect.txt", "uvm_ral_conn"),
        ("uvm_ral_backdoor.txt", "uvm_ral_bd"),
        ("uvm_ral_example.txt", "uvm_ral_ex"),
        ("uvm_get_next_item.txt", "uvm_gni"),
        ("uvm_transaction_object.txt", "uvm_txn_obj"),
        ("uvm_get_put.txt", "uvm_get_put"),
        ("uvm_hdl_access.txt", "uvm_hdl"),
        ("uvm_singleton.txt", "uvm_singleton"),
        ("uvm_guide_reusable_vip.txt", "uvm_vip_guide"),
        ("uvm_guide_using_vip.txt", "uvm_uvc_guide"),
        ("uvm_tb_example_pattern.txt", "uvm_tb_pat"),
        ("uvm_tb_example1.txt", "uvm_tb_ex1"),
        ("uvm_tb_example2.txt", "uvm_tb_ex2"),
        ("uvm_patterns.txt", "uvm"),
        ("verification_methodologies_curriculum.txt", "methodology"),
        ("protocol_tb_guidance.txt", "proto_guide"),
        ("protocol_vip_axi_lite.txt", "vip_axil"),
        ("protocol_vip_apb.txt", "vip_apb"),
        ("protocol_vip_ahb.txt", "vip_ahb"),
        ("protocol_vip_axis.txt", "vip_axis"),
        ("protocol_vip_serial.txt", "vip_serial"),
        ("protocol_vip_simple.txt", "vip_simple"),
    ):
        fund = KNOWLEDGE_DIR / fund_name
        if not fund.exists():
            continue
        text = fund.read_text(encoding="utf-8", errors="replace")
        sections = re.split(r"(?m)^##\s+", text)
        for sec in sections[1:]:
            title, _, body = sec.partition("\n")
            body = body.strip()
            if len(body) < 40:
                continue
            rows.append(
                _pair(
                    f"Teach ChipSutra the SystemVerilog topic: {title.strip()}\n"
                    "Give the must-know rules for generating Pure SV testbenches.",
                    f"## {title.strip()}\n{body[:3500]}",
                    f"{tag_prefix}:{title.strip()[:40]}",
                )
            )

    with out.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    meta = {
        "count": len(rows),
        "out": shown_path(out),
        "tags": sorted({r["tag"].split(":")[0] for r in rows}),
    }
    (out.parent / "dataset_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(json.dumps(meta, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
