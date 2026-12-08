"""The ``publish`` stage: chooses the set's subsets, writes its dataset card and uploads it to a
private dataset on the Hugging Face Hub (ADR-0042, ADR-0048, ADR-0049).

The fixed subset takes problems in turn from each source and difficulty, in a seeded order, so
it stays balanced however small it is; the intermediate subset is the fixed subset's first
problems, so it is balanced the same way. The stage's output holds the set as uploaded, in
``dataset/``, and the repository and commit it was uploaded to, in ``published.json``. The Hub
token comes from ``HF_TOKEN`` in the environment.
"""

import random
import shutil
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from itertools import chain, zip_longest
from pathlib import Path
from typing import Final, Self

from pydantic import Field, model_validator

from distillery.core.api import EXIT_RESUMABLE, FrozenModel, StageChannel, StageContext
from distillery.domains.coding.layout import SetFiles, Subsets
from distillery.domains.coding.records import Exclusion, Problem
from distillery.domains.coding.stages import (
    BuilderParams,
    builder_program,
    input_set,
    main,
)

DATASET_DIR: Final = "dataset"
PUBLISHED_FILE: Final = "published.json"
CARD_FILE: Final = "README.md"


class PublishParams(BuilderParams):
    repository: str = Field(pattern=r"^[\w.-]+/[\w.-]+$")
    """The dataset's Hub repository, such as ``owner/name``; created private when missing."""
    seed: int
    fixed: int = Field(ge=1)
    """How many problems the fixed subset holds, at most."""
    intermediate: int = Field(ge=1)
    """How many of the fixed subset's problems the intermediate subset holds, at most."""

    @model_validator(mode="after")
    def _intermediate_within_fixed(self) -> Self:
        if self.intermediate > self.fixed:
            raise ValueError("the intermediate subset is drawn from the fixed one")
        return self


class Published(FrozenModel):
    repository: str
    revision: str
    """The commit the set was uploaded in."""


PROGRAM: Final = builder_program("distillery.domains.coding.stages.publish", PublishParams)
"""What the ``publish`` entry point names."""

type Upload = Callable[[Path, str], str]
"""Uploads the directory to the private dataset repository; returns the commit."""


def upload_to_hub(directory: Path, repository: str) -> str:
    from huggingface_hub import HfApi

    hub = HfApi()
    hub.create_repo(repository, repo_type="dataset", private=True, exist_ok=True)
    commit = hub.upload_folder(
        repo_id=repository,
        repo_type="dataset",
        folder_path=directory,
        commit_message="Publish the coding eval set",
    )
    return commit.oid


def run(context: StageContext, channel: StageChannel, upload: Upload = upload_to_hub) -> int:
    params = PublishParams.model_validate(context.params)
    dataset = context.output_dir / DATASET_DIR
    shutil.copytree(input_set(context).root, dataset)
    files = SetFiles(dataset)
    problems = list(files.read_problems(Problem))
    subsets = choose_subsets(problems, params.seed, params.fixed, params.intermediate)
    files.write_subsets(subsets)
    (dataset / CARD_FILE).write_text(dataset_card(problems, list(files.read_excluded()), subsets))
    if channel.stop_requested():
        return EXIT_RESUMABLE
    published = Published(repository=params.repository, revision=upload(dataset, params.repository))
    (context.output_dir / PUBLISHED_FILE).write_text(published.model_dump_json(indent=2) + "\n")
    return 0


def choose_subsets(
    problems: Sequence[Problem], seed: int, fixed: int, intermediate: int
) -> Subsets:
    """The fixed subset, taken in turn from each source and difficulty in a seeded order, and
    the intermediate subset, its first problems."""
    shuffle = random.Random(seed)
    strata: dict[tuple[str, str], list[str]] = {}
    for problem in sorted(problems, key=lambda problem: problem.id):
        strata.setdefault((problem.source, problem.difficulty), []).append(problem.id)
    for ids in strata.values():
        shuffle.shuffle(ids)
    turns = zip_longest(*(strata[key] for key in sorted(strata)))
    order = [problem for problem in chain.from_iterable(turns) if problem is not None]
    chosen = tuple(order[:fixed])
    return Subsets(seed=seed, fixed=chosen, intermediate=chosen[:intermediate])


def dataset_card(
    problems: Sequence[Problem], excluded: Sequence[Exclusion], subsets: Subsets
) -> str:
    """The dataset's README: what it holds, where from, under which licences, what was left out
    and why."""
    lines = [
        "---",
        "license: other",
        "viewer: false",
        "---",
        "",
        "# Coding eval set",
        "",
        "Programming problems first published after the student's release date, with their "
        "tests, for scoring Python answers. Each problem keeps its source's licence and credits.",
        "",
        f"{len(problems)} problems, {len(excluded)} excluded. The fixed subset holds "
        f"{len(subsets.fixed)} problems and the intermediate subset {len(subsets.intermediate)}, "
        f"chosen with seed {subsets.seed}.",
        "",
        *_table("Problems by contest", Counter(problem.contest for problem in problems)),
        *_table("Problems by difficulty", Counter(problem.difficulty for problem in problems)),
        *_table("Licences", Counter(problem.license for problem in problems)),
        *_table("Statements with a figure", Counter(str(p.figure).lower() for p in problems)),
        "## Excluded problems",
        "",
        "| Problem | Reason |",
        "| --- | --- |",
        *(f"| {_cell(e.id)} | {_cell(e.reason)} |" for e in excluded),
    ]
    return "\n".join(lines) + "\n"


def _table(title: str, counts: Counter[str]) -> list[str]:
    rows = [f"| {_cell(value)} | {count} |" for value, count in sorted(counts.items())]
    return [f"## {title}", "", "| | Problems |", "| --- | --- |", *rows, ""]


def _cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


if __name__ == "__main__":
    sys.exit(main(run, sys.argv[1:], prog="distillery-publish"))
