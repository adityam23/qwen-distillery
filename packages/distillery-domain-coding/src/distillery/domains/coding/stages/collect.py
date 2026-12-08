"""The ``collect`` stage: fetches each source's problem packages and reads them into candidates
with their tests (ADR-0043, ADR-0049).

A problem whose contest started on or before ``released_after`` is excluded, as is one whose
package cannot be read. A source that cannot be fetched is left out with the reason, and the
others are still collected (ADR-0042).
"""

import sys
import tempfile
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Final, Self

import httpx
from pydantic import Field, model_validator

from distillery.core.api import Progress, StageChannel, StageContext
from distillery.core.api.program import EXIT_RESUMABLE
from distillery.domains.coding.files import FormatError
from distillery.domains.coding.icpc import SOURCE, problem_id_of, read_package
from distillery.domains.coding.layout import SetFiles
from distillery.domains.coding.records import Candidate, Exclusion, Test
from distillery.domains.coding.sources import Fetched, Source, SourceError, fetch, http_client
from distillery.domains.coding.stages import BuilderParams, builder_program, main


class CollectParams(BuilderParams):
    sources: tuple[Source, ...] = Field(min_length=1)
    released_after: date
    """The student's release date: only problems of contests that started after it are kept."""

    @model_validator(mode="after")
    def _contests_are_unique(self) -> Self:
        names = [source.contest for source in self.sources]
        if len(set(names)) != len(names):
            raise ValueError("each source must name a different contest")
        return self


PROGRAM: Final = builder_program("distillery.domains.coding.stages.collect", CollectParams)
"""What the ``collect`` entry point names."""


def run(
    context: StageContext,
    channel: StageChannel,
    client: Callable[[], httpx.Client] = http_client,
) -> int:
    params = CollectParams.model_validate(context.params)
    output = SetFiles(context.output_dir)
    candidates: list[Candidate] = []
    excluded: list[Exclusion] = []
    with client() as http, tempfile.TemporaryDirectory(prefix="distillery-collect-") as scratch:
        for number, source in enumerate(params.sources):
            directory = Path(scratch, str(number))
            directory.mkdir()
            try:
                fetched = fetch(source, directory, http)
            except (SourceError, FormatError) as error:
                reason = f"source not fetched: {error}"
                excluded.append(Exclusion(id=f"{SOURCE}-{source.contest}", reason=reason))
                continue
            for name, package in fetched.packages.items():
                if channel.stop_requested():
                    return EXIT_RESUMABLE
                read = _read(fetched, name, package, params.released_after)
                if isinstance(read, Exclusion):
                    excluded.append(read)
                else:
                    candidate, tests = read
                    output.write_tests(candidate.id, tests)
                    candidates.append(candidate)
                channel.report(Progress(step=len(candidates) + len(excluded)))
    output.write_problems(sorted(candidates, key=lambda candidate: candidate.id))
    output.write_excluded(sorted(excluded, key=lambda exclusion: exclusion.id))
    return 0


def _read(
    fetched: Fetched, name: str, package: Path, released_after: date
) -> tuple[Candidate, list[Test]] | Exclusion:
    contest = fetched.contest
    if contest.date <= released_after:
        reason = f"contest started on {contest.date}, not after {released_after}"
        return Exclusion(id=problem_id_of(contest, name), reason=reason)
    return read_package(package, name, contest)


if __name__ == "__main__":
    sys.exit(main(run, sys.argv[1:], prog="distillery-collect"))
