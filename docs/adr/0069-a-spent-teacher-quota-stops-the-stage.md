# ADR-0069: A spent teacher quota stops the stage for the user to resume

- **Status:** Accepted
- **Date:** 2026-12-31
- **Amends:** ADR-0068 (what a daily cap does to a call) and ADR-0004 (the stage statuses).

## Context

The training data is solved and summarised by OpenRouter's `:free` models, which an account may ask 1,000 times a day (ADR-0068). About 250 problems, each solved several times by two models and then summarised, take more than one day's requests. ADR-0068 left a spent daily cap as a `429` that the plugin retries and then fails, so a stage would go on asking for completions that cannot come, record each as a failure, and finish with a training set made of the problems it reached before the cap. Whether the stage should instead wait for the cap to reset was left to the stages that use free teachers.

The user chose to resume such a run by hand each day rather than have the core wait.

## Decision

- A teacher plugin raises `TeacherQuotaError`, a new `TeacherError` in `distillery.core.api`, when its provider refuses every request until a quota of the account resets. The `openai_compatible` plugin raises it at once, without retrying, for a `429` whose message names OpenRouter's `free-models-per-day` limit. Other `429`s are still retried as rate limits.
- A stage that meets it starts no more calls, lets those in flight finish, checkpoints, and exits with the new `EXIT_QUOTA_SPENT` (76). The coding stages' shared asking loop (`distillery.domains.coding.asking`) does this for `generate`, `solve` and `summarise`.
- The supervisor ends such an attempt `stopped:quota`, a new resumable stage status, with the reason "a teacher's quota is spent: resume the run once it resets". It does not restart it on another node.
- Nothing else changes. With no stage able to move and none failed, the watcher settles the run `stopped`, as it does for `stopped:user`, and notifies. Once the quota resets, `distillery resume` puts the stage back to `pending`, and it carries on from its checkpoint. Completions already received are kept in the store (`CachedTeacher`, ADR-0066), so none is asked for twice.

## Consequences

- A day's cap ends the run within the minutes its calls in flight take, and the node is released, so no compute is billed while it waits.
- The user resumes the run by hand each day it takes. A core that waits for a quota to reset, or a stage that moves to another teacher once one is spent, is not built; either would need a decision of its own.
- A free model's cap of 20 requests a minute is a plain rate limit, which the plugin retries. A stage asking only free models keeps its `concurrency` low, a few calls at once, so that few calls wait on retries.
