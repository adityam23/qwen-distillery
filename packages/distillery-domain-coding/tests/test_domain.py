from collections.abc import Sequence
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
from distillery.domains.coding.testing import FIXED, sample_set

SETTINGS = CodingDomainSettings(repository="owner/set", revision="c" * 40)


class _Hub:
    """Downloads from a set already on disk, recording the patterns asked for."""

    def __init__(self, root: Path) -> None:
        sample_set(root)
        self.root = root
        self.asked: list[list[str]] = []

    def download(self, settings: CodingDomainSettings, patterns: Sequence[str]) -> Path:
        assert settings == SETTINGS
        self.asked.append(list(patterns))
        return self.root


class TestCodingDomain(DomainPackContract):
    @pytest.fixture
    def pack(self, tmp_path: Path) -> DomainPack:
        return CodingDomain(SETTINGS, _Hub(tmp_path).download)


def test_downloads_the_tests_of_the_fixed_subset_only_once(tmp_path: Path) -> None:
    hub = _Hub(tmp_path)
    domain = CodingDomain(SETTINGS, hub.download)
    suites = domain.eval_suites()
    assert [problem.id for problem in suites[FIXED_SUITE].problems()] == list(FIXED)
    assert domain.eval_suites() is suites
    assert hub.asked == [
        ["subsets.json", "problems/*"],
        [f"tests/{problem}.jsonl.gz" for problem in FIXED],
    ]


def test_installs_the_coding_domain() -> None:
    check_entry_point(PluginGroup.DOMAINS, "coding", PLUGIN, SETTINGS.model_dump())
