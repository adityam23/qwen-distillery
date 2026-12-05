"""KeyringSecrets against the OS keyring of this machine, under a throwaway service."""

import contextlib
import uuid
from collections.abc import Iterator

import keyring
import pytest
from keyring.errors import KeyringError
from pydantic import SecretStr

from distillery.core.api import SecretError, SecretProvider, SecretRef
from distillery.core.testing.contracts import SecretProviderContract
from distillery.secrets.keyring import KeyringSecrets, KeyringSettings

pytestmark = pytest.mark.integration


class TestOsKeyring(SecretProviderContract):
    @pytest.fixture
    def secrets(self, names: tuple[SecretRef, SecretRef]) -> Iterator[SecretProvider]:
        backend = keyring.get_keyring()
        service = f"distillery-test-{uuid.uuid4().hex}"
        secrets = KeyringSecrets(KeyringSettings(service=service), backend)
        probe = SecretRef(name="PROBE")
        try:
            secrets.put(probe, SecretStr("probe"))
        except SecretError as error:
            pytest.skip(f"no usable OS keyring: {error}")
        try:
            yield secrets
        finally:
            for ref in (probe, *names):
                with contextlib.suppress(KeyringError):
                    backend.delete_password(service, ref.name)
