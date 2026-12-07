# ADR-0036: No code comments

- **Status:** Accepted
- **Date:** 2026-12-07
- **Amends:** ADR-0023 (tooling and documentation).

## Context

Comments in the code are not checked by anything. When the code beside them changes, they stay as they were, and a reader, human or model, trusts them over the code. Building M1 left several comments and docstrings that described designs since replaced, such as spot bids and pre-approved limits. Docstrings drift too, but they sit at a function's or module's boundary, describe its contract, and are read and reviewed with it.

## Decision

- Python code in the workspace (`packages/`, `tests/` and `tools/`) has **no `#` comments**. What a reader needs to know goes in a name, or in the docstring of the module, class or function it concerns.
- Tool directives stay: `noqa`, `type: ignore`, `pyright:`, `pragma:`, `fmt:` and `ruff:`, and a shebang on the first line. A short reason may follow a directive on the same line.
- Docstrings stay, and must match the code. A change that makes one wrong fixes it in the same PR.
- `tools/check_comments.py` finds comments with Python's tokenizer, so a `#` inside a string, such as a verbose regex, is not one. `make comments` runs it, `make check` includes it, and a pre-commit hook runs it.
- The rule covers Python code only. Comments in configuration files such as `pyproject.toml`, the `Makefile` and workflow files stay, since those formats have no docstrings.

## Consequences

- Reasons that lived in comments inside a function now sit in its docstring, where a reader of the signature finds them.
- A stale explanation can still hide in a docstring, so reviews check docstrings against the code they describe.
