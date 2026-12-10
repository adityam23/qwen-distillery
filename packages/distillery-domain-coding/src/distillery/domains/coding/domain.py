"""The ``coding`` domain pack: the published coding eval set, at a fixed commit of its Hub
dataset (ADR-0042, ADR-0044, ADR-0049).

The set is downloaded on first use, with the tests of the fixed subset's problems only. The Hub
token comes from ``HF_TOKEN`` in the environment.
"""

from collections.abc import Callable, Sequence
from functools import cached_property
from pathlib import Path
from typing import Final

from pydantic import Field

from distillery.core.api import (
    HUB_COMMIT_PATTERN,
    HUB_REPOSITORY_PATTERN,
    EvalSuite,
    FrozenModel,
    Plugin,
)
from distillery.domains.coding.layout import SetFiles
from distillery.domains.coding.suite import CodingSuite

FIXED_SUITE: Final = "fixed"
"""The suite of the fixed subset, which baseline and final evals score."""


class CodingDomainSettings(FrozenModel):
    repository: str = Field(pattern=HUB_REPOSITORY_PATTERN)
    """The set's Hub dataset, such as the ``publish`` stage's ``published.json`` names."""
    revision: str = Field(pattern=HUB_COMMIT_PATTERN)
    """The commit of the set to use, so that every run scores the same problems."""


type Download = Callable[[CodingDomainSettings, Sequence[str]], Path]
"""Downloads the files of the set that match the patterns; returns the set's local root."""


def download_from_hub(settings: CodingDomainSettings, patterns: Sequence[str]) -> Path:
    from huggingface_hub import snapshot_download  # pyright: ignore[reportUnknownVariableType]

    return Path(
        snapshot_download(
            settings.repository,
            repo_type="dataset",
            revision=settings.revision,
            allow_patterns=list(patterns),
        )
    )


class CodingDomain:
    def __init__(
        self, settings: CodingDomainSettings, download: Download = download_from_hub
    ) -> None:
        self._settings = settings
        self._download = download

    def suite_names(self) -> Sequence[str]:
        return (FIXED_SUITE,)

    def eval_suite(self, name: str) -> EvalSuite:
        if name != FIXED_SUITE:
            raise KeyError(name)
        return self._fixed

    @cached_property
    def _fixed(self) -> CodingSuite:
        files = SetFiles(self._download(self._settings, ["subsets.json", "problems/*"]))
        fixed = files.read_subsets().fixed
        tests = [str(files.tests_file(problem).relative_to(files.root)) for problem in fixed]
        self._download(self._settings, tests)
        return CodingSuite(files, fixed)


PLUGIN: Final = Plugin(CodingDomainSettings, CodingDomain)
"""What the ``coding`` entry point under ``distillery.domains`` names."""
