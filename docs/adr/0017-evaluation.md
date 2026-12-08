# ADR-0017: Evaluation

- **Status:** Accepted; what baseline and final evals score amended by [ADR-0042](0042-post-release-coding-eval-set.md), where they run by [ADR-0044](0044-eval-stage-and-m2-scope.md), the intermediate subset and the degradation reference by [ADR-0048](0048-intermediate-eval-subset.md)
- **Date:** 2026-12-02

## Context

A run is only useful if we can show the student improved on its target domain and did not regress during training. Evaluation costs money (it needs generation), so it must be budgeted.

## Decision

### Stages

- **Baseline eval** (before training): the base student on the domain pack's full suite, plus the fixed **subset** used for intermediate evals. Optionally the teacher, for reference.
- **Intermediate evals** (during training): the fixed subset (about 100–200 problems) every N steps, plus validation loss.
- **Final eval** (after training): the full suite on the **best** checkpoint. Deltas against the baseline are logged to MLflow.
- Eval spend is a separate line in the plan and is funded up front (ADR-0011).

### Intermediate eval mechanics (v1)

For SFT with Axolotl, intermediate evals run **in-process through the engine hook**: training pauses at the eval step, the hook generates for the subset with the current weights (HF generation, capped output length), the sandbox scores the outputs, and training resumes. This needs no extra GPU memory. It is slower than vLLM; the planner accounts for the time. Moving intermediate evals to vLLM (sleep mode on the same GPU, or an asynchronous eval node) is a later optimisation.

For RL with verl (M3), verl's own validation with its rollout engine is used.

Pre- and post-training full evals use vLLM in the `eval` image.

### Degradation early exit

- **Degradation:** the subset score is **more than 5% (relative) below the baseline subset score for 3 consecutive intermediate evals**.
- Checks are skipped during a **warm-up period** (default: the first 20% of steps, configurable), because SFT and LoRA often dip while the model adapts to the new format.
- On degradation, the supervisor performs a graceful exit with status `stopped:degraded` (ADR-0010).

### Checkpoint selection

The best checkpoint by subset score is retained (ADR-0012) and is the one evaluated on the full suite and exported.

### Harness

The `EvalSuite` interface is supplied by domain packs. A suite may wrap an existing harness (lm-evaluation-harness, BigCodeBench's harness) or be native, but scoring of generated code always goes through our `SandboxPool`, so isolation and limits are uniform.

## Consequences

- In-process HF generation makes intermediate evals slow for large students and long reasoning traces. The subset size and output cap in presets must keep eval time to a small share of training time.
- Using the baseline (not the best-so-far) as the degradation reference means a run that peaks and then slides back but stays above baseline will not exit early. Best-checkpoint retention covers that case.
