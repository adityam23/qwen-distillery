"""KeyringSecrets over an in-memory keyring backend."""

from pathlib import Path

import pytest
from keyring.backend import KeyringBackend
from keyring.errors import KeyringError, NoKeyringError
from pydantic import SecretStr

from distillery.core.api import SecretError, SecretNotFoundError, SecretRef
from distillery.secrets.keyring import KeyringSecrets, KeyringSettings

REF = SecretRef(name="RUNPOD_API_KEY")


class _MemoryKeyring(KeyringBackend):
    priority = 1  # pyright: ignore[reportAssignmentType]

    def __init__(self) -> None:
        super().__init__()
        self.items: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.items.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.items[service, username] = password

    def delete_password(self, service: str, username: str) -> None:
        del self.items[service, username]


class _BrokenKeyring(_MemoryKeyring):
    def get_password(self, service: str, username: str) -> str | None:  # noqa: ARG002
        raise NoKeyringError("no backend")

    def set_password(self, service: str, username: str, password: str) -> None:  # noqa: ARG002
        raise KeyringError("locked")


@pytest.fixture
def backend() -> _MemoryKeyring:
    return _MemoryKeyring()


def _env_file(tmp_path: Path, text: str) -> Path:
    path = tmp_path / ".env"
    path.write_text(text)
    return path


def test_put_then_get_uses_service_and_name(backend: _MemoryKeyring) -> None:
    secrets = KeyringSecrets(KeyringSettings(), backend)
    secrets.put(REF, SecretStr("rpa_x"))
    assert backend.items == {("distillery", "RUNPOD_API_KEY"): "rpa_x"}
    assert secrets.get(REF).get_secret_value() == "rpa_x"


def test_keyring_wins_over_the_env_file(backend: _MemoryKeyring, tmp_path: Path) -> None:
    backend.items["lab", "RUNPOD_API_KEY"] = "from-keyring"
    settings = KeyringSettings(service="lab", env_file=_env_file(tmp_path, "RUNPOD_API_KEY=env\n"))
    assert KeyringSecrets(settings, backend).get(REF).get_secret_value() == "from-keyring"


def test_env_file_fills_in_what_the_keyring_lacks(backend: _MemoryKeyring, tmp_path: Path) -> None:
    settings = KeyringSettings(env_file=_env_file(tmp_path, 'RUNPOD_API_KEY="from-env"\n'))
    assert KeyringSecrets(settings, backend).get(REF).get_secret_value() == "from-env"


def test_env_file_is_used_when_there_is_no_keyring(tmp_path: Path) -> None:
    settings = KeyringSettings(env_file=_env_file(tmp_path, "RUNPOD_API_KEY=from-env\n"))
    assert KeyringSecrets(settings, _BrokenKeyring()).get(REF).get_secret_value() == "from-env"


def test_missing_secret_says_how_to_store_it(backend: _MemoryKeyring, tmp_path: Path) -> None:
    with pytest.raises(SecretNotFoundError, match=r"keyring set distillery RUNPOD_API_KEY`$"):
        KeyringSecrets(KeyringSettings(), backend).get(REF)
    settings = KeyringSettings(env_file=_env_file(tmp_path, "OTHER=1\n"))
    with pytest.raises(SecretNotFoundError, match=r"or add RUNPOD_API_KEY=\.\.\. to .*\.env"):
        KeyringSecrets(settings, backend).get(REF)


def test_unavailable_keyring_without_fallback_is_an_error() -> None:
    secrets = KeyringSecrets(KeyringSettings(), _BrokenKeyring())
    with pytest.raises(SecretError, match="keyring is unavailable"):
        secrets.get(REF)
    with pytest.raises(SecretError, match="cannot store secret://RUNPOD_API_KEY"):
        secrets.put(REF, SecretStr("x"))


def test_missing_env_file_is_an_error(backend: _MemoryKeyring, tmp_path: Path) -> None:
    settings = KeyringSettings(env_file=tmp_path / "absent.env")
    with pytest.raises(SecretError, match="does not exist"):
        KeyringSecrets(settings, backend).get(REF)


def test_env_file_path_expands_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    settings = KeyringSettings.model_validate({"env_file": "~/.env"})
    assert settings.env_file == tmp_path / ".env"
