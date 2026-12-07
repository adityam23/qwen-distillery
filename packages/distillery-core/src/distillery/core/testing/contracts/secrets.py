"""Conformance suite for ``SecretProvider`` (ADR-0019).

Subclass ``SecretProviderContract`` and provide a ``secrets`` fixture: a provider that holds
none of the names the suite uses. Override ``names`` to keep runs apart on a shared provider.
"""

import uuid

import pytest
from pydantic import SecretStr

from distillery.core.api.secrets import SecretNotFoundError, SecretProvider, SecretRef


class SecretProviderContract:
    """Behaviour every SecretProvider must show."""

    @pytest.fixture
    def names(self) -> tuple[SecretRef, SecretRef]:
        """Two names nothing else stores under."""
        tag = uuid.uuid4().hex[:12]
        return SecretRef(name=f"contract-{tag}-a"), SecretRef(name=f"contract-{tag}-b")

    def test_a_stored_value_is_read_back(
        self, secrets: SecretProvider, names: tuple[SecretRef, SecretRef]
    ) -> None:
        ref, _ = names
        secrets.put(ref, SecretStr("s3cret"))
        assert secrets.get(ref).get_secret_value() == "s3cret"

    def test_put_replaces_the_value(
        self, secrets: SecretProvider, names: tuple[SecretRef, SecretRef]
    ) -> None:
        ref, _ = names
        secrets.put(ref, SecretStr("old"))
        secrets.put(ref, SecretStr("new"))
        assert secrets.get(ref).get_secret_value() == "new"

    def test_a_missing_secret_raises_not_found(
        self, secrets: SecretProvider, names: tuple[SecretRef, SecretRef]
    ) -> None:
        ref, _ = names
        with pytest.raises(SecretNotFoundError):
            secrets.get(ref)

    def test_names_are_kept_apart(
        self, secrets: SecretProvider, names: tuple[SecretRef, SecretRef]
    ) -> None:
        first, second = names
        secrets.put(first, SecretStr("one"))
        secrets.put(second, SecretStr("two"))
        assert secrets.get(first).get_secret_value() == "one"
        assert secrets.get(second).get_secret_value() == "two"
