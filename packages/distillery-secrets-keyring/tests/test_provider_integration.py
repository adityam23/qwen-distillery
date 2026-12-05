"""KeyringSecrets against the OS keyring of this machine, under a throwaway service."""

import contextlib
import uuid
from collections.abc import Iterator, Mapping

import keyring
import pytest
from keyring.errors import KeyringError

from distillery.core.api import SecretProvider, SecretRef
from distillery.core.testing.contracts import Holding, SecretProviderContract
from distillery.secrets.keyring import KeyringSecrets, KeyringSettings

pytestmark = pytest.mark.integration


class TestOsKeyring(SecretProviderContract):
    @pytest.fixture
    def holding(self, names: tuple[SecretRef, SecretRef]) -> Iterator[Holding]:
        backend = keyring.get_keyring()
        service = f"distillery-test-{uuid.uuid4().hex}"

        def holding(values: Mapping[str, str]) -> SecretProvider:
            for name, value in values.items():
                try:
                    # keyring wraps set_password in an untyped decorator.
                    backend.set_password(service, name, value)  # pyright: ignore[reportUnknownMemberType]
                except KeyringError as error:
                    pytest.skip(f"no usable OS keyring: {error}")
            return KeyringSecrets(KeyringSettings(service=service), backend)

        try:
            yield holding
        finally:
            for ref in names:
                with contextlib.suppress(KeyringError):
                    backend.delete_password(service, ref.name)
