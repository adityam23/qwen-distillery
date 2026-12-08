"""The ``local`` sandbox pool: isolated child processes on the stage's own node (ADR-0029)."""

import contextlib
import ctypes
import os
import queue
import signal
import sys
import tempfile
import time
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Final

from pydantic import Field

from distillery.core.api import (
    ExecRequest,
    ExecResult,
    FrozenModel,
    Isolation,
    SandboxCapabilities,
    execute,
    run_concurrently,
)
from distillery.sandbox import jail

FIRST_UID: Final = 61000
"""The user of the pool's first execution slot; slot ``n`` runs as ``FIRST_UID + n``."""

CLEAR_SECONDS: Final = 10.0
"""How long the processes an execution left behind may take to end before its slot is retired."""

_PR_SET_CHILD_SUBREAPER: Final = 36


class LocalSandboxSettings(FrozenModel):
    concurrency: int | None = Field(default=None, ge=1)
    """How many executions run at once; the node's CPU count when unset."""


class SandboxUnavailableError(RuntimeError):
    """The node cannot give executions the isolation ADR-0029 requires."""


class LocalSandbox:
    """Runs each execution through ``jail`` in its own scratch directory, as the user of a
    free execution slot, so no two executions share a user at once.

    The pool's process adopts the orphans of executions. When an execution ends, every process
    still running as its slot's user is killed and reaped before the slot is used again, so
    nothing an execution leaves behind counts against the next one's process limit."""

    def __init__(self, settings: LocalSandboxSettings) -> None:
        if os.geteuid() != 0:
            raise SandboxUnavailableError("the local sandbox must run as root to switch users")
        abi = jail.landlock_abi()
        if abi < jail.MIN_LANDLOCK_ABI:
            raise SandboxUnavailableError(
                f"the kernel's Landlock ABI is {abi}; the local sandbox needs "
                f"{jail.MIN_LANDLOCK_ABI} or later"
            )
        try:
            jail.seccomp_filter()
        except Exception as error:
            raise SandboxUnavailableError(f"cannot build a seccomp filter: {error}") from error
        if ctypes.CDLL(None).prctl(_PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) != 0:
            raise SandboxUnavailableError("cannot adopt the processes executions leave behind")
        concurrency = settings.concurrency or os.cpu_count() or 1
        self._capabilities = SandboxCapabilities(
            isolation=Isolation.REDUCED, concurrency=concurrency
        )
        self._uids: queue.SimpleQueue[int] = queue.SimpleQueue()
        for slot in range(concurrency):
            self._uids.put(FIRST_UID + slot)

    @property
    def capabilities(self) -> SandboxCapabilities:
        return self._capabilities

    def run(self, requests: Sequence[ExecRequest]) -> Iterator[ExecResult]:
        return run_concurrently(requests, self._capabilities.concurrency, self._execute)

    def _execute(self, request: ExecRequest) -> ExecResult:
        uid = self._uids.get()
        launcher = (sys.executable, "-I", jail.__file__, str(uid), request.limits.model_dump_json())
        with tempfile.TemporaryDirectory(prefix="sandbox-") as scratch:
            try:
                result = execute(request, Path(scratch), launcher)
            finally:
                _clear(uid)
        self._uids.put(uid)
        return result


def _clear(uid: int) -> None:
    """Kill every process of ``uid`` and reap those this process adopted, or raise
    ``SandboxUnavailableError`` if some outlive ``CLEAR_SECONDS``."""
    deadline = time.monotonic() + CLEAR_SECONDS
    while left := list(_processes_of(uid)):
        if time.monotonic() > deadline:
            raise SandboxUnavailableError(f"processes {left} of slot user {uid} do not end")
        for pid in left:
            _kill(pid, uid)
        time.sleep(0.001)


def _processes_of(uid: int) -> Iterator[int]:
    for status in Path("/proc").glob("[0-9]*/status"):
        with contextlib.suppress(FileNotFoundError, ProcessLookupError):
            if _owner(status) == uid:
                yield int(status.parent.name)


def _owner(status: Path) -> int:
    uids = next(line for line in status.read_text().splitlines() if line.startswith("Uid:"))
    return int(uids.split()[1])


def _kill(pid: int, uid: int) -> None:
    """Kill ``pid`` if it still runs as ``uid``, and reap it if it is this process's child.

    The pidfd pins the process, so a pid reused by another user's process is never signalled."""
    try:
        descriptor = os.pidfd_open(pid)
    except ProcessLookupError:
        return
    try:
        if _owner(Path(f"/proc/{pid}/status")) == uid:
            signal.pidfd_send_signal(descriptor, signal.SIGKILL)
            with contextlib.suppress(ChildProcessError):
                os.waitid(os.P_PIDFD, descriptor, os.WEXITED | os.WNOHANG)
    except (FileNotFoundError, ProcessLookupError):
        pass
    finally:
        os.close(descriptor)
