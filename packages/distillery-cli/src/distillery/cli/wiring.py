"""Builds what the commands use from the user config. Tests pass their own factory as ``obj``."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from distillery.core.config import ConfigError, UserConfig
from distillery.core.service import RunService
from distillery.core.stages import builtin_programs


@dataclass(frozen=True, slots=True)
class Services:
    runs: RunService
    node_image: str | None
    poll_interval: float = 5
    """Seconds between reads of a run's state while waiting for it."""

    def image(self) -> str:
        if self.node_image is None:
            raise ConfigError("set node.image in the config to the stage image, pinned by digest")
        return self.node_image


type ServicesFactory = Callable[[], Services]


def from_config(path: Path | None) -> ServicesFactory:
    """Reads the config only when a command needs it, so ``--help`` works without one."""

    def build() -> Services:
        config = UserConfig.load(path)
        secrets = config.make_secrets()
        runs = RunService(
            config.make_store(secrets),
            config.make_backend(secrets),
            programs=builtin_programs(),
        )
        return Services(runs=runs, node_image=config.node.image)

    return build
