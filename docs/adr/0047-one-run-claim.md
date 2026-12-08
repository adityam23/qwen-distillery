# ADR-0047: One run at a time, enforced by a run claim

- **Status:** Accepted
- **Date:** 2026-12-08
- **Amends:** ADR-0022 (how `run` and `resume` refuse while another run is active) and ADR-0004 (a new key in the store).

## Context

ADR-0022 lets v1 run one run at a time. `run` and `resume` enforced it by listing the `active/` markers and refusing if another run had one, then writing. Two starts at once could both pass the check and both spend.

Two more holes sat next to it:

- **Resume could strand a run.** It wrote the resumed state before the marker. A crash between the two writes left a run with pending stages that no watcher looked at, and repeating `resume` raised `NothingToResumeError` because nothing was left to resume.
- **Settling could end a run that had just been resumed.** The watcher decided that nothing could move on the state it had read. When its write lost the race to a concurrent resume, the repository applied `settle` again to the resumed state, and it went through. After that, the watcher removed the marker the resume had just written.

The store has conditional writes but no conditional delete, and a run's state and the markers are separate objects, so no single write can cover both.

## Decision

- **The claim.** The store holds one `claim.json` naming the run that may spend and the generation of its state the claim was taken for. A run's state counts its `generation`: 0 when created, and one more each time `resume` changes it.
- **Taking the claim.** A run takes the claim by a conditional write on its ETag (or `if_none_match` when there is none). It may do so only if:
  - it holds the claim already, or
  - the run named in the claim has ended at that generation or a later one, or
  - that run has no state.

  Of two runs taking it at once, exactly one write wins. The loser re-reads the claim and is refused with `AnotherRunActiveError`.
- **No release.** The claim is never deleted or released. It becomes free when the holder's state says the holder has ended. Because a resume takes the claim for its new generation before it changes the state, a settle of the old generation never frees it.
- **Order of writes.**
  - `create` writes the plan and the state, then takes the claim, then writes the marker. A create that is refused leaves an inactive run, which a later `create` with the same plan starts.
  - `resume` takes the claim for the resumed generation, then writes the state, then the marker. A resume that is refused changes nothing.
  - `RunService.start` checks the claim before writing anything, so the usual refusal leaves no trace.
- **Resume can be repeated.** A run that has not ended and has nothing to resume is left as it is, and only gets its claim and marker. So a resume that crashed part-way can be repeated, and `distillery resume` on a run that is going does nothing.
- **Settling re-checks.** The watcher's settle checks again that nothing can move, on the state it writes to. When it removes a settled run's marker, it reads the state once more and puts the marker back if the run was resumed meanwhile.

## Consequences

- The one-run rule holds under concurrent `run` and `resume`. The marker prefix is still what the watcher lists, so a later multi-run service can drop the claim without touching the watcher.
- A start that crashes after taking the claim but before the marker leaves a run that holds the claim and is not watched. `AnotherRunActiveError` names it, and `distillery resume` on it hands it to the watcher.
- A store written before this change has no claim, so the first run after the upgrade takes it even if an older run is still active.
