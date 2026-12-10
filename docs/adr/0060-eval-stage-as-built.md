# ADR-0060: The `eval` stage as built

- **Status:** Accepted
- **Date:** 2026-12-10
- **Amends:** ADR-0044 (how the `eval` stage generates, scores, resumes and runs, and which image it runs in). Relies on ADR-0061 for its work log and plan-time checks.

## Context

ADR-0044 adds the `eval` stage in a new package, `distillery-engine-vllm`, which merges a `train_sft` stage's adapter into the base weights, generates with vLLM and scores the answers through a domain's `EvalSuite` in a `local` sandbox on the same node. ADR-0042 and ADR-0048 fix the sampling: 4 answers per problem at temperature 0.6, in the run's chat-template mode, scored as mean pass@1. Building the stage settled what those leave open: the vLLM release and its CUDA, how the merge finds the adapter's modules, what the model's thinking does to an answer, how long an answer may be, and how a stage that runs for hours survives losing its node.

## Decision

### Params

`EvalParams` holds:

- the base model, pinned to a Hub commit, as `train_sft` pins it (`HubModelParams`, now shared by both engines);
- `domain`, the domain plugin with its settings. For the coding domain these name the set's repository and its commit, which is how the eval set is pinned;
- `suite`, the name of the domain's eval suite, such as the coding domain's `fixed`;
- `sandbox`, the sandbox plugin, which is not part of the stage key (`SandboxParams`, shared with `agree` and `filter`);
- `thinking`, the chat-template mode, **on by default**. Qwen students think unless told not to, and ADR-0042 requires that a run's baseline and final eval use the same mode;
- `max_tokens`, the most tokens an answer may take, thinking included. It is **required and has no default**: with thinking on, the length the model needs depends on the model and the problems, and a default would silently cut answers off;
- `samples` (4) and `temperature` (0.6), from ADR-0042;
- `top_p` (0.95) and `top_k` (20), the values Qwen's model card recommends for coding with thinking on. Qwen3.5 ships no generation config, so without them vLLM would sample from every token;
- `checkpoint_interval` (10 minutes), which is not part of the stage key (`CheckpointedParams`, ADR-0061);
- `estimated_duration` (30 minutes), the planner's estimate, as the builder stages have it (`FixedDurationParams`, now in the core API).

A stage that needs a `train_sft` stage scores the base model with that stage's adapter merged in. One that needs no stage scores the base model, which is the baseline. The planner refuses an `eval` stage that needs more than one stage, or a stage of another kind, and one whose `suite` its domain does not name (ADR-0061).

### Generation

- **vLLM 0.32.0 for CUDA 12.9**, the last vLLM release published for CUDA 12. A CUDA 13 image would rule out every Runpod host whose driver supports only CUDA 12. The config sets the image's `min_cuda_version` to `12.9` so the planner picks only hosts that can run it.
- **The adapter is merged on the CPU, before vLLM takes the GPU, one safetensors shard of the base model at a time**, without loading the model. For each module the adapter changes, the merged weight is `W + scale · B·A`, computed in float32 and stored in the base weight's dtype, with `scale` = `lora_alpha / r`, or `lora_alpha / √r` for rsLoRA. Only the shards that hold a changed weight are rewritten; every other file of the base model (the other shards, tokenizer, chat template, processor) is a symbolic link to the downloaded one, so the merge needs memory for one shard and disk for the shards it changes. The adapter's module names are matched against the weight names in the shards, which for Qwen3.5, a vision-language model, are those of the full model (`model.language_model.…`); an adapter trained on the text model alone, whose names lack `language_model`, is refused as one whose modules the base model lacks. Before writing anything the merge refuses an adapter that is not a plain LoRA (DoRA, `fan_in_fan_out`, a bias, `modules_to_save`, rank or alpha patterns), that holds a weight that is not half of a LoRA pair, or any of whose modules the base model lacks. In the engine image it gives the same weights as peft 0.21.2's `merge_and_unload`, the release the Axolotl image trains with, for LoRA and rsLoRA. The image does not hold peft.
- **Each problem has a seed of its own**, from a CRC32 of its id, so a problem's answers do not depend on which problems are generated with it or on a resumed attempt.
- **Sampling starts from any generation defaults the model ships**, such as a repetition penalty, with `n`, `temperature`, `top_p`, `top_k`, `max_tokens` and the seed set by the stage.
- **The context is as long as the longest prompt of the suite plus `max_tokens`**, counted with the base model's chat template in the stage's thinking mode. The prompts are given to vLLM as those tokens. vLLM loads only the language model (`language_model_only`), as the eval sends no images.
- **The answer is the text after the first `</think>`.** With thinking on, an answer cut off before its thinking ended has no answer and fails. With thinking off, an answer with no `</think>` is the whole text. Each answer records whether it was cut off at `max_tokens`.

### Streaming and resuming

Every problem not yet done is queued in vLLM at once, so vLLM batches across problems as it sees fit. As soon as all the answers to a problem are done, a background thread scores them in the sandbox while vLLM generates the rest, and the problem's result goes into a `WorkLog` (ADR-0061), which checkpoints the results every `checkpoint_interval`. A resumed attempt scores only the problems not yet done, and opens vLLM only if some are left. Asked to stop, the stage aborts the answers still being generated, waits for the problems being scored, checkpoints and exits with `EXIT_RESUMABLE`, so a stop never waits for generation to finish.

### Outputs and metrics

The output directory holds `results.jsonl.gz`, with each problem's raw answers (thinking included), whether each was cut off, and its verdict and detail; and `scores.json`, the scores of `pass_at_1` (`pass_at_1` overall and `pass_at_1/<label>/<value>` per label). The stage reports the scores as the metrics of its final progress report, which the supervisor logs to the tracker.

### Image

The `engine-vllm` target of `images/Dockerfile` is vLLM's release image, pinned by digest, with g++ for the coding suite's checkers and the node's packages, `distillery-engine-vllm`, `distillery-sandbox` and `distillery-domain-coding` installed into vLLM's system Python. The Axolotl and vLLM targets install through the same script, which constrains the workspace packages' dependencies to what the engine image already has. The release image's torchcodec is built for CUDA 13; importing it raises an error vLLM does not catch, so vLLM cannot be imported at all. The eval decodes no audio or video, so the target uninstalls torchcodec, and vLLM takes its path for when it is absent. The stage checks at start that the image holds the vLLM release it was built for (`require_release`), and a test checks that the image's target is built from that release.

## Consequences

- The merge needs CPU memory for one shard of the base model and disk for the shards the adapter changes, on top of vLLM's own copy on the GPU.
- The merge covers plain LoRA and rsLoRA only; an adapter of another kind is refused, and merging it means extending the merge.
- vLLM's request queue and aborts were checked against vLLM 0.32's code, not yet on a GPU.
- With thinking on, `max_tokens` decides how many answers are cut off. A run reads the share of cut-off answers from `results.jsonl.gz` to choose it; nothing reports it as a metric yet.
- Moving to CUDA 13 is a new image and a new `min_cuda_version`, and changes the implementation version, so cached `eval` results are not reused across it.
- No live run has used the stage. It needs a published eval set, and the set has not been built yet.
