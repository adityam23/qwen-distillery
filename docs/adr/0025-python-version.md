# ADR-0025: Python version

- **Status:** Accepted
- **Date:** 2026-12-02

## Context

The latest Python release is 3.15 (3.15.2). The core and the engine adapters' runtime hooks run inside the engine images (ADR-0007), so they must run on whatever Python the engines support. As of December 2026 on PyPI:

| Package | Python support |
|---|---|
| verl 0.9.1 | `>=3.10, <3.13` |
| vLLM 0.34.0 | `>=3.11, <3.15` |
| Ray 2.60.1 | wheels up to 3.14 |
| torch 2.15.0 | wheels up to 3.15 |
| Axolotl 0.21.1 | `>=3.12` |

verl is the most restrictive and caps us at 3.12. Python 3.12 receives security fixes until October 2028.

## Decision

- **Python 3.12 everywhere**: development, local CI, and every image. `requires-python = ">=3.12"` in all packages, `.python-version` pinned to 3.12, and ruff and pyright target 3.12.
- One version keeps behaviour identical between the laptop, CI and the engine images, with no test matrix.
- We revisit this when verl supports a newer Python. Raising the version is a new ADR that supersedes this one.

## Consequences

- Language features newer than 3.12 (e.g. 3.13+ typing additions) are not available.
- Python 3.12 reaches end of life in October 2028, which bounds how long this decision can stand.
