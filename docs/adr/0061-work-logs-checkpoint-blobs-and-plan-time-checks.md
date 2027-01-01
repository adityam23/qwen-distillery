# ADR-0061: One work loop, checkpoints stored by content, and plan-time checks of a stage's inputs

- **Status:** Accepted (amended by [ADR-0062](0062-collect-checkpoints-each-problem.md), [ADR-0066](0066-no-wasted-spend.md) and [ADR-0072](0072-train-sft-on-a-dataset-stage.md))
- **Date:** 2026-12-10
- **Amends:** ADR-0012 (how a checkpoint is uploaded and kept), ADR-0037 (what a stage program checks when the run is planned), ADR-0044 (the `DomainPack` protocol), ADR-0049, ADR-0054 and ADR-0055 (when `filter`, `generate` and `agree` checkpoint).

## Context

The `generate`, `agree` and `filter` stages and the new `eval` stage all do a list of independent pieces of work and must resume without redoing what is done. Each had its own copy of the same loop: read the done records from a checkpoint, skip them, record new ones, write a checkpoint of everything so far. `generate` checkpointed every `checkpoint_every` completions, `agree` and `filter` only when asked to stop, and `eval` after each chunk of problems. Every checkpoint held all the work so far in one file, and the supervisor uploaded each checkpoint whole, so a stage that checkpoints often uploads the same bytes again and again: `agree`'s tests, gigabytes for a large set, were uploaded again with every checkpoint.

A stage's params were checked only when its process started on a node. A graph whose stage needed the wrong kind of stage, or an `eval` stage naming a suite its domain does not have, failed after a node had been paid for.

## Decision

### One work loop

`distillery.core.api.work.WorkLog` is the one implementation of resumable work. A stage records each piece of work done as a `Done` record with a unique `id`; the log resumes the records from the attempt's checkpoint, reports the progress, and checkpoints:

- **by time**, every `checkpoint_interval` (default 10 minutes), a `CheckpointedParams` setting that is not part of the stage key. It bounds what a lost node loses, whatever a piece of work costs. It replaces `generate`'s `checkpoint_every`;
- **when asked to stop**, through `WorkLog.stop_requested()`, after which the stage exits with `EXIT_RESUMABLE`.

Each checkpoint adds one segment with the records since the one before and holds the earlier segments as hard links, so no record is written twice. A stage whose work writes files once and never changes them, such as `agree`'s tests, gives the log their directory; checkpoints hold those files as hard links too, and a resumed stage gets them back.

The stop the supervisor asks for (`checkpoint_and_exit`, the only command, ADR-0010) latches in the stage's `StageChannel`: once asked, `stop_requested()` stays true, so every part of a stage that asks sees the same answer.

### Checkpoints stored by content

A checkpoint in the store is a manifest of its files, and each file is a blob named by its SHA-256 under the attempt that uploaded it (`RunLayout.checkpoint_blob`). Saving a checkpoint uploads only the blobs no recorded checkpoint holds yet, then the manifest, then records it in `state.json` by conditional write as before (ADR-0012), then deletes the manifest it replaced and the blobs only that manifest named. A segment of finished work, or a test file, is so uploaded once however many checkpoints hold it, including those of a later attempt that continued from it. The supervisor hashes each file once per node; the hard links a work log makes share their hash.

Checkpoints in the store from before this change hold no manifest, and cannot be resumed from: a run in flight starts those stages over.

### Plan-time checks

`StageProgram.check(params, inputs)` takes the kinds of the stages a stage needs as well as its params, and the planner refuses a graph any of whose stages fails it (`PlanningError("stage X cannot run: ...")`) before it books anything. A `ModuleProgram` declares its inputs as a `StageInputs` (which kinds, how few and how many) and may add a check of its params:

- `collect` and `train_sft` take no inputs; `generate`, `agree`, `filter` and `publish` take exactly one stage, of the kind before them in the builder; `eval` takes at most one `train_sft` stage; `noop` takes any number of `noop` stages.
- `eval` builds its domain plugin and refuses a suite the domain does not name. Planning so needs the domain plugin installed.

`DomainPack` is split so that check costs nothing: `suite_names()` names the suites without downloading anything, and `eval_suite(name)` builds one, raising `KeyError` for a name it does not have. It replaces `eval_suites()`, which built every suite.

### Helpers in the core API

A stage process starts through `stage_main`. `require_release(distribution, version)` makes an engine stage refuse to start in an image whose engine release is not the one its implementation version names. `distillery.core.testing.check_engine_image` checks that `images/Dockerfile` builds an engine target from that release.

## Consequences

- A stage that resumes uploads only what it did since its last checkpoint, so checkpointing every few minutes costs little even for large outputs.
- Old checkpoints cannot be resumed; runs started before this change start their checkpointed stages over.
- A graph that wires stages wrongly, or names a suite its domain lacks, fails at `distillery run` instead of on a node.
- The planner's host needs every domain plugin that an `eval` stage of its graphs names.
