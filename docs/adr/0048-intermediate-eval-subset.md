# ADR-0048: The intermediate-eval subset and what degradation compares

- **Status:** Accepted
- **Date:** 2026-12-08
- **Amends:** ADR-0042 (how the intermediate subset is chosen) and ADR-0017 (the reference of the degradation check).

## Context

ADR-0017 makes the baseline eval score the full suite plus the fixed subset that intermediate evals score, and stops a run when that subset's score falls more than 5% below the baseline's. ADR-0042 then replaced the full suite with a fixed, seeded subset of about 1,000 to 2,000 problems for baseline and final evals, and said that intermediate evals keep "their own smaller subset, chosen when they are built". It did not say how that subset relates to the baseline's problems, nor that the baseline must score it. A run could therefore compare an intermediate score on one set of problems with a baseline score on another, and the degradation check would measure the difference between problem sets instead of a change in the student.

## Decision

- The **intermediate subset** is drawn, seeded, from the fixed subset of ADR-0042, balanced by source and difficulty like it. Its seed and its list of problem ids are part of the published dataset, beside the fixed subset's, so every run against the same commit uses the same intermediate problems.
- The baseline scores the fixed subset, which contains the intermediate subset. The **degradation reference** is the baseline's mean pass@1 over the intermediate subset's problems only, computed from the baseline's per-problem results. No separate baseline pass over the intermediate subset is needed.
- An intermediate eval and its reference are always computed over the same problem ids, with the same sampling settings (4 samples at temperature 0.6, the run's chat-template mode). A run whose baseline did not score every problem of the intermediate subset has no reference, and its planner refuses to plan intermediate evals for it.
- The best checkpoint is still chosen by the intermediate subset's score (ADR-0017).

## Consequences

- Building the set chooses both subsets, and the dataset card lists both.
- Degradation and best-checkpoint selection compare like with like, at the cost of the intermediate subset being only as varied as the fixed subset it is drawn from.
- Slice 2b implements this; slice 2a only publishes the subset with the set.
