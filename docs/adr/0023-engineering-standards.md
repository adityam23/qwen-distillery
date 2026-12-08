# ADR-0023: Engineering standards

- **Status:** Accepted; code comments and their check amended by [ADR-0036](0036-no-code-comments.md), where the checks run by [ADR-0050](0050-checks-run-on-github-and-gate-merges.md)
- **Date:** 2026-12-02

## Context

The project's guiding principle is to avoid tech debt: no duplicated implementations of the same concern, refactors are preferred over hacks, and abstractions are introduced when they serve known future cases. There is no local GPU suitable for training (the user's GPU has 6 GB).

## Decision

### Tooling

- **Python with uv** (workspace, lockfile committed).
- **ruff** for linting and formatting.
- **pyright in strict mode** for every package.
- **pytest** with coverage; **85% line coverage on `distillery-core`**. Engine and backend adapters rely on conformance and integration tests instead of a coverage target.
- **pylint's `duplicate-code` check** over every package's sources and tests, failing on four or more repeated lines. Ruff and pyright cannot see copied code, so pylint runs with only this check enabled.
- **pre-commit** running ruff, pyright, import-linter and the duplicate-code check.
- **import-linter contracts** enforcing the layering in ADR-0003: core imports no plugin; plugins import only `distillery.core.api`; plugins do not import each other.
- **Conventional commits.**
- No Claude or other AI attribution in commits, PRs or any project artifact.

### Testing

- **CI runs locally** (CPU): unit tests with the interface fakes, config validation of every preset, dry-run plans with frozen price fixtures, and a tiny random-weight model run through the full pipeline with stub engines.
- **GPU integration tests run on demand** on Runpod (later Modal's free tier), each with its own small budget cap, and cover the engine adapter conformance suites.

### Images

- **Dockerfiles per engine** (`engine-axolotl`, `engine-verl`, `eval`, `data`, `sandbox-*`), built and published to GHCR, referenced by digest in plans.
- Later: a Nix dev shell. Nix-built OCI images (nix2container) only once the project is stable.

### Documentation

- ADRs in `docs/adr/` (ADR-0001).
- Markdown prose in full sentences without hard wrapping.

## Consequences

- Strict typing and layering contracts slow down quick hacks on purpose.
- GPU behaviour is only verified by on-demand runs, so engine upgrades require an explicit integration run before release.
