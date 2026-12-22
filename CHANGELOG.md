# Changelog

All notable changes to ChipSutra are recorded here. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); releases will follow
[Semantic Versioning](https://semver.org/) once the first version is tagged.

## [Unreleased]

### Changed
- Ollama is pinned to 0.40.25, the current free release, in `toolchain.json`, Compose, and the
  Cloud Run model image. The ChipSutra-VLSI tags are still built from the same Modelfiles on that
  runtime. Flash attention is on, and each Ollama server keeps one model loaded.

### Added
- Google Cloud Phase 1 deploy (`deploy/gcp/`): idempotent `bootstrap.sh`, slim CPU/GPU Ollama
  image, Cloud Build configs for the private LLM, API (Firestore MongoDB compatibility + GCSFuse
  volume mount), and nginx frontend, plus `firebase.json` and `.gcloudignore`.
- Google identity-token auth for a private Cloud Run Ollama service (`OLLAMA_AUTH=gcp_id_token`,
  `backend/ollama_auth.py`).
- Sign-up allowlist (`CHIPSUTRA_SIGNUP_ALLOWLIST`, `backend/core/signup.py`) gating registration
  and new-user Google sign-in while keeping existing accounts able to sign in.
- Repository governance: `CODEOWNERS`, PR and issue templates, `CONTRIBUTING.md`,
  `CODE_OF_CONDUCT.md`, `SUPPORT.md`, `.editorconfig`, this changelog.
- Byte-exact snapshot pin for every TB, SVA, VIP-stub, RAL and lint output (755 cases).

### Fixed
- `backend/formal_verify.py` avoids a Python 3.12-only backslash inside an f-string so the API
  imports cleanly on Python 3.11 (`debian:bookworm-slim`).
- Startup index creation runs with bounded concurrency (4) and retries transient schema contention
  (code 112), preventing fresh Firestore databases from hitting Cloud Run's startup timeout
  (`db_indexes.create_index_safe`).
- A Verilator launcher outage (the WSL shim failing with `Wsl/Service/E_UNEXPECTED`, a shell
  that cannot exec the tool) is now reported as `toolchain_unavailable` — skipped, not verified —
  instead of a parse error or `sim_failed`. Generate no longer runs LLM repair rounds against a
  broken toolchain, and mutation scoring leaves such runs out of the kill rate rather than
  counting them as kills (`dv_verify.toolchain_failure`).
- Generate's closed loop (simulation, repair, mutation, evidence) crashed with `UnboundLocalError`
  on every skeleton or assembled bench, and the result was stamped `engine: llm`. Both are fixed
  and pinned by static tests on `event_gen`.
- A spec-only testbench took its module name from `# name: ...` headings and `Spec: name` lines
  instead of falling back to `dut`.
- Simulation verdict accepts `TEST PASSED` / `TEST FAILED` as well as `PASS` / `FAIL`
  (`dv_verify.sim_log_verdict`). The golden `fifo_tb.sv` and `axi_lite_slave_tb.sv` print the long
  form and were scored `sim_failed`; a log that printed `PASS` and `TEST FAILED` was scored a pass.
- Two golden testbenches instantiated modules that do not exist (`counter_rtl`, `sync_fifo`); they
  now target `counter_en` and `fifo`. The premium `edge_detect_tb.sv` drove `din` in the same
  timestep as the clock edge and failed against a correct DUT; stimulus now changes on `negedge`.
  Every golden and premium testbench is simulated against the DUT it instantiates in
  `tests/test_reference_tbs.py`, and each still kills a mutant.
- `/api/golden-duts` and testbench promotion no longer return absolute server paths.
- The LoRA export pairs each reference testbench with the DUT it instantiates (it guessed from the
  file name, pairing the counter golden with the wrong counter) and skips byte-identical references.
- 16 broken relative links in `README.md`, `docs/OPEN_SOURCE.md`, `docs/PRODUCTION.md` and
  `models/chipsutra-vlsi/README.md`; `tests/test_docs_links.py` keeps tracked Markdown links valid.

### Removed
- Duplicate and stale code: the first-killing-mutant loop (three copies, now
  `dv_mutation.first_killing_mutant`), `tracked_files()` (three copies, now `scripts/repo_files.py`),
  six unused functions, unused imports and dead locals in `server.py`, `tb_skeleton.py` and
  `sim_adapter.py`.
- One-off scripts: `backend/scripts/lookup_file_id.py`, `deploy/gce-check-mongo-url.py`,
  `deploy/gce-fix-mongo-url.py`, and `sample_closure_check.py` / `check_axi_gold.py`, whose checks
  are now tests.

### Changed
- `knowledge/golden/README.md` describes every file and states that the AXI-Lite and APB goldens are
  injected into bus-protocol prompts. `deploy/README.md` and `docs/MONGODB_ATLAS_SETUP.md` document the
  GCE and Atlas helper scripts. `COMPETITIVE.md` drops the stale v1.3/v1.4 "active" sections.
- No local machine paths in the repo. The counter smoke script uses the eval-suite DUT (or a
  path argument) instead of a file on a developer desktop, and the LoRA export and model card
  record repo-relative paths. `/api/learning/status` no longer returns the server's absolute
  learning-store folder (`core.layout.shown_path`). `check_secrets` and the shared CI secret scan (also used by
  ChipSutra-VLSI-LLM) now reject absolute home-folder paths (`C:\\Users\\<name>`, `/home/<name>`,
  `/Users/<name>`); placeholders such as `YOURUSER` stay allowed.
- ChipSutra no longer names the third-party projects, tutorials or books it learned from. The
  optional wrappers for external lint CLIs and add-on folders are removed; their useful checks are
  now 14 native rules in the catalogue (`docs/RULES.md`, 24 rules), and Generate attaches catalogue
  findings to SVA, coverage, RTL and testbench results. Knowledge files keep ChipSutra's own wording
  without source labels. `scripts/check_external_names.py` enforces this in CI and pre-commit.
  Icarus extra include dirs are now `CHIPSUTRA_IVERILOG_INCDIR`.
- The ChipSutra-VLSI-LLM mirror follows `toolchain.json` too. The exporter discovers every
  `Modelfile.<tag>`, reports Modelfiles the mirror should delete, and publishes a generated
  `toolchain.env` (model name, default tag, Ollama URL, download URL, winget ID, CI Python) that the mirror's
  scripts read. The Compose `ollama-bootstrap` derives the Modelfile from the tag and the base from
  its `FROM` line, and fails on an unknown tag instead of silently building 3b. `toolchain.py check`
  verifies each `models.*` tag has a Modelfile and that `models.fast_base` matches its `FROM`. The
  mirror clone URL and the Ollama installer ID and URL now come from `toolchain.json`.
- Rule checks are bounded to one statement or block, so every rule stays fast on adversarial input.
- `toolchain.json` is the single source for Node/Python versions, base images, the OSS CAD Suite
  release, ports, public URLs, model tags and repo paths. Workflows and the Windows launchers read
  it; the remaining copies are verified by `scripts/toolchain.py check` in CI. CI now builds the
  frontend on Node 24, matching the Docker image (it was Node 20).
- Every EDA binary resolves through `backend/core/toolchain.py`, with a `CHIPSUTRA_<TOOL>_BIN`
  override per tool, replacing ~45 scattered `shutil.which` calls. `/api/health` reports the
  model tags, so the portal no longer hardcodes them.
- Backend directories resolve through `backend/core/layout.py` (`CHIPSUTRA_KNOWLEDGE_DIR`,
  `_FIXTURES_DIR`, `_EVAL_SUITE_DIR`, `_TOOLS_DIR`, `_MODELFILES_DIR`) instead of per-module
  `Path(__file__)` arithmetic in ~30 modules and scripts. A relative `STORAGE_LOCAL_PATH`,
  `CHIPSUTRA_LEARNING_DIR` or `CHIPSUTRA_FAILFIX_JSONL` now resolves against `backend/` rather than
  the working directory, and the learning and fail-fix logs follow `STORAGE_LOCAL_PATH`. The WSL
  distro is configurable with `CHIPSUTRA_WSL_DISTRO`; the backend port and Python version are
  mirrored from `toolchain.json`.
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
- PR diff review now finds HDL files in CRLF diffs (the path used to keep a trailing `\r`).

### Security
- File paths taken from requests stay inside a known root (CodeQL `py/path-injection`). DV config
  `ip_hjson` / `top_hjson` / config-file paths are read only from directories listed in the new
  `CHIPSUTRA_DV_FILE_ROOTS` (unset = no file is read from a path; inline JSON still works). This is
  a behaviour change for setups that pointed these at arbitrary server paths. Storage keys, CI-review
  file names and golden imports go through `core.paths.contained_path`.
- API responses no longer carry exception text (CodeQL `py/stack-trace-exposure`). Unexpected
  errors in generation, EDA steps, CDC, CI review, learning status and project purge return
  `internal error (ref <id>)`; the traceback is logged under the same id by `core.errors.public_error`.
  This now holds in lab mode too, not only `PUBLIC_MODE`. `/health` reports Mongo failures as
  `unreachable` or `tls_handshake_failed` instead of the driver message.
- `scripts/test_mongo_connect.py` refuses TLS below 1.2.
- Backend dependencies patched for open advisories: FastAPI 0.168.3 / Starlette 1.11.2,
  PyMongo 4.20.3 / Motor 3.7.1, PyJWT 2.15.0, cryptography 50.0.2, urllib3 2.8.0, certifi
  2026.10.18, dnspython 2.9.2. Unused `python-jose`, `ecdsa`, `rsa` and `pyasn1` removed (two of
  their advisories have no fix). `backend/requirements.txt` now points at `requirements-oss.txt`
  instead of a stale snapshot of packages the app never installs.
- Frontend migrated from deprecated Create React App (`react-scripts` 5 + `@craco/craco`) to Vite
  7.3.8 (`@vitejs/plugin-react` 5.2.0) and React / React DOM bumped to 19.3.1 (ESLint 9.39.5,
  axios 1.22.0, react-router 7.18.8, zod 4.6.7). Removes `glob` 7, the ~40 CRA `resolutions` pins,
  `frontend/package-lock.json`, `frontend/craco.config.js`, `frontend/plugins/health-check/`, and
  the external `@emergentbase/visual-edits` tarball dependency, shrinking `yarn.lock` from ~1,500
  packages to 585 with zero `yarn audit` or Dependabot advisories. Existing `REACT_APP_BACKEND_URL`
  and `PUBLIC_URL` settings continue to work alongside `VITE_*`.
- Linters and parsers that read user-supplied SV, specs, prompts and diffs no longer backtrack
  super-linearly (CodeQL `py/redos` and `py/polynomial-redos`, 68 alerts, one of them exponential).
  Crafted 20 kB inputs that took 1.5 to 6 s per call now take about 20 ms, and `opener … closer`
  blocks (classes, interfaces, modules, module headers, `build_phase`, `write`, C-style braces,
  code fences) are scanned in one pass by `core.sv_patterns.Block`. Covered by
  `test_regex_redos.py` (timing) and `test_regex_equivalence.py`, which checks each rewrite against
  the original regex on random inputs. All generated outputs are unchanged (snapshot pin). The only
  differences in what gets matched are on extreme input, from deliberate bounds:
  - an identifier around `scoreboard`, `monitor` or `count` may have at most 64 characters on each
    side of that word;
  - a CSR or memory-map name may have at most 128 characters;
  - a single handshake-wait line is searched at most 256 characters past `wait(` for its ready or
    valid signal;
  - `function … ) {`, `covergroup (…)` and `assert(txn.randomize())` tails are searched at most 400
    characters;
  - statement indentation removed by the repair passes is capped at 64 characters;
  - a `parameter`'s packed range (`parameter [W-1:0] N = 4`) may not contain a nested `[`;
  - argument lists for `for (…) begin`, `build_phase`, `write`, `connect` and `predict` may not
    contain an unbalanced `(`.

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
