"""User configuration and run files (ADR-0006).

M1 reads two files: the user config at ``~/.config/distillery/config.yaml``, which says
which secret provider, store, backend, tracker and notifiers to use and what stage nodes are
given, and a run file that lists the stages of a run. Layering, presets and ``--set`` come in M2.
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
    model_validator,
)

from distillery.core.api import FrozenModel
from distillery.core.api.backend import Backend
from distillery.core.api.events import DEFAULT_NOTIFIED, EVENT_NAMES, EventName
from distillery.core.api.mesh import MESH_PROXY_ENV
from distillery.core.api.notify import Notifier
from distillery.core.api.plugin import Plugin, PluginGroup
from distillery.core.api.secrets import SECRET_SCHEME, SecretError, SecretProvider, SecretRef
from distillery.core.api.stage import StageKind
from distillery.core.api.store import ArtifactStore
from distillery.core.api.tracker import Tracker
from distillery.core.node import (
    MESH_AUTH_KEY_ENV,
    MESH_PROXY,
    RESERVED_ENV,
    STORE_ENV,
    TRACKER_ENV,
    NodeEnvironment,
)
from distillery.core.notify import FilteredNotifier
from distillery.core.plugins import UnknownPluginError, load_plugin
from distillery.core.run.plan import NodeImage, StageGraph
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


class MeshSection(FrozenModel):
    """How nodes join the tailnet (ADR-0030)."""

    auth_key: str
    """A ``secret://`` reference to the key nodes join with."""

    @field_validator("auth_key")
    @classmethod
    def _reference(cls, auth_key: str) -> str:
        SecretRef.parse(auth_key)
        return auth_key


type Overlay = dict[str, JsonValue]
"""Settings laid over a plugin section: a key set to ``null`` removes it, ``kind`` stays."""


class NodeSection(FrozenModel):
    """What stage nodes run and are given."""

    image: str | None = None
    """The image, pinned by digest, that nodes run for stage kinds ``images`` names none for. It
    asks no CUDA UMD version of the node's host."""
    images: dict[StageKind, NodeImage] = Field(default_factory=dict[StageKind, NodeImage])
    """The image of each stage kind that needs its own, such as one built on an engine, with the
    CUDA version it needs (ADR-0037)."""
    mesh: MeshSection | None = None
    """Set to have nodes join the tailnet, where every plugin on the node sends its requests
    through the node's tailnet proxy. Only backends whose nodes can join are allowed."""
    store: Overlay | None = None
    """Changes to the ``store`` section for nodes, for example ``{profile: null}`` to drop the
    laptop's AWS profile."""
    tracker: Overlay | None = None
    """Changes to the ``tracker`` section for nodes, like ``store``."""
    env: dict[str, str] = Field(default_factory=dict[str, str])
    """Variables every node gets, such as the store credentials. Secret values must be
    ``secret://`` references; nodes get them resolved."""

    def image_for(self, kind: StageKind) -> NodeImage | None:
        """The image stages of ``kind`` run, or ``None`` if the config sets none."""
        if kind in self.images:
            return self.images[kind]
        return None if self.image is None else NodeImage(image=self.image)

    @field_validator("store", "tracker")
    @classmethod
    def _keeps_kind(cls, overlay: Overlay | None) -> Overlay | None:
        if overlay is not None and "kind" in overlay:
            raise ValueError("a node overlay cannot change the plugin kind")
        return overlay

    @field_validator("env")
    @classmethod
    def _unreserved(cls, env: dict[str, str]) -> dict[str, str]:
        if reserved := sorted(RESERVED_ENV & env.keys()):
            raise ValueError(f"{', '.join(reserved)} are set by distillery itself")
        return env


class NotifierSection(PluginSection):
    """A notifier: ``kind`` picks the plugin, ``events`` the event names it is sent."""

    events: Literal["all"] | frozenset[EventName] = DEFAULT_NOTIFIED
    """``all``, or names such as ``run_failed`` and ``stage_stalled`` (``RunEvent.name``). By
    default the run's end and every stage that stopped early (ADR-0021)."""

    @field_validator("events")
    @classmethod
    def _known(
        cls, events: Literal["all"] | frozenset[EventName]
    ) -> Literal["all"] | frozenset[EventName]:
        if events != "all" and (unknown := events - EVENT_NAMES):
            known = ", ".join(sorted(EVENT_NAMES))
            raise ValueError(f"unknown events {sorted(unknown)}; known: {known}")
        return events


class UserConfig(FrozenModel):
    """The user config. ``make_secrets()`` builds the secret provider; every other plugin
    resolves its ``secret://`` references through the provider the caller passes it."""

    secrets: PluginSection = PluginSection(kind="keyring")
    """Where ``secret://`` references are resolved; the OS keyring unless set (ADR-0019)."""
    store: PluginSection
    backend: PluginSection
    tracker: PluginSection | None = None
    """Where metrics go (ADR-0018). Nodes write their stage's metrics; the watcher ends runs."""
    node: NodeSection = NodeSection()
    notifiers: list[NotifierSection] = Field(default_factory=list[NotifierSection])
    """Where the watcher sends run events (ADR-0021)."""

    @model_validator(mode="after")
    def _overlays_have_a_section(self) -> Self:
        if self.node.tracker is not None and self.tracker is None:
            raise ValueError("node.tracker changes the tracker section, which is not set")
        return self

    @classmethod
    def load(cls, path: Path | None = None) -> Self:
        return _load(cls, path or default_config_path())

    def make_secrets(self) -> SecretProvider:
        """The secret provider. Its own settings cannot reference secrets."""
        return cast(SecretProvider, _build(PluginGroup.SECRETS, self.secrets, _NoSecrets()))

    def make_store(self, secrets: SecretProvider) -> ArtifactStore:
        return cast(ArtifactStore, _build(PluginGroup.STORES, self.store, secrets))

    def make_backend(self, secrets: SecretProvider) -> Backend:
        """The backend; one whose nodes cannot join the tailnet is refused if ``node.mesh`` is
        set."""
        backend = cast(Backend, _build(PluginGroup.BACKENDS, self.backend, secrets))
        if self.node.mesh is not None and not backend.capabilities.joins_mesh:
            raise ConfigError(
                f"node.mesh is set, but nodes of the {self.backend.kind!r} backend cannot join "
                "the tailnet"
            )
        return backend

    def make_tracker(self, secrets: SecretProvider) -> Tracker | None:
        """The tracker, if one is configured."""
        if self.tracker is None:
            return None
        return cast(Tracker, _build(PluginGroup.TRACKERS, self.tracker, secrets))

    def make_notifiers(self, secrets: SecretProvider) -> list[FilteredNotifier]:
        """The notifiers with their event filters."""
        return [
            FilteredNotifier(
                name=section.kind,
                notifier=cast(Notifier, _build(PluginGroup.NOTIFIERS, section, secrets)),
                events=None if section.events == "all" else section.events,
            )
            for section in self.notifiers
        ]

    def node_environment(self, secrets: SecretProvider) -> NodeEnvironment:
        """What the watcher passes to every node: the ``node`` section's variables, the store
        and tracker sections with the node's overlays and the tailnet key and proxy, with their
        ``secret://`` references resolved."""
        _refuse_plaintext(dict(self.node.env), BaseModel, "node env")
        env: dict[str, str] = {}
        secret_env: dict[str, SecretStr] = {}
        for name, value in self.node.env.items():
            if value.startswith(SECRET_SCHEME):
                secret_env[name] = _secret(secrets, value, f"node env {name}")
            else:
                env[name] = value
        if mesh := self.node.mesh:
            secret_env[MESH_AUTH_KEY_ENV] = _secret(secrets, mesh.auth_key, "node mesh auth_key")
            env[MESH_PROXY_ENV] = MESH_PROXY
        store = _overlaid(self.store, self.node.store)
        secret_env[STORE_ENV] = _node_section(PluginGroup.STORES, store, secrets)
        if self.tracker is not None:
            tracker = _overlaid(self.tracker, self.node.tracker)
            secret_env[TRACKER_ENV] = _node_section(PluginGroup.TRACKERS, tracker, secrets)
        return NodeEnvironment(env=env, secret_env=secret_env)


def store_from_env(environ: Mapping[str, str]) -> ArtifactStore:
    """The store a node works against, from the section the watcher put in ``STORE_ENV``."""
    store = _plugin_from_env(environ, PluginGroup.STORES, STORE_ENV)
    if store is None:
        raise ConfigError(f"{STORE_ENV} is not set: nodes get it from the watcher")
    return cast(ArtifactStore, store)


def tracker_from_env(environ: Mapping[str, str]) -> Tracker | None:
    """The tracker a node writes to, from ``TRACKER_ENV``; ``None`` if none is configured."""
    return cast(Tracker | None, _plugin_from_env(environ, PluginGroup.TRACKERS, TRACKER_ENV))


def _overlaid(section: PluginSection, overlay: Overlay | None) -> PluginSection:
    """``section`` with ``overlay`` laid over its settings."""
    if overlay is None:
        return section
    settings = {
        key: value
        for key, value in (section.settings | overlay).items()
        if key not in overlay or value is not None
    }
    return PluginSection.model_validate({"kind": section.kind, **settings})


def _node_section(group: PluginGroup, section: PluginSection, secrets: SecretProvider) -> SecretStr:
    """``section`` as a node gets it in its environment: JSON with its references resolved."""
    settings = _resolved(_plugin(group, section.kind), section, secrets)
    return SecretStr(json.dumps({"kind": section.kind, **settings}))


def _plugin_from_env(
    environ: Mapping[str, str], group: PluginGroup, variable: str
) -> object | None:
    """The plugin of the section ``_node_section`` put in ``variable``, if it is set."""
    raw = environ.get(variable)
    if raw is None:
        return None
    try:
        section = PluginSection.model_validate_json(raw)
    except ValidationError as error:
        raise ConfigError(f"{variable} is invalid:\n{error}") from None
    return _construct(_plugin(group, section.kind), section.kind, section.settings)


def default_config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "distillery" / "config.yaml"


def load_graph(path: Path) -> StageGraph:
    """The stages of a run file: a ``stages:`` list of stage specs."""
    return _load(StageGraph, path)


def _load[M: BaseModel](model: type[M], path: Path) -> M:
    """Read ``path`` as YAML and validate it as ``model``. The data goes through JSON, so strict
    models accept the strings YAML gives for enums and the like."""
    try:
        data: Any = yaml.safe_load(path.read_text())
    except OSError as error:
        raise ConfigError(f"cannot read {path}: {error.strerror}") from None
    except yaml.YAMLError as error:
        raise ConfigError(f"{path} is not valid YAML:\n{error}") from None
    try:
        return model.model_validate_json(json.dumps(data))
    except ValidationError as error:
        raise ConfigError(f"{path} is invalid:\n{error}") from None


def _build(group: PluginGroup, section: PluginSection, secrets: SecretProvider) -> object:
    """Build the plugin of ``section`` once its ``secret://`` references are resolved through
    ``secrets``."""
    plugin = _plugin(group, section.kind)
    return _construct(plugin, section.kind, _resolved(plugin, section, secrets))


def _resolved(
    plugin: Plugin[BaseModel, object], section: PluginSection, secrets: SecretProvider
) -> dict[str, JsonValue]:
    """The settings of ``section`` with their references resolved. Settings that hold a
    secret value instead of a reference are refused."""
    _refuse_plaintext(section.settings, plugin.config_model, f"{section.kind!r} settings")
    try:
        settings = resolve_secrets(section.settings, secrets)
    except (SecretError, ValueError) as error:
        raise ConfigError(f"{section.kind!r} settings: {error}") from None
    assert isinstance(settings, dict)
    return settings


def _refuse_plaintext(settings: dict[str, JsonValue], model: type[BaseModel], where: str) -> None:
    """ADR-0006: no config layer holds a secret value, only ``secret://`` references."""
    if found := plaintext_secrets(settings, model):
        raise ConfigError(
            f"{where}: secret values in {', '.join(found)}; store each with the secret "
            "provider and write secret://NAME instead (ADR-0006)"
        )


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

    def get(self, ref: SecretRef) -> SecretStr:
        raise SecretError(f"{ref} cannot be used in the secrets section")


def _plugin(group: PluginGroup, kind: str) -> Plugin[BaseModel, object]:
    try:
        return load_plugin(group, kind)
    except UnknownPluginError as error:
        raise ConfigError(str(error)) from None
