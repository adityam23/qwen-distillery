# ADR-0014: Data pipeline, decontamination and licensing

- **Status:** Accepted
- **Date:** 2026-12-02

## Context

Evaluation numbers are meaningless if training data contains benchmark problems or solutions. Decontamination must therefore be impossible to skip. Generated datasets are expensive and should be reused. Inputs carry licenses that constrain what may be published.

## Decision

### Prompt sources

Prompts come from **curated Hugging Face datasets** listed by domain packs and from **teacher-synthesised prompts**, both through the `PromptSource` interface.

### Decontamination is enforced by types

- Decontamination lives in `distillery.core.data` and is applied **inside data loading**: every `PromptSource` is wrapped by the decontaminator when loaded, including teacher-synthesised prompts.
- The final training dataset (prompt plus response) is decontaminated again before it is committed, because teacher responses can reproduce benchmark solutions.
- Training stages accept only the artifact type `DecontaminatedDataset`, and only the core decontaminator can construct it. There is no configuration flag to disable it; skipping it would require changing core code.
- **Method:** exact match on normalised text plus **13-gram overlap** on normalised word tokens. Embedding-based paraphrase detection may be added later as an option, never as a replacement.
- **Reference set:** a **global benchmark registry** built from every installed domain pack's `benchmarks()` plus a core list. It is checked regardless of which domain the run uses.
- Every removal is logged in a decontamination report artifact (which item, which benchmark, which n-gram), logged to MLflow.

### Dataset cache and publishing

- Generated, filtered and decontaminated datasets are cached by stage key and **reused across runs** (ADR-0004). The calculator prices them at zero.
- `distillery data publish` pushes a dataset to the Hugging Face Hub with a dataset card generated from its lineage.

### Licensing

- The licenses of **every input** (source datasets and teachers) are recorded. Every artifact manifest carries the union of its inputs' licenses.
- A license policy table maps each license to whether it allows redistribution and use for training derivative models. Restrictive licenses produce warnings in the plan.
- **Publishing to the HF Hub is blocked** when an inherited license forbids redistribution, unless the user passes `--i-understand-license`, which is logged in lineage.

## Consequences

- The benchmark registry grows with every domain pack; decontamination cost grows with it. N-gram indexes are built once per registry version and cached.
- Unknown licenses are treated as restrictive until the user classifies them.
