"""In-memory SecretProvider."""

from collections.abc import Mapping

from pydantic import SecretStr

from distillery.core.api.secrets import SecretNotFoundError, SecretRef


class InMemorySecrets:
    """Secrets given as ``{"secret://NAME": "value"}``."""

    def __init__(self, values: Mapping[str, str] | None = None) -> None:
        self._values = {SecretRef.parse(k): SecretStr(v) for k, v in (values or {}).items()}

    def put(self, ref: SecretRef, value: SecretStr) -> None:
        self._values[ref] = value

    def get(self, ref: SecretRef) -> SecretStr:
        try:
            return self._values[ref]
        except KeyError:
            raise SecretNotFoundError(str(ref)) from None
