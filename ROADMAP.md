# Public roadmap — ChipSutra

Last updated: 2026-08-15

ChipSutra is an **AI verification copilot** (not a full sign-off EDA replacement). This roadmap splits **Community (open source)** from **Enterprise (commercial, future)**.

## Editions

| | **Community Edition** (this repo) | **Enterprise Edition** (planned) |
|---|-----------------------------------|----------------------------------|
| License | MIT + attribution | Commercial agreement |
| LLM | Local **[ChipSutra-VLSI-LLM](https://github.com/sriharshaduppalli/ChipSutra-VLSI-LLM)** via Ollama | Same + optional hosted GPU |
| Sim | Verilator lint/run/VCD | Questa/VCS/Xcelium adapters |
| Support | GitHub Issues, community | SLA, on-prem, SSO/SAML |
| Rebrand | “Powered by ChipSutra” required | White-label option |

## Shipped (Community)

- [x] 10 AI modules (testbench, SVA, covergroups, spec2rtl, …)
- [x] Zero-key Ollama path + optional Claude/OpenAI
- [x] Verilator lint + compile/run + VCD
- [x] SymbiYosys formal (best-effort; Yosys version notes)
- [x] Coverage report parser + waveform (VCD) viewer
- [x] Workspaces, roles, notifications, templates, CI template
- [x] **ChipSutra-VLSI** custom Ollama model (default in Docker) — **v1.2.x** protocol index
- [x] Keyword + hybrid vector RAG (`backend/knowledge/`) + RTL port injection + lint/sim fix-loop (`tool_log`)
- [x] Verilator coverage persist + run manifests + formal CEX/property table
- [x] CDC/RDC heuristic analyzer (experimental) + optional Yosys JSON merge
- [x] Seeded multi-test regression matrix (parallel workers 1–4, coverage, trends)
- [x] Project lint policy + owned/reasoned waivers (`chipsutra.lint.json`)
- [x] Yosys synthesis + equivalence sanity + **eqy LEC** (fallback to internal equiv) + synth artifacts
- [x] VCD hierarchy/search/zoom/cursor + **FST** via `fst2vcd` when available
- [x] cocotb project scaffold + **one-click runner** (mock if tools missing)
- [x] Coverage merge/trends; **UCIS / IMC / URG / CSV** adapters; closure plan + delta compare
- [x] **Closed-loop UX**: Generate hole tests + Apply seeds → Regression from Coverage page
- [x] **Auto-attach** Verilator/sim log into Generate `tool_log` after Simulate finishes
- [x] OpenSTA run path (SDC + TCL + liberty upload; mock if `sta`/liberty missing)
- [x] **Open Lab** one-click lint→sim→synth→STA (`POST /api/lab/stream` + UI)
- [x] Golden DUT suite: `counter`, `fifo`, `axi_lite_slave` (+ TBs)
- [x] Optional **Redis** rate limiter (`REDIS_URL` + compose `--profile redis`)
- [x] GHCR publish workflow on `main` / `v*` tags (see `.github/workflows/docker-publish.yml`)
- [x] GHCR compose overlay (`docker-compose.ghcr.yml`) + GPU overlay (`docker-compose.gpu.yml`)
- [x] First-project wizard (`POST /projects/quickstart` + 60s UI)
- [x] Formal pack from Spec IR (`POST /formal/pack`) + CEX → Debug
- [x] Simulator adapter interface (Verilator; Questa/VCS/Xcelium Enterprise stubs)
- [x] Multi-revision LEC UI (gold vs gate file ids on eqy)
- [x] Native SVA / FCOV / FPGA / TB-class lint (ChipSutra rule set)

## In progress (Community — next 90 days)

Architecture spine for advanced DV / sign-off readiness:
**[docs/ADVANCED_DV_ARCHITECTURE.md](./docs/ADVANCED_DV_ARCHITECTURE.md)** (30/60/90).

### Phase 1 (0–30) — Prove any block smoke
- [x] DV Planner module (`backend/dv_planner.py`) + eval suite script
- [x] Verilator verify loop on TB generate + skeleton repair fallback (`dv_verify.py`)
- [x] Ollama pre-warm on startup + 3B/7B model router (`llm_router.py`) + Generate progress SSE
- [x] Spec→RTL checklist guardrails (clocks/reset/I/O)
- [x] Debug log classifier pack (compile / assert / timeout / X)
- [x] Default self-host docs/compose to pull GHCR `:edge` / release tags
- [x] Demo liberty fixture or documented sky130 path for non-mock STA smoke
- [x] Embedding / `sentence-transformers` optional extra + index warm at boot

### Phase 2–3 (31–90) — Close loop + sign-off board
- [x] Auto-repair from sim fail; protocol packs (APB/AXIS/UART)
- [x] Spec IR → RTL + SVA; Sign-off dashboard + evidence ZIP
- [x] LoRA dataset from fail→fix; nightly DV eval in CI
- [x] CI webhook worker: PR diff → lint → optional AI review comment
- [x] UCIS fixture corpus in CI for vendor dialect drift
- [x] Screen recording / first-project wizard polish

### Next — spec2tb and rtl2tb (milestones M1 to M10)

One verification engine with two front doors (specification or RTL), with Pure SV and UVM output:
**[docs/SPEC2TB_RTL2TB_ARCHITECTURE.md](./docs/SPEC2TB_RTL2TB_ARCHITECTURE.md)**.

- [x] M1 Verification contract foundation (`backend/dv/contract`, `g_independent_checker` gate)
- [x] M2 Interface library v1 (`backend/dv/interfaces`: wires, valid/ready, strobe/busy, APB, AXI-Lite, UART line; Pure SV, UVM, protocol checkers)
- [ ] M3 Oracle layer, bench assembler, spec traceability
  - [x] M3a Oracle layer and bench assembler (`backend/dv/oracle`, `backend/dv/bench`): counter, FIFO and UART TX golden models; Pure SV and UVM benches with named tests and coverage; mutation kills no lower than the legacy goldens, enforced in CI
  - [x] M3b Generate and Auto-Verify route counter, FIFO and UART TX to the assembler (`dv.bench.route_bench`, off switch `CHIPSUTRA_ASSEMBLED_BENCH=0`); generic spec trace in Auto-Verify
  - [ ] M3c Model-from-RTL and reference-RTL oracles; APB and stream goldens on the interface agents
  - APB golden: one access per transfer (no PENABLE held for two edges) and a setup edge before the first transfer
  - `apb_regs` eval DUT: drive PRDATA in the access phase, not on the completion edge
  - AXI-Stream golden: hold valid and data until ready
- [ ] M4 spec2tb
- [ ] M5 rtl2tb
- [ ] M6 One engine, both outputs
- [ ] M7 Stimulus and regression intelligence
- [ ] M8 Formal strengthening and waivers
- [ ] M9 Evaluation, promotion, learning
- [ ] M10 Sign-off certificate

### Next — spec2rtl (stages S1 to S4)

Contract-driven RTL generation, checked by the spec2tb bench:
**[docs/SPEC2RTL_ARCHITECTURE.md](./docs/SPEC2RTL_ARCHITECTURE.md)**.

- [x] S1 Contract shell, compile, synthesis and interface gates, repair loop (`backend/rtlgen`)
- [ ] S2 Parametric templates for the golden families
- [ ] S3 Verification with the spec2tb bench and RTL claim labels
- [ ] S4 Evidence, training pairs and evaluation suite

Industry gap matrix: **[docs/INDUSTRY_EDA_GAPS.md](./docs/INDUSTRY_EDA_GAPS.md)**.
Lint rules: **[docs/RULES.md](./docs/RULES.md)**.

## Enterprise backlog (not in OSS unless contributed)

- Simulator farm integration (LSF/SLURM + vendor runners)
- Air-gapped install bundles + audit logs
- Fine-tuned private weights per customer (on-prem)
- SAML/OIDC, VPC deploy, data residency (India region)

## How to influence the roadmap

1. Open a [GitHub Issue](https://github.com/sriharshaduppalli/ChipSutra/issues) with label `enhancement`
2. For large features, discuss in an issue before opening a PR
3. See [CONTRIBUTOR_GUIDE.md](./docs/CONTRIBUTOR_GUIDE.md)

## Related repos

| Repo | Purpose |
|------|---------|
| [ChipSutra-VLSI-LLM](https://github.com/sriharshaduppalli/ChipSutra-VLSI-LLM) | Local Ollama models — no API credits |
| [UVM_TB_AUTOGEN](https://github.com/sriharshaduppalli/UVM_TB_AUTOGEN) | Legacy TB templates (ideas for datasets) |
