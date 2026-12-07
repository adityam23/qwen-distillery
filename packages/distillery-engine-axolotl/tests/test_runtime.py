import io
import subprocess
import sys
from pathlib import Path

import pytest

from distillery.core.api import EXIT_RESUMABLE, CheckpointSaved
from distillery.core.testing import stage_context, stage_messages
from distillery.engines.axolotl.runtime import run
from distillery.engines.axolotl.testing import ADAPTER_FILES, FakeAxolotl, sft_params


def test_trains_and_leaves_the_adapter_in_the_output_dir(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    axolotl = FakeAxolotl(steps=5)
    context = stage_context(tmp_path, sft_params(save_steps=2))
    assert run(context, io.StringIO(), sys.stdout, axolotl) == 0
    assert axolotl.config["output_dir"] == str(context.checkpoint_dir)
    assert sorted(p.name for p in context.output_dir.iterdir()) == sorted(ADAPTER_FILES)
    assert sorted(p.name for p in context.checkpoint_dir.iterdir()) == [
        "checkpoint-2",
        "checkpoint-4",
    ]
    saved = [m for m in stage_messages(capsys.readouterr().out) if isinstance(m, CheckpointSaved)]
    assert [m.path for m in saved] == [
        context.checkpoint_dir / "checkpoint-2",
        context.checkpoint_dir / "checkpoint-4",
    ]


def test_checkpoint_and_exit_saves_and_exits_resumable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    axolotl = FakeAxolotl(steps=1_000_000)
    context = stage_context(tmp_path, sft_params(save_steps=1_000_000))
    stdin = io.StringIO('{"command": "checkpoint_and_exit"}\n')
    assert run(context, stdin, sys.stdout, axolotl) == EXIT_RESUMABLE
    saved = [m for m in stage_messages(capsys.readouterr().out) if isinstance(m, CheckpointSaved)]
    assert [m.step for m in saved] == [axolotl.stopped_at]
    assert not context.output_dir.exists()


def test_protocol_stdout_keeps_library_output_off_the_reports() -> None:
    script = (
        "from distillery.engines.axolotl.runtime import protocol_stdout\n"
        "reports = protocol_stdout()\n"
        "print('library noise')\n"
        "print('report', file=reports, flush=True)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=True
    )
    assert result.stdout == "report\n"
    assert "library noise" in result.stderr
