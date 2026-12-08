"""What a plugin package exposes through its entry point (ADR-0005)."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum

from pydantic import BaseModel


class PluginGroup(StrEnum):
    """The entry-point groups plugins register under."""

    BACKENDS = "distillery.backends"
    STORES = "distillery.stores"
    SECRETS = "distillery.secrets"
    NOTIFIERS = "distillery.notifiers"
    TRACKERS = "distillery.trackers"
    TEACHERS = "distillery.teachers"
    SANDBOXES = "distillery.sandboxes"
    DOMAINS = "distillery.domains"
    STAGES = "distillery.stages"
    """Stage programs, each named after the stage kind it runs. Unlike the other groups, an
    entry point here names a ``StageProgram``, not a ``Plugin``: a program has no config section
    (ADR-0037)."""


@dataclass(frozen=True, slots=True)
class Plugin[C: BaseModel, T]:
    """The model of a plugin's config section and a factory for its implementation.

    A plugin package names one of these in its entry point, for example
    ``s3 = "distillery.stores.s3:PLUGIN"`` under ``distillery.stores``.
    """

    config_model: type[C]
    create: Callable[[C], T]

    def build(self, settings: Mapping[str, object]) -> T:
        """Validate ``settings`` against the config model and create the implementation."""
        return self.create(self.config_model.model_validate(settings))
