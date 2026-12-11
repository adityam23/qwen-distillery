# ADR-0055: Generated tests: the agree stage

- **Status:** Accepted; who votes, and the time limit of a problem whose source states none, amended by [ADR-0057](0057-leetcode-source-and-function-call-problems.md); choosing a checker for problems with official tests added by [ADR-0059](0059-teacher-checkers-for-official-tests.md); when `agree` checkpoints, and how its tests are uploaded, amended by [ADR-0061](0061-work-logs-checkpoint-blobs-and-plan-time-checks.md)
- **Date:** 2026-12-08
- **Amends:** ADR-0042 (when a generated test is kept), ADR-0043 (which stage runs what teachers wrote) and ADR-0054 (what `filter` does with a generated candidate).

## Context

ADR-0042 keeps a generated test only when every solution that passes the samples agrees on its output. ADR-0043 gives that work to `filter`, which also calibrates the Python time limits. ADR-0054 has `generate` write, for each problem without official tests, a Python generator, a Python input validator, a checker when any valid answer is accepted, and a solution in Python and in C++ from each solver. Until now nothing ran them, so a generated candidate was kept with only its samples.

Three questions were open. A solution can time out or crash on one input while the others answer it, and ADR-0042 does not say whether that drops the input. C++ and Python solutions cannot run under the same limit. And the generated tests of a whole set can be gigabytes, while a stage checkpoint is uploaded whole each time it is saved.

## Decision

### A stage of its own

A new `agree` stage runs between `generate` and `filter`. It makes the tests; `filter` stays as it is and calibrates the time limits of every candidate, with the Python solutions that `agree` keeps as the references of a generated one. A problem with official tests passes through `agree` unchanged.

### Making a problem's tests

For each problem whose tests are generated, one at a time:

1. The generator runs for each of its 30 indexes, as `gen.py <index> <seed>`, with a seed derived from the problem's id so that a rerun makes the same inputs. An index whose run fails gives no test.
2. The input validator reads each input; one it does not accept gives no test. Both programs get `kit_seconds` (default 10) per input.
3. Each solution runs on the samples. A C++ solution may take the source's time limit times `cpp_time_factor` (default 2), and a Python one times `python_time_factor` (default 5). The solutions that pass every sample vote.
4. Each voter runs on each input under the same limit. A voter that times out, crashes or writes too much on an input fails that input and casts no answer for it; the input is not dropped for it.
5. An input becomes a test, named `generated-NN`, when at least two voters answered it and the problem's judge accepts every answer against the first voter's, which becomes the test's answer. Any disagreement drops the input. The judge is the default output validator, or the checker the kit wrote.

A problem is excluded, with the reason, when it has no generated kit or no stated time limit, when fewer than two solutions pass the samples, or when fewer than `min_tests` (default 20) inputs become tests. A kept problem's tests are its samples followed by its generated tests.

### Running programs

The judge runs Python and C++ programs alike, compiling each C++ source once in the sandbox, and checks outputs by either kind of judge. `filter`, the eval suite and `agree` share it. Each problem gets a judge of its own in `agree`, so the binaries compiled for one problem are not held through the rest of the set.

### Persistence

The stage writes each kept problem's tests to its output directory as soon as the problem is finished, and records the problem's outcome. Asked to stop, it checkpoints the outcomes together with the tests written so far, and a resumed stage restores both and does only the remaining problems. Like `filter`, it checkpoints only when asked to stop.

## Consequences

- A set built from a source without official tests now has tests the solutions agree on, and the warning of ADR-0054 that such a set must not be used for eval is lifted.
- A generated problem's references are its Python voters, so `filter` excludes it when none of them passes its generated tests within the calibrated limit.
- The stage runs in the `coding-builder` image, which already has g++ and the `local` sandbox.
- A checkpoint holds every test written so far, so a stop late in a large set uploads a large checkpoint. Stops are rare, and the alternative, rerunning every problem, costs more.
