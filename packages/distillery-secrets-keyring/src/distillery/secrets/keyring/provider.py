"""``SecretProvider`` over the OS keyring, through the ``keyring`` library (ADR-0019).

``secret://NAME`` is the keyring item of service ``settings.service`` and username ``NAME``,
which is what ``keyring set distillery NAME`` stores. On Linux the library uses the Secret
Service (GNOME Keyring, KWallet, oo7). A value the keyring does not have is looked up as
``NAME`` in the optional ``.env`` file. Values are only ever written to the keyring.
"""

from pathlib import Path

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, SecretStr, field_validator

import keyring
from distillery.core.api.secrets import SecretError, SecretNotFoundError, SecretRef
from keyring.backend import KeyringBackend
from keyring.errors import KeyringError


class KeyringSettings(BaseModel):
    """The ``secrets:`` section of the user config for ``kind: keyring``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    service: str = "distillery"
    """The keyring service all of distillery's secrets are stored under."""
    env_file: Path | None = None
    """A ``.env`` file read for the secrets the keyring does not have."""

    @field_validator("env_file")
    @classmethod
    def _expand_user(cls, path: Path | None) -> Path | None:
        return None if path is None else path.expanduser()


class KeyringSecrets:
    def __init__(self, settings: KeyringSettings, backend: KeyringBackend | None = None) -> None:
        self._settings = settings
        self._backend = backend or keyring.get_keyring()

    def put(self, ref: SecretRef, value: SecretStr) -> None:
        try:
            # keyring wraps set_password in an untyped decorator.
            self._backend.set_password(  # pyright: ignore[reportUnknownMemberType]
                self._settings.service, ref.name, value.get_secret_value()
            )
        except KeyringError as error:
            raise SecretError(f"cannot store {ref} in the keyring: {error}") from None

    def get(self, ref: SecretRef) -> SecretStr:
        try:
            value = self._backend.get_password(self._settings.service, ref.name)
        except KeyringError as error:
            # No usable keyring (a container, a locked session): the .env file may still have it.
            unavailable: KeyringError | None = error
            value = None
        else:
            unavailable = None
        if value is None:
            value = self._from_env_file(ref)
        if value is not None:
            return SecretStr(value)
        if unavailable is not None:
            raise SecretError(f"cannot read {ref}: the keyring is unavailable ({unavailable})")
        raise SecretNotFoundError(f"no value for {ref}: {self._how_to_store(ref)}")

    def _from_env_file(self, ref: SecretRef) -> str | None:
        path = self._settings.env_file
        if path is None:
            return None
        if not path.is_file():
            raise SecretError(f"the env_file {path} does not exist")
        return dotenv_values(path).get(ref.name) or None

    def _how_to_store(self, ref: SecretRef) -> str:
        hint = f"store it with `keyring set {self._settings.service} {ref.name}`"
        if self._settings.env_file is not None:
            hint += f" or add {ref.name}=... to {self._settings.env_file}"
        return hint
