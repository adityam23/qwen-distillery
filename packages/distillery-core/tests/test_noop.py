import json
import subprocess
import sys
from pathlib import Path

import pytest

from distillery.core.api import EXIT_RESUMABLE, CheckpointSaved, Progress, StageContext, StageKind
from distillery.core.stages.noop import PROGRAM, NoopParams, run
from distillery.core.testing import stage_channel, stage_context, stage_messages


def _context(tmp_path: Path, resume_from: Path | None = None, **params: float) -> StageContext:
    return stage_context(
        tmp_path, params, inputs={"upstream": tmp_path / "in"}, resume_from=resume_from
    )


def test_runs_all_steps_with_periodic_checkpoints(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(_context(tmp_path, steps=5, checkpoint_every=2), stage_channel(sys.stdout)) == 0
    messages = stage_messages(capsys.readouterr().out)
    assert [m.step for m in messages if isinstance(m, CheckpointSaved)] == [2, 4]
    assert [m.step for m in messages if isinstance(m, Progress)] == [1, 2, 3, 4, 5]
    output = json.loads((tmp_path / "out" / "output.json").read_text())
    assert output == {"steps": 5, "inputs": ["upstream"]}


def test_checkpoint_and_exit_saves_then_exits(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    channel = stage_channel(sys.stdout, commands='not json\n{"command": "checkpoint_and_exit"}\n')
    context = _context(tmp_path, steps=100_000, checkpoint_every=100_000, step_seconds=0.001)
    assert run(context, channel) == EXIT_RESUMABLE
    captured = capsys.readouterr()
    assert "ignoring bad command" in captured.err
    saved = [m for m in stage_messages(captured.out) if isinstance(m, CheckpointSaved)]
    assert len(saved) == 1
    assert saved[-1].step < 100_000


def test_resumes_from_checkpoint(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    checkpoint = tmp_path / "resume"
    checkpoint.mkdir()
    (checkpoint / "state.json").write_text('{"step": 3}')
    context = _context(tmp_path, checkpoint, steps=5, checkpoint_every=100)
    assert run(context, stage_channel(sys.stdout)) == 0
    steps = [m.step for m in stage_messages(capsys.readouterr().out) if isinstance(m, Progress)]
    assert steps == [4, 5]


def test_the_module_runs_the_stage_of_its_context_file(tmp_path: Path) -> None:
    context_file = tmp_path / "context.json"
    context_file.write_text(_context(tmp_path, steps=2, checkpoint_every=1).model_dump_json())
    result = subprocess.run(
        PROGRAM.command(context_file), capture_output=True, text=True, check=True
    )
    assert [m.step for m in stage_messages(result.stdout) if isinstance(m, Progress)] == [1, 2]
    assert (tmp_path / "out" / "output.json").exists()


def test_command_runs_the_noop_module() -> None:
    command = PROGRAM.command(Path("/x/context.json"))
    assert command[1:] == ["-m", "distillery.core.stages.noop", "--context", "/x/context.json"]


def test_estimate_rejects_params_of_another_program() -> None:
    with pytest.raises(TypeError, match="expected NoopParams, got StageContext"):
        PROGRAM.estimate_duration(stage_context(Path("/x")))


def test_takes_any_number_of_noop_stages_and_nothing_else() -> None:
    PROGRAM.check(NoopParams(), [StageKind.NOOP, StageKind.NOOP])
    with pytest.raises(ValueError, match="cannot take the outputs of eval"):
        PROGRAM.check(NoopParams(), [StageKind.EVAL])
