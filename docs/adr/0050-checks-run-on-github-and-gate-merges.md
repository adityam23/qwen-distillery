# ADR-0050: The checks run on GitHub and gate every merge

- **Status:** Accepted
- **Date:** 2026-12-08
- **Amends:** ADR-0023 (where the checks run, and what a merge requires).

## Context

ADR-0023 has the checks run locally: `make check` before each commit, enforced by the pre-commit hooks. Nothing stopped a pull request whose head had not passed them from merging, and a hook can be skipped. The node images were built on GitHub by a workflow of their own, on every push to `main`, whether or not the commit passed the checks.

## Decision

- One workflow, `ci` (`.github/workflows/ci.yml`), runs `make check` in its `checks` job on every pull request, on every push to `main` and on demand. The runner installs the pinned pandoc through `tools/install_pandoc.py`, the script the `coding-builder` image installs it with, so both run the same release.
- The node images are built by the same workflow's `images` job, only after `checks` passes on a push to `main` or a manual run, and only when the push changes something an image holds (`images/`, `packages/`, the pandoc script, the lockfile, the workspace manifest or the workflow).
- `main` is protected: a pull request merges only when `checks` has passed on its head.
- The repository uses SHA-256 object names, which `actions/checkout` cannot fetch, so the workflow fetches the commit with plain git, in one step every job reuses.
- Integration tests stay out of CI, as before: they need containers, the sandbox as root, the OS keyring or billed services.

## Consequences

- A change reaches `main` only through a pull request whose checks passed on GitHub; the pre-commit hooks remain the fast local loop.
- An image is never built from a commit that failed the checks.
- The pandoc release is pinned in one place.
