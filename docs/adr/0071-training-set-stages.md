# ADR-0071: The training set is built by `solve`, `verify`, `summarise` and `dataset`

- **Status:** Accepted
- **Date:** 2026-12-31

## Context

The student is trained on teacher solutions to the problems `select` chooses (ADR-0070). A solution must pass its problem's tests to be trained on. The solvers are free models first (OpenRouter's `:free` GLM-5.3 and Nemotron 3 Ultra), whose reasoning is long and wanders; a free model rewrites that reasoning before training, so the student learns the steps to a solution rather than the loops. The student is scored by the eval suite, which asks for a Python program in one code block (ADR-0042), so it is trained on the same question and answer.

A stage reads the outputs of the stages it needs, but the core gives a stage with several inputs no way to tell them apart by kind, and every builder stage so far reads the one before it.

## Decision

Four new stage kinds follow `select` in a chain, each reading the one before it. Each passes the coding set on, its problems and their tests carried by reference (ADR-0066), and adds its own file (`distillery.domains.coding.training`). Those that ask teachers do it through the loop that `generate` already used, now shared (`distillery.domains.coding.asking`): within a budget, with each cost booked, checkpointed, and stopped by a spent quota (ADR-0069).

- **`solve`** asks each teacher model in `models` for `samples` solutions of each problem (4 by default), with the eval suite's question. Problems are asked in id order, every completion of one before the next, so a stage that stops at its budget has finished problems. It keeps each completion's reasoning and writes every completion, failed ones included, in `completions.jsonl.gz`. It never reads the tests.
- **`verify`** judges the program the eval suite would take from each completion that did not fail, on every test of its problem, in the sandbox under the problem's limits. Programs that are the same once parsed and written back out count once. It keeps the `keep` (2 by default) passing programs with the fewest lines, and excludes a problem none of whose programs pass, with the first failure. It writes the kept solutions, with the solver's reasoning, or its answer when the model gives none, in `solutions.jsonl.gz`. It checkpoints the programs judged, as `filter` does, through one shared loop.
- **`summarise`** has the one model in its `models` rewrite each kept solution's reasoning as the steps that lead to it, given the statement, the reasoning and the program. A solution without a summary is dropped, and a problem left without one is excluded.
- **`dataset`** writes `train.jsonl.gz`, one chat per summarised solution: the eval suite's question, then an answer with the summary in a `<think>` block and the program in one `python` code block. With no summarised solution it fails, since Axolotl cannot load an empty training set, so a run with nothing to train on stops on a CPU node rather than on the GPU node of `train_sft`.

The stages run in the `coding-builder` image, which has the sandbox and the teacher plugin.

## Consequences

- The problems that `verify` excludes for want of a passing solution are listed with the reason in its `excluded.jsonl.gz`. Solving those with a paid model is a later stage, not built: the free models solve first, and the $10 left on the account is kept for that.
- 250 problems, two models and four samples are 2,000 requests, and their summaries some 500 more, so a run with free models takes about three days of OpenRouter's 1,000 requests a day, resumed by hand each day (ADR-0069).
- `train_sft` trains on the `dataset` stage's output (ADR-0072).
