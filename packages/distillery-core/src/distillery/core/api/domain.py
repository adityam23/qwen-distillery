"""The DomainPack interface: what a domain provides to the platform (ADR-0005, ADR-0044).

A pack has only eval suites for now; the other members of ADR-0005's sketch are added with
their first consumer. Every implementation must pass the conformance suite in
``distillery.core.testing.contracts.domain``.
"""

from collections.abc import Sequence
from typing import Protocol

from distillery.core.api.eval import EvalSuite


class DomainPack(Protocol):
    """One domain's problems and how to judge answers to them, configured by its plugin's
    settings."""

    def suite_names(self) -> Sequence[str]:
        """The names of the domain's eval suites, known without fetching any of them, so the
        planner can check a stage's suite before the run spends anything."""
        ...

    def eval_suite(self, name: str) -> EvalSuite:
        """The eval suite ``name``. Raises ``KeyError`` for a name not in ``suite_names``."""
        ...
