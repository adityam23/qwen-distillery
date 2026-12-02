# ADR-0007: Training engines

- **Status:** Accepted; remote Ray roles over the tailnet from Runpod pods amended by [ADR-0030](0030-m1-spike-results.md)
- **Date:** 2026-12-02

## Context

We wrap existing engines rather than write trainers (ADR-0002). We compared verl, slime, Axolotl and Ray:

- **verl**: RL and post-training framework with FSDP2 and Megatron backends and vLLM/SGLang rollouts. It has the broadest algorithm coverage (PPO, GRPO, DAPO, GSPO, REINFORCE++), an SFT trainer, on-policy distillation recipes and the largest community.
- **slime**: Megatron plus SGLang, built for large-scale and asynchronous RL with clean custom rollout and reward hooks. Heavier to set up.
- **Axolotl**: mature SFT, LoRA and QLoRA trainer with simple YAML config, FSDP2 and DeepSpeed, and sample packing. No serious RL.
- **Ray**: not a trainer, but the distributed runtime that verl and slime both use.

## Decision

- **Axolotl** is the SFT, LoRA and adapter engine (M2).
- **verl** is the RL and on-policy distillation engine (M3, M4), using FSDP2 by default and Megatron when needed for MoE students.
- **slime** is added later as a second RL adapter.
- **Ray** runs **per training stage**, not per run. A stage that needs several nodes or remote roles starts a Ray cluster whose head is on the stage's primary node; remote roles (a self-hosted teacher, a remote sandbox pool) join over Tailscale. Stages hand off only through the ArtifactStore.

### Adapter mechanics

An engine adapter has two halves:

1. **Planning side** (runs on the laptop, no heavy imports): translates our `TrainSpec` into the engine's native config, and provides resource requirements and throughput priors to the calculator.
2. **Runtime side** (runs inside the engine image): a hook installed through the engine's native extension mechanism (an Axolotl plugin with a Trainer callback; a verl tracker/trainer hook). The hook:
   - emits structured progress events (step, tokens, loss, learning rate, eval results) to the supervisor over a local Unix socket;
   - checks the supervisor's control channel at every step boundary and executes `checkpoint`, `checkpoint_and_exit` or `start_decay` commands (ADR-0011);
   - runs intermediate subset evaluations when asked (ADR-0017).

Engines' own MLflow integrations are disabled. The supervisor is the single writer to the Tracker, so buffering and run hierarchy stay consistent (ADR-0018).

Each adapter has a conformance test suite (tiny model, CPU or a single GPU) that checks config translation, progress events, the control commands, checkpoint format and resume.

### Learning-rate schedule

Presets default to a **warmup–stable–decay (WSD)** schedule. The decay phase can begin at any step, so a run can be shortened mid-flight to fit its budget (ADR-0011) without leaving the model in a high-learning-rate state.

## Consequences

- Engine upgrades are pinned per image and must pass the adapter conformance suite.
- Free-tier T4 GPUs are not training targets in v1 because neither engine performs well on them. An Unsloth adapter may be contributed later.
- If an engine cannot honour `start_decay` or step-boundary control, its adapter must declare this, and the calculator falls back to hard-cap-only behaviour for that engine.
