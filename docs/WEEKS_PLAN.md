# ChipSutra — six-week improvement plan

**Reviewed:** 26 Sep 2026.  
**Product:** verification copilot. Known blocks get a skeleton bench. Unknown blocks get a model bench that must be labeled. Verilator runs Pure SystemVerilog. UVM is a vendor export.

This plan does not add a new EDA tool. It makes automatic testbench generation measurable, then honest, then faster.

## What is true now

- Port-matched goldens skip the model: counter, FIFO, mux, parity, ALU, APB, AXI-Lite, AHB, SPI, UART, I2C, PWM, debounce, shifter, gray, edge, sync flop, stream.
- Twenty-one RTL files sit in `backend/scripts/eval_suite/duts/`, with reference benches in `premium_refs/`. Unit tests lint most of the generated class benches. They do not sim them.
- `backend/scripts/check_verify_gate.py` can sim four names (`counter_en`, `sync_fifo8`, `sample_parity`, `mux2_8`) only when `chipsutra_out/` already has a bench.
- A specification with no RTL returns HTTP 400 on testbench Generate. The first parsed module is the one that gets a bench.
- An unknown protocol can still print PASS. That is smoke, not a functional proof.
- Formal auto-properties exist in the working tree (`backend/formal_props.py`). Unmapped requirements stay comments.
- Ratings, sim failures, and engineer corrections now feed the next prompt via exemplar memory (`backend/exemplar_memory.py`) and `storage/learning/`. The model is still a prompted Qwen coder; QLoRA stays offline until ~200 fail→fix pairs and a green `prove_designs.py` gate.

## Week 1 — Prove the 21 designs

One command, LLM off, for every file in `eval_suite/duts/`:

1. Render the skeleton bench.
2. Verilator compile (Eval0).
3. Sim on the real RTL and require PASS (Eval1).
4. Flip one operator in the DUT. The same bench must fail.

Add three designs to that folder:

- Unknown module with no golden. Sim may pass. The report must say **unproven**.
- Two modules in one file. The report must name the first module.
- Spec text with no port list. Generate must refuse.

**Done when** the command prints those three scores for all 21, and the three negative cases match the expected label.

Command: `python scripts/prove_designs.py` from `backend/`. Report: `scripts/eval_suite/reports/week1.json`.

Status (27 Sep 2026): 21/21 designs compile, sim-PASS, and kill one mutant. Negatives: `unknown_box` is unproven, `two_mods` benches `alpha` only, `no_ports.txt` is refused.

## Week 2 — Say what the bench is

- Show **unproven** in Generate when no golden matched, including when the log says PASS.
- A spec that lists clock, reset, and ports uses the same skeleton as RTL. A spec with no port list stays a refusal. Both paths fill one IR (ports, clock, reset, protocol). Register fields appear only when the user supplied them.
- The result names which module was benched.
- README and `docs/SUPPORTED_FEATURES.md` match this: Pure SV sims; UVM does not run on Verilator; block and IP are the supported scope.

**Done when** the week-1 command is still green and the three negative cases show the same labels in the UI.

Status (25 Oct 2026): done. Learning loops (same day): every Generate writes `storage/learning/experience.jsonl`; Verilator/sim/human repairs write fail→fix pairs; proven benches + recurring failures are injected into the next testbench prompt; `GET /api/learning/status` + Reports "Model learning" panel; `export_lora_dataset.py --experience` + `scripts/learning_cycle.py` refresh `MODEL_CARD.md`. QLoRA still waits on the pair threshold.
- `bench_claim.admit_tb_source(text, prompt)` is the one intake. RTL → `extract_modules`; otherwise `spec_ir` ports (bullets, `name: input, 8-bit`, markdown tables, same-line prose) → the same module dict. `.pdf` (pypdf) and `.docx` (zip XML) are text-extracted at upload.
- `/api/generate/stream` emits `claim` on `meta`, a `claim` progress line, `learning.claim` + `done.claim`, and stores it on the generation. The UI shows a golden/amber badge, an amber "unproven" note even when the log says PASS, and a spec note.
- A spec bench is compiled against `dut_stub_sv` (outputs tied to 0) and the sim gate is skipped (`sim_gate=skipped_no_rtl`); the label says `from spec`.
- New refusals with reasons: `vhdl_not_supported`, `interface_ports_unsupported`, `unsupported_port_type` (unpacked arrays). AXI4-burst / coherent / high-speed port sets can no longer come out golden (`module_needs_user_vip`).
- Generic unproven benches no longer assert an invented post-reset zero (observed + X-check only); clockless unproven DUTs use the combo-safe renderer (drive via module nets).
- Found and fixed on the way: the closed-loop sim/mutation only ran when the first Verilator lint *failed*; it now runs on the lint-OK path too, so a clean bench gets `sim_pass`/`mutation` instead of silence. UI "Class-based" now sends `gen_mode=auto` (golden skeleton when matched; model otherwise) instead of forcing the LLM.
- Gate: `python scripts/prove_designs.py` → 21/21 designs, 10/10 styles (1995, 2001 sync reset, params, typedefs, multi-clock, inout, generate, FSM, wrapper, AXI4 burst), 4/4 specs, 7/7 negatives.

## Week 3 — Cut prefill

- `num_ctx` 4096 on testbench calls.
- One short counter example in the Modelfile. Protocol goldens injected by the app only when the planner tags that protocol.
- `repeat_penalty` near 1.05.
- Record skeleton seconds vs model seconds on the 21 DUTs.

**Done when** a known DUT still sim-passes with the model skipped, and an unknown DUT’s first token is timed against the old prompt.

Status (2 Nov 2026): done on the app path; v1.8.1 slims the contract. Testbench Ollama calls use `num_ctx=4096` and `repeat_penalty=1.05`. Protocol goldens are injected only when the planner tags a bus (`inject_protocol_golden`). Modelfile.3b / 7b / 14b share one layered counter few-shot (no compact-vs-layered split). Unknown/unproven Generate gets `TESTBENCH_RULES_SLIM` + staged scenarios, not the SCALE/chiplet essay. Model-quality lane: `python scripts/eval_model_lane.py` (add `--live` when Ollama is up). Recreate the Ollama tags to pick up baked few-shots; request options override ctx/penalty without a recreate.

## Week 4 — Unknown DUT in stages

For a DUT with no golden only:

1. Write the scenario list.
2. Write the driver.
3. Write the checker.
4. Reject the driver if a scenario is missing.

The checker updates expected state from expected state, not from the DUT pin. Known shapes still skip the model.

**Done when** a dropped scenario fails the gate, and week 1’s 21 still pass on the skeleton path.

Status (2 Nov 2026): done. `tb_staged.py` plans reset / idle / random / mid-reset / enable-held / combo walks, stamps `// scenario: <id>` on unproven benches, and fails `assert_driver_covers_scenarios` if a tag is missing or `expected` is copied from a DUT pin. Known goldens are not stamped. Promote (same day): `POST /generations/{id}/promote` + UI **promote if it kills** — a human-approved unproven bench joins `storage/learning/promoted_goldens.jsonl` only after sim PASS and one mutant kill. The next Generate for that port signature emits the saved TB. Built-in detectors still win.

## Week 5 — Formal and coverage on the same DUT

- Save auto properties next to the bench. Run SymbiYosys when it is installed. Do not emit `1'b1` asserts.
- Take a coverage-hole sequence, compile it back into the bench, and re-sim.
- Combo DUTs with no clock do not get an invented clock.

**Done when** one eval DUT shows bench PASS, a killed mutant, and a formal result or an explicit “tool missing” line.

## Week 6 — Remember this project

- A sim fail or a weak rating on this project is included in the next Generate prompt.
- Export fail-to-fix rows. Do not train.
- QLoRA waits until about 200 rows exist and week 1 has not regressed.

**Done when** a second Generate on the same project can show the previous failure in the prompt, and the week-1 scores are unchanged.

## Not in these six weeks

- A new foundation model.
- Rewriting skeletons into Jinja. Jinja may stamp the shell later. The scoreboard stays Python.
- A UVM topology agent plus VCS, Xcelium, or Questa as the proof loop. See `docs/LEARNING_PLAN.md` §10. The same IR can emit a UVM export. Verilator still proves the Pure SystemVerilog bench.
- LlamaIndex. PDF text goes through pypdf into `spec_ir.py` only after week 2’s spec path works on text.
- Icarus as the class-SystemVerilog runner.
- Vendor simulators.
- Starting the GCE VM. Production cutover stays blocked on billing and Atlas.
- Scheme filings. See `docs/INDIA_SEMICONDUCTOR_FUNDING.md`.
