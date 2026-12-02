# ADR-0002: Product scope

- **Status:** Accepted
- **Date:** 2026-12-02

## Context

Strong open-source engines already exist for supervised fine-tuning (Axolotl, TRL, LLaMA-Factory) and RL post-training (verl, slime, OpenRLHF). What is missing is the layer that ties them together for a single user with a limited budget: generating distillation data from open-weight teachers, verifying it, choosing hardware within a budget, running training on cheap or free compute, evaluating the result and tracking everything.

## Decision

qwen-distillery is an **orchestration layer**. It does not implement trainers. It connects off-the-shelf engines that are used to train state-of-the-art models, and provides a simple CLI that plans, budgets, launches, supervises, evaluates and exports a run with minimal user configuration.

Scope:

- **License:** Apache-2.0. Open source and usable by others from day one, while also serving the maintainer's personal use.
- **Students:** Qwen only for now (launch generation Qwen 3.6), up to 40B parameters. Other model families can be contributed through the model-family registry (ADR-0005).
- **Training methods:** LoRA/adapters and full SFT first, then RL (GRPO-family), then on-policy distillation.
- **Distillation order:**
  1. Black-box synthetic-data distillation (teacher generates, outputs are verified, student is fine-tuned).
  2. On-policy distillation (student samples, a self-hosted Qwen-family teacher scores per-token logprobs, reverse-KL training).
  3. Later: model transform stages (prune and heal; abliteration-style removal of knowledge that is not useful for the target task).
- **Domains:** delivered as domain packs (ADR-0005). Coding first; UI/UX and cybersecurity later.
- **Budget:** typical runs cost $50–100, with an upper limit of about $150 per run. Budget is a first-class input (ADR-0011).
- **v1 = milestones M1 + M2** (ADR-0024): the core platform plus an end-to-end coding SFT pipeline on Runpod.

Out of scope for v1: concurrent runs, a web UI, cross-provider synchronous gradient sync over the internet, non-Qwen students, and hyperparameter sweeps.

## Consequences

- Most engineering effort goes into planning, supervision, data quality, cost control and observability, not into training loops.
- Engine upgrades are integration work. Engine adapters must be thin so this stays cheap.
- Because the project is open source from the start, interfaces must be designed for third-party plugins (engines, backends, domains) and documented.
