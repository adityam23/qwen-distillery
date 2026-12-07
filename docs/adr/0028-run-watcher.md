# ADR-0028: Run watcher

- **Status:** Accepted; relay requests, where the watcher runs, consent and timings amended by [ADR-0032](0032-watcher-protocol-as-built.md)
- **Date:** 2026-12-02
- **Amends:** ADR-0010 (who runs the relay and which credentials nodes hold) and ADR-0024 (the long-running controller moves into v1).

## Context

ADR-0010 has each finishing stage node provision its successor through the Backend, using provider credentials fetched at relay time. A stalled relay is recovered by `distillery resume` from the laptop, and a VPS controller that watches for stalled runs was deferred.

Two findings change this:

- Runpod has no API keys scoped to a budget or to a single run, so any key a node holds can create pods without limit. Each user supplies their own normal Runpod key (ADR-0027), and it should not sit on rented machines.
- Runpod preempts spot pods without warning (ADR-0027). With spot as the default, lost nodes are routine, and waiting for the user to notice and run `distillery resume` from the laptop would waste time and paid-for work.

## Decision

- **A run watcher ships in v1.** It is a small container on the user's always-on server (the VPS of ADR-0020), deployed with the other infrastructure by `distillery infra up`.
- **The watcher is the only component that holds the Runpod API key** and the only one that creates or terminates pods. Stage nodes never hold provisioning credentials.
- **Same relay logic, different place.** The relay code of ADR-0010 is unchanged in substance; it runs in the watcher instead of on the finishing node:
  1. A finishing node finalizes its outputs and writes a **relay request** ("start next stage") to the run's state in the store by conditional write, then exits.
  2. The watcher picks up the request and runs relay steps 1–8 of ADR-0010, then terminates the finished node.
  3. Successors that share the finishing node's placement group still start in-process on that node, without involving the watcher.
- **The watcher watches heartbeats.** When a stage's heartbeat lease in the store expires, the watcher classifies the cause through the Backend and recovers it as described in ADR-0027 (re-provision from the last checkpoint, retry with backoff, or stall and notify).
- **The watcher executes consent-gated actions.** Actions within the plan's pre-approved limits happen automatically; anything else pauses the run and notifies (ADR-0027).
- **The watcher cleans up orphans** by terminating tagged pods that no attempt holds (ADR-0027): an attempt holds its node while it runs and, once it ends, until the watcher releases the node and books its cost.
- `distillery run`, `distillery resume` and `distillery stop` keep their meaning. The laptop writes the same requests to the store; it does not need the watcher to be reachable directly.
- **If the watcher is down, runs wait.** Running stages continue and finish, their relay requests stay in the store, and no new pods are created, so spending stops. The watcher processes pending requests when it comes back.

## Consequences

- The "Credentials used by the relay" section of ADR-0010 no longer applies to Runpod: nodes get no provisioning credentials at all. Nodes still exchange the run identity for the short-lived secrets they need (ADR-0019).
- The relay's correctness still rests on conditional writes (ADR-0010, ADR-0026), now also for relay requests, so the watcher and a laptop `resume` can never both provision the same successor.
- The watcher is a single point of progress but not of correctness: losing it delays runs but never corrupts state or spends money.
- The always-on server gains one small, long-running service, which must fit the resource budget of ADR-0020.
