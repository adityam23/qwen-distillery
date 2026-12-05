"""KeyringSecrets over an in-memory keyring backend."""

from collections.abc import Mapping
from pathlib import Path

import pytest

from distillery.core.api import (
    PluginGroup,
    SecretError,
    SecretNotFoundError,
    SecretProvider,
    SecretRef,
)
from distillery.core.testing import check_entry_point
from distillery.core.testing.contracts import Holding, SecretProviderContract
from distillery.secrets.keyring import PLUGIN, KeyringSecrets, KeyringSettings
from distillery.secrets.keyring.testing import BrokenKeyring, MemoryKeyring

REF = SecretRef(name="RUNPOD_API_KEY")


@pytest.fixture
def backend() -> MemoryKeyring:
    return MemoryKeyring()


class TestKeyringContract(SecretProviderContract):
    @pytest.fixture
    def holding(self, backend: MemoryKeyring) -> Holding:
        def holding(values: Mapping[str, str]) -> SecretProvider:
            backend.items.update({("distillery", name): value for name, value in values.items()})
            return KeyringSecrets(KeyringSettings(), backend)

        return holding


def _env_file(tmp_path: Path, text: str) -> Path:
    path = tmp_path / ".env"
    path.write_text(text)
    return path


def test_get_reads_the_item_of_the_service_and_name(backend: MemoryKeyring) -> None:
    backend.items["distillery", "RUNPOD_API_KEY"] = "rpa_x"
    assert KeyringSecrets(KeyringSettings(), backend).get(REF).get_secret_value() == "rpa_x"


def test_keyring_wins_over_the_env_file(backend: MemoryKeyring, tmp_path: Path) -> None:
    backend.items["lab", "RUNPOD_API_KEY"] = "from-keyring"
    settings = KeyringSettings(service="lab", env_file=_env_file(tmp_path, "RUNPOD_API_KEY=env\n"))
    assert KeyringSecrets(settings, backend).get(REF).get_secret_value() == "from-keyring"


def test_env_file_fills_in_what_the_keyring_lacks(backend: MemoryKeyring, tmp_path: Path) -> None:
    settings = KeyringSettings(env_file=_env_file(tmp_path, 'RUNPOD_API_KEY="from-env"\n'))
    assert KeyringSecrets(settings, backend).get(REF).get_secret_value() == "from-env"


def test_env_file_is_used_when_there_is_no_keyring(tmp_path: Path) -> None:
    settings = KeyringSettings(env_file=_env_file(tmp_path, "RUNPOD_API_KEY=from-env\n"))
    assert KeyringSecrets(settings, BrokenKeyring()).get(REF).get_secret_value() == "from-env"


def test_missing_secret_says_how_to_store_it(backend: MemoryKeyring, tmp_path: Path) -> None:
    with pytest.raises(SecretNotFoundError, match=r"keyring set distillery RUNPOD_API_KEY`$"):
        KeyringSecrets(KeyringSettings(), backend).get(REF)
    settings = KeyringSettings(env_file=_env_file(tmp_path, "OTHER=1\n"))
    with pytest.raises(SecretNotFoundError, match=r"or add RUNPOD_API_KEY=\.\.\. to .*\.env"):
        KeyringSecrets(settings, backend).get(REF)


def test_unavailable_keyring_without_fallback_is_an_error() -> None:
    secrets = KeyringSecrets(KeyringSettings(), BrokenKeyring())
    with pytest.raises(SecretError, match="keyring is unavailable"):
        secrets.get(REF)


def test_missing_env_file_is_an_error(backend: MemoryKeyring, tmp_path: Path) -> None:
    settings = KeyringSettings(env_file=tmp_path / "absent.env")
    with pytest.raises(SecretError, match="does not exist"):
        KeyringSecrets(settings, backend).get(REF)


def test_env_file_path_expands_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    settings = KeyringSettings.model_validate({"env_file": "~/.env"})
    assert settings.env_file == tmp_path / ".env"


def test_the_keyring_entry_point_builds_a_provider() -> None:
    check_entry_point(PluginGroup.SECRETS, "keyring", PLUGIN, {})
