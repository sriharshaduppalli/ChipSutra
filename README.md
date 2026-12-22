<div align="center">

# ChipSutra™

### AI-Powered VLSI Design Verification — Open Source

**Generate UVM testbenches, SVA assertions, coverage plans, and debug hints for your Verilog/SystemVerilog/VHDL designs — automatically, in seconds, with zero API keys.**

[**🚀 Try live**](https://chipsutra.org/) · [**📥 Self-host**](#-quick-start-30-seconds) · [**📚 Docs**](./SELF_HOST.md) · [**🗺️ Roadmap**](./ROADMAP.md) · [**✅ Supported features**](./docs/SUPPORTED_FEATURES.md) · [**🏭 Industry EDA gaps**](./docs/INDUSTRY_EDA_GAPS.md) · [**🇮🇳 India scheme funding**](./docs/INDIA_SEMICONDUCTOR_FUNDING.md) · [**🤖 Local LLM**](https://github.com/sriharshaduppalli/ChipSutra-VLSI-LLM) · [**🎯 LLM accuracy**](./docs/LLM_ACCURACY.md) · [**🔄 LLM sync**](./docs/LLM_SYNC.md)

[![License: MIT+attribution](https://img.shields.io/badge/License-MIT%20+%20attribution-emerald)](./LICENSE)
[![Made in India](https://img.shields.io/badge/Made%20in-India-orange)](https://github.com/sriharshaduppalli/ChipSutra)
[![Zero API Keys](https://img.shields.io/badge/API%20keys-not%20required-brightgreen)](#-quick-start-30-seconds)
[![Docker Compose](https://img.shields.io/badge/Docker-Compose%20ready-blue)](./docker-compose.yml)

</div>

---

## ⚡ What ChipSutra does

Upload your RTL. Click **Generate**. Get production-quality verification artifacts in seconds.

| Input you provide | Output ChipSutra generates |
|---|---|
| `counter.sv` | Complete **UVM testbench** with driver, monitor, scoreboard, sequences |
| A block spec (PDF/MD) | Synthesizable **RTL** in Verilog / SystemVerilog / VHDL |
| Existing RTL | **SVA assertions**, **covergroups**, **checkers**, **testplan** |
| Coverage report | Ranked **coverage holes** + auto-generated closure tests |
| Simulation log | **Debug analysis** with ranked root-cause hypotheses |
| RTL + testbench | Actual **Verilator compile + run + VCD** you can inspect |

**Supports**: Verilog · SystemVerilog · VHDL · UVM · SVA. **Design scopes**: Block · IP · Subsystem · SoC · Chiplet · Multi-chiplet.

---

## 📈 Progress & verification benchmarks

Auto-updated on `main` by `scripts/gen_progress_graphs.py` from measured runs in [`benchmarks/history.json`](./benchmarks/history.json), separated Knowledge Graphs in `backend/knowledge/kg/`, and Verilator-linted checkers in `backend/knowledge/sva/`.

![ChipSutra core latency progression](./docs/assets/chipsutra-latency.svg)

![ChipSutra verification accuracy and honesty score](./docs/assets/chipsutra-accuracy.svg)

![ChipSutra knowledge graph and SVA checker growth](./docs/assets/chipsutra-knowledge.svg)

---

## 🚀 Quick start

**Prerequisites**: **6 GB RAM** (8 GB recommended). The repo **installs/configures what it can** via scripts; Docker Desktop is installed via `winget` on Windows (one-time, ~500MB). Details: **[docs/AUTOMATED_SETUP.md](./docs/AUTOMATED_SETUP.md)**.

### Windows (recommended — one repo command)

```powershell
git clone https://github.com/sriharshaduppalli/ChipSutra.git
cd ChipSutra
.\setup.ps1 -InstallDependencies
# After restart + Docker Desktop running:
.\setup.ps1 -Start
```

Or from `scripts/`: `.\scripts\setup-windows.ps1 -InstallDependencies` then `-Start`.

### Linux / macOS

```bash
git clone https://github.com/sriharshaduppalli/ChipSutra.git
cd ChipSutra
chmod +x scripts/setup.sh scripts/bootstrap.sh
./scripts/setup.sh --install-deps   # prints install hints if Docker missing
./scripts/setup.sh --start
```

### Already have Docker?

```powershell
.\scripts\bootstrap.ps1
docker compose up --build
```

**Skip the local backend rebuild** (pull GHCR `:edge` / a release tag). Omit `--build`:

```bash
docker compose -f docker-compose.yml -f docker-compose.ghcr.yml up -d
# CHIPSUTRA_TAG=1.2.0 docker compose -f docker-compose.yml -f docker-compose.ghcr.yml up -d
```

NVIDIA GPU for Ollama: add `-f docker-compose.gpu.yml`. STA demo liberty: [docs/STA_LIBERTY.md](./docs/STA_LIBERTY.md). 60-second first project: **Projects → 60s wizard (counter)**.

Then open **http://localhost:3000**. Sign up with any email → upload RTL → click **Generate**.

**That's it.** Zero API keys required. No credit card. The default LLM is **`chipsutra-vlsi:3b`** (built locally from open Qwen weights via Ollama). See [ChipSutra-VLSI-LLM](https://github.com/sriharshaduppalli/ChipSutra-VLSI-LLM).

Open-source deploy checklist: **[docs/OPEN_SOURCE.md](./docs/OPEN_SOURCE.md)** · **Production / chipsutra.org:** **[docs/PRODUCTION.md](./docs/PRODUCTION.md)** · **[docs/CHIPSUTRA_ORG_LAUNCH.md](./docs/CHIPSUTRA_ORG_LAUNCH.md)**

**No Docker / no local Mongo?** Start here: **[Step 1 — MongoDB Atlas](./docs/MONGODB_ATLAS_SETUP.md)** then `.\setup-native.ps1`

### Which setup path?

| Path | Best for | Verilator sim |
|------|----------|----------------|
| **Docker Compose** (`setup.ps1 -Start`) | Full stack on Linux/macOS; Windows when Docker pulls work | Real lint / compile / VCD |
| **Native Windows** (`setup-native.ps1`) | AI + UI when Docker Hub pulls fail | Mock sim only — use Docker or WSL2 for real sim |

Real Verilator on Windows (hybrid backend): **[docs/VERILATOR_WINDOWS.md](./docs/VERILATOR_WINDOWS.md)** (`docker-compose.backend-verilator.yml`).

Frontend: **Yarn** is primary (`yarn install` / `yarn start`); **npm** works with `frontend/.npmrc` (see `package.json` overrides).

### First-run behavior
1. Docker pulls MongoDB, Ollama, and base images (~2 min)
2. Ollama pulls `qwen2.5-coder:3b`, then builds **`chipsutra-vlsi:3b`** (~2 GB base, one-time)
3. Backend (public PyPI deps only), frontend, and Verilator toolchain come online
4. First generation may take ~30–90s while the model loads into RAM

---

## 🎯 Live Example

**Input** — a tiny 8-bit counter (`counter.sv`, 3 lines):
```systemverilog
module counter(input clk, input rst, output reg [7:0] q);
  always @(posedge clk or posedge rst) if (rst) q<=0; else q<=q+1;
endmodule
```

**Output in ~7 seconds** — full UVM testbench with driver, monitor, scoreboard, reference model, and mismatch check:
```systemverilog
// UVM Testbench for 8-bit counter (auto-generated by ChipSutra)
class counter_txn extends uvm_sequence_item;
  rand bit rst; bit [7:0] q;
  `uvm_object_utils_begin(counter_txn)
    `uvm_field_int(rst, UVM_ALL_FLAGS)
    `uvm_field_int(q,   UVM_ALL_FLAGS)
  `uvm_object_utils_end
endclass

interface counter_if(input logic clk); logic rst; logic [7:0] q; endinterface

class counter_driver extends uvm_driver#(counter_txn) …
class counter_monitor extends uvm_monitor …
class counter_sb extends uvm_scoreboard …
  virtual function void write(counter_txn t);
    if(t.rst) exp_q=0; else exp_q++;
    if(t.q!=exp_q) `uvm_error("SB",$sformatf("Mismatch exp=%0d got=%0d",exp_q,t.q))
  endfunction
```

Then click **Simulate → Compile + Run** and get a real VCD trace back, viewable in the built-in waveform viewer. That's the complete flow.

---

## ✨ Features

<table>
<tr><td width="50%">

### 🤖 10 AI Generation Modules
- Testbench — Pure SV closed loop on Verilator from **RTL or a spec port list**; every result is labelled **golden** / **unproven** / **refuse** (see [what a bench claims](docs/SUPPORTED_FEATURES.md#what-a-generated-testbench-claims)); UVM/OVM/VMM as vendor-sim export. Proven benches from this workspace are retrieved into the next prompt; an unproven bench can be **promoted** only after it kills a mutant. Fail→fix pairs and engineer edits feed a later QLoRA pass ([LORA.md](models/chipsutra-vlsi/LORA.md))
- SVA Assertions
- Checkers & Reference Models
- Covergroups
- Spec → RTL
- RTL → Spec
- Testplan / Coverage Plan
- Coverage-Hole Tests
- Debug Analysis
- Formal Hints (SVA properties)

</td><td width="50%">

### 🔬 Real Verification Toolchain
- **Verilator** lint + compile + run + VCD capture
- Seeded **regression matrix** (parallel workers, coverage, trends)
- Project **lint policy / waivers**
- **SymbiYosys** formal verification (Yosys + Z3 SMT)
- **Yosys synthesis / equivalence / eqy LEC** (eqy optional; falls back) + synth artifacts
- **OpenSTA** SDC/TCL scaffold (liberty still required for real STA)
- In-browser **VCD waveform viewer** with hierarchy/search/zoom/cursor
- Experimental **CDC/RDC** (heuristic + Yosys JSON) + **cocotb** scaffold/runner
- **Coverage** heatmap + hole ranking + trends/merge
- **Monaco** code editor with SV syntax highlighting

</td></tr>
<tr><td>

### 👥 Team Collaboration
- Workspaces / Orgs with roles (owner/admin/member)
- Invite by email, editor/viewer permissions
- Threaded comments on every generation
- Activity log per workspace
- In-app notifications (bell icon + unread count)

</td><td>

### 🧩 Chiplet-Era Templates
- UCIe Basic + FLIT layer
- BoW die-to-die interconnect
- Chiplet Power Sequencing
- Chiplet Root-of-Trust
- AXI4 IP
- Copy-prompt-to-clipboard → use in any project

</td></tr>
<tr><td>

### 🔌 Zero-Config LLM
- **ChipSutra-VLSI** on **Ollama** (bundled, zero-key, default — [model repo](https://github.com/sriharshaduppalli/ChipSutra-VLSI-LLM))
- Optional Anthropic Claude Sonnet 4.5
- Optional OpenAI GPT-5.2
- Auto-detects & prefers highest quality available
- Model routing is transparent to users

</td><td>

### 🚢 CI/CD Integration
- Downloadable GitHub Actions workflow
- Webhook stub for AI review on PRs
- Verilator lint on changed files
- Optional ChipSutra AI review trigger
- CI events log in dashboard

</td></tr>
</table>

---

## 🏗️ How it works

```
      ┌─────────────────────────┐
      │   React SPA (port 3000) │  Monaco · WaveDrom · Framer Motion
      └───────────┬─────────────┘
                  │ /api/*
      ┌───────────▼─────────────┐        ┌──────────────────────────┐
      │  FastAPI (port 8001)    │───────►│  Ollama — chipsutra-vlsi:3b │
      │  SSE streams · JWT      │        │  (from Qwen2.5-Coder, local) │
      └───┬───────┬────────┬────┘        └──────────────────────────┘
          │       │        │              (fallback: Claude / GPT / Emergent)
          │       │        ├───► Verilator (--cc --exe --build --trace --timing)
          │       │        └───► SymbiYosys + Yosys + Z3 SMT
          │       │
          │       └───► MongoDB (users, projects, generations, workspaces)
          │
          └───► Local disk storage (./storage) or Emergent Object Storage
```

**Every LLM call, every simulation, every waveform stays on your machine.** No data leaves your infrastructure unless you explicitly configure an external LLM provider.

---

## 🎨 Screenshots

_Add screenshots to `docs/screenshots/` — placeholders below._

<table>
<tr>
<td><img alt="Landing" src="docs/screenshots/landing.png" width="100%" onerror="this.style.display='none'"/><sub>Landing page — silicon-slate + oscilloscope-green</sub></td>
<td><img alt="Generate" src="docs/screenshots/generate.png" width="100%" onerror="this.style.display='none'"/><sub>AI module picker → Monaco streaming output</sub></td>
</tr>
<tr>
<td><img alt="Waveform" src="docs/screenshots/waveform.png" width="100%" onerror="this.style.display='none'"/><sub>In-browser VCD viewer</sub></td>
<td><img alt="Coverage" src="docs/screenshots/coverage.png" width="100%" onerror="this.style.display='none'"/><sub>Coverage heatmap + hole ranking</sub></td>
</tr>
</table>

---

## ⚙️ Configuration options

All optional — the defaults just work out of the box.

### LLM providers (`backend/.env`)

| Variable | What it does | Default |
|---|---|---|
| `OLLAMA_URL` | Local Ollama server | `http://ollama:11434` (auto-set in docker) |
| `OLLAMA_MODEL` | ChipSutra-VLSI tag | `chipsutra-vlsi:3b` |
| `OLLAMA_BASE_MODEL` | Base weights for `ollama create` | `qwen2.5-coder:3b` |
| `ANTHROPIC_API_KEY` | Use Claude Sonnet 4.5 (paid, best quality) | *(unset)* |
| `OPENAI_API_KEY` | Use GPT-5.2 (paid) | *(unset)* |
| `EMERGENT_LLM_KEY` | Emergent Universal Key | *(unset)* |

**Want higher quality with more RAM?** Use tags from [ChipSutra-VLSI-LLM](https://github.com/sriharshaduppalli/ChipSutra-VLSI-LLM):
- `chipsutra-vlsi:1.5b` — ~4 GB RAM
- `chipsutra-vlsi:3b` — default, ~6 GB RAM
- `chipsutra-vlsi:7b` — ~10 GB RAM
- Raw Qwen: `qwen2.5-coder:7b` if you skip the custom Modelfile

### Google Sign-in (optional)
Leave blank to hide the Google button. To enable, create OAuth credentials at [Google Cloud Console](https://console.cloud.google.com/apis/credentials) and set:
```
GOOGLE_CLIENT_ID=...
GOOGLE_CLIENT_SECRET=...
GOOGLE_REDIRECT_URI=http://localhost:8001/api/auth/google/callback
FRONTEND_URL=http://localhost:3000
```

### Storage (optional)
- `STORAGE_MODE=local` (default) — uses `./storage` on disk
- `STORAGE_MODE=emergent` — uses Emergent Object Storage (requires `EMERGENT_LLM_KEY`)

Full self-host + production deploy guide: **[SELF_HOST.md](./SELF_HOST.md)**

---

## 📈 Community & tracking

**GitHub gives you built-in analytics** for this repo:
- **Clones**: https://github.com/sriharshaduppalli/ChipSutra/graphs/traffic → clones + visitors + referrers
- **Stars & Forks**: counted on the repo homepage
- **API access**: `curl -H "Authorization: token <PAT>" https://api.github.com/repos/sriharshaduppalli/ChipSutra/traffic/clones` (needs push access + `repo` scope)

For deeper insight, hook up:
- **Plausible** or **Umami** for privacy-friendly web analytics on your hosted deployment
- **PostHog** for product analytics on the SaaS side

### Optional anonymous telemetry
Set `TELEMETRY_ENABLED=true` in `backend/.env` and every backend startup will send a **one-line anonymous ping** (version + random UUID, no user data) so you can count active installations. Opt-out is the default.

---

## 🔧 Troubleshooting

| Symptom | Fix |
|---------|-----|
| `docker` not recognized | `.\setup.ps1 -InstallDependencies`, restart PC, [AUTOMATED_SETUP.md](docs/AUTOMATED_SETUP.md) |
| **Server: Docker Desktop is unable to start** | [DOCKER_WINDOWS_TROUBLESHOOTING.md](docs/DOCKER_WINDOWS_TROUBLESHOOTING.md) (WSL2, virtualization, reset) |
| **Pull failed / CloudFront EOF** | Retry `docker compose pull`; [DOCKER_PULL_TROUBLESHOOTING.md](docs/DOCKER_PULL_TROUBLESHOOTING.md) |
| Generate fails: model not found | Wait for `ollama-create` to finish on first boot; check `curl http://localhost:11434/api/tags` for `chipsutra-vlsi:3b` |
| UI shows “ChipSutra-VLSI — starting…” | Ollama still pulling weights (~2 GB first time); wait 5–15 min on slow networks |
| Slow first token | Normal — model loads into RAM once; later runs are faster |
| Verilator UVM errors | UVM is LLM-style TB; use block-level SV or a vendor simulator for full UVM |
| Formal (SBY) warnings | Upgrade Yosys ≥ 0.35 — see [SELF_HOST.md](./SELF_HOST.md) |

Health check: `curl http://localhost:8001/api/health` → `llm_providers.ollama` and `ollama.ready`.

---

**Q: Do I need an API key to use it?**
No. Ollama runs locally and is bundled in Docker Compose. Zero keys required.

**Q: What if I want better quality output?**
Set `ANTHROPIC_API_KEY=sk-ant-...` in `backend/.env` — ChipSutra will automatically prefer Claude Sonnet 4.5 over local Ollama for higher-quality testbenches.

**Q: How much RAM does it need?**
- Default **`chipsutra-vlsi:3b`**: **6 GB** system RAM (8 GB comfortable)
- `chipsutra-vlsi:1.5b`: ~4 GB
- `chipsutra-vlsi:7b`: ~10 GB
- Optional Claude/GPT via API: same ChipSutra stack; inference runs in the cloud

**Q: Is ChipSutra-VLSI as good as Claude/GPT?**
It is tuned for **VLSI/UVM/SVA** and costs **$0 per token** on your hardware. Cloud models are still stronger on huge SoCs and subtle specs — use them optionally via API keys. See [ChipSutra-VLSI-LLM](https://github.com/sriharshaduppalli/ChipSutra-VLSI-LLM).

**Q: Can I run it on a MacBook / laptop?**
Yes. Ollama supports Apple Silicon acceleration. Docker Compose works on macOS, Linux, and Windows.

**Q: Is my RTL uploaded anywhere?**
Only to your local Docker container. Nothing leaves your machine unless you configure an external LLM provider.

**Q: Can I use this commercially?**
Yes — MIT license with attribution. You must keep "Powered by ChipSutra" visible in derivative UIs. For commercial rebranding, contact `verification@chipsutra.ai`.

**Q: What about actual simulation (not just generation)?**
Verilator is fully integrated. Select mode `Compile + Run` in the Simulate modal — it compiles your RTL+TB, executes, captures a VCD, and stores it back as a project file viewable in the built-in waveform viewer.

**Q: Formal verification?**
SymbiYosys is wired in but Debian's default Yosys 0.23 is version-mismatched with the latest SBY. Build Yosys ≥ 0.35 from source for full formal proofs — see [SELF_HOST.md](./SELF_HOST.md#troubleshooting).

---

## 🛣️ Roadmap

See **[ROADMAP.md](./ROADMAP.md)** for Community vs Enterprise plans.

Highlights:

- [x] Zero-key local LLM (ChipSutra-VLSI + Ollama)
- [x] Public PyPI Docker build (`requirements-oss.txt`)
- [x] Real Verilator compile+run+VCD
- [x] SymbiYosys formal integration
- [x] Team workspaces + roles + activity log
- [x] In-app notifications
- [x] GitHub Actions template
- [ ] Pre-built Docker Hub / GHCR images (skip build step)
- [ ] CXL / HBM / D2D template gallery
- [ ] Regression dashboard (pass/fail sparklines per project)
- [ ] Full CI webhook AI review worker
- [ ] Yosys ≥ 0.35 in the default Docker image
- [ ] Redis-backed rate limiter (multi-pod)

Have an idea? Open an issue: https://github.com/sriharshaduppalli/ChipSutra/issues

---

## 🤝 Contributing

Contributions are welcome. Please:
1. Fork the repo
2. Create a feature branch (`git checkout -b feat/my-feature`)
3. Run **`./scripts/validate-community.sh`** (or `scripts/validate-community.ps1` on Windows)
4. Submit a PR against `main`

CI runs the same checks on every PR, and a merge to `main` builds, publishes images,
and deploys chipsutra.org on its own — see **[docs/AUTOMATION.md](./docs/AUTOMATION.md)**.

See **[docs/CONTRIBUTOR_GUIDE.md](./docs/CONTRIBUTOR_GUIDE.md)** and **[docs/SUPPORTED_FEATURES.md](./docs/SUPPORTED_FEATURES.md)**.

---

## 📜 License & Ownership

- **Software license**: MIT with attribution — see [LICENSE](./LICENSE)
- **Trademark**: "ChipSutra™" is a trademark of Sri Harsha Duppalli
- **Attribution requirement**: Derivative UIs must keep "Powered by ChipSutra" + link to this repo
- **Ownership**: This project — code, brand, domain, hosted deployment — belongs to Sri Harsha Duppalli ([@sriharshaduppalli](https://github.com/sriharshaduppalli))
- **Commercial re-branding**: reach out at `verification@chipsutra.ai`

---

## 📞 Contact

- 🌐 Website: **https://chipsutra.org**
- 🐛 Issues: https://github.com/sriharshaduppalli/ChipSutra/issues
- 📧 Email: `verification@chipsutra.ai`

---

<div align="center">

**Made with ❤️ in India — for verification engineers, by verification engineers.**

⭐ Star this repo if ChipSutra saves you an afternoon of writing UVM boilerplate!

</div>
