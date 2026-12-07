# ADR-0032: The watcher protocol as built in M1

- **Status:** Accepted
- **Date:** 2026-12-07
- **Amends:** ADR-0010 (supervisor arguments, telemetry, crash retries, who ends a node) and ADR-0028 (relay requests, where the watcher runs, consent, timings).

## Context

ADR-0028 moved the relay from the finishing node into a run watcher on the user's always-on server. It has finishing nodes write a relay request into the run's state, which the watcher then serves. Building M1 showed a simpler shape: the watcher can read each active run's `state.json` and decide what to do from the state alone. Building it also fixed the timings, the retry limits and the rules for settling a run, which no ADR records. The store layout these rules work on is in ADR-0004 and the checkpoint rules in ADR-0012.

## Decision

### `state.json` is the to-do list

- There are **no relay requests**. A finishing node only marks its stage `succeeded`. `distillery run` only creates the run's plan and state and writes its `active/<run_id>` marker. `distillery stop` sets `stop_requested`. `distillery resume` puts stopped, stalled and preempted stages back to `pending`, clears `stop_requested` and the run's outcome, and writes the marker again. Failed stages stay failed.
- The watcher lists `active/` and, on every pass, for each active run:
  1. declares an active attempt lost when its lease is older than `lost_after`, or, before its first lease, when the attempt is older than `boot_timeout`. The Backend is asked for the node's status only to label the cause. A preempted attempt ends as `preempted`; any other loss ends as `failed`. The stage goes back to `pending` and restarts from its latest checkpoint, unless `max_lost_retries` losses that were not preemptions have already happened, in which case the stage fails;
  2. terminates the node of every ended attempt that still holds one, books the node's estimated cost (price × time from the attempt's start to its release) in the run's ledger under the attempt's name, and records the release on the attempt;
  3. starts every `pending` stage whose needs have all succeeded, unless a stop was requested: from the cache if its outputs exist, otherwise on the cheapest offer at or below the plan's price cap for the stage (ADR-0031). It first claims the stage (`pending` → `provisioning` with a new attempt), then tries the offers in order. If none can be placed, the attempt is retracted and the stage waits for capacity, recording `waiting_since`; after `max_capacity_wait` it is marked `stalled`. A launch the backend rejects stalls the stage at once;
  4. settles the run once no stage is active, preempted or ready and no ended attempt holds a node: `succeeded` if every stage succeeded, `failed` if any failed, otherwise `stopped` (stages that `resume` can continue). It records the outcome, ends the run's tracked run (ADR-0034) and removes the marker last, so a pass that fails part-way settles the run again on the next pass without announcing anything twice;
  5. relays the run's new events to the notifiers (ADR-0034).
- Every `orphan_sweep_interval` the watcher terminates nodes that no live attempt holds (ADR-0027). `distillery gc` runs the same function.
- Every change is one conditional write through `RunRepository.update`, which re-applies the change to a fresh state on conflict, so a second watcher or a laptop command racing this one cannot start a stage twice. A failure in one run is logged and the pass goes on with the others.
- `relaying` and in-process handover to a successor in the same placement group (ADR-0010) are not built. They come with placement groups.

### Defaults

| Setting | Default | Meaning |
|---|---|---|
| `poll_interval` | 15 s | Time between passes. |
| `lost_after` | 3 min | Lease age at which a node counts as lost. |
| `boot_timeout` | 20 min | Time an attempt may take to write its first lease (provisioning, image pull, bootstrap). |
| `max_lost_retries` | 2 | Restarts after losses that were not preemptions, before the stage fails. |
| `max_capacity_wait` | 30 min | Time a stage waits for capacity before it is marked `stalled`. |
| `lifetime_reserve` | 1 h | Added to a stage's estimated duration to give its node's deadline (ADR-0031). |
| `orphan_sweep_interval` | 5 min | Time between orphan sweeps. |
| supervisor `heartbeat_interval` | 30 s | How often a node rewrites its lease and checks `stop_requested` and that its attempt is still live. |
| supervisor `max_crash_retries` | 2 | Restarts of a crashed stage process on the same node, from its last checkpoint, before the attempt fails. |

### Where the watcher runs

- The watcher is its own console script, `distillery-watcher`, in the `distillery-watcher` package at the CLI's layer. A CLI command would have to import the watcher package, which the import contracts forbid. Both read the same user config.
- In M1 it runs in the foreground on the operator's machine. Deploying it to the always-on server comes with `infra up` in M2 (ADR-0035).
- It holds the backend's credentials and resolves the secrets every node needs, which it passes in the node's environment (ADR-0033).
- Consent-gated actions (ADR-0027, ADR-0028) are not built; the price cap is the only spend guard (ADR-0031).

### The supervisor on the node

- Nodes run `distillery-supervisor --run <run_id> --stage <name> --attempt <attempt_id>`. The stage is named by its plan name, not its stage key, because the key is only known once the inputs exist. The key is recorded in the stage's state when the watcher claims it.
- The supervisor and its stage process speak JSON lines: commands on the child's stdin, `progress` and `checkpoint` messages on its stdout, logs on stderr. Exit code 0 means done; 75 (`EX_TEMPFAIL`) means checkpointed and exited on request; anything else is a crash. M1 sends only `checkpoint_and_exit`.
- Metrics go to the tracker without a local buffer (ADR-0034).
- The supervisor never ends its own node. The watcher releases it (step 2), and on Runpod the lifetime guard deletes the pod when the supervisor exits (ADR-0031).
- A node checks on every heartbeat and before every checkpoint that its attempt is still the stage's live attempt. If it is not, it kills its stage process at once and gives up, so a node that outlives its attempt stops writing to the stage within one heartbeat.

## Consequences

- ADR-0028's relay requests, and the conditional writes it describes for them, do not exist. Its other points stand: the watcher is the only component that creates or ends nodes with the user's credentials, a watcher that is down makes runs wait rather than spend, and its loss never corrupts state.
- The watcher's work is driven by state alone, so a watcher restarted at any point repeats at most the step it was in, and every step is safe to repeat.
- `RunWatcher.check_once` is one synchronous pass, driven by hand with a manual clock in tests.
