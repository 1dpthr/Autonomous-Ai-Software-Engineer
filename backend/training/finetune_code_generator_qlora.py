"""QLoRA fine-tuning script for AISE's code/UI generation model (GPU required).

This script does NOT run full LLM fine-tuning on a CPU-only laptop. Run it on
a CUDA GPU (e.g. Google Colab T4/L4, Kaggle GPU, or a local NVIDIA workstation)
after installing the GPU dependencies:

    pip install torch transformers datasets peft trl bitsandbytes accelerate

It supports:
  1. Exporting AISE's own structured SRS-to-project JSON examples to JSONL
     (`--export-srs-jsonl`) so you can verify your dataset format locally on CPU.
  2. Fine-tuning a coder base model (default: Qwen/Qwen2.5-Coder-3B-Instruct)
     using 4-bit QLoRA on a real Hugging Face code-instruction dataset such as
     `bigcode/self-oss-instruct-sc2-exec-filter-50k` or
     `m-a-p/CodeFeedback-Filtered-Instruction`, optionally mixed with your own
     AISE SRS-to-JSONL pairs.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any


BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.generation import build_app_spec, detect_roles, generate_locally
from app.srs import extract_locally

DEFAULT_BASE_MODEL = "Qwen/Qwen2.5-Coder-3B-Instruct"
DEFAULT_HF_DATASET = "bigcode/self-oss-instruct-sc2-exec-filter-50k"
DEFAULT_OUTPUT_DIR = BACKEND_DIR / "training-data" / "models" / "aise-coder-qlora"
DEFAULT_JSONL_PATH = (
    BACKEND_DIR / "training-data" / "aise-srs-to-code-samples.jsonl"
)

SYSTEM_PROMPT = (
    "You are AISE, a software-engineering assistant that converts structured "
    "Software Requirements Specifications (SRS) into clean full-stack project "
    "files (FastAPI backend, React/TypeScript frontend, static HTML/CSS preview, "
    "and unittest tests). Return only valid JSON with a top-level `files` object "
    "mapping relative POSIX paths to UTF-8 file contents."
)


def _format_hf_row(row: dict[str, Any]) -> dict[str, list[dict[str, str]]] | None:
    """Normalize common Hugging Face code-instruction schemas to chat messages."""
    if isinstance(row.get("messages"), list) and row["messages"]:
        msgs = [
            {"role": str(m["role"]), "content": str(m["content"])}
            for m in row["messages"]
            if isinstance(m, dict) and m.get("role") and m.get("content")
        ]
        if len(msgs) >= 2:
            return {"messages": msgs}

    instruction = (
        row.get("instruction")
        or row.get("prompt")
        or row.get("query")
        or ""
    )
    response = (
        row.get("response")
        or row.get("output")
        or row.get("answer")
        or ""
    )
    extra_input = row.get("input") or ""
    if extra_input:
        instruction = f"{instruction}\n\n{extra_input}".strip()
    if not str(instruction).strip() or not str(response).strip():
        return None
    return {
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": str(instruction).strip()},
            {"role": "assistant", "content": str(response).strip()},
        ]
    }


def export_srs_jsonl(db_path: Path, output_path: Path) -> int:
    """Export stored AISE projects as SRS-to-files chat-JSONL training records."""
    if not db_path.is_file():
        raise FileNotFoundError(f"SQLite database not found: {db_path}")

    connection = sqlite3.connect(db_path)
    try:
        rows = connection.execute(
            "SELECT id, name, srs_text, requirements_json FROM projects"
        ).fetchall()
    finally:
        connection.close()

    records: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for _project_id, name, srs_text, requirements_json in rows:
        key = (name or "").strip().lower()
        if key in seen_names:
            continue
        seen_names.add(key)

        try:
            requirements = extract_locally(srs_text) if srs_text else json.loads(requirements_json)
        except ValueError:
            requirements = json.loads(requirements_json)
        if not requirements:
            continue

        roles = detect_roles(requirements)
        modules = build_app_spec(requirements, name)
        files = generate_locally(requirements, name)

        compact_reqs = [
            {"id": req["id"], "text": str(req["text"])[:240]}
            for req in requirements[:80]
        ]
        compact_modules = [
            {
                "key": m["key"],
                "title": m["shortTitle"],
                "role": m["role"],
                "screens": m["screens"],
                "actions": m["actions"],
            }
            for m in modules
        ]

        # Produce focused per-stage examples matching AISE's runtime stages.
        stages = [
            ("backend", ["backend/app.py", "backend/requirements.txt"]),
            (
                "frontend",
                [
                    "frontend/index.html",
                    "frontend/package.json",
                    "frontend/src/App.tsx",
                    "frontend/src/main.tsx",
                    "frontend/src/style.css",
                    "frontend/preview.html",
                ],
            ),
            ("tests", ["tests/test_backend.py", "tests/test_traceability.py"]),
        ]
        for stage_name, stage_paths in stages:
            stage_files = {p: files[p] for p in stage_paths if p in files}
            if not stage_files:
                continue
            user_payload = {
                "stage": stage_name,
                "project_name": name,
                "roles": roles,
                "modules": compact_modules,
                "requirements": compact_reqs,
                "requested_paths": list(stage_files.keys()),
            }
            records.append(
                {
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {
                            "role": "user",
                            "content": json.dumps(user_payload, ensure_ascii=False),
                        },
                        {
                            "role": "assistant",
                            "content": json.dumps(
                                {"files": stage_files}, ensure_ascii=False
                            ),
                        },
                    ]
                }
            )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return len(records)


def run_qlora_training(args: argparse.Namespace) -> None:
    """Fine-tune a coding LLM with 4-bit QLoRA (requires CUDA GPU)."""
    try:
        import torch
        from datasets import Dataset, concatenate_datasets, load_dataset
        from peft import LoraConfig
        from transformers import (
            AutoModelForCausalLM,
            AutoTokenizer,
            BitsAndBytesConfig,
            TrainingArguments,
        )
        from trl import SFTTrainer
    except ImportError as error:
        raise SystemExit(
            f"Missing GPU fine-tuning dependency: {error}\n"
            "Install on a CUDA GPU machine (e.g. Google Colab):\n"
            "  pip install torch transformers datasets peft trl bitsandbytes accelerate"
        ) from error

    if not torch.cuda.is_available():
        raise SystemExit(
            "No CUDA GPU detected on this machine. Fine-tuning a 3B+ code LLM "
            "on CPU is impractical before a deadline. Run this script on Google "
            "Colab (T4/L4 GPU) or Kaggle GPU — see backend/training/COLAB_FINETUNE.md."
        )

    print(f"Loading base model: {args.model}")
    tokenizer = AutoTokenizer.from_pretrained(args.model, trust_remote_code=True)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16,
    )
    model = AutoModelForCausalLM.from_pretrained(
        args.model,
        quantization_config=bnb_config,
        device_map="auto",
        trust_remote_code=True,
    )

    print(f"Loading Hugging Face dataset: {args.dataset} (max {args.max_samples} rows)")
    hf_raw = load_dataset(args.dataset, split="train")
    if args.max_samples and len(hf_raw) > args.max_samples:
        hf_raw = hf_raw.select(range(args.max_samples))

    formatted_rows = []
    for row in hf_raw:
        formatted = _format_hf_row(dict(row))
        if formatted is not None:
            formatted_rows.append(formatted)
    if not formatted_rows:
        raise SystemExit(f"Could not extract chat pairs from dataset {args.dataset}.")

    train_dataset = Dataset.from_list(formatted_rows)

    if args.extra_jsonl and Path(args.extra_jsonl).is_file():
        extra_rows = [
            json.loads(line)
            for line in Path(args.extra_jsonl).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if extra_rows:
            print(f"Mixing in {len(extra_rows)} AISE SRS-to-code examples from {args.extra_jsonl}")
            extra_ds = Dataset.from_list(extra_rows)
            train_dataset = concatenate_datasets([train_dataset, extra_ds])

    def apply_template(batch: dict[str, Any]) -> dict[str, list[str]]:
        texts = [
            tokenizer.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=False
            )
            for messages in batch["messages"]
        ]
        return {"text": texts}

    train_dataset = train_dataset.map(apply_template, batched=True)
    split = train_dataset.train_test_split(test_size=0.05, seed=42)

    lora_config = LoraConfig(
        r=16,
        lora_alpha=32,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=[
            "q_proj",
            "k_proj",
            "v_proj",
            "o_proj",
            "gate_proj",
            "up_proj",
            "down_proj",
        ],
    )

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    training_args = TrainingArguments(
        output_dir=str(output_dir),
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch_size,
        gradient_accumulation_steps=args.grad_accum,
        learning_rate=args.learning_rate,
        lr_scheduler_type="cosine",
        warmup_ratio=0.05,
        logging_steps=25,
        save_strategy="epoch",
        eval_strategy="epoch",
        bf16=torch.cuda.is_bf16_supported(),
        fp16=not torch.cuda.is_bf16_supported(),
        report_to="none",
    )

    trainer = SFTTrainer(
        model=model,
        tokenizer=tokenizer,
        train_dataset=split["train"],
        eval_dataset=split["test"],
        dataset_text_field="text",
        max_seq_length=args.max_seq_length,
        peft_config=lora_config,
        args=training_args,
    )
    trainer.train()
    trainer.save_model(str(output_dir / "adapter"))
    tokenizer.save_pretrained(str(output_dir / "adapter"))
    print(f"Saved QLoRA adapter to {output_dir / 'adapter'}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Export AISE SRS-to-code JSONL or fine-tune a code LLM with QLoRA (CUDA GPU required)."
    )
    parser.add_argument(
        "--export-srs-jsonl",
        action="store_true",
        help="Export stored AISE projects into stage-formatted chat JSONL (runs on CPU).",
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=BACKEND_DIR / "data" / "aise.sqlite3",
    )
    parser.add_argument("--jsonl-out", type=Path, default=DEFAULT_JSONL_PATH)
    parser.add_argument("--model", default=DEFAULT_BASE_MODEL)
    parser.add_argument("--dataset", default=DEFAULT_HF_DATASET)
    parser.add_argument("--extra-jsonl", type=Path, default=DEFAULT_JSONL_PATH)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--max-samples", type=int, default=15_000)
    parser.add_argument("--max-seq-length", type=int, default=4096)
    parser.add_argument("--epochs", type=int, default=2)
    parser.add_argument("--batch-size", type=int, default=2)
    parser.add_argument("--grad-accum", type=int, default=8)
    parser.add_argument("--learning-rate", type=float, default=2e-4)
    args = parser.parse_args()

    if args.export_srs_jsonl:
        count = export_srs_jsonl(args.db_path, args.jsonl_out)
        print(f"Exported {count} stage training examples to {args.jsonl_out}")
        return

    run_qlora_training(args)


if __name__ == "__main__":
    main()
