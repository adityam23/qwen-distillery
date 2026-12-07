# ADR-0010: Stage supervisor and relay protocol

- **Status:** Accepted; relay placement and relay credentials amended by [ADR-0028](0028-run-watcher.md); supervisor arguments, telemetry, crash retries and who ends a node amended by [ADR-0032](0032-watcher-protocol-as-built.md)
- **Date:** 2026-12-02

## Context

Runs must not depend on the user's laptop staying up. Each stage runs autonomously on its node, and when a stage finishes it must start the next one. Stages must exit gracefully on budget exhaustion, degradation, preemption, failure or a user stop, without losing paid-for work.

## Decision

### Supervisor

Every stage node runs `distillery-supervisor --run <run_id> --stage <stage_key> --attempt <attempt_id>` as its entrypoint. It is the only long-lived process the platform owns on the node; the stage implementation (and the engine, if any) runs as its child process.

Responsibilities:

- **Bootstrap:** exchange the run identity for short-lived secrets (ADR-0019), join the tailnet if the placement says so, claim the stage in `state.json` by conditional write, download inputs.
- **Watchdogs:** budget (ADR-0011), degradation (ADR-0017), heartbeat, user stop (polls `stop_requested` in `state.json`), preemption (SIGTERM from the provider).
- **Telemetry:** receive progress events from the stage or engine hook, update the live cost projection, write metrics and traces to the Tracker through a **local on-disk buffer** that is flushed when the Tracker is reachable. Short outages of the VPS lose no data.
- **Control:** send `checkpoint`, `checkpoint_and_exit` and `start_decay` commands to the engine hook (ADR-0007). M1 implements only `checkpoint_and_exit`; the others are added with the budget and engine work that sends them.
- **Finalize:** upload outputs to a staging prefix, write the manifest (the commit point), update the cache index, mark the stage `succeeded`.
- **Relay:** start the next stage (below), then terminate its own node through the Backend.

### State machine for one stage attempt

```
            ┌──────────── claim lost / input missing ───────────► failed
            │
 provisioning → bootstrapping → running ──────────────────────► finalizing → relaying → succeeded
                                 │   ▲                              ▲
                                 │   │ checkpoint done (periodic)   │
                                 ▼   │                              │
                            checkpointing ── exit requested ───────┘ (outputs = last checkpoint)
                                 │
                                 └─ exit reason recorded as: stopped:budget | stopped:degraded |
                                    stopped:user | preempted | failed (with resumable checkpoint)
```

- An exit request (budget, degradation, user stop, SIGTERM) moves the attempt to `checkpointing` with `checkpoint_and_exit`. The engine finishes the current step, saves, and exits with a dedicated resumable exit code.
- On preemption the supervisor has only the provider's grace period. It uploads the most recent completed checkpoint it can; periodic checkpoints (ADR-0012) bound the loss.
- Unexpected crashes (non-zero exit without a control command) are retried in place up to a configured count before the attempt is marked `failed`.

### Relay protocol

M1 has no `relaying` status: the watcher starts successors (ADR-0028). The status is added with the node-side relay.

When an attempt reaches `relaying`:

1. Read `plan.json` and `state.json`. Find successor stages whose inputs are all `succeeded`.
2. For each successor, check the cache (`cache/<stage_key>.json`). On a hit, mark it `succeeded` from the cache and continue down the graph.
3. If the successor shares this node's placement group, start its supervisor in-process on this node. Done.
4. Otherwise, write the successor's status to `provisioning` with a new attempt id by conditional write. If the write fails, another actor already owns it; stop.
5. Request a fresh offer from the Backend for the successor's placement (live price and stock), check it against the budget allocation, and provision with a node launch that carries only the bootstrap run identity.
6. Wait for the successor's supervisor to write `bootstrapping` to `state.json`, with a timeout.
7. On success, terminate this node. On failure, retry with the next fallback offer in the placement (different GPU type or region within the price envelope), with backoff.
8. If all offers are exhausted, mark the successor `stalled`, emit an event (notification, ADR-0021) and terminate this node. `distillery resume` re-runs the relay from the laptop.

The final stage's relay step only terminates the node and emits `run_succeeded`.

### Credentials used by the relay

The relay needs credentials that can create machines. They are fetched at relay time through the run identity, are scoped as narrowly as each provider allows, and are revoked when the run ends. Providers do not support budget-scoped API keys, so the cost ledger and the planner's per-stage budget check are the actual spending guard. Users are advised to also set a spending limit on the provider account.

### Starting and resuming from the laptop

- `distillery run` performs steps 1–7 for the first stage(s), then the laptop may disconnect.
- `distillery resume` runs the relay logic from the laptop for any `stalled`, `preempted` or resumable `stopped:*` stage (after a budget top-up where relevant).
- `distillery stop` sets `stop_requested`; the running supervisor performs a graceful exit.

## Consequences

- Correctness depends on conditional writes in the ArtifactStore (ADR-0020); this must be verified for each store by the conformance suite of [ADR-0026](0026-self-hosted-s3-store-rustfs.md).
- A later VPS controller reuses the same relay code and state files; it only adds watching for stalled runs.
- Because supervisors are the single Tracker writer and buffer locally, a VPS outage degrades observability but never kills a run.
