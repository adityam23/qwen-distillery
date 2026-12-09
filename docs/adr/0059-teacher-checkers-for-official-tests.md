# ADR-0059: Teacher-written checkers for problems with official tests

- **Status:** Accepted
- **Date:** 2026-12-09
- **Amends:** ADR-0058 (which problems with official tests are excluded), ADR-0054 (what `generate` asks teachers for) and ADR-0055 (what `agree` decides).

## Context

ADR-0058 excludes a COCI or USACO problem that accepts any of several answers, because neither source publishes a checker for it, and leaves it out until a teacher-written checker can judge it. Such a problem still has official tests with one correct answer each, so a checker can be tested against them before it is trusted. `generate` already has a teacher write a C++ checker when a generated problem accepts any answer (ADR-0054), and `agree` already runs checkers in the sandbox (ADR-0055).

## Decision

### Which problems need a checker

A problem read by a contest site source (`contest_sites.Page`) needs a checker when it has official tests and its statement says it accepts any of several answers. `Candidate.needs_checker` records it, and `Candidate.needs_teachers` is true for it and for every problem with generated tests, so `generate` and `agree` pass on the rest unchanged.

### Who writes the checkers

`generate` asks the kit model and each of the `solvers`, each once, for the problem's checker with `checker_prompt`, which specifies the checker in the same words as the test kit's prompt. It asks for every checker before any test kit, and outside the `sample`, so a spent budget leaves generated problems out first. A problem is kept with the checkers that were written, in that order, in `Candidate.checkers`, and excluded when none was. Each checker's `ValidatorJudge.written_by` names the model that wrote it, as it does for the checker of a test kit; a source's own validator has none.

### Which checker judges

`agree` runs each checker, in order, on every official test with the test's own answer as the contestant's output, and makes the first that accepts them all the problem's judge. A problem no checker accepts every answer with is excluded, with each checker's first rejection as the reason. A kept problem keeps its official tests and references, and `filter` then checks it as any other.

## Consequences

- COCI and USACO problems that accept any of several answers are in the set when a teacher writes a checker that accepts every official answer.
- A checker that accepts every official answer can still accept wrong outputs; nothing tests it against wrong ones.
- Each such problem costs up to one teacher call per model, whether or not it is in the `sample`.
- The checker's author is recorded in the published problem.
