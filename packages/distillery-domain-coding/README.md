# distillery-domain-coding

The coding domain of [qwen-distillery](../../README.md): a private eval set of programming problems published after the student's release date, the stages that build it, the eval suite that scores Python answers on it (ADR-0042, ADR-0043, ADR-0049, ADR-0052, ADR-0054, ADR-0055, ADR-0056, ADR-0057, ADR-0058), and the stages that build a training set of teacher solutions to older problems (ADR-0070, ADR-0071).

## The builder stages

Five stage kinds, registered under the `distillery.stages` entry point, build the set as a pipeline. They run in the `coding-builder` node image (`images/Dockerfile`), which holds pandoc, git, g++, the `local` sandbox and the `openai_compatible` teacher.

- `collect` fetches ICPC-style problem packages from contest archives and git repositories, COCI tasks with their test data and solutions (reading their PDF statements), USACO problems with their test data from the contests the source lists, Codeforces problems through its API and problem pages, AtCoder problems through AtCoder Problems's lists and AtCoder's task pages, CodeChef problems through CodeChef's API, and LeetCode problems with their solutions from the `doocs/leetcode` repository at a pinned commit. It keeps the problems first published after `released_after`, converts their LaTeX, HTML, Markdown or PDF statements to Markdown and reads their tests (only the samples, for Codeforces, AtCoder, CodeChef and LeetCode) and output validators. A COCI or USACO problem that accepts any of several answers needs a checker, since neither publishes one. COCI, USACO, Codeforces, AtCoder, CodeChef and LeetCode statements are for evaluation only.
- A LeetCode problem's solution is a class the judge calls rather than a program that reads standard input. Its `call` says how, and every stage runs such a solution through a harness (`driver.py`, `driver.hpp`) that reads a test's input, calls it and writes what it returns the same way in Python and in C++.
- `generate` has teachers write what makes the tests of each problem whose source publishes none: one model writes a test kit (an input generator, an input validator and, when any valid answer is accepted, a checker), and each of the `solvers` writes a solution in Python and in C++. For each problem with official tests that needs a checker, the kit model and each solver write one. It can take a seeded sample balanced by source and difficulty, stops starting completions once `budget_usd` is spent, and runs nothing itself. Its `teachers` sections name the teacher plugins and the models each serves, with the provider keys in the node's environment, and its `models` give each model its `max_tokens` and reasoning effort. A teacher whose daily quota is spent stops the stage, checkpointed, for the user to resume (ADR-0069). Every completion is kept in the run's artifact store (ADR-0066), so a later run pays only for the completions that failed or were cut short at a lower `max_tokens` than it gives. It does not download the official tests of the set it reads.
- `agree` runs what the teachers wrote in the sandbox: the generator makes 30 inputs, the input validator drops invalid ones, and the solutions that pass the samples, with a LeetCode problem's doocs solutions, answer each input, C++ under twice the source's time limit and Python under five times (2 seconds when the source states none). An input becomes a test when at least two of them answered it and every answer agrees by the problem's judge. A problem with fewer than two such solutions, or fewer than `min_tests` tests, is dropped, and the Python solutions that agreed become its references. A problem with official tests that needs a checker gets as its judge the first of its checkers that accepts every official answer, and is dropped when none does.
- `filter` compiles each problem's output validator and runs its Python reference solutions in the sandbox, sets each problem's Python time limit from them (three times the slowest for LeetCode, which states none), and drops the problems it cannot check.
- `publish` chooses the fixed and intermediate subsets, writes the dataset card and uploads the set to a private Hugging Face dataset with the `HF_TOKEN` in its environment.

Each stage's output, like the published dataset, holds `problems/` (gzip JSONL shards), `tests/<problem id>.jsonl.gz` and `excluded.jsonl.gz`, which records every problem left out and why. `generate`, `agree` and `filter` pass on the tests they did not write by reference to the stage that stored them, so those tests are not uploaded again, and `publish` passes on its whole input the same way (ADR-0066).

## The training set stages

Five more stage kinds build a training set from the `open-r1/codeforces` dataset (CC BY 4.0) as a chain, each reading the one before it and passing the set on with its own file added. They run in the `coding-builder` image too.

- `select` reads the dataset at a pinned `revision` through the Hub's ranged requests, and writes `size` problems that are stated in text (a description, an input format and an output format), read standard input, are not interactive, have a rating and have tests, taken in turn from each difficulty in a seeded order. It excludes any problem the eval set named by `eval_set` could hold: one with the id of one of its problems, one from a contest that started on or after its earliest, or one whose statement shares 13 words in a row with one of its statements. A problem with a Python checker is judged by it.
- `solve` asks each teacher model in `models` for `samples` Python solutions of each problem, with the eval suite's question, and writes every completion in `completions.jsonl.gz`.
- `verify` judges each completion's program on every test of its problem in the sandbox, keeps the `keep` shortest distinct programs that pass in `solutions.jsonl.gz`, and excludes the problems none passes.
- `summarise` has its one model rewrite each kept solution's reasoning as the steps that lead to it, and drops the solutions it gets no summary of.
- `dataset` writes `train.jsonl.gz`, one chat per summarised solution: the eval suite's question, and the summary in a `<think>` block followed by the program. A `train_sft` stage that needs it trains on these chats (ADR-0072). With no summarised solution, the stage fails, rather than leave an empty set for `train_sft` to fail on its GPU node.

## The domain pack

The `coding` entry point under `distillery.domains` takes the dataset's `repository` and the `revision` (commit) to use, and offers the `fixed` eval suite: the set's fixed subset, judged in the sandbox.

## Tests

The tests need pandoc 3, g++ and git on the machine that runs them.
