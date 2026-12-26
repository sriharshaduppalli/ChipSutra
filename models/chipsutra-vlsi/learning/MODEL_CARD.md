# ChipSutra-VLSI model card (learning state)

Generated 2026-12-26 19:42 UTC by `scripts/learning_cycle.py`. Prompt/Modelfile version `1.11.0`.

## What the model is

`chipsutra-vlsi` = Qwen2.5-Coder (3b/7b) + ChipSutra Modelfile system prompt + baked few-shots.
Known DUT classes are benched by Python skeletons; the model writes benches for the rest and
repairs its own output from Verilator/sim evidence. The skeleton gate (`prove_designs.py`) is the judge.

## Learning loops

| Loop | State | Evidence |
|---|---|---|
| Exemplar memory (in-context, per DUT class) | live | 2 proven benches, 0 engineer-approved |
| Fail→fix pairs (Verilator/sim/human) | live | 8 pairs (4 verified, 0 human) |
| Preference pairs (raw draft vs passing final) | live | 2 |
| Engineer feedback | live | +1: 0, -1: 0 |
| QLoRA fine-tune | collecting | 10/200 pairs, 9/300 experiences |

## Exported this cycle

- SFT rows: 2
- Repair rows: 4
- Preference pairs: 2
- Files: `backend/storage/lora`

## Where experience comes from

- counter: 4 generations, 2 usable as exemplars
- generic: 4 generations, 0 usable as exemplars
- uart: 1 generations, 0 usable as exemplars

## Recurring failure categories

- verilator_mechanical: 3
- parse: 2
- sim_repair: 2
- sim: 1

## Gate

- Not run this cycle (`--gate` to include). Train only on a green gate.

## Next step

Collecting: 10/200 fail→fix pairs, 9/300 experiences. Exemplar memory is live meanwhile.

Fine-tune recipe: `models/chipsutra-vlsi/LORA.md`. Training stays on-prem; this repo never ships weights.
