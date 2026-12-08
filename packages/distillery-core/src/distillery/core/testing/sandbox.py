"""A sandbox pool without isolation, for tests that run trusted programs."""

import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import BinaryIO

from distillery.core.api.sandbox import (
    ExecRequest,
    ExecResult,
    Isolation,
    SandboxCapabilities,
)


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
        executor = ThreadPoolExecutor(max_workers=self._capabilities.concurrency)
        try:
            futures = [executor.submit(_execute, request) for request in requests]
            for future in as_completed(futures):
                yield future.result()
        finally:
            executor.shutdown(wait=True, cancel_futures=True)


def _execute(request: ExecRequest) -> ExecResult:
    with tempfile.TemporaryDirectory(prefix="sandbox-") as scratch:
        root = Path(scratch)
        for name, content in request.files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, Path):
                shutil.copyfile(content, path)
            else:
                path.write_bytes(content)
        with (
            Path(root / request.stdin if request.stdin else "/dev/null").open("rb") as source,
            tempfile.TemporaryFile() as stdout,
            tempfile.TemporaryFile() as stderr,
        ):
            started = time.monotonic()
            process = subprocess.Popen(
                request.command, cwd=root, stdin=source, stdout=stdout, stderr=stderr
            )
            try:
                returncode = process.wait(timeout=request.limits.wall_seconds)
                timed_out = False
            except subprocess.TimeoutExpired:
                process.kill()
                returncode = process.wait()
                timed_out = True
            wall_seconds = time.monotonic() - started
            out, out_truncated = _read_capped(stdout, request.limits.output_bytes)
            err, err_truncated = _read_capped(stderr, request.limits.output_bytes)
    return ExecResult(
        id=request.id,
        exit_code=returncode if returncode >= 0 else None,
        signal=-returncode if returncode < 0 else None,
        timed_out=timed_out,
        output_truncated=out_truncated or err_truncated,
        stdout=out,
        stderr=err,
        wall_seconds=wall_seconds,
    )


def _read_capped(stream: BinaryIO, limit: int) -> tuple[bytes, bool]:
    stream.seek(0)
    data = stream.read(limit + 1)
    return data[:limit], len(data) > limit
