import sys
import types
from importlib.metadata import EntryPoint, EntryPoints
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict, SecretStr

from distillery.core.api import Plugin, PluginGroup, StageKind, StageName
from distillery.core.config import ConfigError, UserConfig, default_config_path, load_graph
from distillery.core.plugins import UnknownPluginError, load_plugin
from distillery.core.testing import FakeBackend, InMemorySecrets, InMemoryStore

_MODULE = "fake_distillery_plugins"


class _MemoryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _FakeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    token: SecretStr | None = None


class _SecretsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    values: dict[str, str] = {}


@pytest.fixture(autouse=True)
def fake_plugins(monkeypatch: pytest.MonkeyPatch) -> None:
    """Entry points for a ``keyring`` secret provider, a ``memory`` store, a ``fake`` backend and
    one that is not a Plugin."""
    module = types.ModuleType(_MODULE)
    module.__dict__.update(
        SECRETS=Plugin(_SecretsConfig, lambda c: InMemorySecrets(c.values)),
        STORE=Plugin(_MemoryConfig, lambda _: InMemoryStore()),
        BACKEND=Plugin(_FakeConfig, lambda c: FakeBackend(name=c.name)),
        BROKEN=object(),
    )
    monkeypatch.setitem(sys.modules, _MODULE, module)
    found = [
        EntryPoint("keyring", f"{_MODULE}:SECRETS", PluginGroup.SECRETS.value),
        EntryPoint("memory", f"{_MODULE}:STORE", PluginGroup.STORES.value),
        EntryPoint("fake", f"{_MODULE}:BACKEND", PluginGroup.BACKENDS.value),
        EntryPoint("broken", f"{_MODULE}:BROKEN", PluginGroup.BACKENDS.value),
    ]

    def entry_points(group: str) -> EntryPoints:
        return EntryPoints(ep for ep in found if ep.group == group)

    monkeypatch.setattr("distillery.core.plugins.entry_points", entry_points)


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "file.yaml"
    path.write_text(text)
    return path


def test_config_builds_plugins_from_their_sections(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "store: {kind: memory}\nbackend: {kind: fake, name: lab}\nnode_image: img@sha256:1\n",
    )
    config = UserConfig.load(path)
    assert config.node_image == "img@sha256:1"
    assert isinstance(config.make_store(), InMemoryStore)
    backend = config.make_backend()
    assert isinstance(backend, FakeBackend)
    assert backend.name == "lab"


def test_plugin_settings_are_checked_by_the_plugin(tmp_path: Path) -> None:
    config = UserConfig.load(_write(tmp_path, "store: {kind: memory}\nbackend: {kind: fake}\n"))
    with pytest.raises(ConfigError, match="invalid 'fake' settings"):
        config.make_backend()


def test_secret_refs_are_resolved_through_the_configured_provider(tmp_path: Path) -> None:
    config = UserConfig.load(
        _write(
            tmp_path,
            "secrets: {kind: keyring, values: {'secret://LAB': resolved}}\n"
            "store: {kind: memory}\nbackend: {kind: fake, name: secret://LAB}\n",
        )
    )
    assert config.make_backend().name == "resolved"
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
        config.make_backend()


@pytest.mark.parametrize(
    ("backend", "where"),
    [
        ("{kind: fake, name: x, token: hunter2}", "token"),
        ("{kind: fake, name: rpa_0123456789ABCDEFGHIJ}", "name"),
    ],
)
def test_plaintext_secrets_are_refused(tmp_path: Path, backend: str, where: str) -> None:
    config = UserConfig.load(_write(tmp_path, f"store: {{kind: memory}}\nbackend: {backend}\n"))
    with pytest.raises(ConfigError, match=rf"hold secret values in {where}: .*secret://NAME"):
        config.make_backend()


def test_unknown_plugin_names_the_installed_ones() -> None:
    with pytest.raises(UnknownPluginError, match=r"'nope' \(available: broken, fake\)"):
        load_plugin(PluginGroup.BACKENDS, "nope")


def test_entry_point_must_name_a_plugin() -> None:
    with pytest.raises(TypeError, match="is not a Plugin"):
        load_plugin(PluginGroup.BACKENDS, "broken")


def test_plugin_build_validates_settings() -> None:
    plugin = load_plugin(PluginGroup.BACKENDS, "fake")
    assert isinstance(plugin.build({"name": "x"}), FakeBackend)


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
    assert second.needs == (StageName("first"),)
    assert first.params == {"steps": 3}
