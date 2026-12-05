import pytest

from distillery.backends.runpod import RunpodBackend
from distillery.backends.runpod.testing import FakeRunpod


@pytest.fixture
def runpod() -> FakeRunpod:
    return FakeRunpod()


@pytest.fixture
def fake_backend(runpod: FakeRunpod) -> RunpodBackend:
    return runpod.backend()
