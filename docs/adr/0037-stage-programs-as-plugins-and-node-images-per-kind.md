# ADR-0037: Stage programs as plugins, and a node image per stage kind

- **Status:** Accepted; the messages a stage reports amended by [ADR-0053](0053-teacher-costs-in-the-ledger.md); what a stage program checks at planning amended by [ADR-0061](0061-work-logs-checkpoint-blobs-and-plan-time-checks.md)
- **Date:** 2026-12-07
- **Amends:** ADR-0004 (the plan records an image per stage), ADR-0005 (a `distillery.stages` entry-point group), ADR-0010 (where the stage protocol lives), ADR-0033 (`node.images`) and ADR-0035 (how built-in stages are found and run).

## Context

M2 adds the first training stage, which runs Axolotl. In M1 the only stage kind, `noop`, lived in the core: the core listed its programs by name, the stage protocol was in `distillery.core.stages`, and every stage ran `python -m distillery.core.stages <kind>`. A training stage cannot live in the core, which must not import heavy libraries, and its package must not import anything outside `distillery.core.api`. So an engine package had no way to provide a stage.

Every stage of a run also ran one node image, set by `node.image`. Axolotl needs PyTorch and CUDA, which make an image of many gigabytes, and a CUDA build that only runs on hosts whose CUDA UMD version (the newest CUDA the installed driver supports, which `nvidia-smi` reports as `CUDA UMD Version` and older releases labelled `CUDA Version`) is at least that CUDA version. Putting the engine in the one node image would make `noop` and every later stage pull it, and Runpod could place a training pod on a host whose driver is too old for it.

## Decision

### Stage programs are plugins

- The stage protocol moves to `distillery.core.api.program`, which is public API: `StageProgram`, `StageContext`, the commands and messages, `EXIT_RESUMABLE`, and two helpers for stage processes, `read_context` (parses `--context`) and `StageChannel` (reads commands in the background and writes reports).
- Stage programs are found through the `distillery.stages` entry-point group. An entry point is named after a `StageKind` and names a `StageProgram` object, not a `Plugin`, since a program takes no config section. `distillery.core.plugins.load_programs` loads them. An entry point whose name is no stage kind, or two packages providing the same kind, is an error.
- Stage kinds stay a fixed list, the `StageKind` enum: one program per kind, and a new kind is added to the enum in the PR that brings its program.
- The core registers `noop` like any other program. Each program's `command` says how its process starts; `noop` runs as `python -m distillery.core.stages.noop`.
- `testing.check_stage_entry_point` checks that a package's entry point loads its program.

This takes the place, for now, of the `Engine` protocol sketched in ADR-0005: an engine package provides the stage programs of the kinds it runs. The `Engine` protocol is added when the budget calculator needs its throughput priors.

### A node image per stage kind

- The user config maps stage kinds to images in `node.images`: each entry is an `image`, pinned by digest, and the `min_cuda_version` (`major.minor`) it was built for. `node.image` stays as the image of every kind `node.images` does not name, and asks for no CUDA version.
- The planner looks up each stage's image and fails if a kind has none. It records the image on the stage's placement in the plan (`StagePlacement.image`; `Plan.image` is gone, and the plan's `schema_version` is 2), so a run and a replay of it use the same images. The watcher launches each stage with its placement's image, and the supervisor reports it to the tracker.
- `ResourceRequirement.min_cuda_version` is the lowest CUDA UMD version the node's host must have. The planner raises it to the image's `min_cuda_version` when that is higher, and records the result in the plan's graph, so the watcher asks for the same floor when it provisions.
- The Runpod backend sends the floor as `minCudaVersion`, both on the GPU catalog query and in the `gpu` object of pod create, so offers come only from hosts that can run the image and the pod lands on one. Its `PodHost` maps the host floors to Runpod's names once for both calls.

## Consequences

- An engine package, such as `distillery-engine-axolotl`, provides a training stage by registering its program, without the core importing it.
- `noop` keeps running on the small node image, and only training stages pull an engine image.
- Plans written before this ADR (`schema_version` 1) no longer load. M1 runs were tests, so none needs to be resumed.
- `node.image` alone still works for a setup where every kind runs one image.
