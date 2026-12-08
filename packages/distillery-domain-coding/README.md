# distillery-domain-coding

The coding domain of [qwen-distillery](../../README.md): a private eval set of programming problems published after the student's release date, the stages that build it, and the eval suite that scores Python answers on it (ADR-0042, ADR-0043, ADR-0049, ADR-0052, ADR-0054).

## The builder stages

Four stage kinds, registered under the `distillery.stages` entry point, build the set as a pipeline. They run in the `coding-builder` node image (`images/Dockerfile`), which holds pandoc, git, g++, the `local` sandbox and the `openai_compatible` teacher.

- `collect` fetches ICPC-style problem packages from contest archives and git repositories, and Codeforces problems through its API and problem pages, keeps the problems of contests that started after `released_after`, converts their LaTeX or HTML statements to Markdown and reads their tests (the samples, for Codeforces) and output validators. Codeforces statements are for evaluation only: its `robots.txt` does not allow training on them.
- `generate` has teachers write what makes the tests of each problem whose source publishes none: one model writes a test kit (an input generator, an input validator and, when any valid answer is accepted, a checker), and each of the `solvers` writes a solution in Python and in C++. It can take a seeded sample balanced by source and difficulty, stops starting completions once `budget_usd` is spent, and runs nothing itself. Its `teacher` section names the teacher plugin, with the provider key in the node's environment.
- `filter` compiles each problem's output validator and runs its Python reference solutions in the sandbox, sets each problem's Python time limit from them, and drops the problems it cannot check.
- `publish` chooses the fixed and intermediate subsets, writes the dataset card and uploads the set to a private Hugging Face dataset with the `HF_TOKEN` in its environment.

Each stage's output, like the published dataset, holds `problems/` (gzip JSONL shards), `tests/<problem id>.jsonl.gz` and `excluded.jsonl.gz`, which records every problem left out and why.

## The domain pack

The `coding` entry point under `distillery.domains` takes the dataset's `repository` and the `revision` (commit) to use, and offers the `fixed` eval suite: the set's fixed subset, judged in the sandbox.

## Tests

The tests need pandoc 3 and g++ on the machine that runs them.
