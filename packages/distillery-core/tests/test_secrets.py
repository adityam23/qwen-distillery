import pytest
from pydantic import BaseModel, JsonValue, SecretStr

from distillery.core.api import EnvironmentSecrets, SecretRef, resolve_secrets
from distillery.core.secrets import plaintext_secrets
from distillery.core.testing import InMemorySecrets
from distillery.core.testing.contracts import Holding, SecretProviderContract


class TestInMemorySecrets(SecretProviderContract):
    @pytest.fixture
    def holding(self) -> Holding:
        return lambda values: InMemorySecrets({f"secret://{name}": v for name, v in values.items()})


class TestEnvironmentSecrets(SecretProviderContract):
    @pytest.fixture
    def holding(self) -> Holding:
        return EnvironmentSecrets


@pytest.mark.parametrize("name", ["RUNPOD_API_KEY", "hf-token", "r2.access_key", "9"])
def test_refs_parse_and_print_back(name: str) -> None:
    ref = SecretRef.parse(f"secret://{name}")
    assert ref.name == name
    assert str(ref) == f"secret://{name}"


@pytest.mark.parametrize(
    "text", ["RUNPOD_API_KEY", "secret://", "secret://a/b", "secret://-x", "secrets://A"]
)
def test_malformed_refs_are_rejected(text: str) -> None:
    with pytest.raises(ValueError, match="not a secret reference"):
        SecretRef.parse(text)


def test_resolve_replaces_refs_anywhere_in_settings() -> None:
    secrets = InMemorySecrets({"secret://A": "1", "secret://B": "2"})
    settings: JsonValue = {"key": "secret://A", "nested": {"list": ["plain", "secret://B"]}, "n": 3}
    assert resolve_secrets(settings, secrets) == {
        "key": "1",
        "nested": {"list": ["plain", "2"]},
        "n": 3,
    }


def test_secret_values_do_not_show_in_reprs() -> None:
    value = InMemorySecrets({"secret://A": "hunter2"}).get(SecretRef(name="A"))
    assert "hunter2" not in repr(value)


class _Settings(BaseModel):
    api_key: SecretStr
    token: SecretStr | None = None
    endpoint: str = ""


@pytest.mark.parametrize(
    "credential",
    [
        "sk-or-v1-0123456789abcdefghij",
        "rpa_0123456789ABCDEFGHIJ",
        "hf_0123456789abcdefghijkl",
        "tskey-auth-0123456789abcdef",
        "ghp_0123456789abcdefghijkl",
        "AKIAIOSFODNN7EXAMPLE",
    ],
)
def test_known_key_prefixes_are_found_in_any_setting(credential: str) -> None:
    settings: dict[str, JsonValue] = {"api_key": "secret://A", "extra": {"list": [credential]}}
    assert plaintext_secrets(settings, _Settings) == ["extra.list[0]"]


def test_secret_fields_must_hold_references() -> None:
    settings: dict[str, JsonValue] = {"api_key": "hunter2", "token": "secret://T"}
    assert plaintext_secrets(settings, _Settings) == ["api_key"]
    settings = {"api_key": "rpa_0123456789ABCDEFGHIJ", "token": "pa55"}
    assert plaintext_secrets(settings, _Settings) == ["api_key", "token"]


class _Outer(BaseModel):
    inner: _Settings | None = None
    name: str = ""


def test_secret_fields_of_nested_models_must_hold_references() -> None:
    settings: dict[str, JsonValue] = {"inner": {"api_key": "hunter2"}, "name": "x"}
    assert plaintext_secrets(settings, _Outer) == ["inner.api_key"]
    assert plaintext_secrets({"inner": {"api_key": "secret://A"}}, _Outer) == []
    assert plaintext_secrets({"inner": None}, _Outer) == []


def test_ordinary_settings_pass() -> None:
    settings: dict[str, JsonValue] = {
        "api_key": "secret://A",
        "endpoint": "https://s3.example.com",
        "image": "ghcr.io/x/y@sha256:" + "a" * 64,
        "skip": "sk-short",
    }
    assert plaintext_secrets(settings, _Settings) == []
