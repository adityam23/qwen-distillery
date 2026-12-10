import io
from datetime import timedelta
from pathlib import Path

import pytest

from distillery.core.api import (
    CheckpointSaved,
    Done,
    Progress,
    StageContext,
    WorkLog,
    read_records,
    write_records,
)
from distillery.core.testing import ManualClock, stage_channel, stage_context, stage_messages

INTERVAL = timedelta(minutes=10)


class _Scored(Done):
    score: int


class _Log:
    """A ``WorkLog`` of ``_Scored`` with the reports it made, on a clock the test moves."""

    def __init__(
        self,
        context: StageContext,
        *,
        files: Path | None = None,
        before_save: list[str] | None = None,
        stopping: bool = False,
    ) -> None:
        self.stdout = io.StringIO()
        self.clock = ManualClock()
        notes = before_save if before_save is not None else []
        self.work = WorkLog(
            context,
            stage_channel(self.stdout, stopping=stopping),
            _Scored,
            INTERVAL,
            files=files,
            before_save=lambda: notes.append(f"saving {len(self.work.done)}"),
            clock=self.clock,
        )

    def saved(self) -> list[CheckpointSaved]:
        messages = stage_messages(self.stdout.getvalue())
        return [m for m in messages if isinstance(m, CheckpointSaved)]


def _scored(*ids: str) -> list[_Scored]:
    return [_Scored(id=i, score=len(i)) for i in ids]


@pytest.mark.parametrize("stopping", [False, True])
def test_checkpoints_when_asked_to_stop_only(tmp_path: Path, stopping: bool) -> None:
    log = _Log(stage_context(tmp_path), stopping=stopping)
    log.work.record(_scored("a")[0])
    assert log.work.stop_requested() is stopping
    assert [s.step for s in log.saved()] == ([1] if stopping else [])


def test_records_read_back_as_written(tmp_path: Path) -> None:
    records = _scored("a", "bb")
    write_records(tmp_path / "deep" / "records.jsonl.gz", records)
    assert list(read_records(tmp_path / "deep" / "records.jsonl.gz", _Scored)) == records


def test_a_fresh_attempt_has_no_work_done(tmp_path: Path) -> None:
    assert _Log(stage_context(tmp_path)).work.done == {}


def test_checkpoints_once_the_interval_has_passed(tmp_path: Path) -> None:
    notes: list[str] = []
    log = _Log(stage_context(tmp_path), before_save=notes)
    first, second, third = _scored("a", "b", "c")
    log.work.record(first)
    log.clock.advance(INTERVAL - timedelta(seconds=1))
    log.work.record(second)
    assert log.saved() == []
    log.clock.advance(timedelta(seconds=1))
    log.work.record(third)
    assert [s.step for s in log.saved()] == [3]
    assert notes == ["saving 3"]
    progress = [m for m in stage_messages(log.stdout.getvalue()) if isinstance(m, Progress)]
    assert [p.step for p in progress] == [1, 2, 3]


def test_save_does_nothing_when_nothing_was_recorded_since(tmp_path: Path) -> None:
    notes: list[str] = []
    log = _Log(stage_context(tmp_path), before_save=notes)
    log.work.save()
    log.work.record(_Scored(id="a", score=1))
    log.work.save()
    log.work.save()
    assert [s.step for s in log.saved()] == [1]
    assert notes == ["saving 1"]


def test_an_id_is_recorded_once(tmp_path: Path) -> None:
    log = _Log(stage_context(tmp_path))
    log.work.record(_Scored(id="a", score=1))
    with pytest.raises(ValueError, match="'a' is already done"):
        log.work.record(_Scored(id="a", score=2))


def test_each_checkpoint_adds_a_segment_and_links_the_earlier_ones(tmp_path: Path) -> None:
    log = _Log(stage_context(tmp_path))
    for done in _scored("a", "b"):
        log.work.record(done)
    log.work.save()
    log.work.record(_Scored(id="c", score=1))
    log.work.save()
    first, second = log.saved()
    [kept] = sorted((first.path / "segments").iterdir())
    linked, added = sorted((second.path / "segments").iterdir())
    assert kept.name == linked.name
    assert kept.stat().st_ino == linked.stat().st_ino
    assert list(read_records(added, _Scored)) == [_Scored(id="c", score=1)]


def test_a_resumed_attempt_gets_its_work_and_files_back(tmp_path: Path) -> None:
    files = tmp_path / "files"
    (files / "deep").mkdir(parents=True)
    (files / "deep" / "a.txt").write_text("written for a")
    log = _Log(stage_context(tmp_path / "first"), files=files)
    for done in _scored("a", "b"):
        log.work.record(done)
    log.work.save()
    log.work.record(_Scored(id="c", score=1))
    log.work.save()
    resumed_files = tmp_path / "resumed-files"
    resumed = _Log(
        stage_context(tmp_path / "next", resume_from=log.saved()[-1].path), files=resumed_files
    )
    assert resumed.work.done == {d.id: d for d in _scored("a", "b", "c")}
    assert (resumed_files / "deep" / "a.txt").read_text() == "written for a"
    resumed.work.record(_Scored(id="d", score=1))
    resumed.work.save()
    [saved] = resumed.saved()
    assert saved.step == 4
    assert len(list((saved.path / "segments").iterdir())) == 3
