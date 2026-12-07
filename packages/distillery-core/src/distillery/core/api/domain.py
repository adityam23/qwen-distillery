"""The DomainPack interface: what a domain provides to the platform (ADR-0005, ADR-0044).

A pack has only eval suites for now; the other members of ADR-0005's sketch are added with
their first consumer. Every implementation must pass the conformance suite in
``distillery.core.testing.contracts.domain``.
"""

from collections.abc import Mapping
from typing import Protocol

from distillery.core.api.eval import EvalSuite


class DomainPack(Protocol):
    """One domain's problems and how to judge answers to them, configured by its plugin's
    settings."""

    def eval_suites(self) -> Mapping[str, EvalSuite]:
        """The domain's eval suites by name."""
        ...
