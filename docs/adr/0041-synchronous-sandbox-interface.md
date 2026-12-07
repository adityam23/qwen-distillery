# ADR-0041: The sandbox interface is synchronous

- **Status:** Accepted
- **Date:** 2026-12-07
- **Amends:** ADR-0005 (the `SandboxPool` protocol) and ADR-0015 (how sandbox runs are called).

## Context

ADR-0005 sketched `SandboxPool.run` as an asynchronous iterator, written before any plugin was built. Every plugin protocol built since is synchronous (`Backend`, `ArtifactStore`, `SecretProvider`, `Notifier`, `Tracker`), as is the stage program protocol (ADR-0037). The asynchronous parts of the system, the supervisor and the watcher loop, call plugins through `asyncio.to_thread`, as the repository's engineering conventions require.

The first callers of the sandbox are the `eval` stage, which scores a batch of generated programs after generating it, and later the `filter` stage and RL rewards. None of them interleaves sandbox work with other I/O in an event loop: verl, for example, calls its reward functions synchronously from its workers.

The concurrency a sandbox needs comes from running many isolated child processes at once, which needs no coroutines.

## Decision

- `SandboxPool.run(requests)` is synchronous. It takes a sequence of `ExecRequest`s and returns an iterator of `ExecResult`s that yields each result as its execution finishes, so callers still process results while other executions run.
- Each `ExecResult` names the request it answers, since results arrive in completion order, not request order.
- The pool runs executions concurrently up to the concurrency its `SandboxCapabilities` reports, using child processes; how it schedules them is the implementation's concern.
- A caller on an event loop calls `run` through `asyncio.to_thread`, as it does every other plugin.

## Consequences

- The sandbox follows the same convention as every other plugin, so its implementations and its contract suite need no event loop.
- A caller that must overlap sandbox runs with its own awaits pays one thread per `run` call. If a caller ever needs finer interleaving than that, an asynchronous adapter over the synchronous pool can be added without changing the protocol.
