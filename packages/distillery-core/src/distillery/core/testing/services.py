"""Live services for integration tests: one given by URL, or a throwaway container.

Needs the ``testing`` extra (pytest). A test that cannot get its service is skipped.
"""

import os
import shutil
import subprocess
import time
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field

import pytest


@dataclass(frozen=True, slots=True)
class Container:
    """An image that serves on ``port``, started with ``env`` and ``command``."""

    image: str
    port: int
    env: Mapping[str, str] = field(default_factory=dict[str, str])
    command: Sequence[str] = ()


@contextmanager
def throwaway_container(
    container: Container, ready: Callable[[str], object], *, timeout: float = 60
) -> Generator[str]:
    """Start ``container`` on a free local port and yield its ``http://`` URL once ``ready``
    accepts it without raising. The container is removed afterwards.
    """
    docker = shutil.which("docker")
    if docker is None:
        pytest.skip(f"needs docker to start {container.image}")
    env = [arg for name, value in container.env.items() for arg in ("-e", f"{name}={value}")]
    started = subprocess.run(
        [docker, "run", "-d", "--rm", "-p", f"127.0.0.1::{container.port}", *env,
         container.image, *container.command],
        check=True, capture_output=True, text=True,
    )  # fmt: skip
    name = started.stdout.strip()
    try:
        published = subprocess.run(
            [docker, "port", name, str(container.port)], check=True, capture_output=True, text=True
        )
        url = f"http://127.0.0.1:{published.stdout.split(':')[-1].strip()}"
        _wait_until(ready, url, timeout)
        yield url
    finally:
        subprocess.run([docker, "rm", "-f", name], check=False, capture_output=True)


@contextmanager
def live_service(
    url_env: str, container: Container, ready: Callable[[str], object]
) -> Generator[str]:
    """The URL in the ``url_env`` variable if it is set, else a ``throwaway_container``."""
    if url := os.environ.get(url_env):
        yield url
        return
    with throwaway_container(container, ready) as url:
        yield url


def _wait_until(ready: Callable[[str], object], url: str, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while True:
        try:
            ready(url)
            return
        except Exception:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.5)
