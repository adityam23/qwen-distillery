"""User configuration and run files (ADR-0006).

M1 reads two files: the user config at ``~/.config/distillery/config.yaml``, which says
which store and backend to use, and a run file that lists the stages of a run. Layering,
presets and ``--set`` come in M2.
"""

import json
import os
from pathlib import Path
from typing import Any, Self, cast

import yaml
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from distillery.core.api.backend import Backend
from distillery.core.api.plugin import PluginGroup
from distillery.core.api.store import ArtifactStore
from distillery.core.plugins import load_plugin
from distillery.core.run.plan import StageGraph


class ConfigError(Exception):
    """A config or run file is missing or invalid."""


class PluginSection(BaseModel):
    """``kind`` picks the plugin; the other keys are its settings, checked by the plugin."""

    model_config = ConfigDict(frozen=True, extra="allow")

    kind: str = Field(min_length=1)

    @property
    def settings(self) -> dict[str, JsonValue]:
        return dict(self.model_extra or {})


class UserConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    store: PluginSection
    backend: PluginSection
    node_image: str | None = None
    """The image stage nodes run, pinned by digest."""

    @classmethod
    def load(cls, path: Path | None = None) -> Self:
        return _load(cls, path or default_config_path())

    def make_store(self) -> ArtifactStore:
        return cast(ArtifactStore, _build(PluginGroup.STORES, self.store))

    def make_backend(self) -> Backend:
        return cast(Backend, _build(PluginGroup.BACKENDS, self.backend))


def default_config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "distillery" / "config.yaml"


def load_graph(path: Path) -> StageGraph:
    """The stages of a run file: a ``stages:`` list of stage specs."""
    return _load(StageGraph, path)


def _load[M: BaseModel](model: type[M], path: Path) -> M:
    try:
        data: Any = yaml.safe_load(path.read_text())
    except OSError as error:
        raise ConfigError(f"cannot read {path}: {error.strerror}") from None
    except yaml.YAMLError as error:
        raise ConfigError(f"{path} is not valid YAML:\n{error}") from None
    try:
        # Through JSON, so strict models accept the strings YAML gives for enums and the like.
        return model.model_validate_json(json.dumps(data))
    except ValidationError as error:
        raise ConfigError(f"{path} is invalid:\n{error}") from None


def _build(group: PluginGroup, section: PluginSection) -> object:
    plugin = load_plugin(group, section.kind)
    try:
        return plugin.build(dict(section.settings))
    except ValidationError as error:
        raise ConfigError(f"invalid {section.kind!r} settings:\n{error}") from None
