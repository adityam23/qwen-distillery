"""The ``collect`` stage: reads each source's problems into candidates with their tests
(ADR-0043, ADR-0049, ADR-0052).

A problem whose contest started on or before ``released_after`` is excluded, as is one its
source cannot read. A source that cannot be fetched is left out with the reason, and the others
are still collected (ADR-0042).

The stage checkpoints each problem it has read, with its tests, every ``checkpoint_interval``
and when asked to stop, and fetches none of them again when it resumes; it reads the sources'
lists of contests and problems again (ADR-0062).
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
    CheckpointedParams,
    Done,
    FixedDurationParams,
    StageChannel,
    StageContext,
    WorkLog,
    stage_main,
)
from distillery.domains.coding.layout import SetFiles
from distillery.domains.coding.records import Candidate, Exclusion
from distillery.domains.coding.sources import Source, collect
from distillery.domains.coding.stages import builder_program
from distillery.domains.coding.web import http_client


class CollectParams(FixedDurationParams, CheckpointedParams):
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


class Read(Done):
    """A problem read from its source: a candidate, whose tests the stage wrote, or the
    problem's exclusion. ``id`` is the problem's."""

    problem: Candidate | Exclusion


def run(
    context: StageContext,
    channel: StageChannel,
    client: Callable[[], httpx.Client] = http_client,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    params = CollectParams.model_validate(context.params)
    output = SetFiles(context.output_dir)
    output.tests_dir.mkdir(parents=True, exist_ok=True)
    work = WorkLog(context, channel, Read, params.checkpoint_interval, files=output.tests_dir)
    with client() as http, tempfile.TemporaryDirectory(prefix="distillery-collect-") as scratch:
        for number, source in enumerate(params.sources):
            directory = Path(scratch, str(number))
            directory.mkdir()
            for read in collect(source, directory, http, params.released_after, sleep, work.done):
                if isinstance(read, Exclusion):
                    work.record(Read(id=read.id, problem=read))
                else:
                    candidate, tests = read
                    output.write_tests(candidate.id, tests)
                    work.record(Read(id=candidate.id, problem=candidate))
                if work.stop_requested():
                    return EXIT_RESUMABLE
    problems = sorted((read.problem for read in work.done.values()), key=lambda p: p.id)
    output.write_problems([problem for problem in problems if isinstance(problem, Candidate)])
    output.write_excluded([problem for problem in problems if isinstance(problem, Exclusion)])
    return 0


if __name__ == "__main__":
    sys.exit(stage_main(run, sys.argv[1:], prog="distillery-collect"))
