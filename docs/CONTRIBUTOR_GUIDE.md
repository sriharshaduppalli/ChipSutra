# Contributor guide — ChipSutra (India & global DV community)

Thank you for helping build open verification tooling from India for the world.

## Who should contribute?

- Verification engineers (UVM, SVA, coverage closure)
- RTL designers moving into DV automation
- Students and faculty at VLSI programs (IITs, NITs, IIITs, private colleges)
- DevOps folks improving Docker, CI, and self-host docs

## Before you code

1. Read [SUPPORTED_FEATURES.md](./SUPPORTED_FEATURES.md) and [ROADMAP.md](../ROADMAP.md)
2. For LLM behavior changes, edit **[ChipSutra-VLSI-LLM](https://github.com/sriharshaduppalli/ChipSutra-VLSI-LLM)**, bump `VERSION`, then run **`./scripts/sync-vlsi-llm.sh`** (see [docs/LLM_SYNC.md](./LLM_SYNC.md))
3. For large features, open an issue first

## Versions, ports, URLs and tool paths

[`toolchain.json`](../toolchain.json) is the one place for runtime versions (Node, Python), container
base images, the OSS CAD Suite release, host ports, public URLs, model tags and repo paths. CI
workflows and the Windows launchers read it directly. Files that cannot (Dockerfile `FROM` lines,
compose YAML, example env files, `backend/core/toolchain.py`) keep a copy that CI checks:

```bash
python scripts/toolchain.py check   # fails on any drift (runs in CI)
python scripts/toolchain.py sync    # after editing toolchain.json, rewrite every copy
python scripts/toolchain.py get ports.backend
```

A Dependabot base-image bump edits a Dockerfile, so `check` fails until `toolchain.json` is updated in
the same PR. EDA binaries all resolve through `backend/core/toolchain.py`; point one at a custom
install with `CHIPSUTRA_<TOOL>_BIN` (see `backend/.env.example`). Never call `shutil.which` for a tool
elsewhere.

Every backend directory (knowledge base, goldens, fixtures, eval suite, tool shims, storage,
learning log) comes from `backend/core/layout.py`, each with an env override, so a test or a
deployment can relocate it without code edits. Import the constant instead of building a path from
`__file__`; `tests/test_layout.py` fails on new hand-built paths.

## Own words, own rules

Learn from any public tutorial, book or open-source project, but write ChipSutra's version in our
own words and code: no source names in code, prompts, knowledge files or docs, and no pasted text.
A new lint idea becomes a `CS-*` rule in `backend/rules/builtin.py` (then run
`python scripts/gen_rules_doc.py`). `scripts/check_external_names.py` fails CI on known source
names. Names of tools ChipSutra runs or imports (Verilator, Yosys, Questa, OpenTitan hjson) are fine.

## Development setup

### Option A — Docker (recommended)

```bash
git clone https://github.com/sriharshaduppalli/ChipSutra.git
cd ChipSutra
cp backend/.env.example backend/.env
docker compose up --build
# http://localhost:3000
```

First boot pulls Qwen base weights and builds `chipsutra-vlsi:3b` locally (no API keys).

### Option B — Native

See [SELF_HOST.md](../SELF_HOST.md). Install Verilator, MongoDB, Ollama, then backend + frontend.

### Custom local LLM (no credits)

```powershell
git clone https://github.com/sriharshaduppalli/ChipSutra-VLSI-LLM.git
cd ChipSutra-VLSI-LLM
.\scripts\create-all.ps1   # or ./scripts/create-all.sh
```

Set in `backend/.env`: `OLLAMA_MODEL=chipsutra-vlsi:3b`

## Running tests

Backend tests assume a **running API** and `REACT_APP_BACKEND_URL`:

```bash
# Terminal 1
cd backend && uvicorn server:app --port 8001

# Terminal 2
cd backend
export REACT_APP_BACKEND_URL=http://localhost:8001   # Git Bash / Linux
# $env:REACT_APP_BACKEND_URL="http://localhost:8001"  # PowerShell
pytest -n 0
```

For file-only checks (no server):

```bash
REPO_ROOT=$(pwd)/.. pytest tests/test_iteration_5.py -n 0 -k "docker_compose or env_example or requirements"
```

(`REPO_ROOT` defaults to repo root detected from test file path when `/app` is absent.)

## Code conventions

- **Backend:** FastAPI in `server.py` (routers split welcome in PRs)
- **Frontend:** React + shadcn; match existing monospace / emerald theme
- **Prompts:** Prefer ChipSutra-VLSI system prompt over one-off prompt hacks
- **Scope:** Smallest correct diff; no drive-by refactors

## Good first issues

- Coverage parser: more simulator report formats (Xcelium, VCS, Questa)
- Docs: Hindi/Telugu quick-start (optional)
- Templates: CXL, HBM, AMBA ACE5
- Tests: make iteration tests offline-friendly

## Attribution & license

- Software: [MIT](../LICENSE) with “Powered by ChipSutra” on derivative UIs
- Do not commit secrets (`.env`, API keys, customer RTL)

## Contact

- Issues: https://github.com/sriharshaduppalli/ChipSutra/issues
- Email: verification@chipsutra.ai
