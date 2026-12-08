# ADR-0013: Teachers and generation

- **Status:** Accepted; how the `generate` stage persists its completions amended by [ADR-0054](0054-generate-stage.md)
- **Date:** 2026-12-02

## Context

Synthetic-data distillation uses large open-weight teachers. OpenRouter gives access to many of them through one OpenAI-compatible API. Free inference tiers (Cerebras, NVIDIA build.nvidia.com, Groq) are also OpenAI-compatible. On-policy distillation (M4) needs per-token logprobs of student tokens under a teacher with a matching tokenizer, which OpenRouter does not reliably provide.

## Decision

### Teacher access

- One `TeacherClient` implementation targets **any OpenAI-compatible endpoint**. OpenRouter is the default provider in v1; free inference tiers and self-hosted vLLM use the same client with different base URLs.
- For on-policy distillation (M4), the teacher is a **self-hosted Qwen-family model served by vLLM**, preferably as a Runpod Serverless endpoint using Runpod's cached models (ADR-0020).
- Each teacher entry records its license; restrictive licenses produce warnings and feed the publishing gate (ADR-0014).

### Teacher selection

- Each domain pack supplies a default teacher list, ranked by quality and cost. The user can override it.
- **Several teachers per dataset are preferred.** More candidate solutions per problem give the ranker more concise, similar implementations to choose from (ADR-0016). The source teacher is recorded on every sample.
- The calculator may **suggest** a cheaper teacher to fit the budget, but never switches silently.

### Generation mechanics

- **Reasoning traces are always on**, with a length cap from the preset or calculator. The student learns the full capped traces (thinking mode) by default.
- Requests are keyed by `(problem_id, teacher, sample_index, generation params hash)`. Results are **persisted as soon as they arrive** in append-only part files in the ArtifactStore, so a crash, preemption or budget stop loses nothing already paid for, and a resumed stage skips completed keys.
- Concurrency is limited per teacher and per provider. Rate-limit and transient errors are retried with exponential backoff and jitter.
- **Failover only goes to providers or teachers in the configured teacher list**, and every failover is logged.
- A sampled fraction of requests is recorded with MLflow tracing (ADR-0018).
- Every response's usage and cost are written to the ledger (ADR-0011).

## Consequences

- Datasets mix teachers by design; lineage per sample makes this analysable later (e.g. which teacher produces the most accepted solutions).
- Teacher-synthesised prompts are subject to the same mandatory decontamination as dataset prompts (ADR-0014).
