# Local CI (ADR-0023). `make check` must pass before every commit.
.PHONY: sync fmt lint typecheck imports duplicates comments test test-integration check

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

# Copied blocks of code across the whole workspace, sources and tests (AGENTS.md).
duplicates:
	uv run pylint packages/*/src packages/*/tests

comments:
	uv run python tools/check_comments.py

test:
	uv run pytest --cov --cov-report=term-missing

# Tests against live services. Starts throwaway RustFS, ntfy and MLflow containers unless
# DISTILLERY_S3_TEST_ENDPOINT and DISTILLERY_S3_TEST_BUCKET, DISTILLERY_NTFY_TEST_URL or
# DISTILLERY_MLFLOW_TEST_URL name other servers. Uses the OS keyring, and provisions Runpod
# pods (billed) when the keyring holds RUNPOD_API_KEY.
test-integration:
	uv run pytest -m integration

check: lint typecheck imports duplicates comments test
