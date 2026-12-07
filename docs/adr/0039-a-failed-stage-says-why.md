# ADR-0039: A failed stage says why, and its processes end with it

- **Status:** Accepted
- **Date:** 2026-12-07
- **Amends:** ADR-0032 (what the supervisor does with the stage process's stderr, and how the stage process ends) and ADR-0010 (a stage that does not answer an exit request).

## Context

The first live `train_sft` run failed three times in under a minute and ended `failed` with an empty reason. The cause, a type error in the call into Axolotl, was on the stage process's stderr, which went only to the pod's log. The pod had been deleted by then, so the only way to find the cause was to reproduce the run locally in the engine image. `distillery status` did not show reasons at all, so even the failures that had one were silent.

Training libraries also start processes of their own (data loader workers, tokenizer pools, compile workers). Such a process inherits the stage process's stdout and stderr. The supervisor read the stage's reports until stdout closed and then waited for the process, and asyncio's `Process.wait` also waits for the process's pipes to close. So a process left behind by the stage held the supervisor up until it ended, and could hold GPU memory that the next try needed.

The second live `train_sft` run hung while Axolotl tokenized the dataset, before the first optimizer step. `distillery stop` asked the stage to checkpoint and exit, but the stage only reads commands at the end of a step, so it never answered, and nothing ended it: the pod kept billing until it was deleted by hand.

## Decision

- The supervisor reads the stage process's stderr as well as its stdout. It copies stderr to its own stderr as it comes, so the node's log keeps everything, and keeps the last `STDERR_TAIL_LINES` lines, each cut to `STDERR_TAIL_WIDTH` characters. A carriage return ends a line, so a progress bar leaves only its last frame.
- When a stage process crashes for the last time allowed, the attempt and the stage record `stage process exited with <code>`, followed by that tail, as their reason. A stage that cannot start (no stage key, a missing input) records why too. The reason reaches the event log and the notifiers as before.
- The stage process starts in a session of its own. Once it exits, the supervisor kills what is left of that session, and it waits for the exit code instead of `Process.wait`. A process that left the session and keeps the output open still holds the supervisor up; none of the libraries in use does that.
- A stage process asked to checkpoint and exit (a user stop) that has not exited `SupervisorSettings.exit_grace` (10 minutes) later is killed with its session. The attempt still ends as the exit request said (`stopped_user` for a stop), so the run resumes from its last uploaded checkpoint, and its reason says the stage was killed after the grace period, followed by the stderr tail. The grace period is not a user setting until a stage needs a different one.
- `distillery status` prints, after the table, each stage's reason, with its lines after the first indented.

## Consequences

- A failed stage can be diagnosed from `distillery status` after its node is gone.
- The reason of a failed attempt is at most about 6 kB in `state.json`.
- No process of a stage outlives a try of it, so a retry on the same node starts with the GPU free.
- A stop ends a stage within the grace period and a heartbeat, whatever the stage does, so a hung stage costs at most that much pod time. A stage whose step plus save takes longer than the grace period loses the work since its last checkpoint on a stop.
