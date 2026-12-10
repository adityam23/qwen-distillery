"""Files of records: one JSON record per line, gzip-compressed, as ``.jsonl.gz``."""

import gzip
from collections.abc import Iterable, Iterator
from pathlib import Path

from pydantic import BaseModel


def write_records(path: Path, records: Iterable[BaseModel]) -> None:
    """Write ``records`` to ``path``, creating its directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as file:
        for record in records:
            file.write(record.model_dump_json() + "\n")


def read_records[M: BaseModel](path: Path, model: type[M]) -> Iterator[M]:
    with gzip.open(path, "rt", encoding="utf-8") as file:
        for line in file:
            yield model.model_validate_json(line)
