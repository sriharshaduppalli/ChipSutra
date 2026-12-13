# ChipSutra ↔ ChipSutra-VLSI-LLM sync

## Repos

| Repo | Role |
|------|------|
| ChipSutra (this repo) | **Canonical.** `models/chipsutra-vlsi/` holds the Modelfiles, VERSION, and model docs |
| [ChipSutra-VLSI-LLM](https://github.com/sriharshaduppalli/ChipSutra-VLSI-LLM) | **Published mirror.** Same files, laid out for standalone use |

**This direction is inverted from the original design.** The doc previously said the LLM repo was
canonical and copied repo → ChipSutra. That stopped being true: the architecture work (slim
SYSTEM, one layered TB shape, `num_ctx` 4096, `repeat_penalty` 1.05, baked few-shot) happened in
`models/chipsutra-vlsi/`, far ahead of the repo, which had stalled at v1.2.1.

Running the old sync would have **regressed the product**, including back to `repeat_penalty 1.18`
— a measured defect that punished repeated port names and `@(posedge clk)`.

## When you change the LLM

1. Edit **`models/chipsutra-vlsi/`** in this repo (Modelfile SYSTEM text, baked MESSAGE few-shots,
   VERSION).
2. Verify the model still produces a compile-clean bench — do not ship a prompt change blind.
3. Export to the public mirror:
   ```bash
   python scripts/export_vlsi_llm.py --repo ../ChipSutra-VLSI-LLM
   ```
4. Review the mirror diff, commit, and tag `v<VERSION>` there.
5. Rebuild Ollama tags locally:
   - Compose `ollama-bootstrap` recreates when `VERSION` changes (or set `OLLAMA_FORCE_RECREATE=1`)
   - Native: `ollama create chipsutra-vlsi:3b -f models/chipsutra-vlsi/Modelfile.3b`

## Drift check (CI)

```bash
python scripts/export_vlsi_llm.py --repo ../ChipSutra-VLSI-LLM --check
```

Exit code 1 means the mirror is stale. Run it in CI so the two copies cannot silently diverge again
— that divergence is what made the public repo ship a 4,096-token window, a 1.18 repeat penalty,
and no baked few-shot while the product ran on 1.05 with a few-shot.

Mirrored files: `Modelfile.{1.5b,3b,7b,14b}`, `VERSION`, `COMPETITIVE.md`, and the RAG prompts
`vlsi_protocols_compact.txt`, `vlsi_soc_dft_power.txt`, `vlsi_verification_glossary.txt`,
`covergroup_patterns.txt`.

**Not mirrored on purpose:** `LORA.md` is ChipSutra-internal (it references `scripts/export_lora_dataset.py`
and `storage/learning/`, which do not exist in the mirror). The mirror keeps its own
`docs/FINE_TUNING.md` for standalone users.

## Compose

All compose files use **`ollama-bootstrap`**. Set in `.env` or shell:

```env
OLLAMA_MODEL=chipsutra-vlsi:7b
```

## Optional git submodule

```bash
git submodule add https://github.com/sriharshaduppalli/ChipSutra-VLSI-LLM.git external/ChipSutra-VLSI-LLM
python scripts/export_vlsi_llm.py --repo external/ChipSutra-VLSI-LLM
```

Submodule is **optional**; the vendored copy keeps single-repo clones simple.

See also: [LLM_ACCURACY.md](./LLM_ACCURACY.md), [ENHANCEMENTS.md](./ENHANCEMENTS.md).
