import pytest

from distillery.core.api import PluginGroup, StageKind
from distillery.core.plugins import load_programs
from distillery.core.stages.noop import PROGRAM, NoopProgram
from distillery.core.testing import check_stage_entry_point
from distillery.core.testing.entry_points import fake_entry_points


def test_noop_is_installed_as_a_stage_program() -> None:
    check_stage_entry_point(StageKind.NOOP, PROGRAM)


def test_programs_come_from_the_stages_group(monkeypatch: pytest.MonkeyPatch) -> None:
    program = NoopProgram()
    fake_entry_points(
        monkeypatch,
        [(PluginGroup.STAGES, "noop", program), (PluginGroup.STORES, "noop", object())],
    )
    assert load_programs() == {StageKind.NOOP: program}


def test_a_program_must_be_named_after_a_stage_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_entry_points(monkeypatch, [(PluginGroup.STAGES, "nope", NoopProgram())])
    with pytest.raises(TypeError, match="stages:nope names no stage kind"):
        load_programs()


def test_two_programs_for_one_kind_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_entry_points(
        monkeypatch,
        [(PluginGroup.STAGES, "noop", NoopProgram()), (PluginGroup.STAGES, "noop", NoopProgram())],
    )
    with pytest.raises(TypeError, match="two installed packages provide the noop"):
        load_programs()
