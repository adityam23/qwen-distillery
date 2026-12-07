# ADR-0040: The student and the data of M2 slice 1

- **Status:** Accepted
- **Date:** 2026-12-07
- **Amends:** ADR-0016 (the first student, and the data of the first slice).

## Context

ADR-0016 rolls out Qwen 3.6 students starting with the 9B model. Qwen 3.6 was released in April 2026 with a 27B model and a 35B-A3B mixture of experts only; there is no 9B or smaller Qwen 3.6. The newest Qwen family with a 9B model is Qwen 3.5 (February 2026, Apache 2.0), which Axolotl v0.21.1 supports (ADR-0038).

ADR-0016 also builds the training data by sampling a teacher and keeping only answers that pass the tests. M2 slice 1 exists to prove the pipeline end to end, from plan to a trained adapter, within $5 of Runpod. Generating data with a teacher would cost more than the slice's whole budget, and curated datasets already hold solved coding problems.

## Decision

- The slice 1 student is **Qwen3.5-9B** (`Qwen/Qwen3.5-9B`), pinned to a Hub commit. The rollout order of ADR-0016 holds for the sizes Qwen 3.6 has; whether later students move to Qwen 3.6 is decided when its sizes fit the budget.
- The slice 1 data is the `exercism` file of `nvidia/Nemotron-SFT-Competitive-Programming-v2` (licensed CC BY 4.0, ODC-By and MIT across its parts), pinned to a Hub commit and read through `dataset_file` (ADR-0038). It is curated, not teacher-generated, and is not filtered by tests. Teacher sampling and test-verified filtering come with the teacher and sandbox packages.
- `examples/train-sft-smoke.yaml` is the slice's smoke run: 64 examples on one GPU with 48 GB, checkpointing every 4 steps.

## Consequences

- The data has no reasoning traces, so the slice 1 student learns to answer without thinking (ADR-0038). The slice measures the pipeline, not the model.
- A model profile for Qwen 3.5 (chat template `qwen3_5`, LoRA on the attention and MLP projections of `DEFAULT_LORA_TARGETS`) is what slice 1 tests. Qwen 3.6 needs its own once used.
