# Fine-Tuning AISE's Code & GUI Generator (QLoRA)

## Honest Hardware Note
This machine has **no NVIDIA CUDA GPU** (`nvidia-smi` unavailable) and does not have `torch`/`transformers`/`peft`/`trl` installed. Fine-tuning a 3B–7B code LLM on 20k–50k examples **cannot finish on CPU before tomorrow's presentation**.

Use one of two realistic paths:

---

## Fastest Path for Tomorrow's Presentation (5 minutes, Recommended)
Use an already-trained open-source coding model locally via Ollama (pre-trained on trillions of code tokens across Python, FastAPI, React, TypeScript, HTML, CSS, and tests):

1. Install Ollama for Windows from https://ollama.com/download
2. Pull a coding model:
   ```powershell
   ollama pull qwen3.5:4b
   # Or stronger code-specialized model if you have 8+ GB RAM:
   ollama pull qwen2.5-coder:7b
   ```
3. If you pick a different model name, set it in `backend\.env`:
   ```env
   AISE_LOCAL_LLM_MODEL=qwen2.5-coder:7b
   ```
4. Keep Ollama running while AISE is open.

Even when Ollama is stopped, AISE's fixed SRS-driven local generator now extracts all 244 Smart Stitch requirements and builds a complete 15-module interactive GUI preview, React/TypeScript frontend, FastAPI CRUD backend, and passing tests.

---

## Verified Real Code & UI Datasets on Hugging Face
There is **no public 50k dataset of complete multi-file SRS-to-full-stack-repo pairs**, so code-generation models are fine-tuned on verified code-instruction and UI datasets:

| Dataset | Focus | Link |
|---|---|---|
| `bigcode/self-oss-instruct-sc2-exec-filter-50k` | ~50k execution-filtered code instruction/response pairs | https://huggingface.co/datasets/bigcode/self-oss-instruct-sc2-exec-filter-50k |
| `m-a-p/CodeFeedback-Filtered-Instruction` | Filtered software-engineering code instructions | https://huggingface.co/datasets/m-a-p/CodeFeedback-Filtered-Instruction |
| `sahil2801/CodeAlpaca-20k` | 20k general code instruction pairs | https://huggingface.co/datasets/sahil2801/CodeAlpaca-20k |
| `HuggingFaceM4/WebSight` | ~2M UI screenshot → HTML/Tailwind CSS pairs (v0.2) | https://huggingface.co/datasets/HuggingFaceM4/WebSight |
| `xcodemind/webcode2m` | Webpage screenshots, layout boxes, HTML/CSS | https://huggingface.co/datasets/xcodemind/webcode2m |
| `ByteDance/FullStackBench` | Full-stack benchmark across languages & domains | https://huggingface.co/datasets/ByteDance/FullStackBench |
| `SWE-bench/SWE-smith` | Real GitHub repository engineering tasks | https://huggingface.co/datasets/SWE-bench/SWE-smith |

---

## GPU Fine-Tuning on Google Colab (T4 / L4)

1. Export AISE's own structured SRS-to-code stage examples locally (works on CPU):
   ```powershell
   python backend\training\finetune_code_generator_qlora.py --export-srs-jsonl
   ```
   This creates `backend\training-data\aise-srs-to-code-samples.jsonl`.

2. Upload `finetune_code_generator_qlora.py` and `aise-srs-to-code-samples.jsonl` to a **Google Colab GPU runtime** (Runtime → Change runtime type → T4 GPU), then run:
   ```bash
   pip install torch transformers datasets peft trl bitsandbytes accelerate
   python finetune_code_generator_qlora.py \
     --model Qwen/Qwen2.5-Coder-3B-Instruct \
     --dataset bigcode/self-oss-instruct-sc2-exec-filter-50k \
     --extra-jsonl aise-srs-to-code-samples.jsonl \
     --max-samples 15000 \
     --epochs 2 \
     --output-dir ./aise-coder-qlora
   ```

3. Merge the LoRA adapter, convert to GGUF (via `llama.cpp`'s `convert_hf_to_gguf.py` or `unsloth`), and import it into Ollama:
   ```bash
   echo "FROM ./aise-coder.gguf" > Modelfile
   ollama create aise-coder -f Modelfile
   ```
   Then set `AISE_LOCAL_LLM_MODEL=aise-coder` in `backend\.env`.

> Be transparent in your presentation: the 50k local datasets in `backend/training-data/` trained the **requirement classifier** (`requirement-classifier`, `functional-vs-nonfunctional`, `gitreq-quality`) and **PlantUCD diagram retriever**, while the **code/GUI generator** relies on a code LLM (Ollama) paired with AISE's deterministic SRS-driven module builder and traceability/CI pipeline.
