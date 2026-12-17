import json
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict, JsonValue, SecretStr

from distillery.core.api import (
    DEFAULT_NOTIFIED,
    MESH_PROXY_ENV,
    BackendCapabilities,
    Plugin,
    PluginGroup,
    StageKind,
)
from distillery.core.api.plugin import (
    STORE_ENV,
    PluginSection,
    build_plugin,
    load_plugin,
    node_plugin,
    node_store,
)
from distillery.core.api.secrets import EnvironmentSecrets, SecretNotFoundError
from distillery.core.config import (
    ConfigError,
    NodeSection,
    UserConfig,
    default_config_path,
    load_graph,
    store_from_env,
    tracker_from_env,
)
from distillery.core.node import (
    MESH_AUTH_KEY_ENV,
    MESH_PROXY,
    TRACKER_ENV,
    NodeEnvironment,
)
from distillery.core.run import NodeImage
from distillery.core.testing import (
    FIRST,
    FakeBackend,
    InMemorySecrets,
    InMemoryStore,
    RecordingNotifier,
    RecordingTracker,
)
from distillery.core.testing.entry_points import fake_entry_points


class _MemoryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: SecretStr | None = None


class _FakeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    token: SecretStr | None = None
    joins_mesh: bool = True


class _SecretsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    values: dict[str, str] = {}


def _fake_backend(config: _FakeConfig) -> FakeBackend:
    capabilities = BackendCapabilities(joins_mesh=config.joins_mesh)
    return FakeBackend(name=config.name, capabilities=capabilities)


@pytest.fixture(autouse=True)
def fake_plugins(monkeypatch: pytest.MonkeyPatch) -> None:
    """Entry points for a ``keyring`` secret provider, a ``memory`` store, a ``fake`` backend,
    ``record`` notifier and tracker, and one that is not a Plugin."""
    fake_entry_points(
        monkeypatch,
        [
            (
                PluginGroup.SECRETS,
                "keyring",
                Plugin(_SecretsConfig, lambda c: InMemorySecrets(c.values)),
            ),
            (PluginGroup.STORES, "memory", Plugin(_MemoryConfig, lambda _: InMemoryStore())),
            (PluginGroup.BACKENDS, "fake", Plugin(_FakeConfig, _fake_backend)),
            (PluginGroup.BACKENDS, "broken", object()),
            (PluginGroup.NOTIFIERS, "record", Plugin(_MemoryConfig, lambda _: RecordingNotifier())),
            (PluginGroup.TRACKERS, "record", Plugin(_MemoryConfig, lambda _: RecordingTracker())),
        ],
    )


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "file.yaml"
    path.write_text(text)
    return path


def test_config_builds_plugins_from_their_sections(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "store: {kind: memory}\nbackend: {kind: fake, name: lab}\nnode: {image: img@sha256:1}\n",
    )
    config = UserConfig.load(path)
    assert config.node.image == "img@sha256:1"
    assert isinstance(config.make_store(config.make_secrets()), InMemoryStore)
    backend = config.make_backend(config.make_secrets())
    assert isinstance(backend, FakeBackend)
    assert backend.name == "lab"


def test_node_images_fall_back_to_the_default_image(tmp_path: Path) -> None:
    node = UserConfig.load(
        _write(
            tmp_path,
            "store: {kind: memory}\nbackend: {kind: fake}\nnode:\n"
            "  image: img@sha256:1\n"
            "  images: {noop: {image: noop@sha256:2, min_cuda_version: '12.8'}}\n",
        )
    ).node
    assert node.image_for(StageKind.NOOP) == NodeImage(
        image="noop@sha256:2", min_cuda_version="12.8"
    )
    default = node.model_copy(update={"images": {}})
    assert default.image_for(StageKind.NOOP) == NodeImage(image="img@sha256:1")
    assert NodeSection().image_for(StageKind.NOOP) is None


def test_plugin_settings_are_checked_by_the_plugin(tmp_path: Path) -> None:
    config = UserConfig.load(_write(tmp_path, "store: {kind: memory}\nbackend: {kind: fake}\n"))
    with pytest.raises(ConfigError, match="invalid 'fake' settings"):
        config.make_backend(config.make_secrets())


def test_secret_refs_are_resolved_through_the_configured_provider(tmp_path: Path) -> None:
    config = UserConfig.load(
        _write(
            tmp_path,
            "secrets: {kind: keyring, values: {'secret://LAB': resolved}}\n"
            "store: {kind: memory}\nbackend: {kind: fake, name: secret://LAB}\n",
        )
    )
    assert config.make_backend(config.make_secrets()).name == "resolved"
    assert config.make_backend(InMemorySecrets({"secret://LAB": "given"})).name == "given"


def test_secrets_section_defaults_to_keyring(tmp_path: Path) -> None:
    config = UserConfig.load(
        _write(tmp_path, "store: {kind: memory}\nbackend: {kind: fake, name: x}\n")
    )
    assert config.secrets.kind == "keyring"
    assert isinstance(config.make_secrets(), InMemorySecrets)


def test_secrets_section_cannot_reference_secrets(tmp_path: Path) -> None:
    config = UserConfig.load(
        _write(
            tmp_path,
            "secrets: {kind: keyring, values: {a: secret://B}}\n"
            "store: {kind: memory}\nbackend: {kind: fake, name: x}\n",
        )
    )
    with pytest.raises(ConfigError, match="cannot be used in the secrets section"):
        config.make_secrets()


@pytest.mark.parametrize(
    ("value", "message"),
    [("secret://MISSING", "'fake' settings: secret://MISSING"), ("secret://a/b", "not a secret")],
)
def test_unresolvable_secret_refs_raise_config_error(
    tmp_path: Path, value: str, message: str
) -> None:
    config = UserConfig.load(
        _write(tmp_path, f"store: {{kind: memory}}\nbackend: {{kind: fake, name: '{value}'}}\n")
    )
    with pytest.raises(ConfigError, match=message):
        config.make_backend(config.make_secrets())


@pytest.mark.parametrize(
    ("backend", "where"),
    [
        ("{kind: fake, name: x, token: hunter2}", "token"),
        ("{kind: fake, name: rpa_0123456789ABCDEFGHIJ}", "name"),
    ],
)
def test_plaintext_secrets_are_refused(tmp_path: Path, backend: str, where: str) -> None:
    config = UserConfig.load(_write(tmp_path, f"store: {{kind: memory}}\nbackend: {backend}\n"))
    with pytest.raises(ConfigError, match=rf"secret values in {where}; .*secret://NAME"):
        config.make_backend(config.make_secrets())


def test_unknown_plugin_is_a_config_error_naming_the_installed_ones(tmp_path: Path) -> None:
    config = UserConfig.load(_write(tmp_path, "store: {kind: memory}\nbackend: {kind: nope}\n"))
    with pytest.raises(ConfigError, match=r"'nope' \(available: broken, fake\)"):
        config.make_backend(config.make_secrets())


def test_entry_point_must_name_a_plugin() -> None:
    with pytest.raises(TypeError, match="is not a Plugin"):
        load_plugin(PluginGroup.BACKENDS, "broken")


def test_plugin_build_validates_settings() -> None:
    plugin = load_plugin(PluginGroup.BACKENDS, "fake")
    assert isinstance(plugin.build({"name": "x"}), FakeBackend)


def test_a_stage_builds_the_plugin_its_params_name_with_secrets_from_the_environment() -> None:
    section = PluginSection.model_validate({"kind": "fake", "name": "secret://LAB"})
    backend = build_plugin(PluginGroup.BACKENDS, section, EnvironmentSecrets({"LAB": "env"}))
    assert isinstance(backend, FakeBackend)
    assert backend.name == "env"
    with pytest.raises(SecretNotFoundError, match="secret://LAB"):
        build_plugin(PluginGroup.BACKENDS, section, EnvironmentSecrets({}))


def test_a_stage_process_builds_its_plugins_with_secrets_from_the_node_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LAB", "node")
    section = PluginSection.model_validate({"kind": "fake", "name": "secret://LAB"})
    backend = node_plugin(FakeBackend, PluginGroup.BACKENDS, section)
    assert backend.name == "node"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("store: [unclosed", "not valid YAML"),
        ("store: {kind: memory}\n", "is invalid"),
        ("store: {kind: memory}\nbackend: {kind: fake}\nextra: 1\n", "is invalid"),
    ],
)
def test_bad_config_files_raise_config_error(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        UserConfig.load(_write(tmp_path, text))


def test_missing_config_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        UserConfig.load(tmp_path / "absent.yaml")


def test_default_config_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert default_config_path() == tmp_path / "distillery" / "config.yaml"
    monkeypatch.delenv("XDG_CONFIG_HOME")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert default_config_path() == tmp_path / ".config" / "distillery" / "config.yaml"


def test_load_graph_reads_stages_from_yaml(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
stages:
  - name: first
    kind: noop
    params: {steps: 3}
    resources: {gpu_count: 1}
  - name: second
    kind: noop
    needs: [first]
""",
    )
    graph = load_graph(path)
    first, second = graph.stages
    assert first.kind is StageKind.NOOP
    assert first.resources.gpu_count == 1
    assert second.needs == (FIRST,)
    assert first.params == {"steps": 3}


def test_load_graph_keeps_yaml_dates_as_iso_strings(tmp_path: Path) -> None:
    path = _write(tmp_path, "stages:\n  - {name: first, kind: noop, params: {after: 2026-02-27}}\n")
    assert load_graph(path).stages[0].params == {"after": "2026-02-27"}


NODE_SECRETS = InMemorySecrets(
    {"secret://S3_KEY": "s3-secret", "secret://TS": "ts-secret", "secret://TOKEN": "t"}
)


def test_node_environment_resolves_secrets_into_secret_env(tmp_path: Path) -> None:
    config = UserConfig.load(
        _write(
            tmp_path,
            "store: {kind: memory, token: secret://TOKEN}\nbackend: {kind: fake, name: lab}\n"
            "node:\n  env: {REGION: eu, AWS_SECRET_ACCESS_KEY: secret://S3_KEY, TS: secret://TS}\n",
        )
    )
    environment = config.node_environment(NODE_SECRETS)
    assert environment.env == {"REGION": "eu"}
    secret_env = {k: v.get_secret_value() for k, v in environment.secret_env.items()}
    assert json.loads(secret_env.pop(STORE_ENV)) == {"kind": "memory", "token": "t"}
    assert secret_env == {"AWS_SECRET_ACCESS_KEY": "s3-secret", "TS": "ts-secret"}


BASE = "store: {kind: memory}\nbackend: {kind: fake, name: lab}\n"


def _node_section(environment: NodeEnvironment, variable: str) -> JsonValue:
    return json.loads(environment.secret_env[variable].get_secret_value())


def test_node_overlays_change_the_store_and_tracker_for_nodes(tmp_path: Path) -> None:
    config = UserConfig.load(
        _write(
            tmp_path,
            "store: {kind: memory, token: secret://TOKEN}\nbackend: {kind: fake, name: lab}\n"
            "tracker: {kind: record}\n"
            "node: {store: {token: null}, tracker: {token: secret://TOKEN}}\n",
        )
    )
    environment = config.node_environment(NODE_SECRETS)
    assert _node_section(environment, STORE_ENV) == {"kind": "memory"}
    assert _node_section(environment, TRACKER_ENV) == {"kind": "record", "token": "t"}


@pytest.mark.parametrize(
    ("node", "message"),
    [
        ("{store: {kind: other}}", "cannot change the plugin kind"),
        ("{tracker: {token: secret://TOKEN}}", "tracker section, which is not set"),
        ("{env: {TS_AUTHKEY: secret://TS}}", "TS_AUTHKEY are set by distillery itself"),
        ("{mesh: {auth_key: tskey-auth-0123}}", "not a secret reference"),
    ],
)
def test_invalid_node_sections_are_refused(tmp_path: Path, node: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        UserConfig.load(_write(tmp_path, f"{BASE}node: {node}\n"))


def test_mesh_nodes_get_the_auth_key_and_the_proxy(tmp_path: Path) -> None:
    config = UserConfig.load(_write(tmp_path, f"{BASE}node: {{mesh: {{auth_key: secret://TS}}}}\n"))
    environment = config.node_environment(NODE_SECRETS)
    assert environment.env == {MESH_PROXY_ENV: MESH_PROXY}
    assert environment.secret_env[MESH_AUTH_KEY_ENV].get_secret_value() == "ts-secret"
    assert config.make_backend(NODE_SECRETS).capabilities.joins_mesh


def test_a_mesh_needs_a_backend_whose_nodes_join_it(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "store: {kind: memory}\nbackend: {kind: fake, name: lab, joins_mesh: false}\n"
        "node: {mesh: {auth_key: secret://TS}}\n",
    )
    with pytest.raises(ConfigError, match="nodes of the 'fake' backend cannot join"):
        UserConfig.load(path).make_backend(NODE_SECRETS)


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ("{TS: tskey-auth-0123456789abcdefghij}", "node env: secret values in TS"),
        ("{TS: secret://MISSING}", "node env TS: secret://MISSING"),
    ],
)
def test_node_env_needs_resolvable_references(tmp_path: Path, env: str, message: str) -> None:
    config = UserConfig.load(
        _write(
            tmp_path,
            f"store: {{kind: memory}}\nbackend: {{kind: fake, name: lab}}\nnode: {{env: {env}}}\n",
        )
    )
    with pytest.raises(ConfigError, match=message):
        config.node_environment(NODE_SECRETS)


def test_nodes_build_their_store_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    section = json.dumps({"kind": "memory", "token": "resolved"})
    assert isinstance(store_from_env({STORE_ENV: section}), InMemoryStore)
    monkeypatch.setenv(STORE_ENV, section)
    assert isinstance(node_store(), InMemoryStore)
    monkeypatch.delenv(STORE_ENV)
    with pytest.raises(LookupError, match="DISTILLERY_STORE is not set"):
        node_store()


@pytest.mark.parametrize(
    ("environ", "message"),
    [({}, "DISTILLERY_STORE is not set"), ({STORE_ENV: "[]"}, "DISTILLERY_STORE is invalid")],
)
def test_nodes_without_a_store_environment(environ: dict[str, str], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        store_from_env(environ)


def test_notifiers_are_built_with_their_event_filters(tmp_path: Path) -> None:
    config = UserConfig.load(
        _write(
            tmp_path,
            "store: {kind: memory}\nbackend: {kind: fake, name: lab}\nnotifiers:\n"
            "  - {kind: record}\n"
            "  - {kind: record, events: all}\n"
            "  - {kind: record, events: [run_failed, stage_stalled], token: secret://TOKEN}\n",
        )
    )
    notifiers = config.make_notifiers(NODE_SECRETS)
    assert [n.name for n in notifiers] == ["record"] * 3
    assert all(isinstance(n.notifier, RecordingNotifier) for n in notifiers)
    assert [n.events for n in notifiers] == [
        DEFAULT_NOTIFIED,
        None,
        frozenset({"run_failed", "stage_stalled"}),
    ]


def test_notifiers_default_to_none(tmp_path: Path) -> None:
    config = UserConfig.load(
        _write(tmp_path, "store: {kind: memory}\nbackend: {kind: fake, name: lab}\n")
    )
    assert config.make_notifiers(NODE_SECRETS) == []


def test_unknown_notifier_events_are_refused(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "store: {kind: memory}\nbackend: {kind: fake, name: lab}\n"
        "notifiers: [{kind: record, events: [run_exploded]}]\n",
    )
    with pytest.raises(ConfigError, match=r"unknown events \['run_exploded'\]"):
        UserConfig.load(path)


def test_the_tracker_is_optional(tmp_path: Path) -> None:
    config = UserConfig.load(
        _write(tmp_path, "store: {kind: memory}\nbackend: {kind: fake, name: lab}\n")
    )
    assert config.make_tracker(NODE_SECRETS) is None
    assert TRACKER_ENV not in config.node_environment(NODE_SECRETS).secret_env
    assert tracker_from_env({}) is None


def test_nodes_get_the_tracker(tmp_path: Path) -> None:
    config = UserConfig.load(
        _write(tmp_path, f"{BASE}tracker: {{kind: record, token: secret://TOKEN}}\n")
    )
    assert isinstance(config.make_tracker(NODE_SECRETS), RecordingTracker)
    tracker = config.node_environment(NODE_SECRETS).secret_env[TRACKER_ENV]
    assert json.loads(tracker.get_secret_value()) == {"kind": "record", "token": "t"}
    assert isinstance(tracker_from_env({TRACKER_ENV: tracker.get_secret_value()}), RecordingTracker)


def test_an_invalid_tracker_environment_is_refused() -> None:
    with pytest.raises(ConfigError, match="DISTILLERY_TRACKER is invalid"):
        tracker_from_env({TRACKER_ENV: "[]"})
