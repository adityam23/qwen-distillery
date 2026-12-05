"""The lifetime guard: a pod that outlives its budget deletes itself.

``provision`` wraps the node command as ``distillery-runpod-lifetime --seconds N -- <command>``
when the launch has a ``max_lifetime``. The guard runs the command and forwards termination
signals to it. If the command is still running after ``N`` seconds, the guard stops it and
deletes its own pod with the pod-scoped ``RUNPOD_API_KEY`` Runpod injects into every pod, so a
pod whose watcher is gone stops billing on its own.
"""

import argparse
import logging
import os
import signal
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from types import FrameType
from typing import Final

import httpx

from distillery.backends.runpod.rest import RestApi
from distillery.backends.runpod.settings import RunpodSettings
from distillery.core.api import BackendError

LIFETIME_COMMAND: Final = "distillery-runpod-lifetime"
POD_ID_ENV: Final = "RUNPOD_POD_ID"
API_KEY_ENV: Final = "RUNPOD_API_KEY"
_STOP_GRACE_SECONDS: Final = 30
_EXPIRED: Final = 124
"""The exit code of a guard whose pod could not be deleted, as ``timeout(1)`` uses."""

_log = logging.getLogger(__name__)


def guard(
    command: Sequence[str],
    seconds: float,
    delete_pod: Callable[[], None],
    *,
    retry_every: float = 60,
    attempts: int = 10,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Run ``command``; when it outlives ``seconds``, stop it and call ``delete_pod`` until it
    succeeds or ``attempts`` run out. The command's exit code, or ``124`` if the pod is still
    there."""
    child = subprocess.Popen(command)
    forward = _forward_to(child)
    previous = {sig: signal.signal(sig, forward) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        return child.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        _log.warning("lifetime of %ss is up: stopping the node and deleting its pod", seconds)
        _stop(child)
        _delete(delete_pod, retry_every=retry_every, attempts=attempts, sleep=sleep)
        return _EXPIRED
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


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
    parser.add_argument("--seconds", type=float, required=True)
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
    return guard(command, args.seconds, delete_pod)


def _forward_to(child: subprocess.Popen[bytes]) -> Callable[[int, FrameType | None], None]:
    def forward(signum: int, _frame: FrameType | None) -> None:
        child.send_signal(signum)

    return forward


def _stop(child: subprocess.Popen[bytes]) -> None:
    child.terminate()
    try:
        child.wait(timeout=_STOP_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()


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
        except (BackendError, httpx.HTTPError) as error:
            _log.warning("deleting the pod failed (attempt %d of %d): %s", attempt, attempts, error)
            if attempt < attempts:
                sleep(retry_every)
        else:
            return
    _log.error("the pod could not delete itself; the watcher or gc must end it")
