# ADR-0018: Observability

- **Status:** Accepted; who writes to the tracker and the local metric buffer amended by [ADR-0034](0034-tracking-and-notifications-in-m1.md)
- **Date:** 2026-12-02

## Context

The user wants full observability in MLflow. A web UI is built only if MLflow cannot show everything about a run's progress. MLflow is self-hosted in Docker on the user's VPS.

## Decision

Observability goes through the `Tracker` interface, implemented with MLflow. Supervisors are the only writers (ADR-0010), buffering on local disk when MLflow is unreachable.

### Run hierarchy

- **Experiment:** one per domain, `distillery/<domain>`.
- **Parent run:** one per pipeline run, named `<student>-<method>-<run_id>`.
- **Child runs:** one per stage, with attempts recorded as tags and events (a resumed stage continues the same child run).

### What is logged

- **Params:** the flattened resolved `RunSpec`.
- **Tags:** run id, stage key, attempt id, backend, GPU type and count, interruptible flag, image digests, git SHA, plugin versions, teacher list, input licenses.
- **Training metrics:** loss, learning rate, gradient norm, tokens per second, step time, WSD phase.
- **System metrics:** GPU utilisation and memory, CPU, RAM, disk, network (MLflow system metrics with NVML).
- **Cost metrics:** spend so far, projected total, ETA, allocation remaining, reserve, and every overrun decision.
- **Eval metrics:** baseline, intermediate and final scores per suite and language, with deltas.
- **Data metrics:** prompts loaded, decontamination removals, samples generated per teacher, pass rate per teacher, cost per accepted sample.
- **Inputs:** datasets logged as MLflow dataset inputs with digest and source.
- **Artifacts:** resolved config, plan, ledger snapshot, decontamination report, stage logs (streamed in chunks), eval reports.
- **Tables:** sample generations and rollout examples at every eval interval (`log_table`).
- **Tracing:** a sampled fraction of teacher and judge calls via MLflow tracing.
- **Model Registry:** the exported model is registered as `qwen-distillery/<domain>/<student>` with aliases (`candidate` on export; `best` set by the user or by eval comparison).

### Lineage

Dataset hashes, teacher and license, resolved config, git SHA and image digests are attached to the parent run and to each artifact manifest, so any registered model can be traced back to the exact data and code that produced it.

## Consequences

- MLflow's UI must be checked against this list during M1/M2. Anything it cannot display well (e.g. live cost projection or the stage graph) is a candidate for a later web UI.
- Supervisor buffering means MLflow can lag reality during VPS outages; `distillery status` reads the authoritative state from the ArtifactStore.
