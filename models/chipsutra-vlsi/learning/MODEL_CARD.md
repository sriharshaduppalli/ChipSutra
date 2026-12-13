# ChipSutra-VLSI model card (learning state)

Generated 2026-12-13 UTC by `scripts/learning_cycle.py`. Prompt/Modelfile version `1.8.1`.

## What the model is

`chipsutra-vlsi` = Qwen2.5-Coder (3b/7b) + ChipSutra Modelfile system prompt + baked few-shots.
Known DUT classes are benched by Python skeletons; the model writes benches for the rest and
repairs its own output from Verilator/sim evidence. The skeleton gate (`prove_designs.py`) is the judge.

## Learning loops

| Loop | State | Evidence |
|---|---|---|
| Exemplar memory (in-context, per DUT class) | live | 0 proven benches, 0 engineer-approved |
| Fail→fix pairs (Verilator/sim/human) | live | 0 pairs (0 verified, 0 human) |
| Preference pairs (raw draft vs passing final) | live | 0 |
| Engineer feedback | live | +1: 0, -1: 0 |
| QLoRA fine-tune | collecting | 0/200 pairs, 0/300 experiences |

## Exported this cycle

- SFT rows: 0
- Repair rows: 0
- Preference pairs: 0
- Files: `C:\Users\sriha\AppData\Local\Temp\cs_lora_smoke`
- Modelfile MESSAGE candidates written: 0 (review `MESSAGES_candidate.txt`)

## Where experience comes from


## Gate

- Not run this cycle (`--gate` to include). Train only on a green gate.

## Next step

Collecting: 0/200 fail→fix pairs, 0/300 experiences. Exemplar memory is live meanwhile.

Fine-tune recipe: `models/chipsutra-vlsi/LORA.md`. Training stays on-prem; this repo never ships weights.
