from collections.abc import Callable
from decimal import Decimal

import pytest
from typer.testing import CliRunner, Result

from distillery.cli.app import app
from distillery.cli.wiring import Services
from distillery.core.api import Offer
from distillery.core.service import RunService
from distillery.core.stages import builtin_programs
from distillery.core.testing import FakeBackend, InMemoryStore

GPU_OFFER = Offer(
    backend="fake",
    offer_id="gpu",
    gpu_type="FAKE",
    gpu_count=1,
    gpu_memory_gb=24,
    price_per_hour=Decimal("0.20"),
    interruptible=True,
)


@pytest.fixture
def store() -> InMemoryStore:
    return InMemoryStore()


@pytest.fixture
def backend() -> FakeBackend:
    backend = FakeBackend()
    backend.add_offer(GPU_OFFER, stock=4)
    return backend


@pytest.fixture
def services(store: InMemoryStore, backend: FakeBackend) -> Services:
    return Services(
        runs=RunService(store, backend, programs=builtin_programs()),
        node_image="img@sha256:1",
        poll_interval=0.01,
    )


@pytest.fixture
def invoke(services: Services) -> Callable[..., Result]:
    """Run the CLI with ``services`` instead of the user config."""
    runner = CliRunner()

    def run(*args: str, stdin: str | None = None) -> Result:
        return runner.invoke(app, list(args), obj=lambda: services, input=stdin)

    return run
