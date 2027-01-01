# ADR-0054: Generated tests: the generate stage

- **Status:** Accepted; `filter`'s handling of generated candidates superseded by the `agree` stage of [ADR-0055](0055-agree-stage.md); the prompts for problems whose solution is a class amended by [ADR-0057](0057-leetcode-source-and-function-call-problems.md); checkers for problems with official tests added by [ADR-0059](0059-teacher-checkers-for-official-tests.md); when `generate` checkpoints amended by [ADR-0061](0061-work-logs-checkpoint-blobs-and-plan-time-checks.md); the limits of each completion amended by [ADR-0063](0063-generate-token-budget.md); one teacher plugin per stage superseded by the teachers of [ADR-0068](0068-teachers-from-several-providers-as-built.md)
- **Date:** 2026-12-08
- **Amends:** ADR-0042 (what teachers write for generated tests), ADR-0043 (the `generate` stage and its budget stop), ADR-0013 (when a stage persists its completions) and ADR-0052 (the tests of a Codeforces candidate).

## Context

ADR-0042 generates the tests of problems whose source publishes none by agreement: a teacher writes an input generator and several independent solutions, and a test is kept when every solution that passes the samples agrees on its output. ADR-0043 splits this into `generate`, which calls teachers, and `filter`, which runs what they wrote in the sandbox. Codeforces is the first such source (ADR-0052). ADR-0053 lets a stage report what its completions cost.

Three gaps were left open. A generator alone cannot tell a valid input from one that breaks the constraints. Some problems accept any of several outputs, so agreement on bytes would drop correct solutions. And ADR-0042 does not say who writes what, in which language, or how a response is read back.

## Decision

### What teachers write

For each problem, the stage makes five completions:

- One **kit** call to `kit_model` writes three things. It writes `gen.py`, a Python generator run as `gen.py <index> <seed>`: indexes 0 to 9 ask for small inputs, 10 to 19 for medium ones, and 20 to 29 for inputs as large as the constraints allow. It writes `validate.py`, a Python input validator that reads one input on standard input and exits 0 to accept it. And it gives an `ANSWERS: unique` or `ANSWERS: any` line. When it answers `any`, it also writes `checker.cpp`, a C++17 checker with the ICPC output validator interface, and the problem's judge becomes a `ValidatorJudge` of that checker.
- Each model in `solvers` (at least two) writes one solution in Python 3 and one in C++17.

The prompts give the statement and the source's time and memory limits, and ask for each file under a heading that names it, in a fenced code block. A kit is read from the first code block after each heading. A solution is the last code block in its language. A completion cut short at `max_tokens` counts as a failure. The reasoning is never kept; summarising it for training is later work.

A problem is excluded, with the reason, in these cases: the kit fails or cannot be read; it answers `any` without a checker; or fewer than two solutions are written. Otherwise its candidate gains a `generation` record (generator, input validator and solutions, each with its model and language). A Python solution among them serves as a Python reference once `filter` has checked it. A problem with official tests passes through unchanged.

### Running the calls

- A problem's solution calls are asked only once its kit reads, and they go to the front of the queue, so each problem is finished before the next is begun. Up to `concurrency` (default 16) completions are in flight at once.
- `sample`, when set, takes only that many problems, in the seeded order balanced by source and difficulty that `publish` already uses for its fixed subset. The rest are excluded as outside the sample. This is how the 50-problem pilot of ADR-0042 is run.
- Once the completions received have cost `budget_usd`, no new one starts. Those in flight finish, so the spend can pass the budget by what they cost. Problems left unfinished are excluded as stopped by the budget, and the stage succeeds.
- A teacher error after the plugin's own retries is that call's failure, at no cost, and is not asked again. A `TeacherRejectedError` (bad key, credit spent) checkpoints what was received and fails the stage, since no call can succeed until the user acts.

### Persistence

ADR-0013 persists each response as it arrives. This stage instead checkpoints its completions every `checkpoint_every` (default 100) completions and when asked to stop, using the stage checkpoint of ADR-0012 that `filter` uses. A resumed stage asks only for completions it has not received, and re-derives the follow-up calls from the kits it holds. A crash loses at most the completions since the last checkpoint, which is at most `checkpoint_every` calls' cost. The stage reports what the completions cost, by model, with each checkpoint and before it exits (ADR-0053). Calls go to one teacher plugin, with no failover.

## Consequences

- `generate` writes what the tests are made of, but `filter` does not use it yet. Until the change that makes `filter` run the generators, validators, checkers and solutions and keep the tests they agree on, a generated candidate is still kept unchecked with only its samples, and a set meant for eval must not be built from a source without official tests.
- The coding builder image carries the `openai_compatible` teacher plugin, and the stage reads the provider key from the node environment (ADR-0051).
- With two solvers, a problem costs five completions. The pilot measures what that costs and how many problems survive before a whole set is generated.
