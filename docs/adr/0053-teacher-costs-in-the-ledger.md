# ADR-0053: Stages report teacher costs, and the supervisor books them in the ledger

- **Status:** Accepted
- **Date:** 2026-12-08
- **Amends:** ADR-0011 (the ledger's categories and bases) and ADR-0037 (the messages a stage process reports).

## Context

ADR-0011 counts every teacher completion in the run's ledger, and ADR-0046 gives each completion's cost as the provider reports it. The `generate` stage of the coding eval set (ADR-0043) calls teachers from a stage process on a node. But only the watcher writes to the ledger, and only compute costs, and a stage process reports only progress and checkpoints to its supervisor (ADR-0037).

## Decision

- A stage process reports what its teacher completions cost with a third stage message, `TeacherCost` (`amount_usd`, `source`), covering the completions it received since its last report. The stage chooses how often to report; a stage reports with each checkpoint and before it exits, so a crash loses at most the spend since its last checkpoint from the ledger.
- The supervisor books each report as its own ledger entry, `<stage>.<attempt>.teacher.<n>`, with category `teacher` and basis `measured`. `n` counts the attempt's reports from 1, across restarts of the stage process, so each entry is written once as ADR-0011 requires.
- Amended 2026-12-16 by ADR-0066: a stage reports each completion's cost before it records the completion as done, and the supervisor adds the reports up by `source` and books one entry per source at each heartbeat and when the attempt ends, so a node killed between checkpoints still books what it spent. An entry whose write fails is written again under its name at the next booking.
- A ledger write that fails is logged and the stage runs on: the money is spent either way, and the stage keeps to its own budget from its own count.
- `CostCategory` gains `teacher` and `CostBasis` gains `measured`, the vocabulary ADR-0011 already uses, now that something books them.

## Consequences

- The run total in `distillery status` includes teacher spend.
- A supervisor that dies between a report and its ledger write loses that entry; the provider's own billing still shows it.
- Budget enforcement across stages (ADR-0011) still waits for its allocations. Until then a stage that calls teachers enforces its own budget from its params.
