# ADR-0072: `train_sft` trains on the chats of a `dataset` stage

- **Status:** Accepted
- **Date:** 2026-12-31
- **Amends:** ADR-0038 (where `train_sft` reads its training data), ADR-0061 (what a program's own check of its params sees).

## Context

The `dataset` stage writes the training set as `train.jsonl.gz`, one chat per summarised solution (ADR-0071). `train_sft` trains only on one pinned file of a Hub dataset (ADR-0038), takes no input stage, and so cannot train on it. A run that builds a training set, trains on it and scores the result therefore needs `train_sft` to read a stage's output.

The Hub source stays useful: the smoke run trains on a slice of `nvidia/Nemotron-SFT-Competitive-Programming-v2` to check the engine without building anything first.

A `ModuleProgram`'s own check saw only the stage's params (ADR-0061), so it could not tell whether a stage that names no Hub dataset has a stage to train on instead.

## Decision

### Either source

`train_sft` trains on exactly one source:

- **A Hub dataset**, as before: `dataset`, `dataset_revision` and `dataset_file`, which are now optional and must be given all together or not at all. The stage then needs no stage.
- **A `dataset` stage**: the stage names no Hub dataset and needs one `dataset` stage, and trains on that stage's `train.jsonl.gz`.

The program takes at most one `dataset` stage (`StageInputs(frozenset({StageKind.DATASET}), most=1)`), and its check refuses a stage with both sources or with neither, when the run is planned.

The file name is `distillery.core.api.DATASET_FILE`, which the coding domain's `dataset` stage writes and the engine reads, since plugins never import each other. The core states the file's format: one gzipped JSON object per line, whose `messages` are role and content messages. The engine reads `messages_field`, `messages` by default, as it does for a Hub dataset.

### The Axolotl config

For a stage's chats, the dataset entry of the Axolotl config is the local file, read as JSON lines (`path` is the file in the input directory, `ds_type: json`). The rest of the entry is unchanged: `split: train[:max_examples]`, the chat template, and training on assistant turns only. Axolotl 0.21.1 loads a local file with `load_dataset("json", data_files=path, split=...)` and keeps a slice in the split, so `max_examples` takes the first chats of the file as it takes the first rows of a Hub file. The chats are in the order of the solutions' ids, so the slice depends on the training set alone.

The config of a Hub dataset is unchanged, so the implementation version stays and stages trained on a Hub dataset keep their keys.

### A program's check sees the input kinds

`ModuleProgram.check_params` and the `check_params` of `fixed_duration_program` now take the kinds of the stages the stage needs as well as its params, as `StageProgram.check` already did. A program whose check does not depend on them ignores them, as `eval`'s suite check does.

### An example run

`examples/coding-train-and-eval.yaml` builds a training set of 250 problems with free OpenRouter models (GLM-5.3 and Nemotron 3 Ultra solve, GLM-5.3 summarises), trains Qwen3.5-9B on it, and scores the base model and the trained adapter on the private eval set's `fixed` suite. A test plans every file in `examples/` with the installed programs, so an example that the planner would refuse fails CI.

## Consequences

- A run can build its own training data and train on it in one graph. The `dataset` stage's key pins the chats, as a Hub commit pins a Hub file.
- `train_sft` still reads one source. A mix of Hub data and built data needs a stage that merges them, which nothing asks for yet.
- The chats were checked against Axolotl 0.21.1's own `qwen3_5` template and its turn locator, without a GPU. The template moves the `<think>` block into Qwen3.5's reasoning slot, so the assistant turn renders as `<think>\n{summary}\n</think>\n\n` and the program. The locator trains the summary, `</think>` and the program, and the default `train_on_eos: turn` trains the closing `<|im_end|>`, which is Qwen3.5-9B's EOS token at the pinned revision. The `datasets` release Axolotl pins (5.0.1) reads the gzipped file and keeps the `train[:N]` slice. What the trained adapter scores is still first seen in a live run.
