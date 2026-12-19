# ChipSutra Multi-Repository Engineering & CI/CD Standards

This document defines the production and enterprise repository standard for **ChipSutra**
and all companion repositories (`ChipSutra-VLSI-LLM`, `UVM_TB_AUTOGEN`, verified-IP packs,
and SDK/CLI packages).

---

## 1. Repository Baseline Checklist

Every ChipSutra-family repository uses:

1. **Protected default branch (`main`)**:
   - Force-pushes and branch deletion disabled; `enforce_admins: true`.
   - `strict: true` required status checks (PR branch must be up to date before merging).
   - Required conversation resolution and automatic head-branch deletion on merge.
2. **Least-privilege GitHub Actions**:
   - Default `GITHUB_TOKEN` workflow permission set to **`read`**.
   - Every workflow sets top-level `permissions: contents: read`, `concurrency:`, and `timeout-minutes:` on every job.
   - Zero direct `${{ inputs.* }}` or PR-metadata interpolation inside `run:` shell scripts (`scripts/check_workflows.py`).
3. **Supply-chain & vulnerability defence**:
   - GitHub **Secret Scanning**, **Push Protection**, **Private Vulnerability Reporting**, and **Dependabot Security Updates** enabled.
   - **CodeQL SAST** (`python`, `javascript-typescript`, `actions`) on PRs, `main`, and weekly schedule.
   - **Dependency & License Review** (`actions/dependency-review-action@v5`) blocking `high`/`critical` CVEs and copyleft (`GPL`/`AGPL`/`LGPL-3.0`) dependencies on PRs.
   - **SLSA build provenance attestations** (`actions/attest-build-provenance@v4`) on published GHCR container images and tagged release archives.
4. **Local pre-commit enforcement**:
   - Activate once after cloning:
     ```bash
     python scripts/install_git_hooks.py
     ```
   - Runs `check_no_debris.py`, `check_secrets.py`, `check_source_sanity.py`, `gen_rules_doc.py --check`, and `check_workflows.py` before every commit.

---

## 2. Applying GitHub Settings to Any Related Repo

Run the idempotent standards script against `ChipSutra` or any companion repo:

```bash
# Main platform repository (with strict required checks)
python scripts/apply_github_repo_standards.py \
  --repo sriharshaduppalli/ChipSutra \
  --required-check validate \
  --required-check frontend-build \
  --required-check golden-rtl

# Companion repositories (enables Private Vulnerability Reporting, Dependabot security fixes,
# read-only default token permissions, auto-merge, branch cleanup, and standard labels)
python scripts/apply_github_repo_standards.py --repo sriharshaduppalli/ChipSutra-VLSI-LLM
python scripts/apply_github_repo_standards.py --repo sriharshaduppalli/UVM_TB_AUTOGEN
```

Use `--dry-run` first to preview every API call.

---

## 3. Reusable Workflows for Companion Repositories

`ChipSutra` publishes two reusable `workflow_call` pipelines so companion Python, UVM, and
verified-IP repositories do not duplicate CI boilerplate.

### 3.1 Python Quality, Secret Scan & Pytest (`reusable-python-ci.yml`)

Create `.github/workflows/ci.yml` in a companion Python repo (e.g. `UVM_TB_AUTOGEN`):

```yaml
name: CI

on:
  push:
    branches: [main]
  pull_request:
    branches: [main]

permissions:
  contents: read

concurrency:
  group: ci-${{ github.ref }}
  cancel-in-progress: ${{ github.ref != 'refs/heads/main' }}

jobs:
  python:
    uses: sriharshaduppalli/ChipSutra/.github/workflows/reusable-python-ci.yml@main
    with:
      python-version: "3.12"
      pytest-args: "tests -q"
```

### 3.2 SystemVerilog & Verilator Lint / Simulation (`reusable-verilator-ci.yml`)

Add a Verilator lint + pure-SV simulation job to any RTL or IP repository:

```yaml
  verilator:
    uses: sriharshaduppalli/ChipSutra/.github/workflows/reusable-verilator-ci.yml@main
    with:
      lint-command: "verilator --lint-only -Wall rtl/*.sv"
      sim-command: "verilator --binary --timing --assert --top-module fifo_tb rtl/fifo.sv tb/fifo_tb.sv && ./obj_dir/Vfifo_tb"
```

---

## 4. Workflow Inventory in `ChipSutra`

| Workflow | Trigger | Purpose |
|---|---|---|
| `community-ci.yml` | PR, push `main` | Compose validation, backend compile, secret/debris/workflow guards, offline pytest, frontend build, golden RTL Verilator lint |
| `codeql.yml` | PR, push `main`, weekly | CodeQL SAST across Python, JS/TS, and GitHub Actions workflows |
| `dependency-review.yml` | PR (deps/Docker/CI) | Blocks vulnerable (`>=high`) or copyleft (`GPL`/`AGPL`) dependency additions |
| `pr-governance.yml` | PR | Area auto-labeling (`.github/labeler.yml`) and verification-surface diff summary |
| `pages.yml` | PR/push (`site/`, `frontend/`) | Marketing site + `/portal/` build, link/placeholder verification, GitHub Pages deploy |
| `docker-publish.yml` | Push `main`, `v*` tags | BuildKit-cached GHCR images + cryptographic SLSA build provenance attestations |
| `release.yml` | `v*` tags | Signed GitHub Release with tarball, dependency manifests, `SHA256SUMS.txt`, and categorized notes (`.github/release.yml`) |
| `eval-nightly.yml` | Nightly `03:00 UTC`, manual | Verilator-backed golden, RAL, closed-loop, mutation, and learning-cycle regression |
| `sync-vlsi-modelfiles.yml` | Push (`models/`), weekly | Verifies `ChipSutra-VLSI-LLM` public mirror has zero drift from canonical `models/chipsutra-vlsi/` |
| `uptime.yml` | Every 30 min (when `UPTIME_ENABLED=true`) | Live smoke probe with automatic incident issue creation and auto-close on recovery |
| `deploy-prod.yml` | After green `Community CI` on `main` | Validated SSH deploy + post-deploy smoke test (gated on `DEPLOY_HOST` secret) |
| `reusable-python-ci.yml` | `workflow_call` | Shared Python + secret-scan + pytest pipeline for companion repos |
| `reusable-verilator-ci.yml` | `workflow_call` | Shared Verilator lint + simulation pipeline for RTL/IP/UVM repos |
