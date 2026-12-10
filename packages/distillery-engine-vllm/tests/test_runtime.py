import io
import json
from pathlib import Path

import pytest
from pydantic import JsonValue

from distillery.core.api import (
    EXIT_RESUMABLE,
    CheckpointSaved,
    EvalProblem,
    Progress,
    StageContext,
    read_records,
)
from distillery.core.testing import (
    SubprocessPool,
    WordDomain,
    WordSuite,
    stage_channel,
    stage_context,
    stage_messages,
)
from distillery.engines.vllm.params import EvalParams
from distillery.engines.vllm.runtime import (
    RESULTS_FILE,
    SCORES_FILE,
    ProblemResult,
    final_answer,
    run,
)
from distillery.engines.vllm.testing import FakeModel, eval_params

PROBLEMS = [problem.id for problem in WordSuite().problems()]


def _thought(problem: EvalProblem, sample: int) -> str:
    """Thinks, then answers correctly on the first sample only."""
    answer = WordSuite.solve(problem) if sample == 0 else "print('wrong')"
    return f"<think>which word?</think>{answer}"


def _run(context: StageContext, model: FakeModel, *, stopping: bool = False) -> tuple[int, str]:
    stdout = io.StringIO()
    channel = stage_channel(stdout, stopping=stopping)
    params = EvalParams.model_validate(context.params)
    code = run(context, params, channel, model.open, WordDomain(), SubprocessPool())
    return code, stdout.getvalue()


def _context(tmp_path: Path, **params: JsonValue) -> StageContext:
    return stage_context(tmp_path, eval_params(**params))


def test_asks_for_every_problem_at_once_and_records_each_as_it_is_answered(
    tmp_path: Path,
) -> None:
    model = FakeModel(_thought)
    code, stdout = _run(_context(tmp_path), model)
    assert code == 0
    assert model.asked == [PROBLEMS]
    messages = stage_messages(stdout)
    assert [m.step for m in messages if isinstance(m, Progress)] == [1, 2, 3, 3]
    progress = messages[-1]
    assert isinstance(progress, Progress)
    assert progress.metrics["pass_at_1"] == pytest.approx(0.5)
    scores = json.loads((tmp_path / "out" / SCORES_FILE).read_text())
    assert scores == progress.metrics


def test_results_keep_the_raw_answers_and_their_verdicts_in_suite_order(tmp_path: Path) -> None:
    _run(_context(tmp_path), FakeModel(_thought))
    results = list(read_records(tmp_path / "out" / RESULTS_FILE, ProblemResult))
    assert [result.id for result in results] == PROBLEMS
    first = results[0].samples
    assert [(s.sample, s.passed) for s in first] == [(0, True), (1, False)]
    assert first[0].text.startswith("<think>")
    assert not first[0].truncated


def test_opens_the_model_once_for_every_problem_with_no_adapter_for_a_baseline(
    tmp_path: Path,
) -> None:
    model = FakeModel(_thought)
    _run(_context(tmp_path), model)
    assert model.opened == [(PROBLEMS, None)]


def test_opens_the_model_with_the_adapter_of_its_one_input(tmp_path: Path) -> None:
    adapter = tmp_path / "adapter"
    model = FakeModel(_thought)
    _run(stage_context(tmp_path, eval_params(), inputs={"train": adapter}), model)
    assert model.opened == [(PROBLEMS, adapter)]


def test_answers_nothing_once_asked_to_stop(tmp_path: Path) -> None:
    model = FakeModel(_thought)
    code, stdout = _run(_context(tmp_path), model, stopping=True)
    assert code == EXIT_RESUMABLE
    assert model.answered == []
    assert stage_messages(stdout) == []


def test_a_resumed_attempt_asks_only_for_the_problems_not_done(tmp_path: Path) -> None:
    first = FakeModel(_thought)
    _, stdout = _run(_context(tmp_path / "first", checkpoint_interval=0.000001), first)
    saved = [m for m in stage_messages(stdout) if isinstance(m, CheckpointSaved)]
    assert [s.step for s in saved] == [1, 2, 3]
    resumed = FakeModel(_thought)
    context = stage_context(tmp_path / "second", eval_params(), resume_from=saved[0].path)
    code, stdout = _run(context, resumed)
    assert code == 0
    assert resumed.asked == [[p for p in PROBLEMS if p != first.answered[0]]]
    final = stage_messages(stdout)[-1]
    assert isinstance(final, Progress)
    assert final.metrics["pass_at_1"] == pytest.approx(0.5)


def test_a_resumed_attempt_with_every_problem_done_opens_no_model(tmp_path: Path) -> None:
    _, stdout = _run(
        _context(tmp_path / "first", checkpoint_interval=0.000001), FakeModel(_thought)
    )
    saved = [m for m in stage_messages(stdout) if isinstance(m, CheckpointSaved)]
    resumed = FakeModel(_thought)
    context = stage_context(tmp_path / "second", eval_params(), resume_from=saved[-1].path)
    assert _run(context, resumed)[0] == 0
    assert resumed.opened == []


@pytest.mark.parametrize(
    ("text", "thinking", "answer"),
    [
        ("<think>a</think>print(1)", True, "print(1)"),
        ("<think>a</think>print('</think>')", True, "print('</think>')"),
        ("<think>cut off", True, ""),
        ("print(1)", False, "print(1)"),
        ("<think></think>print(1)", False, "print(1)"),
    ],
)
def test_final_answer_drops_the_thinking(text: str, thinking: bool, answer: str) -> None:
    assert final_answer(text, thinking) == answer
