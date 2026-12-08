"""Building blocks of ``SandboxPool`` implementations: running one request as a child process
in a scratch directory, and running many at once in completion order (ADR-0041).

A pool adds its isolation by giving ``execute`` a launcher: a command that sets up the
isolation and then executes the request's command in its place.
"""

import contextlib
import os
import shutil
import signal
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import BinaryIO

from distillery.core.api.sandbox import ExecRequest, ExecResult


def run_concurrently(
    requests: Sequence[ExecRequest], concurrency: int, run_one: Callable[[ExecRequest], ExecResult]
) -> Iterator[ExecResult]:
    """Run ``run_one`` on each request, ``concurrency`` at a time, and yield the results in
    completion order. Closing the iterator cancels the requests not yet started."""
    executor = ThreadPoolExecutor(max_workers=concurrency)
    try:
        futures = [executor.submit(run_one, request) for request in requests]
        for future in as_completed(futures):
            yield future.result()
    finally:
        executor.shutdown(wait=True, cancel_futures=True)


def execute(request: ExecRequest, scratch: Path, launcher: Sequence[str] = ()) -> ExecResult:
    """Write the request's files into the empty directory ``scratch`` and run
    ``[*launcher, *request.command]`` there in a new session, under the wall-clock limit.

    Standard output and standard error go to unlinked temporary files and are cut at
    ``output_bytes``. When the program ends, by itself or by the timeout, every process left in
    its session is killed."""
    _write_files(request, scratch)
    stdin = scratch / request.stdin if request.stdin else Path(os.devnull)
    with (
        stdin.open("rb") as source,
        tempfile.TemporaryFile() as stdout,
        tempfile.TemporaryFile() as stderr,
    ):
        started = time.monotonic()
        process = subprocess.Popen(
            [*launcher, *request.command],
            cwd=scratch,
            stdin=source,
            stdout=stdout,
            stderr=stderr,
            start_new_session=True,
        )
        timed_out = not _ended_by(process.pid, started + request.limits.wall_seconds)
        wall_seconds = time.monotonic() - started
        kill_session(process.pid)
        returncode = process.wait()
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


def _write_files(request: ExecRequest, scratch: Path) -> None:
    for name, content in request.files.items():
        path = scratch / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, Path):
            shutil.copyfile(content, path)
        else:
            path.write_bytes(content)


def _ended_by(pid: int, deadline: float) -> bool:
    """Wait until the child ``pid`` exits or ``deadline`` passes; whether it exited. The child
    is left unreaped, so its id cannot be reused while its session is killed."""
    delay = 0.0005
    while os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is None:
        if time.monotonic() >= deadline:
            return False
        time.sleep(delay)
        delay = min(delay * 2, 0.01)
    return True


def kill_session(session: int) -> None:
    """Kill every process still in the session ``session``, the id of the process that started
    it with ``start_new_session``."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(session, signal.SIGKILL)


def _read_capped(stream: BinaryIO, limit: int) -> tuple[bytes, bool]:
    stream.seek(0)
    data = stream.read(limit + 1)
    return data[:limit], len(data) > limit
