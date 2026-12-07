"""Conformance suite for ``SecretProvider`` (ADR-0019).

Subclass ``SecretProviderContract`` and provide a ``holding`` fixture: a factory that stores the
given values, keyed by secret name, where the provider reads them, the way a user would, and
returns the provider.
Override ``names`` to keep runs apart on a shared provider.
"""

import uuid
from collections.abc import Callable, Mapping

import pytest

from distillery.core.api.secrets import SecretNotFoundError, SecretProvider, SecretRef

type Holding = Callable[[Mapping[str, str]], SecretProvider]
"""A provider that holds the given values and none of the other names the suite uses."""


class SecretProviderContract:
    """Behaviour every SecretProvider must show."""

    @pytest.fixture
    def names(self) -> tuple[SecretRef, SecretRef]:
        """Two names nothing else stores under."""
        tag = uuid.uuid4().hex[:12]
        return SecretRef(name=f"contract-{tag}-a"), SecretRef(name=f"contract-{tag}-b")

    def test_a_stored_value_is_read(
        self, holding: Holding, names: tuple[SecretRef, SecretRef]
    ) -> None:
        ref, _ = names
        assert holding({ref.name: "s3cret"}).get(ref).get_secret_value() == "s3cret"

    def test_a_missing_secret_raises_not_found(
        self, holding: Holding, names: tuple[SecretRef, SecretRef]
    ) -> None:
        first, second = names
        with pytest.raises(SecretNotFoundError):
            holding({first.name: "one"}).get(second)

    def test_names_are_kept_apart(
        self, holding: Holding, names: tuple[SecretRef, SecretRef]
    ) -> None:
        first, second = names
        secrets = holding({first.name: "one", second.name: "two"})
        assert secrets.get(first).get_secret_value() == "one"
        assert secrets.get(second).get_secret_value() == "two"
