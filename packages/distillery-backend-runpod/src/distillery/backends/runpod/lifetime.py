"""The lifetime guard: a pod deletes itself when its node command ends or its deadline passes.

``provision`` wraps the node command as ``distillery-runpod-lifetime --until T -- <command>``
when the launch has a ``deadline``. The guard runs the command and forwards termination signals
to it. ``NODE_STOP_GRACE`` before ``T`` it sends the command ``SIGTERM``, so the supervisor can
have its stage checkpoint and hand the stage back (ADR-0066), and at ``T`` it kills the command.
When the command exits or is killed, the guard deletes its own pod with the pod-scoped
``RUNPOD_API_KEY`` Runpod injects into every pod, so a pod whose watcher is gone stops billing
on its own.

Runpod restarts a pod's container whenever it exits, even with code 0 (checked live on
2026-12-05). A node runs one attempt only, so its pod is deleted rather than left to restart,
and ``T`` is a fixed time so a restart cannot extend it.
"""

import argparse
import logging
import os
import signal
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from types import FrameType
from typing import Final

from distillery.backends.runpod.rest import RestApi
from distillery.backends.runpod.settings import RunpodSettings
from distillery.core.api import NODE_STOP_GRACE, BackendError

LIFETIME_COMMAND: Final = "distillery-runpod-lifetime"
POD_ID_ENV: Final = "RUNPOD_POD_ID"
API_KEY_ENV: Final = "RUNPOD_API_KEY"
_EXPIRED: Final = 124
"""The exit code when the deadline passed before the command ended, as ``timeout(1)`` uses."""

_log = logging.getLogger(__name__)


def guard(
    command: Sequence[str],
    deadline: datetime,
    delete_pod: Callable[[], None],
    *,
    stop_grace: timedelta = NODE_STOP_GRACE,
    retry_every: float = 60,
    attempts: int = 10,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Run ``command`` until it exits, sending it ``SIGTERM`` ``stop_grace`` before ``deadline``
    and killing it at ``deadline``, then call ``delete_pod`` until it succeeds or ``attempts``
    run out. The command's exit code, or ``124`` if it was killed at the deadline. Past the
    deadline, the command is not started at all."""
    code = _run_until(command, deadline, stop_grace)
    _delete(delete_pod, retry_every=retry_every, attempts=attempts, sleep=sleep)
    return code


def _run_until(command: Sequence[str], deadline: datetime, stop_grace: timedelta) -> int:
    if _seconds_until(deadline) <= 0:
        _log.warning("the deadline has passed: deleting the pod without running the node")
        return _EXPIRED
    child = subprocess.Popen(command)
    forward = _forward_to(child)
    previous = {sig: signal.signal(sig, forward) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        try:
            return child.wait(timeout=max(0.0, _seconds_until(deadline - stop_grace)))
        except subprocess.TimeoutExpired:
            _log.warning("the deadline is %s away: asking the node to stop", stop_grace)
            child.terminate()
        try:
            return child.wait(timeout=max(0.0, _seconds_until(deadline)))
        except subprocess.TimeoutExpired:
            _log.warning("the deadline has passed: killing the node")
            child.kill()
            child.wait()
            return _EXPIRED
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _seconds_until(moment: datetime) -> float:
    return (moment - datetime.now(UTC)).total_seconds()


def own_pod_deleter(
    environ: Mapping[str, str],
    connect: Callable[[RunpodSettings], RestApi] = RestApi.connect,
) -> Callable[[], None]:
    """Deletes the pod this process runs in, with the key Runpod scoped to it."""
    try:
        pod_id = environ[POD_ID_ENV]
        key = environ[API_KEY_ENV]
    except KeyError as missing:
        raise BackendError(
            f"{missing.args[0]} is not set: the guard only runs on a Runpod pod"
        ) from None
    rest = connect(RunpodSettings.model_validate({"api_key": key}))
    return lambda: rest.delete_pod(pod_id)


def main(argv: Sequence[str] | None = None) -> int:
    """The ``distillery-runpod-lifetime`` console script."""
    parser = argparse.ArgumentParser(prog=LIFETIME_COMMAND, description=__doc__)
    parser.add_argument("--until", type=datetime.fromisoformat, required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    command: list[str] = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("no command to run")
    logging.basicConfig(level=logging.INFO)
    try:
        delete_pod = own_pod_deleter(os.environ)
    except BackendError as error:
        parser.error(str(error))
    return guard(command, args.until, delete_pod)


def _forward_to(child: subprocess.Popen[bytes]) -> Callable[[int, FrameType | None], None]:
    def forward(signum: int, _frame: FrameType | None) -> None:
        child.send_signal(signum)

    return forward


def _delete(
    delete_pod: Callable[[], None],
    *,
    retry_every: float,
    attempts: int,
    sleep: Callable[[float], None],
) -> None:
    for attempt in range(1, attempts + 1):
        try:
            delete_pod()
        except BackendError as error:
            _log.warning("deleting the pod failed (attempt %d of %d): %s", attempt, attempts, error)
            if attempt < attempts:
                sleep(retry_every)
        else:
            return
    _log.error("the pod could not delete itself; the watcher or gc must end it")
