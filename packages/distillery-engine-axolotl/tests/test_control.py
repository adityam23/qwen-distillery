import io
import sys
from pathlib import Path

import pytest

from distillery.core.api import CheckpointSaved, Progress, StageChannel
from distillery.core.testing import stage_messages
from distillery.engines.axolotl.control import TrainingControl, attached, attached_control


def _control(commands: str = "") -> TrainingControl:
    return TrainingControl(StageChannel(io.StringIO(commands), sys.stdout))


def test_reports_only_numeric_logs(capsys: pytest.CaptureFixture[str]) -> None:
    _control().logged(3, {"loss": 0.5, "epoch": 1, "done": True, "note": "x"})
    assert stage_messages(capsys.readouterr().out) == [
        Progress(step=3, metrics={"loss": 0.5, "epoch": 1.0})
    ]


def test_reports_saved_checkpoints(capsys: pytest.CaptureFixture[str]) -> None:
    _control().saved(50, Path("/ckpt/checkpoint-50"))
    assert stage_messages(capsys.readouterr().out) == [
        CheckpointSaved(step=50, path=Path("/ckpt/checkpoint-50"))
    ]


def test_keeps_training_without_a_command() -> None:
    control = _control()
    assert not control.step_ended()
    assert not control.stop_requested


def test_checkpoint_and_exit_stops_training() -> None:
    control = _control('{"command": "checkpoint_and_exit"}\n')
    while not control.step_ended():
        pass
    assert control.stop_requested
    assert control.step_ended()


def test_attaches_one_control_while_training() -> None:
    control = _control()
    with attached(control):
        assert attached_control() is control
        with pytest.raises(RuntimeError, match="already attached"), attached(_control()):
            pass
    with pytest.raises(RuntimeError, match="no training control"):
        attached_control()
