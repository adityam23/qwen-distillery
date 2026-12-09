"""The files of a coding set, the same in every stage's output and in the published dataset
(ADR-0049)::

    problems/shard-00000.jsonl.gz   records, SHARD_SIZE per shard, in id order
    tests/<problem id>.jsonl.gz     each problem's tests
    excluded.jsonl.gz               the problems left out, and why
    subsets.json                    the fixed and intermediate subsets (published sets only)

Every ``.jsonl.gz`` file holds one JSON record per line, gzip-compressed.
"""

import gzip
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Final

from pydantic import BaseModel

from distillery.core.api import FrozenModel
from distillery.domains.coding.records import Exclusion, Test

SHARD_SIZE: Final = 100
"""Records per shard: small enough that a shard of problems with their statements stays a few
megabytes."""


class Subsets(FrozenModel):
    """The problems every run against the set scores (ADR-0042, ADR-0048)."""

    seed: int
    fixed: tuple[str, ...]
    """Scored by baseline and final evals."""
    intermediate: tuple[str, ...]
    """Drawn from ``fixed``; scored by intermediate evals."""


def write_records(path: Path, records: Iterable[BaseModel]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as file:
        for record in records:
            file.write(record.model_dump_json() + "\n")


def read_records[M: BaseModel](path: Path, model: type[M]) -> Iterator[M]:
    with gzip.open(path, "rt", encoding="utf-8") as file:
        for line in file:
            yield model.model_validate_json(line)


class SetFiles:
    """The files of the set in ``root``."""

    def __init__(self, root: Path) -> None:
        self.root = root

    @property
    def subsets_file(self) -> Path:
        return self.root / "subsets.json"

    def write_problems[M: BaseModel](self, records: Iterable[M]) -> None:
        """Write ``records``, which must come in id order, in shards."""
        shard: list[M] = []
        number = 0
        for record in records:
            shard.append(record)
            if len(shard) == SHARD_SIZE:
                write_records(self._shard(number), shard)
                shard, number = [], number + 1
        if shard or number == 0:
            write_records(self._shard(number), shard)

    def read_problems[M: BaseModel](self, model: type[M]) -> Iterator[M]:
        for shard in sorted((self.root / "problems").glob("shard-*.jsonl.gz")):
            yield from read_records(shard, model)

    def write_tests(self, problem_id: str, tests: Iterable[Test]) -> None:
        write_records(self.tests_file(problem_id), tests)

    def read_tests(self, problem_id: str) -> Iterator[Test]:
        return read_records(self.tests_file(problem_id), Test)

    @property
    def tests_dir(self) -> Path:
        return self.root / "tests"

    def tests_file(self, problem_id: str) -> Path:
        return self.tests_dir / f"{problem_id}.jsonl.gz"

    def write_excluded(self, exclusions: Iterable[Exclusion]) -> None:
        write_records(self.root / "excluded.jsonl.gz", exclusions)

    def read_excluded(self) -> Iterator[Exclusion]:
        return read_records(self.root / "excluded.jsonl.gz", Exclusion)

    def write_subsets(self, subsets: Subsets) -> None:
        self.subsets_file.write_text(subsets.model_dump_json(indent=2) + "\n")

    def read_subsets(self) -> Subsets:
        return Subsets.model_validate_json(self.subsets_file.read_bytes())

    def _shard(self, number: int) -> Path:
        return self.root / "problems" / f"shard-{number:05d}.jsonl.gz"
