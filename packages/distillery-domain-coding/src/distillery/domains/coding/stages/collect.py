"""The ``collect`` stage: reads each source's problems into candidates with their tests
(ADR-0043, ADR-0049, ADR-0052).

A problem whose contest started on or before ``released_after`` is excluded, as is one its
source cannot read. A source that cannot be fetched is left out with the reason, and the others
are still collected (ADR-0042).
"""

import sys
import tempfile
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Final, Self

import httpx
from pydantic import Field, model_validator

from distillery.core.api import (
    EXIT_RESUMABLE,
    NO_INPUTS,
    FixedDurationParams,
    Progress,
    StageChannel,
    StageContext,
    stage_main,
)
from distillery.domains.coding.layout import SetFiles
from distillery.domains.coding.records import Candidate, Exclusion
from distillery.domains.coding.sources import Source, collect
from distillery.domains.coding.stages import builder_program
from distillery.domains.coding.web import http_client


class CollectParams(FixedDurationParams):
    sources: tuple[Source, ...] = Field(min_length=1)
    released_after: date
    """The student's release date: only problems of contests that started after it are kept."""

    @model_validator(mode="after")
    def _sources_are_unique(self) -> Self:
        names = [source.name for source in self.sources]
        if len(set(names)) != len(names):
            raise ValueError("each source must be a different one")
        return self


PROGRAM: Final = builder_program(
    "distillery.domains.coding.stages.collect", CollectParams, NO_INPUTS
)
"""What the ``collect`` entry point names."""


def run(
    context: StageContext,
    channel: StageChannel,
    client: Callable[[], httpx.Client] = http_client,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    params = CollectParams.model_validate(context.params)
    output = SetFiles(context.output_dir)
    candidates: list[Candidate] = []
    excluded: list[Exclusion] = []
    with client() as http, tempfile.TemporaryDirectory(prefix="distillery-collect-") as scratch:
        for number, source in enumerate(params.sources):
            directory = Path(scratch, str(number))
            directory.mkdir()
            for read in collect(source, directory, http, params.released_after, sleep):
                if channel.stop_requested():
                    return EXIT_RESUMABLE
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


if __name__ == "__main__":
    sys.exit(stage_main(run, sys.argv[1:], prog="distillery-collect"))
