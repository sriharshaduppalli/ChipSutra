# Changelog

All notable changes to ChipSutra are recorded here. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); releases will follow
[Semantic Versioning](https://semver.org/) once the first version is tagged.

## [Unreleased]

### Added
- Repository governance: `CODEOWNERS`, PR and issue templates, `CONTRIBUTING.md`,
  `CODE_OF_CONDUCT.md`, `SUPPORT.md`, `.editorconfig`, this changelog.
- Byte-exact snapshot pin for every TB, SVA, VIP-stub, RAL and lint output (755 cases).

### Changed
- One shared set of SV identifier, port, width, declaration and comment helpers in `backend/core`
  replaces 14 per-module copies.
- EDA routes share one sandboxed tool runner and one SSE formatter in `server.py`.
- Regression, formal, synthesis/LEC, cocotb, STA and the CDC Yosys pass now hold an `eda` compute
  slot, as simulation already did.

### Fixed
- Auto-formal SVA port order no longer depends on Python hash seed, so the same RTL always gives the
  same SVA text and evidence hash.
- The internal `__TIMEOUT__` marker no longer appears in regression, synthesis, cocotb or STA logs.
- Verilator lint-only runs now time out after 60 s instead of waiting indefinitely.

## History before this changelog

There are no tagged releases yet. Milestones on `main`, newest first:

| Date | Milestone |
|------|-----------|
| 2026-12-13 | Production readiness: sandboxed sim, durable generation jobs, coverage, orgs, scaffold model fill, sign-off evidence merge |
| 2026-12-13 | ChipSutra is canonical for the VLSI model; Modelfile drift guard |
| 2026-09-20 | TB quality review, testplan traceability, coverage-hole sequences, TB architecture diagrams |
| 2026-09-06 | Closed generate → simulate loop for local and vendor flows |
| 2026-08-02 | ChipSutra-VLSI shipped as the default public model |
| 2026-07-31 | Randomized TB skeleton, protocol goldens, LLM quality gates |
| 2026-07-29 | Coverage closure UX; sim logs auto-attached to the fix loop |
| 2026-07-26 | Regression, lint governance, synthesis, waveform debug, cocotb; FST, CDC, UCIS, OpenSTA, vector RAG; deploy, release and uptime automation |
