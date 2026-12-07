"""Conformance suite for ``DomainPack`` (ADR-0005, ADR-0044).

Subclass ``DomainPackContract`` and provide ``pack``, the pack under test. Each of its eval
suites must pass ``EvalSuiteContract`` in its own tests.
"""

from distillery.core.api.domain import DomainPack


class DomainPackContract:
    """Behaviour every DomainPack must show."""

    def test_names_at_least_one_eval_suite_with_problems(self, pack: DomainPack) -> None:
        suites = pack.eval_suites()
        assert suites
        assert all(name and suite.problems() for name, suite in suites.items())
