"""KeyringSecrets against the OS keyring of this machine."""

import contextlib
import uuid

import keyring
import pytest
from keyring.errors import KeyringError
from pydantic import SecretStr

from distillery.core.api import SecretError, SecretRef
from distillery.secrets.keyring import KeyringSecrets, KeyringSettings

pytestmark = pytest.mark.integration


def test_round_trip_through_the_os_keyring() -> None:
    backend = keyring.get_keyring()
    settings = KeyringSettings(service=f"distillery-test-{uuid.uuid4().hex}")
    ref = SecretRef(name="THROWAWAY")
    secrets = KeyringSecrets(settings)
    try:
        secrets.put(ref, SecretStr("throwaway"))
    except SecretError as error:
        pytest.skip(f"no usable OS keyring: {error}")
    try:
        assert secrets.get(ref).get_secret_value() == "throwaway"
    finally:
        with contextlib.suppress(KeyringError):
            backend.delete_password(settings.service, ref.name)
