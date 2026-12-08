# ADR-0016: Coding domain pack

- **Status:** Accepted; students and data amended by [ADR-0040](0040-slice-1-student-and-data.md), evaluation suites by [ADR-0042](0042-post-release-coding-eval-set.md)
- **Date:** 2026-12-02

## Context

Coding is the v1 vertical slice because its outputs can be verified by execution, which makes filtering and RL rewards trustworthy.

## Decision

### Scope

- **v1: function- and library-level coding** (BigCodeBench-style): implement a function or component against a specification, verified by unit tests.
- **Later: repo-level, agentic software engineering** (SWE-bench-style), once multi-turn agentic rollouts exist.
- **Languages:** Python (pytest), Rust (`cargo test`) and React with TypeScript (Vitest plus Testing Library). React here means components and hooks that *work*, checked by tests. Whether a UI *looks right* belongs to the UI/UX domain (M6). Both share the Node sandbox image.

### Students and presets

- Launch generation is **Qwen 3.6**, rolled out in this order: **9B**, then **0.6B**, then **27B**, then **32B** and the **MoE** model. A size is supported only once its `ModelProfile` is tested (chat template, LoRA target modules, memory profile, preset that fits).
- Presets exist per `(model size, method, domain)` and set dataset size bounds, sequence length, LoRA rank and targets, learning rate, WSD schedule and eval cadence. The calculator picks the dataset size within the preset's bounds from the budget.

### Prompt sources

Curated Hugging Face datasets with **executable tests and a known license**, plus teacher-synthesised problems. Problems without tests are dropped in v1. A judge-based or reward-model path for test-less problems comes later. The exact datasets are chosen during M2 and recorded in the pack.

### Filtering

- **n = 4** teacher samples per problem (spread across the configured teachers).
- **Test-verified rejection sampling:** only candidates that pass all tests are kept.
- Up to **2 distinct best** passing solutions per problem are kept, chosen by the `Ranker`.

### Ranker

- The default ranker scores each passing candidate as **`score − λ·LOC`** with configurable λ. In v1, without a reward model, `score` is constant for passing candidates, so this reduces to "fewest lines of code".
- **LOC is counted after formatting** (black for Python, rustfmt for Rust, prettier for TypeScript) and excludes comments and blank lines, so it cannot be gamed by cramming code onto one line.
- **Diversity is the last criterion:** the second pick must be distinct from the first after normalisation; otherwise the next candidate is taken.
- The rationale: good solutions converge on similar, concise implementations, so the ranker prefers concise over diverse.
- A **reward model** can be plugged in as an alternative `Ranker` (supplying `score`), and later as a verifier for test-less problems.

### Evaluation suites

The pack declares its suites (ADR-0017). Candidates, to be confirmed in M2:

- Python: BigCodeBench.
- Rust: a function-level suite (e.g. a MultiPL-E Rust variant) until a better one is chosen.
- React: a held-out, test-based component suite maintained in the pack.

All of these are registered as benchmarks for decontamination (ADR-0014).

### Default teachers

The pack ships a ranked default teacher list from OpenRouter, chosen during M2 by measuring pass rate per dollar in the pilot.

## Consequences

- The quality of the v1 result depends heavily on dataset choice and test quality; M2 includes measuring the pass rate and the false-pass rate (weak tests) of chosen datasets.
- Preferring short code may penalise readability in edge cases. The λ is configurable, and the reward-model ranker exists to correct this later.
