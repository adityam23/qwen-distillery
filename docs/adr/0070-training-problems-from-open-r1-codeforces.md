# ADR-0070: Training problems from `open-r1/codeforces`, judged by its Python checkers

- **Status:** Accepted
- **Date:** 2026-12-31
- **Amends:** ADR-0042 (a problem's judge may be a Python checker).

## Context

The first training run needs a few hundred programming problems with tests that a solution can be judged on, from before the eval set's problems. The `open-r1/codeforces` dataset on the Hub (CC BY 4.0) holds about 9,000 Codeforces problems with their statements, ratings, limits, official tests, and tests generated for problems whose official tests are truncated. For problems that accept several answers it holds a Python checker, `checker.py`, which open-r1's own grader runs as `python3 checker.py input correct_output solution_output` and which prints `1` or `100` for a right output. Its training files take about 2.4 GB; its test split must not be read. The judge of the eval set has no Python checker: a problem's own validator is C++ (ADR-0049).

## Decision

### A `select` stage

A new stage kind, `select`, takes no input and writes a coding set of training problems in the eval set's layout (ADR-0049), so the later stages and the eval suite read it alike.

- It reads the dataset at a pinned commit (`revision`) in place, through the Hub's ranged requests: first the columns that choose a problem, for every problem, then the rest only for the row groups of the problems chosen, then the generated tests only of the chosen problems' contests. The generated tests are kept in one file per contest, of 20 to 80 MB and a single row group, about 40 GB in all, so each contest of a chosen problem with generated tests is downloaded whole: some gigabytes for 250 problems, against a few hundred megabytes for the rest.
- It takes problems that are stated in text, read standard input, are not interactive, have a rating, and have tests: official ones the dataset holds in full, or generated ones. A problem's tests are those official tests and then its generated tests, all of them.
- It excludes any problem that could be in the eval set named by `eval_set`: one with the id the eval set gives a problem, one whose contest started on or after the eval set's earliest, or one whose title and statement share a run of 13 words with a statement of the eval set, compared in lower case without punctuation. This is a check of the coding domain alone; ADR-0014's general decontamination is not built.
- It takes the rest in turn from each difficulty band, in a seeded order (`seed`), until `size` problems are read. A problem whose samples cannot be read, or that has no tests, is excluded and the next one taken.
- A problem's id is the eval set's for the same Codeforces problem, `codeforces-<contest>-<index>`. Its statement is the title, the statement, its input, output and note sections, and the samples, assembled as the eval set's are. Its memory limit is the Codeforces one. Its Python time limit is the Codeforces limit times `time_factor` (3 by default), since that limit was set for C++ and no Python solution is run to calibrate it, as `filter` does for the eval set.

### Python checkers

A problem's judge may now be a `CheckerJudge`, which holds the checker's source. The judge runs it in the sandbox under the validators' limits as `checker.py input answer output`, and accepts an output when the checker prints `1` or `100`. A checker that exits non-zero or runs out of time fails the program, with the reason. A problem without a checker gets the default judge, which compares tokens and ignores case. That is a little more lenient than open-r1's grader, which ignores case only in `yes` and `no`.

## Consequences

- The training problems' licence is CC BY 4.0, and each problem credits Codeforces and the dataset.
- The selected set holds every generated test of a problem, often hundreds, so judging it takes longer than judging the eval set; `verify` runs on the CPU node all the same.
- A dataset revision that changes its columns breaks `select` at once, rather than quietly, since the columns are read by name.
