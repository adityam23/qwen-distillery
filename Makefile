# Local CI (ADR-0023). `make check` must pass before every commit.
.PHONY: sync fmt lint typecheck imports test test-integration check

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

# Tests against live services. Starts a throwaway RustFS container unless
# DISTILLERY_S3_TEST_ENDPOINT and DISTILLERY_S3_TEST_BUCKET name another S3 server.
test-integration:
	uv run pytest -m integration

check: lint typecheck imports test
