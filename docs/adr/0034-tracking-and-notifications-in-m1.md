# ADR-0034: Tracking and notifications in M1

- **Status:** Accepted
- **Date:** 2026-12-07
- **Amends:** ADR-0018 (who writes to the tracker, and the local metric buffer) and ADR-0021 (who sends notifications, and the default events).

## Context

ADR-0018 makes supervisors the only writers to MLflow and has them buffer metrics on local disk while MLflow is unreachable. ADR-0021 has every writer of a run event notify directly. In M1 the watcher already reads every run's state on every pass and is the one component that sees a run end, nodes reach MLflow and ntfy only over the tailnet, and the store holds the authoritative record of every run.

## Decision

### Tracking

- The supervisor on each node writes its stage's metrics to the tracker. The MLflow plugin uses MLflow's REST API over `httpx` through `distillery-http`, so the tailnet proxy applies only to its own requests and the node image does not need the `mlflow` package.
- A run is an MLflow **pipeline run** named after the run id, and each stage a nested run named after the stage. Both are found again by their `distillery.*` tags, so a stage that restarts on a new node reopens its run and continues its metric series, with the new attempt id as a tag.
- **No local buffer.** Metrics wait in an in-memory queue of 1000 for a background sender, so the stage's output is read at its own pace. While the queue is full, new metrics are dropped. A write that fails is logged and dropped, and the stage carries on. The store stays the record.
- When it settles a run, **the watcher ends the run's tracked runs**: the pipeline run, and any stage run still open because its node was lost for good, as `FINISHED`, `FAILED` or `KILLED` for a run that succeeded, failed or stopped. This is the one tracker write that is not made on a node.
- The tracker is configured by the user config's `tracker` section, and `node.tracker` changes it for nodes (ADR-0033). MLflow takes `url`, `experiment` (default `distillery`) and `timeout_seconds`.

### Notifications

- **Nodes never notify.** The watcher relays: after each pass over a run, every event of the run not yet sent goes to each notifier whose filter wants it, in the order the events happened. How many events were sent is kept in `runs/<run_id>/notified.json` (ADR-0004).
- Delivery is at least once and best effort. A failing notifier is logged and the event is not retried; the event log in the store stays the record.
- Each notifier in the user config has an `events` filter: `all`, or a set of event names such as `run_failed` or `stage_stalled`. By default a notifier is sent the end of the run (`run_succeeded`, `run_failed`, `run_stopped`) and `stage_stalled`.
- M1 defines only the events something emits: `run_started`, the three run endings, and a change of a stage's status. The budget, degradation and shortening events of ADR-0021 are added with the work that emits them.
- ntfy, self-hosted on the user's server, is the M1 notifier. It takes `url`, `topic` and `timeout_seconds`.
- MLflow and ntfy on the user's server are reachable only over the tailnet, without application auth. The tailnet policy is the boundary.

## Consequences

- MLflow can miss metrics during an outage of the server. `distillery status` reads the authoritative state from the store, and metric buffering is deferred past M1.
- A watcher that is down delays notifications, but loses none: they are sent from the event log when it comes back.
- Credentials for the tracker and notifiers stay with the watcher and the nodes' tracker section; no node holds a notifier's settings.
