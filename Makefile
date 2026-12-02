# Local CI (ADR-0023). `make check` must pass before every commit.
.PHONY: sync fmt lint typecheck imports test check

sync:
	uv sync --all-packages

fmt:
	uv run ruff format .
	uv run ruff check --fix .

lint:
	uv run ruff format --check .
	uv run ruff check .

typecheck:
	uv run pyright

imports:
	uv run lint-imports

test:
	uv run pytest --cov --cov-report=term-missing

check: lint typecheck imports test
