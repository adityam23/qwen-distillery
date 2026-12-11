# ADR-0044: The `eval` stage, and the rest of M2

- **Status:** Accepted; how the `eval` stage generates, scores, resumes and runs amended by [ADR-0060](0060-eval-stage-as-built.md); the `DomainPack` protocol amended by [ADR-0061](0061-work-logs-checkpoint-blobs-and-plan-time-checks.md)
- **Date:** 2026-12-07
- **Amends:** ADR-0003 (adds `distillery-engine-vllm`), ADR-0005 (the first `DomainPack`), ADR-0017 (where pre- and post-training evals run) and ADR-0024 (the scope of M2).

## Context

M2 slice 1 trained a LoRA student end to end (ADR-0038, ADR-0040). ADR-0017 calls for a baseline eval before training, intermediate evals during it with a degradation exit, and a final eval of the best checkpoint after it. ADR-0042 defines the set those evals score, and ADR-0043 how it is built. None of the eval machinery exists yet: there is no `SandboxPool`, `EvalSuite` or `DomainPack` in `distillery.core.api`, no sandbox and no package that runs vLLM.

ADR-0024 puts OpenRouter generation, full SFT and all three evals in M2. The budget for the rest of M2 is small ($5 of Runpod for the eval slice), and training data from curated datasets has proved enough to exercise the pipeline.

## Decision

### The `eval` stage

- A new package, **`distillery-engine-vllm`** (`distillery.engines.vllm`), provides the `eval` stage kind through the `distillery.stages` entry point (ADR-0037). Its planning side imports neither vLLM nor torch, like the Axolotl engine's (ADR-0038).
- Its params name the base model pinned to a Hub commit, the eval set pinned to a commit and the chat-template mode (ADR-0042). A stage that `needs` a `train_sft` stage evaluates that stage's adapter; one without evaluates the base model, which is the baseline.
- The stage merges the adapter into the base weights, generates with vLLM, and scores the outputs through the domain's `EvalSuite` and a `local` sandbox pool on the same node (ADR-0015 placement 1). It logs the scores to the tracker and writes the per-problem results as its output.
- It runs in a new **`engine-vllm`** target of `images/Dockerfile`, built by the node images workflow, which also holds the sandbox toolchain.

### The core API

- `distillery.core.api` gains **`SandboxPool`** with its request, result and capabilities models (ADR-0015, ADR-0041), **`EvalSuite`**, and **`DomainPack`** with only `eval_suites` for now. The other members of ADR-0005's `DomainPack` sketch are added when a consumer needs them.
- `TeacherClient` is added with the `generate` stage (ADR-0043), and `distillery-teacher-openai` implements it against OpenRouter.
- Each protocol gets its contract suite and fakes in `distillery.core.testing`.

### Packages

- **`distillery-sandbox`** provides the `local` pool with the isolation of ADR-0029.
- **`distillery-domain-coding`** provides the coding `DomainPack`, its eval suite over the set of ADR-0042, the source adapters and the builder's stage kinds.

### M2 is split

- **Slice 2a:** the sandbox, the core API above, CPU pods, the teacher, the eval set builder and the `eval` stage, ending with a live run that scores the base student and the slice 1 adapter.
- **Slice 2b:** intermediate evals in the Axolotl hook, the `stopped:degraded` exit and best-checkpoint selection (ADR-0017).

### Amendments to ADR-0024

- **Full SFT leaves M2.** M2 trains LoRA adapters only; full SFT is added when a student or a budget needs it.
- **OpenRouter generation stays in M2 at small scale:** the teacher is built and proven on the eval set's tests and a small, capped sample of training data. Curated datasets remain M2's main training data.
- The rest of M2 is unchanged, including the items ADR-0035 moved to it.

## Consequences

- The baseline and the final eval are separate stages, each on its own GPU node, which costs one boot more than scoring inside the training node but needs no vLLM in the training image.
- Merging the adapter before generating keeps vLLM's LoRA support out of the stage. It needs disk and memory for a full copy of the weights.
- Without full SFT, M2's students are LoRA students; results for full fine-tuning come later.
