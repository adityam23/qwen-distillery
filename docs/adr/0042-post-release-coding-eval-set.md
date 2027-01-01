# ADR-0042: A post-release coding eval set

- **Status:** Accepted; the intermediate subset amended by [ADR-0048](0048-intermediate-eval-subset.md); figures, difficulty, time limits and publishing amended by [ADR-0049](0049-coding-eval-set-builder-as-built.md); Codeforces's licence, difficulty and fetching amended by [ADR-0052](0052-codeforces-source.md); what teachers write for generated tests amended by [ADR-0054](0054-generate-stage.md); when a generated test is kept amended by [ADR-0055](0055-agree-stage.md); which AtCoder problems are read, how CodeChef is read, and caching amended by [ADR-0056](0056-atcoder-and-codechef-sources.md); how LeetCode problems are read, called and judged amended by [ADR-0057](0057-leetcode-source-and-function-call-problems.md); which olympiads are read first, how they are graded and how hard their problems are amended by [ADR-0058](0058-coci-and-usaco-sources.md); Python checkers as judges amended by [ADR-0070](0070-training-problems-from-open-r1-codeforces.md)
- **Date:** 2026-12-07
- **Amends:** ADR-0016 (its evaluation suites) and ADR-0017 (the size of the fixed subset).

## Context

ADR-0016 named BigCodeBench, a MultiPL-E Rust variant and a React suite as candidate eval suites, to be confirmed in M2. M2 evaluates Qwen3.5-9B (ADR-0040), released on 2026-02-27. A score on problems published before that date cannot tell what the student learned from distillation from what it memorised in pretraining, so the eval must use problems published after it.

No public coding benchmark holds such problems. Measured on 2026-12-07: LiveCodeBench, LiveBench coding and the public LiveCodeBench Pro set stop in 2025, BigCodeBench in April 2025, SWE-rebench V2.1 at 2025-10-31, the Codeforces sets on the Hub at February 2025 and the LeetCode sets at question 3505. Coding problems keep being published by contests, though. Since 2026-02-27, Codeforces has published 525 problems in 80 contests, AtCoder 403 in its ABC, ARC and AGC contests and 1,040 in the new AtCoder Weekday Contest (`awc`) series, and LeetCode about 244 contest problems. The 2026 FPC, DAPC, BAPC and NWERC contests published 50 problems as CC BY-SA packages with their full test data and checkers, and GCPC 2026 is in `mzuenni/kattis-export`. Of these sources, only the ICPC-style packages, USACO, COCI and the olympiads publish their test data. AtCoder no longer does, and Codeforces, CodeChef and LeetCode never have.

Tens of thousands of post-release problems do not exist. Every source together gives roughly 2,500 to 3,000.

## Decision

### Which problems

- The eval set holds coding problems **first published after the student's release date**, 2026-02-27 for Qwen3.5-9B. A problem's date is the start of the contest that first used it. A later student needs a newer set, built the same way with its own cutoff.
- **Sources,** each read by its own adapter in `distillery-domain-coding`:
  - **official-test sources:** ICPC-style problem packages (the Delft contests at `chipcie.wisv.ch`, GCPC through `mzuenni/kattis-export`, and other regionals as their packages appear), USACO, COCI and the 2026 olympiads;
  - **Codeforces;**
  - **AtCoder and CodeChef,** excluding AtCoder Daily Training (`adt_*`), which reuses older problems, and AtCoder Heuristic Contests, which are scored, not judged;
  - **LeetCode,** read from the `doocs/leetcode` mirror (CC BY-SA 4.0, with statements and reference solutions), not scraped from LeetCode.
- Adapters fetch politely: they cache what they fetched, keep to one request at a time per site, and honour `robots.txt` and rate limits. AtCoder dislikes automated downloads and LeetCode's terms forbid scraping; the user accepted that risk for a private dataset.
- **Excluded,** with the reason recorded for each dropped problem:
  - interactive and multi-pass problems;
  - problems whose statement relies on a figure;
  - problems without tests (official or generated, as below);
  - problems that duplicate another in the set: the near-duplicate check of ADR-0014 (exact match after normalisation, or 13-gram overlap) runs across sources, and the copy with official tests is kept.

### What a problem holds

Each record holds the source, the contest, the problem's date, its difficulty as the source states it, the statement, the tests, how its output is judged and its limits.

- **Statement:** Markdown. LaTeX statements are converted with pandoc; HTML statements are converted to Markdown.
- **Mode:** `stdio` (read standard input, write standard output) for contest problems, or `function` for LeetCode, where the solution is a method of a `Solution` class and each test is a call and its expected result.
- **Tests:** the official tests when the source publishes them, else tests generated as below. Each record says which it has.
- **Judging:** exact match after whitespace normalisation, a float tolerance where the problem states one, or the package's own **custom output validator**. Validators are C++ and are compiled and run in the sandbox, so the sandbox toolchain includes g++ and the validator headers of the package format.
- **Limits:** memory as the source states it. The time limit is the source's limit multiplied by a factor for Python, because sources set their limits for C++. The factor is calibrated when the set is built, by running the source's Python reference solutions in the sandbox; a problem whose Python reference solutions do not pass within the scaled limit is dropped, since no Python answer can be expected to pass it.
- **Licence:** the source's licence, per record (ADR-0014).

### Generated tests by agreement

For sources without published tests, a teacher on OpenRouter (ADR-0013) writes, for each problem, a random input generator and several independent solutions. A test is kept only when every solution that passes the problem's official samples agrees on its output. A problem is dropped when fewer than two solutions pass the samples or too few tests survive. LeetCode's reference solutions from the mirror count as one of the solutions. A 50-problem pilot measures the cost per problem and the share of problems kept before the whole set is generated, within a $10 OpenRouter budget for the set.

Generated tests are weaker than official ones: when all the solutions share a bug, the test is wrong. Each record says which kind of tests it has, so scores can be reported by kind.

### Publishing

- The set is a dataset on the user's own Hugging Face account, **private** until the user decides to make it public. The token is `secret://HF_TOKEN` (ADR-0019).
- It is uploaded shard by shard as it is built, so no machine holds the whole set at once. Each eval run pins it to a commit, like the training data.
- It is registered as a benchmark for decontamination (ADR-0014), so no training data can contain its problems.

### What a run scores

- Each run's baseline and final eval score a **fixed, seeded subset** of about 1,000 to 2,000 problems, balanced by source and difficulty. The seed and the list of problem ids are part of the published dataset, so every run against the same commit scores the same problems. The full set is scored only on request, as its own budgeted run.
- The intermediate evals of ADR-0017 keep their own smaller subset, chosen when they are built.
- The eval samples 4 solutions per problem at temperature 0.6 and reports the mean pass@1, overall and by source, difficulty and kind of tests. It generates in the chat-template mode of the run's recipe (with or without thinking), set as a parameter of the eval stage; a run's baseline and final eval use the same mode.
- M2 scores Python solutions only. Rust and React suites, and their sets, come later.

## Consequences

- The set is a few thousand problems, not the tens of thousands a stable benchmark would have. Differences of a point or two between runs are within noise, and reports show the per-problem pass rates and their spread.
- The official test data is large: the four 2026 Delft packages alone are about 730 MB compressed. The set's size is known only once built; the build plan shows it.
- Contests that are not yet published, or sites that change their pages, break their adapters. Each adapter is tested on recorded pages, and a broken adapter leaves its source out of a build rather than failing it.
- Making the set public is a separate decision. Until then it cannot leak into the pretraining data of later models.
