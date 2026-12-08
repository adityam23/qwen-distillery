"""A sandbox pool without isolation, for tests that run trusted programs."""

import tempfile
from collections.abc import Iterator, Sequence
from pathlib import Path

from distillery.core.api.execution import execute, run_concurrently
from distillery.core.api.sandbox import ExecRequest, ExecResult, Isolation, SandboxCapabilities


class SubprocessPool:
    """Runs each request as a plain child process in its own temporary directory.

    It enforces only the wall-clock and output limits, and isolates nothing: use it for
    programs the test wrote itself."""

    def __init__(self, concurrency: int = 4) -> None:
        self._capabilities = SandboxCapabilities(isolation=Isolation.NONE, concurrency=concurrency)

    @property
    def capabilities(self) -> SandboxCapabilities:
        return self._capabilities

    def run(self, requests: Sequence[ExecRequest]) -> Iterator[ExecResult]:
        return run_concurrently(requests, self._capabilities.concurrency, _execute)


def _execute(request: ExecRequest) -> ExecResult:
    with tempfile.TemporaryDirectory(prefix="sandbox-") as scratch:
        return execute(request, Path(scratch))
