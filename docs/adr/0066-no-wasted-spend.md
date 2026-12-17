# ADR-0066: Nodes stop resumably before their deadline, teacher completions are kept, and stages carry inputs they do not change

- **Status:** Accepted
- **Date:** 2026-12-16
- **Amends:** ADR-0031 (what the lifetime guard does at the deadline), ADR-0053 (when teacher costs are booked), ADR-0012 (what a stage's committed outputs hold) and ADR-0061 (how a `WorkLog` reports teacher costs).

## Context

The retry of the pilot's truncated `generate` problems on 2026-12-16 (run `20261216-184855-755c`, $2.53) showed five ways a run spent money for nothing:

- The lifetime guard of ADR-0031 stopped the node at its deadline with 30 seconds of grace, so a stage still working lost everything since its last uploaded checkpoint, and the attempt ended as a lost node rather than one that could continue.
- Teacher spend reached the ledger only when the stage checkpointed (ADR-0053), so a node killed between checkpoints left paid completions out of `distillery status`.
- A node's own log lived only in the container, which the guard deletes with its pod, so why a node failed could only be read while it ran.
- A new run asked the teacher again for every completion an earlier run had already paid for, even when only a few of them had been cut short at too low a `max_tokens`.
- `generate`, `agree` and `filter` downloaded every official test of the set they read and uploaded it again as their own output, although none of them changes a test they did not write; `generate` does not read them at all.

## Decision

### A node asked to stop hands its stage back

- `NODE_STOP_GRACE` (15 minutes, in `distillery.core.api`) is how long before its deadline a node is asked to stop. The Runpod lifetime guard sends the node's command `SIGTERM` at the deadline less `NODE_STOP_GRACE` and kills it at the deadline, then deletes the pod as before. The deadline stays a hard ceiling on what a node can cost.
- On `SIGTERM` the supervisor asks the stage to checkpoint and exit (`request_exit(preempted)`), with `exit_grace` (10 minutes, shorter than `NODE_STOP_GRACE`) to do so. A stage that exits with `EXIT_RESUMABLE` has its checkpoint uploaded, and the supervisor ends the attempt `preempted` and sends the stage back to `pending` in the same write (`RunState.requeue`, which also sends back lost attempts). The watcher then starts a new attempt, with a new deadline, from that checkpoint.
- An attempt that saved no checkpoint of its own before it was asked to stop ends `failed` instead, since another attempt would stop at the same point; its reason says to give the stage a longer `estimated_duration` or have it checkpoint sooner.
- A stage that finishes its work inside the grace and exits 0 commits as usual.

### Teacher costs are booked at every heartbeat

A stage reports each completion's `TeacherCost` before it records the completion as done, rather than adding them up until its next checkpoint. The supervisor adds the reports up by `source` and books one ledger entry per source at each heartbeat and when the attempt ends, named `<stage>.<attempt>.teacher.<n>` as before. An entry whose write fails is written again under the same name at the next booking, so it is never booked twice. `WorkLog` loses its `before_save` hook, which only the per-checkpoint reports used.

### A node's log goes to the store

The supervisor keeps what its process logs, and what the stage process writes to stderr, and uploads what is new at each heartbeat and when the attempt ends as `runs/<run_id>/logs/<stage>/<attempt>/<n>.log`. A failed upload is logged and its text uploaded with the next segment.

### Teacher completions are kept for later runs

- `CachedTeacher` (in `distillery.core.api`) wraps a teacher client and keeps every completion in the store as `teacher/completions/<sha256>.json`, keyed by the digest of the request without `max_tokens`, with the request it answered. A request's `sample` index, which teachers ignore, is part of the key, so a stage that asks the same request for several samples gets a kept completion for each.
- A request is answered from a kept completion, at no cost, when its `max_tokens` could not have changed it: a whole completion that used no more tokens than the new `max_tokens`, or one cut short at a `max_tokens` at least as high as the new one. Any other request is asked of the teacher, and its completion replaces the one kept. A failed request keeps nothing.
- `node_store()` builds the store a stage process's node was given, from `DISTILLERY_STORE`, which the supervisor's environment passes on. `generate` asks its teachers through `CachedTeacher` over it, so a rerun with a higher `max_tokens` pays only for the completions that were cut short.

### Stages carry the input files they do not change

- A stage's `StageInputs` may name `unread` patterns (fnmatch, relative to an input's root). The supervisor does not download the input files they match.
- A stage reports with `Carried` the input files it passes on unchanged as its own outputs, at most `CARRIED_PER_MESSAGE` paths a message so that no line outgrows the supervisor's reader. A carried file is committed as an entry of the stage's manifest whose `stored_in` names the stage key that holds its bytes, so it is neither downloaded nor uploaded again; downloads follow the manifest. Committed artifacts are never deleted, so the reference stays valid.
- A stage that carries a path that is not a file of one of its inputs, or both writes and carries the same path, fails its attempt.
- `generate` leaves the official tests of its `collect` input unread, and `generate`, `agree` and `filter` carry the tests they did not write instead of copying them. `publish` downloads its input, because it uploads every file to the Hub, but carries all of it, so its output adds only the subsets, the card and the published commit.

## Consequences

- A stage that runs past its estimate continues on a new node from its checkpoint instead of being lost, and pays at most `NODE_STOP_GRACE` of idle time to get there.
- `distillery status` shows teacher spend within a heartbeat of its arrival.
- A node's log can be read from the store after its pod is gone.
- Completions are kept for every run, whether it succeeds or not, so the store grows with every new prompt asked.
- No stage asks for more than one sample of a request yet, so every request has sample 0.
