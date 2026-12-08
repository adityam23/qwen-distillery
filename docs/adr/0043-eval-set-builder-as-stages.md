# ADR-0043: The eval set is built by a pipeline of stages on a CPU pod

- **Status:** Accepted; the stages as built amended by [ADR-0049](0049-coding-eval-set-builder-as-built.md); the `generate` stage and its budget stop amended by [ADR-0054](0054-generate-stage.md); running what teachers wrote moved from `filter` to an `agree` stage by [ADR-0055](0055-agree-stage.md)
- **Date:** 2026-12-07
- **Amends:** ADR-0031 (CPU-only pods).

## Context

Building the eval set of ADR-0042 fetches thousands of problems and gigabytes of test data, calls a teacher on OpenRouter, runs teacher-written programs in the sandbox, and uploads the result to Hugging Face. Neither the user's laptop nor the always-on server has the disk to hold the whole set, and a build of several hours must survive interruptions without paying for teacher calls twice.

A distillery run already gives a long job resumable stages, checkpoints, a ledger, tracking and notifications. Training data needs the same steps later: generate teacher solutions, filter them through the sandbox, publish the result (ADR-0013, ADR-0014, ADR-0016). The Runpod backend rents only GPU pods so far.

## Decision

### The pipeline

The builder is a stage graph, run with `distillery run` like any other:

1. **`collect`:** each source adapter fetches its problems, converts the statements, applies the exclusions that need no execution, and writes normalised problem records.
2. **`generate`:** for problems without official tests, the teacher writes input generators and solutions (ADR-0042). Each response is written as soon as it arrives, keyed as ADR-0013 describes, so a resumed stage skips what it already paid for.
3. **`filter`:** the sandbox runs the generators and solutions, keeps the tests the solutions agree on, calibrates the Python time limits and drops problems that fail any check.
4. **`publish`:** uploads the set to the private dataset, shard by shard, with a dataset card listing the sources, licences, exclusions and their counts, and the fixed subset.

Each stage's output is a set of compressed shards in the artifact store, so each stage restarts from its inputs and its own checkpoint, as every stage does (ADR-0012). The `generate` and `filter` stage kinds are the ones training data is built with later; the eval set is their first user.

### Where it runs

- The stages need no GPU. They run on a **Runpod CPU pod**, and the Runpod backend gains CPU-only offers: a stage whose `ResourceRequirement` asks for no GPU is placed on a CPU pod, priced and capped like a GPU pod (ADR-0031).
- The stages run in a node image with the sandbox toolchain (Python, g++, the validator headers) and pandoc.

### Budget

- The pod time of the build comes out of the eval slice's $5 Runpod budget.
- Teacher calls come out of a separate $10 OpenRouter budget for the set. The `generate` stage stops when its budget is spent, and the plan shows it.

## Consequences

- Building the set exercises the same run machinery as training: a build can be stopped, resumed and watched, and its cost is in the ledger.
- The intermediate shards live in the artifact store for the length of the run. With a few gigabytes of test data, the store needs that much free space until `gc` removes the run's outputs.
- CPU pods become available to every stage kind that asks for no GPU, not only the builder's.
