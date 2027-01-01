"""Kaggle 2x T4 QLoRA training script for ChipSutra-VLSI-7B (DeepSeek-Coder-6.7B).

Base model: deepseek-ai/deepseek-coder-6.7b-instruct (override with --base-model).
Input JSONL: ChatML `{"messages": [{"role": "system"|"user"|"assistant", "content": "..."}]}`
produced by `backend/scripts/export_lora_dataset.py`.

Usage (Kaggle notebook with Accelerator = GPU T4 x2, Internet = On):
  pip install -q "transformers>=4.46" "peft>=0.13" "trl>=0.12" "bitsandbytes>=0.44" "datasets>=3.0" "accelerate>=1.0"
  python train_chipsutra_7b_kaggle.py --data /kaggle/input/chipsutra-dataset/train.jsonl --out /kaggle/working/chipsutra-7b-lora --merge

After training, merge + quantize to Q4_K_M GGUF with llama.cpp and upload to GitHub Releases.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Dict, List


DEFAULT_BASE_MODEL = "deepseek-ai/deepseek-coder-6.7b-instruct"


def load_chat_jsonl(path: Path) -> List[Dict]:
    rows: List[Dict] = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            msgs = obj.get("messages")
            if isinstance(msgs, list) and len(msgs) >= 2:
                rows.append({"messages": msgs})
    if not rows:
        raise ValueError(f"No valid chat `messages` rows found in {path}")
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Train ChipSutra-VLSI-7B with QLoRA on Kaggle 2x T4")
    parser.add_argument("--base-model", default=DEFAULT_BASE_MODEL)
    parser.add_argument("--data", required=True, help="Path to JSONL with `messages` rows")
    parser.add_argument("--out", default="/kaggle/working/chipsutra-7b-lora")
    parser.add_argument("--epochs", type=float, default=1.0)
    parser.add_argument("--lr", type=float, default=1e-4)
    parser.add_argument("--max-seq-len", type=int, default=4096)
    parser.add_argument("--lora-r", type=int, default=16)
    parser.add_argument("--lora-alpha", type=int, default=32)
    parser.add_argument("--merge", action="store_true", help="Also save merged FP16 model for GGUF conversion")
    args = parser.parse_args()

    import inspect
    import torch
    from datasets import Dataset
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig, TrainingArguments
    from trl import SFTConfig, SFTTrainer

    rows = load_chat_jsonl(Path(args.data))
    print(f"Loaded {len(rows)} training rows from {args.data}")

    tokenizer = AutoTokenizer.from_pretrained(args.base_model, trust_remote_code=False)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    def format_row(example: Dict) -> Dict[str, str]:
        return {
            "text": tokenizer.apply_chat_template(
                example["messages"],
                tokenize=False,
                add_generation_prompt=False,
            )
        }

    ds = Dataset.from_list(rows).map(format_row, remove_columns=["messages"])

    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=torch.float16,  # T4 does not support native bf16
    )

    model = AutoModelForCausalLM.from_pretrained(
        args.base_model,
        quantization_config=bnb_config,
        device_map="auto",
        torch_dtype=torch.float16,
        trust_remote_code=False,
    )
    model.config.use_cache = False
    model = prepare_model_for_kbit_training(model)

    lora_cfg = LoraConfig(
        r=args.lora_r,
        lora_alpha=args.lora_alpha,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    )
    model = get_peft_model(model, lora_cfg)
    model.print_trainable_parameters()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    grad_accum = 16
    total_steps = max(1, int((len(ds) * args.epochs) / grad_accum))
    warmup_steps = max(1, int(total_steps * 0.05))

    sft_cfg_params = inspect.signature(SFTConfig.__init__).parameters
    cfg_kwargs: Dict = {
        "output_dir": str(out_dir / "checkpoints"),
        "num_train_epochs": args.epochs,
        "per_device_train_batch_size": 1,
        "gradient_accumulation_steps": grad_accum,
        "learning_rate": args.lr,
        "lr_scheduler_type": "cosine",
        "fp16": True,
        "bf16": False,
        "logging_steps": 10,
        "save_strategy": "no",
        "optim": "paged_adamw_8bit",
        "gradient_checkpointing": True,
        "report_to": "none",
        "seed": 42,
    }
    if "warmup_steps" in sft_cfg_params:
        cfg_kwargs["warmup_steps"] = warmup_steps
    elif "warmup_ratio" in sft_cfg_params:
        cfg_kwargs["warmup_ratio"] = 0.05
    if "dataset_text_field" in sft_cfg_params:
        cfg_kwargs["dataset_text_field"] = "text"
    if "max_length" in sft_cfg_params:
        cfg_kwargs["max_length"] = args.max_seq_len
    elif "max_seq_length" in sft_cfg_params:
        cfg_kwargs["max_seq_length"] = args.max_seq_len

    train_args = SFTConfig(**cfg_kwargs)

    trainer_params = inspect.signature(SFTTrainer.__init__).parameters
    trainer_kwargs: Dict = {
        "model": model,
        "train_dataset": ds,
        "args": train_args,
    }
    if "processing_class" in trainer_params:
        trainer_kwargs["processing_class"] = tokenizer
    elif "tokenizer" in trainer_params:
        trainer_kwargs["tokenizer"] = tokenizer
    if "dataset_text_field" in trainer_params and "dataset_text_field" not in cfg_kwargs:
        trainer_kwargs["dataset_text_field"] = "text"
    if "max_seq_length" in trainer_params and "max_seq_length" not in cfg_kwargs and "max_length" not in cfg_kwargs:
        trainer_kwargs["max_seq_length"] = args.max_seq_len

    trainer = SFTTrainer(**trainer_kwargs)
    trainer.train()

    adapter_dir = out_dir / "adapter"
    model.save_pretrained(str(adapter_dir))
    tokenizer.save_pretrained(str(adapter_dir))
    print(f"Saved LoRA adapter to {adapter_dir}")

    if args.merge:
        from peft import PeftModel

        del model, trainer
        torch.cuda.empty_cache()

        base = AutoModelForCausalLM.from_pretrained(
            args.base_model,
            dtype=torch.float16,
            device_map="cpu",
            trust_remote_code=False,
        )
        merged = PeftModel.from_pretrained(base, str(adapter_dir)).merge_and_unload()
        merged_dir = out_dir / "merged_fp16"
        merged.save_pretrained(str(merged_dir), safe_serialization=True)
        tokenizer.save_pretrained(str(merged_dir))
        print(f"Saved merged FP16 model to {merged_dir}")
        print("Next: convert_hf_to_gguf.py -> llama-quantize Q4_K_M -> upload to GitHub Releases")


if __name__ == "__main__":
    main()
