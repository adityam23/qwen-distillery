"""User configuration and run files (ADR-0006).

M1 reads two files: the user config at ``~/.config/distillery/config.yaml``, which says
which secret provider, store, backend and notifiers to use and what stage nodes are given,
and a run file that lists the stages of a run. Layering, presets and ``--set`` come in M2.
"""

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal, Self, cast

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    SecretStr,
    ValidationError,
    field_validator,
)

from distillery.core.api.backend import Backend
from distillery.core.api.events import DEFAULT_NOTIFIED, EVENT_NAMES
from distillery.core.api.notify import Notifier
from distillery.core.api.plugin import Plugin, PluginGroup
from distillery.core.api.secrets import SECRET_SCHEME, SecretError, SecretProvider, SecretRef
from distillery.core.api.store import ArtifactStore
from distillery.core.node import STORE_ENV, NodeEnvironment
from distillery.core.notify import FilteredNotifier
from distillery.core.plugins import load_plugin
from distillery.core.run.plan import StageGraph
from distillery.core.secrets import plaintext_secrets, resolve_secrets


class ConfigError(Exception):
    """A config or run file is missing or invalid."""


class PluginSection(BaseModel):
    """``kind`` picks the plugin; the other keys are its settings, checked by the plugin."""

    model_config = ConfigDict(frozen=True, extra="allow")

    kind: str = Field(min_length=1)

    @property
    def settings(self) -> dict[str, JsonValue]:
        return dict(self.model_extra or {})


class NodeSection(BaseModel):
    """What stage nodes run and are given."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    image: str | None = None
    """The image stage nodes run, pinned by digest."""
    store: PluginSection | None = None
    """How nodes reach the store, when that differs from the ``store`` section (for example
    without the laptop's AWS ``profile``)."""
    env: dict[str, str] = Field(default_factory=dict[str, str])
    """Variables every node gets, such as the store credentials and the tailnet key. Secret
    values must be ``secret://`` references; nodes get them resolved."""


class NotifierSection(PluginSection):
    """A notifier: ``kind`` picks the plugin, ``events`` the event names it is sent."""

    events: Literal["all"] | frozenset[str] = DEFAULT_NOTIFIED
    """``all``, or names such as ``run_failed`` and ``stage_stalled`` (``RunEvent.name``). By
    default the run's end and every stage that stopped early (ADR-0021)."""

    @field_validator("events")
    @classmethod
    def _known(cls, events: Literal["all"] | frozenset[str]) -> Literal["all"] | frozenset[str]:
        if events != "all" and (unknown := events - EVENT_NAMES):
            known = ", ".join(sorted(EVENT_NAMES))
            raise ValueError(f"unknown events {sorted(unknown)}; known: {known}")
        return events


class UserConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    secrets: PluginSection = PluginSection(kind="keyring")
    """Where ``secret://`` references are resolved; the OS keyring unless set (ADR-0019)."""
    store: PluginSection
    backend: PluginSection
    node: NodeSection = NodeSection()
    notifiers: list[NotifierSection] = Field(default_factory=list[NotifierSection])
    """Where the watcher sends run events (ADR-0021)."""

    @classmethod
    def load(cls, path: Path | None = None) -> Self:
        return _load(cls, path or default_config_path())

    def make_secrets(self) -> SecretProvider:
        """The secret provider. Its own settings cannot reference secrets."""
        return cast(SecretProvider, _build(PluginGroup.SECRETS, self.secrets, _NoSecrets()))

    def make_store(self, secrets: SecretProvider | None = None) -> ArtifactStore:
        """The artifact store; ``secrets`` defaults to ``make_secrets()``."""
        provider = secrets or self.make_secrets()
        return cast(ArtifactStore, _build(PluginGroup.STORES, self.store, provider))

    def make_backend(self, secrets: SecretProvider | None = None) -> Backend:
        """The compute backend; ``secrets`` defaults to ``make_secrets()``."""
        provider = secrets or self.make_secrets()
        return cast(Backend, _build(PluginGroup.BACKENDS, self.backend, provider))

    def make_notifiers(self, secrets: SecretProvider | None = None) -> list[FilteredNotifier]:
        """The notifiers with their event filters; ``secrets`` defaults to ``make_secrets()``."""
        provider = secrets or self.make_secrets()
        return [
            FilteredNotifier(
                name=section.kind,
                notifier=cast(Notifier, _build(PluginGroup.NOTIFIERS, section, provider)),
                events=None if section.events == "all" else section.events,
            )
            for section in self.notifiers
        ]

    def node_environment(self, secrets: SecretProvider | None = None) -> NodeEnvironment:
        """What the watcher passes to every node: the ``node`` section's variables and the
        node's store section, with their ``secret://`` references resolved."""
        provider = secrets or self.make_secrets()
        variables: dict[str, JsonValue] = dict(self.node.env)
        if found := plaintext_secrets(variables, BaseModel):
            raise ConfigError(
                f"node env holds secret values in {', '.join(found)}: store each with the "
                "secret provider and write secret://NAME instead (ADR-0006)"
            )
        env: dict[str, str] = {}
        secret_env: dict[str, SecretStr] = {}
        for name, value in self.node.env.items():
            if value.startswith(SECRET_SCHEME):
                secret_env[name] = _secret(provider, value, f"node env {name}")
            else:
                env[name] = value
        store = self.node.store or self.store
        settings = _resolved(load_plugin(PluginGroup.STORES, store.kind), store, provider)
        secret_env[STORE_ENV] = SecretStr(json.dumps({"kind": store.kind, **settings}))
        return NodeEnvironment(env=env, secret_env=secret_env)


def store_from_env(environ: Mapping[str, str]) -> ArtifactStore:
    """The store a node works against, from the section the watcher put in ``STORE_ENV``."""
    raw = environ.get(STORE_ENV)
    if raw is None:
        raise ConfigError(f"{STORE_ENV} is not set: nodes get it from the watcher")
    try:
        section = PluginSection.model_validate_json(raw)
    except ValidationError as error:
        raise ConfigError(f"{STORE_ENV} is invalid:\n{error}") from None
    plugin = load_plugin(PluginGroup.STORES, section.kind)
    return cast(ArtifactStore, _construct(plugin, section.kind, section.settings))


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


def _build(group: PluginGroup, section: PluginSection, secrets: SecretProvider) -> object:
    """Build the plugin of ``section`` once its ``secret://`` references are resolved through
    ``secrets``."""
    plugin = load_plugin(group, section.kind)
    return _construct(plugin, section.kind, _resolved(plugin, section, secrets))


def _resolved(
    plugin: Plugin[BaseModel, object], section: PluginSection, secrets: SecretProvider
) -> dict[str, JsonValue]:
    """The settings of ``section`` with their references resolved. Settings that hold a
    secret value instead of a reference are refused."""
    if found := plaintext_secrets(section.settings, plugin.config_model):
        raise ConfigError(
            f"{section.kind!r} settings hold secret values in {', '.join(found)}: store each "
            "with the secret provider and write secret://NAME instead (ADR-0006)"
        )
    try:
        settings = resolve_secrets(section.settings, secrets)
    except (SecretError, ValueError) as error:
        raise ConfigError(f"{section.kind!r} settings: {error}") from None
    assert isinstance(settings, dict)
    return settings


def _construct(
    plugin: Plugin[BaseModel, object], kind: str, settings: Mapping[str, JsonValue]
) -> object:
    try:
        return plugin.build(settings)
    except ValidationError as error:
        raise ConfigError(f"invalid {kind!r} settings:\n{error}") from None


def _secret(provider: SecretProvider, reference: str, where: str) -> SecretStr:
    try:
        return provider.get(SecretRef.parse(reference))
    except (SecretError, ValueError) as error:
        raise ConfigError(f"{where}: {error}") from None


class _NoSecrets:
    """The provider used while the secret provider itself is built."""

    def put(self, ref: SecretRef, value: SecretStr) -> None:  # noqa: ARG002
        raise SecretError(f"cannot store {ref}: no secret provider is configured yet")

    def get(self, ref: SecretRef) -> SecretStr:
        raise SecretError(f"{ref} cannot be used in the secrets section")
