import io
import json
from pathlib import Path

import pytest

from distillery.core.api import StageKind
from distillery.core.stages import (
    EXIT_RESUMABLE,
    CheckpointSaved,
    NoopProgram,
    Progress,
    StageContext,
    builtin_programs,
    parse_message,
)
from distillery.core.stages.__main__ import main as stage_main
from distillery.core.stages.noop import main, run


def _context(tmp_path: Path, resume_from: Path | None = None, **params: float) -> StageContext:
    return StageContext(
        params=dict(params),
        inputs={"upstream": tmp_path / "in"},
        output_dir=tmp_path / "out",
        checkpoint_dir=tmp_path / "ckpt",
        resume_from=resume_from,
    )


def _messages(out: str) -> list[Progress | CheckpointSaved]:
    return [parse_message(line) for line in out.splitlines()]


def test_runs_all_steps_with_periodic_checkpoints(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(_context(tmp_path, steps=5, checkpoint_every=2), io.StringIO()) == 0
    messages = _messages(capsys.readouterr().out)
    assert [m.step for m in messages if isinstance(m, CheckpointSaved)] == [2, 4]
    assert [m.step for m in messages if isinstance(m, Progress)] == [1, 2, 3, 4, 5]
    output = json.loads((tmp_path / "out" / "output.json").read_text())
    assert output == {"steps": 5, "inputs": ["upstream"]}


def test_commands_checkpoint_decay_and_exit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stdin = io.StringIO(
        '{"command": "start_decay"}\nnot json\n{"command": "checkpoint"}\n'
        '{"command": "checkpoint_and_exit"}\n'
    )
    context = _context(tmp_path, steps=100_000, checkpoint_every=100_000, step_seconds=0.001)
    assert run(context, stdin) == EXIT_RESUMABLE
    captured = capsys.readouterr()
    assert "ignoring bad command" in captured.err
    saved = [m for m in _messages(captured.out) if isinstance(m, CheckpointSaved)]
    assert len(saved) == 2
    assert saved[-1].step < 100_000


def test_resumes_from_checkpoint(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    checkpoint = tmp_path / "resume"
    checkpoint.mkdir()
    (checkpoint / "state.json").write_text('{"step": 3}')
    assert run(_context(tmp_path, checkpoint, steps=5, checkpoint_every=100), io.StringIO()) == 0
    steps = [m.step for m in _messages(capsys.readouterr().out)]
    assert steps == [4, 5]


def test_main_reads_context_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    context_file = tmp_path / "context.json"
    context_file.write_text(_context(tmp_path, steps=1).model_dump_json())
    monkeypatch.setattr("sys.stdin", io.StringIO())
    assert main(["--context", str(context_file)]) == 0
    assert stage_main(["noop", "--context", str(context_file)]) == 0


@pytest.mark.parametrize("argv", [[], ["nope", "--context", "x"]])
def test_stage_entry_point_rejects_unknown_kinds(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert stage_main(argv) == 2
    assert "usage: python -m distillery.core.stages {noop}" in capsys.readouterr().err


def test_program_registry() -> None:
    program = builtin_programs()[StageKind.NOOP]
    assert isinstance(program, NoopProgram)
    assert program.kind is StageKind.NOOP
    assert program.implementation_version == "1"
    command = program.command(Path("/x/context.json"))
    assert command[1:] == ["-m", "distillery.core.stages", "noop", "--context", "/x/context.json"]
