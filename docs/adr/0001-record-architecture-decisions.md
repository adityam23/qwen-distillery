# ADR-0001: Record architecture decisions

- **Status:** Accepted
- **Date:** 2026-12-02

## Context

qwen-distillery is an orchestration framework with many moving parts (engines, backends, domain packs, budget control). It is open source from day one, so contributors need to understand why the system is shaped the way it is, not only how. Decisions were first gathered in a grilling session and need a durable, reviewable home.

## Decision

We record every significant architecture decision as an ADR in `docs/adr/`, numbered sequentially (`NNNN-kebab-title.md`). Each ADR has the sections Status, Date, Context, Decision, Consequences and, where useful, Alternatives considered.

Statuses:

- **Proposed**: drafted, awaiting maintainer review.
- **Accepted**: agreed; code must follow it.
- **Superseded by ADR-XXXX**: replaced; kept for history.
- **Deprecated**: no longer relevant.

ADRs are immutable once accepted, apart from typo fixes and status changes. A changed decision gets a new ADR that supersedes the old one. Prose is written in full sentences without hard line wrapping.

## Consequences

- Every pull request that changes an architectural boundary, interface or policy must add or supersede an ADR.
- `docs/adr/README.md` is the index and must be updated with each new ADR.
