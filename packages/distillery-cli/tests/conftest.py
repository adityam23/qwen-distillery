from collections.abc import Callable

import pytest
from typer.testing import CliRunner, Result

from distillery.cli.app import app
from distillery.cli.wiring import Services
from distillery.core.plugins import load_programs
from distillery.core.service import RunService
from distillery.core.testing import FakeBackend, InMemoryStore, gpu_offer, node_images


@pytest.fixture
def store() -> InMemoryStore:
    return InMemoryStore()


@pytest.fixture
def backend() -> FakeBackend:
    backend = FakeBackend()
    backend.add_offer(gpu_offer(price="0.20"), stock=4)
    return backend


@pytest.fixture
def services(store: InMemoryStore, backend: FakeBackend) -> Services:
    return Services(
        runs=RunService(store, backend, programs=load_programs()),
        images=node_images("img@sha256:1"),
        poll_interval=0.01,
    )


@pytest.fixture
def invoke(services: Services) -> Callable[..., Result]:
    """Run the CLI with ``services`` instead of the user config."""
    runner = CliRunner()

    def run(*args: str, stdin: str | None = None) -> Result:
        return runner.invoke(app, list(args), obj=lambda: services, input=stdin)

    return run
