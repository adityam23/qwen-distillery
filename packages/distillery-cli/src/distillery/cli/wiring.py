"""Builds what the commands use from the user config. Tests pass their own factory as ``obj``."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from distillery.core.config import UserConfig
from distillery.core.plugins import load_programs
from distillery.core.run.plan import NodeImageOf
from distillery.core.service import RunService


@dataclass(frozen=True, slots=True)
class Services:
    runs: RunService
    images: NodeImageOf
    """The node image of each stage kind, from the config's ``node`` section."""
    poll_interval: float = 5
    """Seconds between reads of a run's state while waiting for it."""


type ServicesFactory = Callable[[], Services]


def from_config(path: Path | None) -> ServicesFactory:
    """Reads the config only when a command needs it, so ``--help`` works without one."""

    def build() -> Services:
        config = UserConfig.load(path)
        secrets = config.make_secrets()
        runs = RunService(
            config.make_store(secrets),
            config.make_backend(secrets),
            programs=load_programs(),
        )
        return Services(runs=runs, images=config.node.image_for)

    return build
