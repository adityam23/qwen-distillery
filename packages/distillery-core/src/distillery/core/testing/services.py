"""Live services for integration tests: one given by URL, or a throwaway container; commands run
as root in a throwaway container; and the local keyring's secrets for paid APIs.

Needs the ``testing`` extra (pytest). A test that cannot get its service is skipped.
"""

import os
import shutil
import subprocess
import time
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import pytest
from pydantic import SecretStr

from distillery.core.api.plugin import PluginGroup
from distillery.core.api.secrets import SecretError, SecretProvider, SecretRef
from distillery.core.plugins import load_plugin


def local_secret(name: str) -> SecretStr:
    """``secret://NAME`` from the local ``keyring`` provider, or skip the test without it."""
    secrets = cast(SecretProvider, load_plugin(PluginGroup.SECRETS, "keyring").build({}))
    try:
        return secrets.get(SecretRef(name=name))
    except SecretError as error:
        pytest.skip(f"no {name}: {error}")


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
    docker = _docker(container.image)
    env = _env_args(container.env)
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


def run_in_container(
    image: str, command: Sequence[str], *, mount: Path, env: Mapping[str, str]
) -> subprocess.CompletedProcess[str]:
    """Run ``command`` as root in a throwaway ``image`` with ``mount`` read-only at its own
    path, and return how it ended. Unlike a service, the command's output is the result."""
    docker = _docker(image)
    return subprocess.run(
        [docker, "run", "--rm", "--security-opt", "label=disable",
         "-v", f"{mount}:{mount}:ro", "-w", str(mount), *_env_args(env), image, *command],
        check=False, capture_output=True, text=True,
    )  # fmt: skip


def _docker(image: str) -> str:
    docker = shutil.which("docker")
    if docker is None:
        pytest.skip(f"needs docker to start {image}")
    return docker


def _env_args(env: Mapping[str, str]) -> list[str]:
    return [arg for name, value in env.items() for arg in ("-e", f"{name}={value}")]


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
