"""Conformance suite for ``DomainPack`` (ADR-0005, ADR-0044).

Subclass ``DomainPackContract`` and provide ``pack``, the pack under test. Each of its eval
suites must pass ``EvalSuiteContract`` in its own tests.
"""

import pytest

from distillery.core.api.domain import DomainPack


class DomainPackContract:
    """Behaviour every DomainPack must show."""

    def test_names_at_least_one_eval_suite_with_problems(self, pack: DomainPack) -> None:
        names = pack.suite_names()
        assert names
        assert all(name and pack.eval_suite(name).problems() for name in names)

    def test_refuses_a_suite_it_does_not_name(self, pack: DomainPack) -> None:
        with pytest.raises(KeyError):
            pack.eval_suite("no such suite")
