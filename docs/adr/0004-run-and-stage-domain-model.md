# ADR-0004: Run and stage domain model

- **Status:** Accepted; the `noop` stage kind added by [ADR-0035](0035-m1-as-delivered-and-roadmap.md); the `stopped:quota` status added by [ADR-0069](0069-a-spent-teacher-quota-stops-the-stage.md)
- **Date:** 2026-12-02

## Context

A run is made of steps with very different needs: teacher generation is API-bound, filtering needs a sandbox, training needs GPUs, evaluation needs an inference engine. Steps must be cacheable (generated data is expensive), resumable (interruptible instances, budget stops) and placeable on different backends. The grilling session settled on a graph of stages executed by our own thin runner.

## Decision

### Core types

- **`RunSpec`**: the fully resolved, validated configuration of a run (ADR-0006). Immutable.
- **`Plan`**: produced by the Planner from a `RunSpec`. Contains the `StageGraph`, a `Placement` per stage, a per-stage budget allocation and the cost estimate (ADR-0011). The user confirms a plan before anything is billed.
- **`StageGraph`**: a directed acyclic graph of `Stage`s. v1 graphs are linear, but the model is a DAG so that later stages (e.g. parallel evals) need no redesign.
- **`Stage`**: `kind`, `params`, input `ArtifactRef`s (by edge), declared output artifact types, and a `stage_key`.
- **`StageKind`**: `generate`, `filter`, `train_sft`, `eval`, `export` in v1. Reserved for later: `train_rl`, `distill_onpolicy`, `transform`, `sweep`. The code holds only the kinds that have a program: M1 has `noop`, and each v1 kind is added with the program that runs it.
- **`Placement`**: backend, resource request (GPU type and count, CPU, memory, disk), interruptible or on-demand, a ranked list of fallback offers, and a placement group.
- **`Artifact`**: an immutable, typed output with a content hash and a manifest. Types: `PromptSet`, `GenerationSet`, `DecontaminatedDataset`, `Checkpoint`, `Adapter`, `MergedModel`, `EvalReport`. Every manifest carries lineage (producing stage key, input artifact hashes) and the union of input licenses (ADR-0014).
- **`StageAttempt`**: one execution of a stage on one node. A stage may have several attempts (preemption, failure, resume).

### Stage keys and caching

`stage_key = sha256(kind, canonical(params), sorted(input artifact hashes), stage implementation version)`.

The stage implementation version is the version of the stage's runtime: the stage program declares it and changes it whenever its results could change, including when the engine or libraries it runs change. The node image digest is not part of the key. The image also carries the store, backend and tracker plugins, so keying on it would throw away every cached output whenever any plugin is upgraded. The run's plan still records the image, so a replay uses the same one.

Before provisioning a stage, the runner or relay looks up the manifest `cache/<stage_key>.json` in the ArtifactStore. A hit skips the stage and reuses its outputs, which live under `artifacts/<stage_key>/files/`. Cache entries are write-once; concurrent writers are prevented by conditional writes (ADR-0020). This is what makes generated datasets reusable across runs, and the calculator prices cached stages at zero.

Parameters that should not invalidate the cache (e.g. logging verbosity) are marked as non-semantic in the stage's parameter model and excluded from the key.

### Run state

The **ArtifactStore is the authoritative store of run state**; MLflow mirrors it for observability. Run state lives under `runs/<run_id>/`:

- `plan.json`: the confirmed plan, including the stage graph.
- `state.json`: per-stage status, attempt ids, node handles, the latest checkpoint, the `stop_requested` flag. Updated only by conditional write (compare-and-swap on the object ETag), so two nodes cannot both claim a stage.
- `ledger/`: append-only cost entries (ADR-0011).
- `events/<n>.json`: the run's lifecycle events, numbered in the order they happened (used for notifications and `distillery logs`). They are a projection of `state.json`: each write of the state derives its events from the change it makes, records them in the state, then writes them create-only. Every writer first writes the events of the state it replaces, so a crash between the two writes loses no event.
- `notified.json`: how many events the watcher has sent to the notifiers, so the relay reads only the new ones.
- `leases/<stage>/<attempt_id>`: the heartbeat lease of one attempt, judged by the object's last-modified time.
- `stages/<stage>/checkpoints/<attempt_id>/<step>/`: one folder per checkpoint, under the attempt that uploaded it. The stage's latest checkpoint is recorded in `state.json` (ADR-0012).

A marker `active/<run_id>` lists each run the watcher looks after. Every store key is built in one module, `distillery.core.run.layout`, so the layout changes only there.

Stage statuses: `pending → provisioning → running → (checkpointing) → finalizing → succeeded`, with terminal alternatives `failed`, `stopped:budget`, `stopped:degraded`, `stopped:user`, and the non-terminal `preempted` and `stalled`, which are resumable. `stopped:budget` and `stopped:degraded` are added to the code with the budget enforcement and eval gates that set them.

### Placement groups

Consecutive stages with compatible resource needs can share a placement group, so they run one after another on the same node and the relay hands over in-process instead of provisioning a new machine. Example: `generate` and `filter` share one CPU node; `train_sft` and the post-training `eval` share one GPU node.

### v1 coding pipeline

```
generate → filter ─────────────┐
                               ▼
              eval(baseline) → train_sft → eval(final) → export
```

`eval(baseline)` precedes `train_sft` because the degradation watchdog needs the baseline subset score (ADR-0017). Baseline eval, training, final eval and export share one GPU placement group; generate and filter share one CPU placement group.

Decontamination is not a stage that can be removed from the graph. It is built into data loading (ADR-0014).

## Consequences

- Every stage must be idempotent given its key and must write outputs atomically (staging prefix, then a manifest write that commits them).
- The runner never needs a database; the artifact store plus conditional writes is enough for one run at a time.
- A long-running controller (later) can be built on the same state files without changing the stage model.

## Alternatives considered

- **Prefect, Dagster or Flyte.** Rejected for v1: they add a server and concepts that users must learn, which conflicts with minimal configuration. The runner is kept thin so it can be swapped later.
- **MLflow as the state store.** Rejected: MLflow has no compare-and-swap semantics and is not built to coordinate between nodes.
