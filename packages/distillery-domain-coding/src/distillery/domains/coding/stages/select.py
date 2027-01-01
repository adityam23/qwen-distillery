"""The ``select`` stage: chooses the training problems from the ``open-r1/codeforces`` dataset at
``revision`` and writes them as a coding set (ADR-0070).

Of the dataset's problems that are stated in text, read standard input, are not interactive,
have a rating and are judged on tests (``distillery.domains.coding.openr1``), those that could be
in the eval set named by ``eval_set`` are excluded (``distillery.domains.coding.contamination``).
The rest are taken in turn from each difficulty in a seeded order until ``size`` of them are read.
A problem whose samples cannot be read, or that has no tests, is excluded and the next one taken.

Each problem's Python time limit is its Codeforces limit times ``time_factor``, since its limit
was set for C++ and no Python solution is run to calibrate it. A problem with a checker is judged
by it (``CheckerJudge``); any other by the default judge, which compares tokens and ignores case.

The stage starts over when it resumes: it only reads the dataset, in a few minutes.
"""

import sys
from collections.abc import Callable
from typing import Final

from pydantic import Field

from distillery.core.api import (
    HUB_COMMIT_PATTERN,
    NO_INPUTS,
    FixedDurationParams,
    StageChannel,
    StageContext,
    stage_main,
)
from distillery.domains.coding.contamination import Contamination
from distillery.domains.coding.domain import CodingDomainSettings, Download, download_from_hub
from distillery.domains.coding.layout import SetFiles
from distillery.domains.coding.openr1 import DatasetFiles, HubFiles, Listed, listed, problems
from distillery.domains.coding.records import Exclusion, Problem, Test
from distillery.domains.coding.stages import balanced_order, builder_program


class SelectParams(FixedDurationParams):
    revision: str = Field(pattern=HUB_COMMIT_PATTERN)
    """The commit of ``open-r1/codeforces`` to read, so that every run chooses the same problems."""
    eval_set: CodingDomainSettings
    """The eval set no training problem may be from."""
    size: int = Field(ge=1)
    """How many problems to choose."""
    seed: int
    """Orders the problems, and so chooses them."""
    time_factor: float = Field(default=3.0, ge=1)
    """How much longer than its Codeforces limit a Python answer may take."""


PROGRAM: Final = builder_program("distillery.domains.coding.stages.select", SelectParams, NO_INPUTS)
"""What the ``select`` entry point names."""


def run(
    context: StageContext,
    channel: StageChannel,  # noqa: ARG001
    files: Callable[[str], DatasetFiles] = HubFiles,
    download: Download = download_from_hub,
) -> int:
    params = SelectParams.model_validate(context.params)
    dataset = files(params.revision)
    evaluated = SetFiles(download(params.eval_set, ["problems/*"]))
    contamination = Contamination(evaluated.read_problems(Problem))
    pool: list[Listed] = []
    excluded: list[Exclusion] = []
    for problem in listed(dataset):
        statement = f"{problem.title}\n\n{problem.description}"
        reason = contamination.reason(problem.id, problem.started, statement)
        if reason is None:
            pool.append(problem)
        else:
            excluded.append(Exclusion(id=problem.id, reason=reason))
    by_id = {problem.id: problem for problem in pool}
    order = [by_id[problem_id] for problem_id in balanced_order(pool, params.seed)]
    chosen: dict[str, tuple[Problem, list[Test]]] = {}
    while order and len(chosen) < params.size:
        batch, order = order[: params.size - len(chosen)], order[params.size - len(chosen) :]
        for read in problems(dataset, batch, params.time_factor):
            if isinstance(read, Exclusion):
                excluded.append(read)
            else:
                chosen[read[0].id] = read
    output = SetFiles(context.output_dir)
    for problem_id, (_, tests) in chosen.items():
        output.write_tests(problem_id, tests)
    output.write_problems([chosen[problem_id][0] for problem_id in sorted(chosen)])
    output.write_excluded(sorted(excluded, key=lambda exclusion: exclusion.id))
    return 0


if __name__ == "__main__":
    sys.exit(stage_main(run, sys.argv[1:], prog="distillery-select"))
