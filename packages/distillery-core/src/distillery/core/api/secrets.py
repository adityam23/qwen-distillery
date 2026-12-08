"""Secret references and the SecretProvider interface (ADR-0005, ADR-0006, ADR-0019).

Config files never hold secret values, only references such as ``secret://RUNPOD_API_KEY``. The
core resolves them through the configured ``SecretProvider`` before a plugin sees its settings,
so plugins type such fields as ``SecretStr`` and never handle references themselves.

ADR-0005 sketches one ``SecretProvider`` that also issues and revokes run identities. Only a
remote provider such as Infisical can do that, so the run identity half becomes a separate
interface, added with the Infisical provider; a local provider is not forced to stub it out.
"""

import re
from collections.abc import Mapping
from typing import Final, Protocol, Self

from pydantic import Field, JsonValue, SecretStr

from distillery.core.api._model import ApiModel

SECRET_SCHEME: Final = "secret://"
SECRET_NAME_PATTERN: Final = r"^[A-Za-z0-9][A-Za-z0-9_.-]*$"


class SecretError(Exception):
    """Base class of secret errors."""


class SecretNotFoundError(SecretError):
    """No value is stored for the reference."""


class SecretRef(ApiModel):
    """Names a secret: ``secret://NAME`` (ADR-0006)."""

    name: str = Field(pattern=SECRET_NAME_PATTERN)

    @classmethod
    def parse(cls, text: str) -> Self:
        name = text.removeprefix(SECRET_SCHEME)
        if name == text or re.match(SECRET_NAME_PATTERN, name) is None:
            raise ValueError(f"not a secret reference: {text!r} (expected secret://NAME)")
        return cls(name=name)

    def __str__(self) -> str:
        return f"{SECRET_SCHEME}{self.name}"


class SecretProvider(Protocol):
    """Where secret values are read. Users store them with the provider's own tools, such as
    ``keyring set``; distillery only reads them."""

    def get(self, ref: SecretRef) -> SecretStr:
        """The value of ``ref``. Raises ``SecretNotFoundError`` if none is stored."""
        ...


class EnvironmentSecrets:
    """Secrets held in environment variables, each named after its secret: ``secret://HF_TOKEN``
    is the variable ``HF_TOKEN``. A stage process reads the secrets its params reference this way,
    from the variables the config's ``node.env`` gives every node."""

    def __init__(self, environ: Mapping[str, str]) -> None:
        self._environ = environ

    def get(self, ref: SecretRef) -> SecretStr:
        value = self._environ.get(ref.name)
        if value is None:
            raise SecretNotFoundError(str(ref))
        return SecretStr(value)


def resolve_secrets(value: JsonValue, provider: SecretProvider) -> JsonValue:
    """``value`` with every string that is a ``secret://`` reference replaced by its value."""
    if isinstance(value, str) and value.startswith(SECRET_SCHEME):
        return provider.get(SecretRef.parse(value)).get_secret_value()
    if isinstance(value, dict):
        return {k: resolve_secrets(v, provider) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve_secrets(v, provider) for v in value]
    return value
