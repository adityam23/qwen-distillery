# ADR-0038: The Axolotl `train_sft` stage

- **Status:** Accepted (amended by [ADR-0072](0072-train-sft-on-a-dataset-stage.md))
- **Date:** 2026-12-07
- **Amends:** ADR-0007 (adapter mechanics and learning-rate schedule in M2 slice 1).

## Context

M2 slice 1 trains a first student end to end: LoRA supervised fine-tuning of Qwen3.5-9B on the `exercism` split of `nvidia/Nemotron-SFT-Competitive-Programming-v2`, within a $5 Runpod budget. ADR-0037 lets an engine package provide a stage program through the `distillery.stages` entry point. ADR-0007 chose Axolotl for SFT and sketched an adapter with a planning side, which must not import heavy libraries, and a runtime side, a hook installed through Axolotl's plugin mechanism.

Axolotl v0.21.1 is the release that supports Qwen3.5 (`chat_template: qwen3_5`). It pins transformers 5.20 and PyTorch 2.13 to 2.14, and its images are built on CUDA 13.0.

## Decision

### The package

`distillery-engine-axolotl` adds the `train_sft` stage kind and registers its program under the `train_sft` entry point. Axolotl is not a dependency of the package: the engine image provides it, and the stage process checks that the image holds the release the package was written for (`AXOLOTL_VERSION`, part of the program's `implementation_version`) and refuses to train otherwise.

- **Planning side** (`program`, `params`): `TrainSftParams` holds the stage's settings. The base model and the dataset are pinned to a Hub commit hash, so equal settings mean equal training data and weights, as the stage key assumes. The dataset is read from one data file in its repository (`dataset_file`), not by split name: the `datasets` release Axolotl pins downloads the files of every split of a repository when asked for one, which for this dataset is 97 GB for a 0.7 GB split. `max_examples` takes the first examples of the file. The checkpoint interval and the two estimates the planner uses (start-up time and seconds per example) are non-semantic. The estimate is start-up plus examples times epochs times seconds per example, until the budget calculator measures throughput.
- **Config translation** (`config`): a pure function from the settings and the `StageContext` to an Axolotl config. Fixed choices that are not settings, covered by the implementation version: LoRA in bf16 with gradient checkpointing, SDPA attention (flash attention is not checked for Qwen3.5 in Axolotl), no sample packing (it needs the flash-linear-attention kernels on Qwen3.5's linear attention layers), no forked workers to tokenize the dataset or load batches (`dataset_num_proc` and `dataloader_num_workers` are 0: the stage process forks only after CUDA and the Hub's download threads have started, and live runs hung in the forked workers; `datasets` forks a pool for any `num_proc` of 1 or more), a cosine schedule with warm-up, no validation split, and no engine-side tracker.
- **Control** (`control`): `TrainingControl` turns the trainer's logs into `Progress`, its saves into `CheckpointSaved`, and the supervisor's `checkpoint_and_exit` into a save followed by a stop at the next optimizer step boundary. It imports neither Axolotl nor transformers, so it is tested in CI.
- **Glue** (`trainer`): a transformers `TrainerCallback` that forwards to `TrainingControl`, an Axolotl `BasePlugin` that adds it, named in the config's `plugins`, and the call into Axolotl's `do_train`. Axolotl builds plugins itself from class paths, so the runtime attaches the run's `TrainingControl` where the plugin finds it. This module imports Axolotl and runs only in the engine image.
- **Runtime** (`runtime`): the stage process. It points file descriptor 1 at stderr and keeps a duplicate of it for the protocol, so whatever Axolotl and its libraries print goes to the log instead of the supervisor. It writes the Axolotl config to a scratch directory, trains, and then either exits with `EXIT_RESUMABLE` if the supervisor asked it to stop, or moves the files Axolotl saved at the end (the adapter and the tokenizer) from the checkpoint directory to the output directory.

### Checkpoints

Axolotl's `output_dir` is the stage's checkpoint directory, so the trainer saves each checkpoint as `checkpoint-<step>` in it, and `on_save` reports it once complete. `save_total_limit` stays unset, because the supervisor owns every reported checkpoint and deletes the older ones itself. `resume_from_checkpoint` is the context's `resume_from`, and Axolotl's own auto-resume is off, so only the supervisor chooses what to resume from.

### Training data in slice 1

The `exercism` split has no reasoning traces, and Axolotl's `qwen3_5` template renders an empty think block before an answer without reasoning. Training on it teaches the student to answer without thinking. This is accepted for slice 1, whose goal is the pipeline, not the model. Data with reasoning comes later.

Each row holds four user and assistant exchanges, of which only the last answer is the solution; the earlier answers are short filler such as "Ok.". Axolotl has no setting to train only the last assistant turn without a per-message field in the data, so slice 1 trains every assistant turn. The filler is a small share of the tokens.

### Amendments to ADR-0007

- Progress and commands use the stage protocol of ADR-0010 as built (JSON lines on stdin and stdout, ADR-0037), not a Unix socket.
- Slice 1 handles `checkpoint_and_exit` only. `checkpoint` and `start_decay` come with the budget calculator that sends them, and the warmup–stable–decay schedule with them; until then the schedule is cosine.
- The adapter is checked against Axolotl itself by a live run in the engine image, which is built with the next change. CI tests the planning side, the config translation and the control logic, and the runtime against a stand-in for Axolotl (`testing.FakeAxolotl`).

## Consequences

- The CLI and the watcher plan `train_sft` stages without Axolotl installed. The engine image must install this package into Axolotl's environment.
- Upgrading Axolotl means changing `AXOLOTL_VERSION` and the engine image together, which also changes the stage key, so cached results of the old release are not reused.
- Whether the config fields that CI cannot exercise (the data file slice, the chat template on Qwen3.5, resuming) behave as expected is first checked by a live run in the engine image.
