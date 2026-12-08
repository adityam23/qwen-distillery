"""In-memory SecretProvider."""

from collections.abc import Mapping

from distillery.core.api.secrets import EnvironmentSecrets, SecretRef


class InMemorySecrets(EnvironmentSecrets):
    """Secrets given as ``{"secret://NAME": "value"}``."""

    def __init__(self, values: Mapping[str, str] | None = None) -> None:
        super().__init__({SecretRef.parse(k).name: v for k, v in (values or {}).items()})
