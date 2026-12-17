"""What a plugin package exposes through its entry point (ADR-0005), and how a plugin is found
by its name. Stage processes use ``build_plugin`` to build the plugins their params name, such
as a sandbox pool or a teacher, and ``node_store`` to reach the store their node works against,
since they may import nothing of the core but this API."""

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from importlib.metadata import entry_points
from typing import Final, cast

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from distillery.core.api.secrets import EnvironmentSecrets, SecretProvider, resolve_secrets
from distillery.core.api.store import ArtifactStore

STORE_ENV: Final = "DISTILLERY_STORE"
"""Holds the node's store section, as JSON with its ``secret://`` references resolved."""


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


class PluginSection(BaseModel):
    """A plugin chosen in a config or in stage params: ``kind`` names it, the other keys are its
    settings, checked by the plugin."""

    model_config = ConfigDict(frozen=True, extra="allow")

    kind: str = Field(min_length=1)

    @property
    def settings(self) -> dict[str, JsonValue]:
        return dict(self.model_extra or {})


class UnknownPluginError(LookupError):
    pass


def load_plugin(group: PluginGroup, name: str) -> Plugin[BaseModel, object]:
    """The plugin ``name`` of ``group``. Raises ``UnknownPluginError`` naming the ones found."""
    found = entry_points(group=group.value)
    matches = found.select(name=name)
    if not matches:
        available = ", ".join(sorted(found.names)) or "none installed"
        raise UnknownPluginError(f"no {group.value} plugin {name!r} (available: {available})")
    plugin = next(iter(matches)).load()
    if not isinstance(plugin, Plugin):
        raise TypeError(f"entry point {group.value}:{name} is not a Plugin")
    return plugin  # pyright: ignore[reportUnknownVariableType]


def build_plugin(group: PluginGroup, section: PluginSection, secrets: SecretProvider) -> object:
    """The plugin ``section`` names, built from its settings once their ``secret://`` references
    are resolved through ``secrets``. A stage process passes ``EnvironmentSecrets(os.environ)``."""
    settings = resolve_secrets(section.settings, secrets)
    assert isinstance(settings, dict)
    return load_plugin(group, section.kind).build(settings)


def node_plugin[T](
    protocol: type[T],  # noqa: ARG001
    group: PluginGroup,
    section: PluginSection,
) -> T:
    """The plugin ``section`` names, built with secrets from the node's environment
    (ADR-0051), as the ``protocol`` it implements in ``group``."""
    return cast(T, build_plugin(group, section, EnvironmentSecrets(os.environ)))


def section_from_env(environ: Mapping[str, str], variable: str) -> PluginSection | None:
    """The plugin section the watcher put in ``variable`` of a node's environment, its
    references resolved, or ``None`` if it is not set. Raises ``ValidationError`` if it is not a
    section."""
    raw = environ.get(variable)
    return None if raw is None else PluginSection.model_validate_json(raw)


def node_store() -> ArtifactStore:
    """The store the node works against, which the supervisor reaches through ``STORE_ENV`` and
    a stage process inherits."""
    section = section_from_env(os.environ, STORE_ENV)
    if section is None:
        raise LookupError(f"{STORE_ENV} is not set: nodes get it from the watcher")
    store = load_plugin(PluginGroup.STORES, section.kind).build(section.settings)
    return cast(ArtifactStore, store)
