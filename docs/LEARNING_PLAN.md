# ChipSutra learning plan — speed, accuracy, efficiency

**Purpose:** what to study so automatic testbench generation gets faster and more correct.  
**How to use:** paste your links under **Your references** for each topic. Do not start a new base model.  
**Product fact:** [ChipSutra-VLSI](https://github.com/sriharshaduppalli/ChipSutra-VLSI-LLM) is a system prompt on Qwen2.5-Coder. Accurate benches come from port-matched skeletons in `backend/tb_skeleton.py`. The model is the fallback.

Order is fixed. Later topics waste time if earlier ones are skipped.

---

## 0. Outcome we are learning toward

| Goal | Done when |
|------|-----------|
| Accuracy | Known port shapes skip the LLM and sim-PASS with a real scoreboard. Unknown shapes get a layered bench labeled **unproven**. |
| Speed | A known DUT returns in seconds (skeleton). An unknown DUT’s first model token arrives without an 8k-token prefill. |
| Efficiency | One short system prompt. Few-shots injected only for the detected protocol. One repair pass, fed by the Verilator log. |

---

## 1. SystemVerilog testbench mechanics

**Why:** the skeleton, not the 3B model, is the accurate generator. You need to read a scoreboard and say whether it is independent.

**Learn**

- `module` port maps, widths, parameters (`#(.WIDTH(8))`).
- Clock and reset: `always #5 clk = ~clk`, active-low vs active-high, one settle edge after reset.
- Class-based Pure SV: transaction, constraint, generator, driver, monitor, scoreboard, env, test. No `uvm_*` on this path.
- Independent golden: `expected = expected + 1` is legal; `expected = count + 1` is not.
- FIFO queue golden (`q[$]`, `push_back` / `pop_front`) and AXI-Lite / APB handshake order.
- What Verilator will not run: UVM, some assertions, delays without `--timing`.

**ChipSutra files:** `backend/tb_skeleton.py`, `backend/tb_dut_goldens.py`, `backend/tb_class_lint.py`, `models/chipsutra-vlsi/Modelfile.3b` / `7b` / `14b` (one layered counter few-shot).

**Your references**

- Jinja2 — stamp the **structural shell** only (module, clock, port map, class names). The scoreboard `predict` stays Python in `tb_skeleton.py` / `tb_dut_goldens.py`, because that is the part that must match the DUT.
- Do not use Jinja to emit default UVM. Verilator will not run it. UVM shells stay behind `tb_methodology=uvm`.

**Practice:** take `scripts/eval_suite/duts/counter_en.sv` and write the predict/check by hand before reading the generated bench.

---

## 2. When the generator must refuse or label “unproven”

**Why:** “any spec / any design” fails today because a spec with no RTL is rejected, and an unknown protocol still looks like a passing bench.

**Learn**

- Parse a module header (ANSI and legacy Verilog). Know what the regex cannot do (VHDL, `` `include `` only, encrypted RTL).
- Spec checklist: clock, reset polarity, I/O list. No port list → no bench.
- VIP boundary: AXI4 burst, ACE, CHI, PCIe, CXL, DDR, USB, MIPI → user VIP, no invented pins.
- Difference between smoke (no X, clock toggles) and a functional scoreboard.

**ChipSutra files:** `backend/rtl_ports.py`, `backend/dv_planner.py` (`classify_dut`, `require_user_vip`), `backend/spec_checklist.py`, `backend/spec_ir.py`.

**Your references**

- pypdf (PyPDF) — extract text from a specification PDF, then run the existing `spec_ir.py` checklist (clock, reset, I/O). Chunk the PDF so only those pages enter the prompt.
- LlamaIndex — optional later index over many manuals. Do not add it until pypdf → spec IR → skeleton works on one PDF. It duplicates `backend/rag.py` if used as a second framework.

**Practice:** classify five DUTs as Band A (known golden), Band B (unproven smoke), or refuse.

---

## 3. Ollama runtime — where the minutes go

**Why:** on CPU, time is prompt prefill. `num_ctx 8192` plus five baked-in `MESSAGE` pairs plus ChipSutra’s second prompt and RAG is the slow path.

**Learn**

- Prefill vs decode. Why a shorter prompt beats a faster sampler.
- Ollama `PARAMETER`: `num_ctx`, `temperature`, `repeat_penalty`, `num_predict`.
- `repeat_penalty` around 1.18 hurts code (repeated port names and `@(posedge clk)`). Prefer ~1.05.
- `keep_alive` so the 7B stays resident.
- Quantization (Q4/Q5) and when a GPU only speeds prefill.
- Stop sequences so the model does not write an essay after `endmodule`.

**ChipSutra files:** `models/chipsutra-vlsi/Modelfile.3b`, `backend/llm_provider.py`, `backend/generation_rules.py` (`num_predict_for_module`).

**Targets**

- `num_ctx` 4096 for testbench calls.
- Model few-shot: one short counter example only.
- Protocol goldens injected by the app only when the planner tags that protocol.

**Your references**

- Verilator — already integrated in Python (`backend/dv_verify.py`), including Windows. Study its flags (`--timing`, `--binary`, `--assert`), not a new Bash wrapper.
- Icarus Verilog — already selectable as `CHIPSUTRA_SIM_ADAPTER=iverilog` for Verilog-2012 lint. It is not the runner for class-based SystemVerilog benches.
- Bash wrappers — Linux lab scripts only. ChipSutra’s app path stays Python so Windows and Docker keep one caller.

**Practice:** time one Generate with the current 3B tag, then again after cutting the Modelfile `MESSAGE` block. Record seconds to first token and total seconds.

---

## 4. Prompt and RAG hygiene

**Why:** the model is taught the same rules twice (Modelfile and `generation_rules.py`) and then handed a 4,000-character RTL slice. The real ports lose.

**Learn**

- One system prompt: exact ports, class Pure SV by default, real constraint, independent predict, one PASS/FAIL, no invented VIP.
- Retrieval: top-k chunks that match the protocol, not the whole UVM textbook.
- Few-shot selection: counter skeleton is the default; FIFO / AXI-Lite / APB text only if ports match.
- What not to put in the system prompt: SoC, chiplet, DFT, UPF, “prefer synthesizable RTL” on a testbench call.

**ChipSutra files:** `backend/generation_rules.py`, `backend/rag.py`, `backend/knowledge/`, [ChipSutra-VLSI-LLM prompts](https://github.com/sriharshaduppalli/ChipSutra-VLSI-LLM).

**Your references**

- 

**Practice:** diff a Generate request log. Unknown/unproven must use `TESTBENCH_RULES_SLIM` (no SCALE/chiplet essay). Named protocols keep the full HARD RULES.

---

## 5. Proof loop — lint, sim, mutation

**Why:** a model change is real only if the eval suite does not regress. Style bugs (undeclared `logic`, `{ 1; }`, missing reset check) are what a later LoRA is allowed to fix.

**Learn**

- Verilator lint vs `verilator --binary --timing` sim. PASS means the TB printed PASS, not that the DUT is correct.
- Mutation: flip an operator in the DUT; a real scoreboard must fail.
- Repair budget: mechanical fix first, one LLM pass with the compiler error text, then stop.

**ChipSutra files:** `backend/dv_verify.py`, `backend/tb_llm_repair.py`, `backend/scripts/run_nightly_bench.py`, `backend/scripts/eval_suite/`.

**Your references**

- [AutoBench](https://github.com/AutoBench/AutoBench) and [the paper](https://arxiv.org/html/2407.03891v2) — Eval0 / Eval1 / Eval2 / Eval2b. Full mapping in §9.
- A PASS on golden RTL (their Eval1) is not enough. A checker that never looks at the pins also passes Eval1. Mutation against an independent expected value is the check that counts.

**Practice:** run the nightly bench with `--skip-llm` on the skeleton path and list which DUTs are Band A.

---

## 6. Fine-tune the model you have (after 1–5)

**Why:** QLoRA on Qwen2.5-Coder-7B fixes repeated style mistakes. It does not create a golden for a new IP. Do this only after skeletons and the slim prompt are in place.

**Loops that are live today (no GPU)**

| Loop | What happens |
|------|----------------|
| Experience log | Every testbench Generate writes `storage/learning/experience.jsonl` (ports, protocol, claim, first draft, final bench, lint, sim, mutation). |
| Fail→fix pairs | Mechanical / model / closed-loop / human corrections write `storage/learning/failfix_pairs.jsonl`. |
| Exemplar memory | Proven benches (sim PASS + golden, or engineer +1) are retrieved into the next prompt for the same DUT class. Recurring failure categories become "Avoid:" lines. |
| Engineer correction | Edit the generated bench, click **teach my fix**. The pair is the strongest signal. |
| Promote unproven → golden | **promote if it kills** (`POST /generations/{id}/promote`). Sim PASS plus one mutant kill writes `storage/learning/promoted_goldens.jsonl`; the next Generate for that port signature skips the model. Built-in detectors still win. |
| Feedback | Thumbs up/down steer exemplar selection (`/generations/{id}/feedback`). |

**QLoRA (offline, later)**

- Dataset row = system + user (RTL ports + rules) + assistant (bench that passed sim).
- Sources: `python scripts/export_lora_dataset.py --experience` (SFT + repair + preference pairs from the experience log). Open DUTs only. No customer RTL.
- Cycle: `python scripts/learning_cycle.py --gate --messages` → refresh `MODEL_CARD.md` and Modelfile MESSAGE candidates. Train only when `experience_meta.ready` is true and `prove_designs.py` is green.
- QLoRA: rank 16, short run (1–2 epochs), merge to GGUF, `ollama create chipsutra-vlsi:7b-ft`.
- Accept the tag only if the nightly bench is no worse than the current 7B.

**ChipSutra files:** `backend/learning_loop.py`, `backend/exemplar_memory.py`, `backend/scripts/export_lora_dataset.py`, `backend/scripts/learning_cycle.py`, `models/chipsutra-vlsi/LORA.md`, `GET /api/learning/status`, [FINE_TUNING.md](https://github.com/sriharshaduppalli/ChipSutra-VLSI-LLM/blob/master/docs/FINE_TUNING.md).

**Gate:** at least ~200 fail→fix / preference pairs and ~300 experiences before the first GPU job. Until then, exemplar memory is the learning loop.

**Your references**

- Focus set: `python scripts/export_lora_dataset.py --focus` writes `models/chipsutra-vlsi/learning/chipsutra_focus.jsonl`. Policy cards plus one classify row per eval design. Review this before any QLoRA. The large UVM textbook export is a later corpus.
- Experience export: `python scripts/export_lora_dataset.py --experience` → `storage/lora/chipsutra_exp_sft.jsonl`, `chipsutra_exp_repair.jsonl`, `chipsutra_pref.jsonl`.

---

## 7. Spec → ports → the same bench

**Why:** this is the missing “generic” feature. Study it last so the spec path reuses Band A detectors instead of a second LLM.

**Learn**

- Pull clock, reset, and `input`/`output` lines out of a text spec (`spec_ir.py`).
- If that list matches a detector, call the skeleton. If not, emit the unproven layered bench and say so.
- Do not generate a DUT from a vague paragraph and then a bench for the invented pins.

**ChipSutra files:** `backend/spec_ir.py`, `backend/spec_checklist.py`, `backend/formal_props.py` (same “no invented ports” rule).

**Your references**

- [SiMa.ai](https://sima.ai/) — product shape only. See §8. Do not copy the MLSoC, TOPS, or “any input” claim.

---

## 8. Product patterns from SiMa.ai

**Why:** [Palette Neat](https://sima.ai/press-release/sima-ai-launches-palette-neat-industrys-first-agentic-environment-for-physical-ai-slashes-development-from-months-to-days/) is an agent sitting on a fixed library. Their own note is that the agent feels automatic only because the library underneath already knows the operations. That is the same split as ChipSutra: skeletons are the library, the model is the agent.

**Take**

- One pushbutton. The user describes the job in the project. The planner picks skeleton, 3B, or 7B. The user does not pick the engine. SiMa calls this abstracting heterogeneous compute.
- `@` the real files. Explorer context is the RTL and spec the user named, not a 4000-character slice of the first module.
- Playbooks for known jobs. SiMa ships `sima-neat/playbooks` for repeated workflows. ChipSutra’s playbooks are the port-matched goldens (counter, FIFO, AXI-Lite, APB), run before the model.
- Example apps the user can open. Their Apps repo is reference pipelines. Ours should be the eval DUTs, visible in the product, each with a known PASS bench.
- Insight on the run. They show the pipeline and the profile. We show driver → monitor → scoreboard, the Verilator log, and PASS / unproven / fail on one screen.
- The generated bench stays the user’s source. Palette is open and the application code is theirs. Do not hide the SystemVerilog behind the chat.
- One runtime on Linux, Windows, and Mac. Their suite targets all three. Our caller stays Python plus Verilator, matching §3.
- DevKit before a claim. They ask you to run the real board before production. We sim the generated bench before calling it correct.

**Leave**

- Modalix, 50 TOPS, and performance per watt. Different product.
- “Any input” as a correctness promise. Accept any file, then classify it: known golden, unproven, or refuse.
- A second agent framework, GStreamer pipelines, or a model compiler. The library we still need is more DUT goldens, not a new stack.

**ChipSutra files:** `backend/dv_planner.py`, `backend/tb_skeleton.py`, `backend/dv_verify.py`, frontend Generate / Architecture / Coverage.

**Your references**

- [sima.ai](https://sima.ai/) — Palette Neat, Modalix, Developer Center.
- [Palette Neat launch](https://sima.ai/press-release/sima-ai-launches-palette-neat-industrys-first-agentic-environment-for-physical-ai-slashes-development-from-months-to-days/) — natural language on top of an execution library, legacy code kept, open source.
- [Palette Neat release notes](https://community.sima.ai/t/palette-neat-official-release/1602) — playbooks, example apps, Insight visualizer, cross-compile SDK.

---

## 9. AutoBench, VerTGen, and shell generators

**Why:** these are the public attempts at “DUT in, testbench out.” [AutoBench](https://github.com/AutoBench/AutoBench) is the one that measures the bench instead of only printing it. The paper is [AutoBench: Automatic Testbench Generation and Evaluation Using LLMs for HDL Design](https://arxiv.org/html/2407.03891v2).

**What AutoBench actually does**

- Input is an HDLBits-style problem description plus a module header, not an arbitrary SoC or a PDF manual.
- Stages: guess combinational vs sequential, write scenarios, write a Verilog driver that dumps signals to a text file, write a Python checker, then syntax-repair and reboot. The checker is Python because a Verilog checker often copies the DUT’s bug.
- Self-repair fixes syntax only. The paper says it does not have extra data to correct the checker’s function.
- Simulator is Icarus Verilog on that simpler driver. ChipSutra’s class-based benches stay on Verilator.

**Their scores, sequential circuits, pass@1**

| Check | Meaning | AutoBench | Raw LLM prompt |
|-------|---------|-----------|----------------|
| Eval0 | Compiles | 97.33% | 55.47% |
| Eval1 | Golden RTL does not false-fail | 37.07% | 23.60% |
| Eval2 | Agrees with a golden bench on mutants, threshold 80% | 26.00% | 7.73% |

Eval2b is Eval2 run on RTL the same LLM wrote, instead of hand-edited mutants. Staged generation is about 3.4× the raw prompt on Eval2. A quarter of sequential benches pass the hard check. That is the honest “any DUT” result.

**Take**

- Report the same ladder on our eval DUTs: compiles, sim on the real RTL, mutation kill. A tautological checker fails the ladder even when the log says PASS.
- For an unknown DUT, generate in stages (scenarios, then driver, then checker) and reject a driver that dropped a scenario. One-shot “write the whole bench” is their weak baseline.
- Keep the checker independent of the DUT. Their reason for Python is the same rule we already use: `expected` updates from `expected`, not from the DUT output.
- Syntax repair has a budget, then regenerate that stage. We already stop after one LLM repair.

**Leave**

- Replacing the SystemVerilog scoreboard with a Python file-dump checker. Engineers need a bench Verilator can run.
- Switching the class-SV path to Icarus because AutoBench used it.
- Treating 26% Eval2 as a product claim. Known shapes keep the Python skeleton and skip the model.

**VerTGen and shell generators**

- [VerTGen](https://www.researchgate.net/publication/312571613_VerTGen_An_automatic_verilog_testbench_generator_for_generic_circuits) is a GUI that emits random vectors (clock, reset, probability distributions) for combinational and sequential Verilog. No functional scoreboard.
- Shell generators ([tbgen](https://github.com/phillbush/tbgen), [EDAUtils](https://edautils.com/VlogTBGen.html)) parse the port map, instantiate the DUT, toggle clock and reset, drive `$random` or a ramp, and `$monitor` the pins.
- Use that shape only as the unproven bench when no golden matches. Label it unproven. Do not present random stimulus as functional proof.

**ChipSutra files:** `backend/dv_verify.py`, `backend/dv_mutation.py`, `backend/tb_review.py`, `backend/tb_skeleton.py`.

**Your references**

- [AutoBench repo](https://github.com/AutoBench/AutoBench)
- [AutoBench paper](https://arxiv.org/html/2407.03891v2)
- [VerTGen](https://www.researchgate.net/publication/312571613_VerTGen_An_automatic_verilog_testbench_generator_for_generic_circuits)
- [tbgen](https://github.com/phillbush/tbgen)

---

## 10. Four-phase UVM generator (IR, planner, Jinja, vendor sim)

**Why:** the useful rule in that pipeline is the same one ChipSutra already runs. A parser fills a schema. A planner stamps a shell. The model writes only the gap. A simulator log repairs one file.

**Take**

- One IR, JSON, shared by RTL and spec. Fields we already have pieces of: ports, clock, reset, protocol, parameters. Register map only when the user gave a `csr_list`. State-machine edges only when the RTL or spec actually names them. `backend/spec_ir.py` and `backend/rtl_ports.py` should fill that same object. `admit_tb_source` already refuses an empty port list.
- Topology from the IR by rule. One active agent per interface that is driven. A register block only if the IR has a register map. The planner does not ask the model how many agents to build.
- Jinja2 for the shell only: `tb_top`, class headers, `build_phase`. Scoreboard `predict` stays the Python detectors in `tb_dut_goldens.py`. The model fills an anchor only when no detector matched, and that bench stays labeled unproven until a mutant dies.
- Repair the way the reflection prompt says: one file, one error, the line, then stop. `backend/closed_loop.py` already feeds a Verilator log back. Do not resend the whole environment.

**Leave**

- pyverilog or slang as the first parser. The regex ports are enough for the 21 designs that now sim-pass. An AST parser is for hierarchy and `` `include `` later, after the IR schema exists.
- A hierarchical RAG stack for PDF manuals. Text extraction into the IR comes first. A PDF with no pin list is still a refusal.
- UVM as the environment Verilator must validate. Phase 2 through 4 in that write-up end at a UVM tree. ChipSutra’s proved benches are class-based Pure SystemVerilog. The same IR can emit a UVM export when `tb_methodology=uvm`. That export is not the sim gate.
- VCS, Xcelium, or Questa as the compile loop. The repair prompt is the part to keep. The compiler stays Verilator.
- LangGraph, OpenAI Assistants, or MCP as a new repair runtime.
- Three hand-written UVM benches baked into the model as few-shots. Protocol goldens already live in Python. More UVM text in the Modelfile lengthens prefill and does not fix an unknown scoreboard.

**Their three stages, in our order**

1. Schema. RTL and a spec with a port list produce the same IR. A spec with no ports fails validation. This is Week 2.
2. Shell vs anchor. Known IR shapes skip the model. Unknown shapes get a shell plus one logic anchor, then the Week 1 mutant check.
3. The iteration script we have. Tighten it so the model sees the broken file and the error line, not a second copy of the whole bench.

**ChipSutra files:** `backend/rtl_ports.py`, `backend/spec_ir.py`, `backend/bench_claim.py`, `backend/dv_planner.py`, `backend/tb_skeleton.py`, `backend/tb_uvm_skeleton.py`, `backend/closed_loop.py`.

---

## 11. Protocol library, not a bigger prompt

**Why:** PCIe and AXI4 burst timings do not belong in the model context. `classify_dut` in `backend/dv_planner.py` already reads port names (`awvalid`, `awlen`, `psel`, `scl`, `s_axis_tvalid`) and emits a protocol token. The generator then picks a path. That is the plug-in layer.

**Tiers that match the code**

| Tier | Examples already classified | What the generator does |
|------|-----------------------------|-------------------------|
| Synthesized golden | UART, SPI, I2C, APB, AHB, AXI4-Lite, Wishbone, Avalon, AXI-Stream, CAN | Python scoreboard. The model is not asked to wiggle `sda`. Week 1 sim-proved UART, SPI, I2C, APB, AHB, AXI4-Lite. |
| User VIP | AXI4 when `awlen`/`arlen` is present, ACE, CHI, PCIe, CXL, UCIe, DDR, USB, MIPI | Tag `require_user_vip`. No invented pins, no generated burst engine. |
| Named, not proved | TileLink, Ethernet, JTAG, I3C | Classified. Not a Week 1 kill. Stay unproven until a detector exists. |
| Custom | No port-name match | Shell plus one logic anchor. Label **unproven** until a mutant dies. |

AXI4-Lite stays in the golden tier. AXI4 with burst length does not. Putting them in one “template master” bucket is how a generator invents a burst engine.

**Take**

- The IR interface list: name, protocol token, data width, address width, clock, reset. One object per interface. `classify_dut` is the identifier. It does not need a second LLM pass on the spec when the port names already match.
- Asset library = `tb_dut_goldens.py` and `tb_skeleton.py`. A new protocol is a new detector plus a Week 1 mutant kill, not a new prompt.
- Custom timing text is allowed only in the anchor, and only for a protocol the library missed. Return the loop, not a new `tb_top`.
- Register block from a user register list, later, with a generator such as PeakRDL. The model does not emit bit-field classes.
- A virtual sequence may call two agents only when both already exist as a golden or as user VIP. It does not create a PCIe agent in order to have something to call.

**Leave**

- “The LLM writes `drive_transfer` for UART, SPI, and I2C.” Those drivers are already deterministic. Pin-wiggling from the model is the path that fails the mutant check.
- Generating AXI4, PCIe, USB, Ethernet, MIPI, or DDR from a template or from the model. Those stay `require_user_vip` until a real VIP is attached.
- Importing Synopsys or Cadence VIP into the open-source tree.
- Vendoring OpenTitan or lowRISC UVM as the default bench. Useful later as a reading source for one protocol. Not a dependency of Generate.
- SVUnit as the runner. The proof loop stays Verilator on the Pure SystemVerilog bench.

**ChipSutra files:** `backend/dv_planner.py`, `backend/tb_dut_goldens.py`, `backend/tb_vip_stub.py`, `backend/tb_skeleton.py`.

---

## What not to study for this goal

- Pretraining a foundation model.
- Replacing Qwen with another base “for VLSI” before the skeleton and prompt are slim.
- Vendor simulator certification (Questa/VCS/Jasper) as a way to make Community benches correct.
- Collecting more UVM textbook RAG. It lengthens prefill and does not fix unknown scoreboards.
- SiMa’s silicon, model compiler, or “any input” slogan. Use only the agent-on-a-library pattern in §8.
- Porting AutoBench’s Python checker or Icarus flow into ChipSutra. Use the Eval0–Eval2 ladder in §9.
- Rebuilding Generate as a UVM-only pipeline on VCS, Xcelium, or Questa. Use the IR-plus-shell split in §10. The proved path stays Pure SystemVerilog on Verilator.
- Asking the model to wiggle UART, SPI, I2C, or AXI4-Lite pins, or to invent AXI4-burst, PCIe, USB, or DDR VIP. Protocol paths are §11.

---

## Suggested cadence

| Week | Topic | You add links | We change in ChipSutra |
|------|--------|----------------|------------------------|
| 1 | §1 SV benches, §2 refuse / unproven | | Label generic scoreboards unproven |
| 2 | §3 Ollama prefill | | Slim Modelfile: `num_ctx 4096`, `repeat_penalty 1.05`, one few-shot |
| 3 | §4 Prompt/RAG | | Inject protocol goldens only on a planner match |
| 4 | §5 Bench + mutation | | Record skeleton vs LLM seconds on the eval DUTs |
| Later | §6 LoRA | | Only if §5 did not regress and the JSONL has ~200 rows |
| Later | §7 Spec → ports | | Spec with a real port list uses the same skeleton |

Paste references under the matching **Your references** list. A link should say which section it feeds (SV, Ollama, LoRA, or spec parsing).
