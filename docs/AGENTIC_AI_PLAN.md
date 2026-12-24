# ChipSutra Agentic AI Architecture & Phased Plan

**Core principle:** *The LLM proposes, real EDA tools decide, and honesty gates enforce the verdict.*

ChipSutra is designed to deliver **accurate, fast, low-cost** end-to-end verification across `spec2tb`, `spec2rtl`, and `rtl2tb` without multi-agent LLM chatter or unbounded token burn. Deterministic Python orchestrates each stage; the local 3B model (`chipsutra-vlsi:3b`) is invoked only when deterministic generation or mechanical repair cannot solve the step.

---

## 1. What Already Exists on `main`

| Agentic Layer | Existing Modules | Status |
|---|---|---|
| **Ingest, Contract & Planning** | `backend/spec_ir.py`, `backend/dv/contract/{schema,from_spec,from_rtl,merge}.py`, `backend/spec_kg.py`, `backend/kg_loader.py`, `backend/design_analyze.py`, `backend/dv_planner.py`, `backend/dv/bench/route.py` | **Live.** Builds structured `Contract` + `Spec-KG`, classifies protocol/timing/reset, routes known protocols to 0-token golden/assembled paths (**1.4–2.0 s**). |
| **Spec -> RTL Build & Repair Agent** | `backend/rtlgen/{shell,gates,loop}.py` | **Live.** Locks exact spec header (`restore_header`), enforces parse + contract + Verilator `-Wall` lint (blocking `WIDTHTRUNC`, `BLKANDNBLK`, `MULTIDRIVEN`), bounded repair rounds (max 2) with targeted fix hints. |
| **Spec -> TB / RTL -> TB Closed-Loop Agent** | `backend/dv/interfaces/*.py`, `backend/dv/oracle/*.py`, `backend/dv/bench/{assemble,render_sv,render_uvm}.py`, `backend/tb_skeleton.py`, `backend/tb_spec_fill.py`, `backend/closed_loop.py`, `backend/tb_class_lint.py`, `backend/tb_llm_repair.py` | **Live.** Deterministic-first assembly, spec-derived checkers with invariant templates (`$onehot`, CRC-8/16/32), Verilator `5.032` + `Z3 4.8.12`, mechanical -> LLM repair, `sim_log_tail` retained on `sim_pass: false`. |
| **Adversarial Attack (Mutation & Formal)** | `backend/dv_mutation.py`, `backend/formal_props.py`, `backend/formal_verify.py`, `backend/sva_kill.py`, `backend/equiv_check.py`, `backend/tb_promote.py` | **Live.** Parallel Verilator mutation testing (`fifo`: **4/4**, `i2c_slave`: **4/4**, `uart_tx`: **4/4** including baud-period shift detection). Auto-formal SVA via `verilator_sva`. `unproven` benches promoted *only* if clean sim passes **and** a mutant is killed. |
| **Coverage Closure** | `backend/coverage_parse.py`, `backend/coverage_merge.py`, `backend/coverage_loop.py`, `backend/best_of_n.py` | **Built.** Parses Verilator coverage `.dat`, renders hole-targeting sequences, supports best-of-N selection. |
| **Debug & Self-Heal Agent** | `backend/debug_classify.py`, `backend/debug_agent.py` | **Live.** Backward cone-of-influence slicing, deterministic single-line operator patches first -> `chipsutra-vlsi:3b` second, accepts a patch *only* if failing bench + re-seeded regression pass. |
| **Orchestration, Sign-Off & Honesty** | `backend/signoff_autopilot.py`, `backend/signoff_evidence.py`, `backend/bench_claim.py`, `backend/evidence_pack.py` | **Live.** 1-click flow bundling sim + mutation + SVA + CDC into hash-stamped records. `is_tool_of_record` stays `False`; failing sims always downgrade `golden -> unproven`. |
| **Memory & Continuous Learning** | `backend/rag.py`, `backend/rag_vector.py` (1,075 chunks), `backend/failfix_log.py`, `backend/exemplar_memory.py`, `backend/learning_loop.py`, `backend/kg_rating.py`, `models/chipsutra-vlsi/` (`v1.10.0`) | **Live.** Separated hierarchical KGs (`block`/`ip`/`subsystem`/`soc`/`chiplet`/`interchiplet`/`clock_reset_power`), 19 lint-clean SVA `.sv` modules, verified JSONL corpus. |
| **Cost & Latency Guardrails** | `backend/compute_guard.py`, `backend/llm_router.py`, `backend/rate_limit.py`, `backend/dv_sandbox.py`, `-O0` Verilator | **Live.** Lazy `acquire_compute_slot("llm")`, strict timeouts, CPU-only local 3B. |

### Latest Measured Live Baseline (Cloud Run, Verilator `5.032` + `Z3 4.8.12`)
- `spec2tb_golden_fifo`: **2.0 s** (`golden`)
- `spec2tb_custom_counter`: **1.5 s** (`golden`)
- `spec2tb_uart_tx`: **1.6 s** (`golden`)
- `rtl2tb_golden_fifo`: **71.0 s** (`golden`, **4/4** mutants killed)
- `rtl2tb_i2c_slave`: **63.6 s** (`golden`, **4/4** mutants killed, auto-formal PASS via `verilator_sva`)
- `rtl2tb_uart_tx`: **4/4** mutants killed after baud-period shift detection (PR #100)
- `spec2rtl_sat_add`: **164.1 s** (`draft`, 0 repairs, first-try pass; down from 284.1 s)
- `spec2rtl_counter`: `llm_ttft_ms` **101.3 s** (down 16.2% from 120.9 s); 3B still shows occasional `BLKANDNBLK`/`MULTIDRIVEN` variance caught honestly by Verilator

---

## 2. What Is Required for a Full End-to-End Agentic System

1. **Unified Spec -> RTL -> TB -> Debug -> Sign-Off Supervisor** — single bounded state machine taking one spec, keeping `spec2tb` strictly independent (never peeking at generated RTL), simulating together, invoking `debug_agent` on mismatch, running mutation + SVA, and emitting one honest evidence bundle.
2. **Container EDA Tool Parity** — live Cloud Run currently has `verilator: 5.032` and `z3: 4.8.12`, while `yosys`, `sby`, `eqy`, `slang`, and `iverilog` are `null`. Restoring `oss-cad-suite` unlocks real `synth` gates, BMC/k-induction proofs, and equivalence checking.
3. **Repair-Loop Efficiency & Memory** — early-exit when repair round 1 repeats the same blocking error code (saves ~100–140 s of wasted CPU inference), and automatically retrieve top-1 verified fix from `failfix_log.py` / `exemplar_memory.py` during repair rounds.
4. **Deterministic Block RTL Templates** — mirror `spec2tb`'s 0-token speed on common verified building blocks (`counter`, `sat_add`, `mux`, `shift_reg`, `sync_fifo`) while still enforcing every lint, sim, and mutation gate.
5. **Closed-Loop Coverage Escalation** — wire `coverage_loop.py` into `signoff_autopilot.py` for bounded 1–2 coverage-closure passes after `sim_pass` + mutation.
6. **Agentic Eval Scorecard** — repeatable benchmark across 10+ unseen specs (block -> IP -> subsystem) measuring first-try pass rate, repair convergence, latency per stage, mutation kill rate, and tokens per passing design.

---

## 3. Phased Execution Roadmap

### Phase 1 — End-to-End Autonomous Supervisor (0 Infra Cost)
- [x] Add `backend/agent_orchestrator.py` — bounded state machine (`max_steps`, `max_llm_calls`, `max_wall_s`):
  1. `parse_spec` -> `Contract` + `Spec-KG`
  2. `spec2rtl` (bounded repair, header locked)
  3. **Independent** `spec2tb` (no RTL leaked to `tb_spec_fill`)
  4. `simulate(rtl, tb)` -> on fail, invoke `debug_agent` (cone slice -> deterministic patch -> 3B patch)
  5. `dv_mutation` + `formal_props` (`verilator_sva`)
  6. `signoff_evidence` (honest verdict + artifact bundle + reproducible command)
- [x] Stream every transition via SSE (`POST /api/agent/run` in `backend/server.py`).
- [x] Add offline unit tests mocking each stage (verify independence, budgets, and honesty downgrades).

### Phase 2 — Speed, Accuracy & Low-Cost `spec2rtl` Repairs
- [x] Surgical `BLKANDNBLK` / `MULTIDRIVEN` / `WIDTHTRUNC` / `LATCH` hints in `repair_prompt()` (`backend/rtlgen/loop.py`, PR #101) — 0 extra prefill tokens on attempt 1.
- [x] Early-exit in `refine_rtl()` when a repair round repeats the exact same blocking error signature with no score improvement (PR #103; saves ~100–140 s per stuck CPU run).
- [x] Retrieve top-1 verified fix snippet from `failfix_log.py` (`verified: true`, ~80 tokens max) only during repair rounds.
- [x] Add deterministic verified block RTL templates (`sat_add`, `mux2`, `adder`, `counter_en`, `shift_reg`) behind strict `Contract` matching, verified through the same Verilator `-Wall` lint gates.

### Phase 3 — Synthesis, Formal & Equivalence Parity in Cloud Run
- [x] Scope `oss-cad-suite` symlinks in `backend/Dockerfile` (`yosys`, `sby`, `eqy`, `z3`, `bitwuzla`) so pinned `Verilator 5.032` and `python3` are never shadowed.
- [ ] Verify `/api/health` after deploy reports `yosys`, `sby`, and `eqy` alongside `verilator 5.032` and `z3 4.8.12`.

### Phase 4 — Coverage Closure, Self-Improvement & Agentic Evals
- [ ] Wire `coverage_loop.py` into `signoff_autopilot.py` (bounded 1–2 passes after `sim_pass` + mutation).
- [ ] Auto-promote verified `(failure, verified_fix)` pairs into `models/chipsutra-vlsi/learning/` JSONL and sync to `ChipSutra-VLSI-LLM`.
- [ ] Add nightly agentic eval tracking pass rate, latency, mutation kill rate, and tokens per passing design across 10+ unseen specs.

---

## 4. Non-Negotiable Guardrails
- **No multi-agent LLM chatter:** deterministic Python orchestrates; real EDA tools judge.
- **No unbounded loops:** hard caps on repair rounds, wall-clock seconds, and compute slots.
- **No self-grading:** an LLM never upgrades `unproven -> golden` or marks `draft -> sign-off`.
- **No spec/RTL leakage:** `spec2tb` never inspects generated RTL during `spec2rtl -> spec2tb` verification, keeping the testbench an independent oracle.
- **Honest tool labeling:** `is_tool_of_record` remains `False` for Verilator, Yosys, and SymbiYosys.

---

## 5. Continuous Calibration & Continuous Development Loop

An agentic system stays accurate, fast, and cheap only if it **measures, calibrates, and improves from verified tool outcomes** on a regular cadence:

```text
Live / Nightly Eval Run -> Detect Failure & Latency Drift -> Calibrate (Prompts, RAG, Templates, Thresholds)
       ^                                                                         |
       |                                                                         v
Verify on Unseen Specs & Update benchmarks/history.json <- Promote Verified Fail->Fix Pairs / Update Model
```

### A. What Gets Continuously Calibrated
- **Latency & token budgets:** `_rag_chars`, `num_predict`, `max_rounds`, early-exit thresholds, and `-O0`/worker counts tuned against live `llm_ttft_ms`, `llm_ms`, and `closed_loop_ms`.
- **Router & fallback thresholds:** `dv_planner.py` and `bench_claim.py` thresholds calibrated so known patterns hit 0-token deterministic paths without false-positive `"golden"` claims.
- **Repair hints & RAG ranking:** recurring Verilator/sim failure codes (tracked via `sim_log_tail` and `failfix_log.py`) drive targeted hints in `rtlgen/loop.py` / `tb_llm_repair.py` and weight updates in `rag_vector.py`.
- **Mutation & formal effectiveness:** track surviving mutants (`eq_to_neq`, `off_by_one`, `invert_nba`, etc.) to add stronger protocol/invariant checks and prevent self-calibrating monitors from masking bugs.
- **KG & SVA coverage:** expand separated hierarchical KGs (`block`/`ip`/`subsystem`/`soc`/`chiplet`/`interchiplet`/`clock_reset_power`) and Verilator-linted `backend/knowledge/sva/*.sv` modules as new protocols fail or fall back.

### B. Continuous Development Cadence
- **Every PR (automated CI):** offline unit tests, snapshot drift checks, secret/debris guards, `golden-rtl` Verilator suite, and CodeQL.
- **After every deploy (live smoke + benchmark):** verify `/api/health` (EDA tool versions, `z3`, RAG chunk count), run key `spec2tb`/`rtl2tb`/`spec2rtl` checks, and append real measured numbers to `benchmarks/history.json` -> regenerate `docs/assets/*.svg`.
- **Weekly / nightly (unseen-spec eval):** run `eval-nightly.yml` across held-out specs (never used in training or templates) to catch regressions in first-try pass rate, repair convergence, mutation kill rate, and tokens per passing design.
- **Monthly / milestone (model & mirror sync):** promote *only* tool-verified `(failure, verified_fix)` and lint-clean SVA/RTL examples into `models/chipsutra-vlsi/learning/` JSONL, fine-tune/update `chipsutra-vlsi:3b`, bump `VERSION` + `CHANGELOG.md`, and mirror to `ChipSutra-VLSI-LLM`.

### C. Promotion Rule (Zero Unverified Feedback)
- **Never** feed raw LLM outputs, unverified repairs, or downgraded `unproven` runs back into RAG, exemplar memory, or training JSONL.
- Promote an artifact **only** when it clears real EDA gates (Verilator lint clean + sim pass + mutation kill where applicable).

