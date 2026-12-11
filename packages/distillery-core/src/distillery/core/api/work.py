"""Work a stage checkpoints piece by piece, so that a resumed attempt does only the rest.

Each piece of work done is a ``Done`` record. A ``WorkLog`` checkpoints the records in segments:
each checkpoint adds one segment with the records since the one before, and holds the earlier
segments as hard links, so no record is written twice and the supervisor, which uploads each
file's content once (ADR-0012), uploads each segment once. A checkpoint's step is how many
records it holds.
"""

import errno
import os
import shutil
from collections.abc import Callable, Mapping
from datetime import timedelta
from pathlib import Path
from typing import Final

from distillery.core.api._model import FrozenModel
from distillery.core.api.clock import Clock, system_clock
from distillery.core.api.program import (
    CheckpointSaved,
    Progress,
    StageChannel,
    StageContext,
    new_checkpoint,
)
from distillery.core.api.records import read_records, write_records

SEGMENTS_DIR: Final = "segments"
FILES_DIR: Final = "files"


class Done(FrozenModel):
    """A piece of work a stage checkpoints: ``id`` is unique among the stage's work."""

    id: str


class WorkLog[D: Done]:
    """The work a stage has done, resumed from its checkpoint and checkpointed every
    ``interval`` as it is recorded.

    ``files``, when given, is a directory of files the work writes, each once and never changed
    after; the checkpoints hold them as hard links, and a resumed stage gets them back there.
    ``before_save`` runs before each checkpoint, for whatever the supervisor must hear before
    the work is saved, such as what it cost."""

    def __init__(
        self,
        context: StageContext,
        channel: StageChannel,
        model: type[D],
        interval: timedelta,
        *,
        files: Path | None = None,
        before_save: Callable[[], None] = lambda: None,
        clock: Clock = system_clock,
    ) -> None:
        self._context = context
        self._channel = channel
        self._interval = interval
        self._files = files
        self._before_save = before_save
        self._clock = clock
        self._done: dict[str, D] = {}
        self._segments: list[Path] = []
        self._unsaved: list[D] = []
        if context.resume_from is not None:
            self._segments = sorted((context.resume_from / SEGMENTS_DIR).glob("*.jsonl.gz"))
            for segment in self._segments:
                self._done.update((done.id, done) for done in read_records(segment, model))
            if files is not None:
                _link_tree(context.resume_from / FILES_DIR, files)
        self._saved_at = clock()

    @property
    def done(self) -> Mapping[str, D]:
        """The work done so far, by id."""
        return self._done

    def record(self, done: D) -> None:
        """Add ``done``, report the progress, and checkpoint once ``interval`` has passed since
        the last checkpoint. Raises ``ValueError`` for an id already recorded."""
        if done.id in self._done:
            raise ValueError(f"{done.id!r} is already done")
        self._done[done.id] = done
        self._unsaved.append(done)
        self._channel.report(Progress(step=len(self._done)))
        if self._clock() - self._saved_at >= self._interval:
            self.save()

    def stop_requested(self) -> bool:
        """Whether the supervisor asked the stage to stop since this was last called, having
        checkpointed the work done when it did, so the stage then just exits with
        ``EXIT_RESUMABLE``."""
        if not self._channel.stop_requested():
            return False
        self.save()
        return True

    def save(self) -> None:
        """Checkpoint the work done, unless nothing was recorded since the last checkpoint, which
        then still holds it all."""
        if not self._unsaved:
            return
        self._before_save()
        directory = new_checkpoint(self._context, len(self._done))
        segments = directory / SEGMENTS_DIR
        segments.mkdir()
        for segment in self._segments:
            _link(segment, segments / segment.name)
        segment = segments / f"{len(self._done):012d}.jsonl.gz"
        write_records(segment, self._unsaved)
        self._segments = sorted(segments.iterdir())
        if self._files is not None:
            _link_tree(self._files, directory / FILES_DIR)
        self._channel.report(CheckpointSaved(step=len(self._done), path=directory))
        self._unsaved.clear()
        self._saved_at = self._clock()


def _link_tree(source: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    for path in source.rglob("*"):
        if path.is_file():
            target = destination / path.relative_to(source)
            target.parent.mkdir(parents=True, exist_ok=True)
            _link(path, target)


def _link(source: Path, target: Path) -> None:
    """Hard-link ``target`` to ``source``, or copy it where the two are on different file
    systems."""
    try:
        os.link(source, target)
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise
        shutil.copyfile(source, target)
