# ADR-0011: Budget calculator and cost control

- **Status:** Accepted
- **Date:** 2026-12-02

## Context

Budget is a primary input. Typical runs cost $50–100, capped at about $150. The user wants a calculator that suggests feasible model and backend combinations for a budget, counts all spend, uses live prices, recalibrates during the run, and enforces a hard cap without losing work.

## Decision

### What is counted

All spend is counted; what cannot be measured exactly is estimated and labelled as an estimate.

- **GPU and CPU time:** node seconds × the hourly price captured when the offer was accepted (from the Backend's live offers), including boot, download, idle and teardown time.
- **Teacher and judge API calls:** the cost reported by the provider per request (OpenRouter returns usage and cost), otherwise tokens × live pricing.
- **Storage and egress:** estimated (R2 storage per GB-month for the run's lifetime; R2 has no egress fees).
- **Cached stages:** priced at zero.

### Cost model used by the planner

For each candidate (student size, method, backend, GPU type and count):

1. **Memory fit** from the `ModelProfile` and method: bytes per parameter for weights, gradients and optimizer state (full SFT is about 16 bytes per parameter, sharded across GPUs with FSDP; LoRA keeps frozen bf16 weights plus small adapter state), plus activation memory as a function of sequence length, micro-batch size and activation checkpointing. Candidates that do not fit are discarded.
2. **Training time:** total training tokens ÷ throughput. Throughput starts from the engine's prior (`throughput_prior`, derived from FLOPs per token and a model-FLOPs-utilisation table per engine, GPU and method) and is replaced by calibrated values when available.
3. **Data generation cost:** a **pilot** of about 20 prompts per teacher measures real output lengths, cost per sample and the filter pass rate. From these, the planner computes how many prompts must be generated to reach the target dataset size, and what that costs.
4. **Filter time:** executions × measured mean execution time ÷ sandbox concurrency at the chosen placement (ADR-0015).
5. **Eval cost:** suite size × generated tokens ÷ inference throughput, for baseline, intermediate and final evals. Evaluation is shown as its own line in the plan.
6. **Overheads:** image pull, weight download, checkpoint uploads, relay gaps, and for interruptible instances an expected restart overhead from a preemption-rate prior.

The pilot costs real money (typically cents); it is shown in the plan and is skipped when its results are cached.

### Budget-only mode

With only `--budget`, the calculator enumerates candidates, discards those whose expected cost (plus reserve) exceeds the budget, and shows a short Pareto list ranked by expected quality proxy (student size, then dataset size) and cost. The user picks one.

### Allocation and hard cap

- The planner splits the run budget into **per-stage allocations**, with the post-training eval and export funded up front. Training cannot consume the budget needed to evaluate and export its result.
- Each supervisor enforces **its stage's allocation**, and the ledger enforces the **run total**.
- **Reserve:** a stage starts its graceful exit when `spent + reserve ≥ allocation`. The reserve is computed from checkpoint size, measured upload bandwidth, teardown time and relay overhead, with a **minimum of 9%** of the allocation.
- Exit is graceful (ADR-0010): checkpoint at the next step boundary, upload, mark `stopped:budget`. The run can be topped up and resumed, also on a different backend or GPU type (ADR-0012).

### Live recalibration and drift policy

- Supervisors continuously recompute throughput, cost per sample and pass rate from observed values, and publish projected total cost and ETA to the Tracker.
- **Default policy when the projection exceeds the allocation: warn, then shorten.** For training, the supervisor sends `start_decay` so the WSD schedule enters its decay phase early and the run ends within budget (ADR-0007). For generation, it lowers the target number of samples.
- **Opt-in policy `--on-overrun=warn`:** warn only and keep running until the hard cap.
- Every shortening decision is logged to the ledger and Tracker so the run remains explainable.

### Ledger

`runs/<run_id>/ledger/` holds append-only entries `{time, stage, attempt, category, amount_usd, measured|estimated, source}`. The run total is the sum of entries plus the live, unflushed spend of running attempts.

### Calibration store

At the end of each attempt, observed rates are written to `calibration/` in the ArtifactStore, keyed by engine, GPU type, method and model profile. Future plans use them instead of priors.

## Consequences

- Plans are only as good as the priors until calibration data exists; early runs should expect wider estimates, and the plan shows uncertainty ranges.
- Automatic shortening makes the final step count depend on observed throughput. The decision is recorded, so the run is still reproducible from its log, if not bit-for-bit from its spec.
