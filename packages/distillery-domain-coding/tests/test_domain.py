from pathlib import Path

import pytest

from distillery.core.api import DomainPack, PluginGroup
from distillery.core.testing import check_entry_point
from distillery.core.testing.contracts import DomainPackContract
from distillery.domains.coding.domain import (
    FIXED_SUITE,
    PLUGIN,
    CodingDomain,
    CodingDomainSettings,
)
from distillery.domains.coding.testing import FIXED, LocalHub, sample_set

SETTINGS = CodingDomainSettings(repository="owner/set", revision="c" * 40)


def _hub(root: Path) -> LocalHub:
    sample_set(root)
    return LocalHub(root, SETTINGS)


class TestCodingDomain(DomainPackContract):
    @pytest.fixture
    def pack(self, tmp_path: Path) -> DomainPack:
        return CodingDomain(SETTINGS, _hub(tmp_path).download)


def test_downloads_the_tests_of_the_fixed_subset_on_first_use_only(tmp_path: Path) -> None:
    hub = _hub(tmp_path)
    domain = CodingDomain(SETTINGS, hub.download)
    assert domain.suite_names() == (FIXED_SUITE,)
    assert hub.asked == []
    suite = domain.eval_suite(FIXED_SUITE)
    assert [problem.id for problem in suite.problems()] == list(FIXED)
    assert domain.eval_suite(FIXED_SUITE) is suite
    assert hub.asked == [
        ["subsets.json", "problems/*"],
        [f"tests/{problem}.jsonl.gz" for problem in FIXED],
    ]


def test_installs_the_coding_domain() -> None:
    check_entry_point(PluginGroup.DOMAINS, "coding", PLUGIN, SETTINGS.model_dump())
