import gzip
from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import JsonValue, ValidationError

from distillery.core.api import (
    DATASET_FILE,
    EXIT_RESUMABLE,
    Carried,
    ChatMessage,
    CheckpointSaved,
    Role,
    StageChannel,
    StageContext,
    StageMessage,
    TeacherError,
    read_records,
    write_records,
)
from distillery.core.testing import (
    REPLY_COST,
    EchoTeacher,
    SubprocessPool,
    run_stage,
    stage_context,
)
from distillery.core.testing.teacher import Reply
from distillery.domains.coding.asking import Call, Completion
from distillery.domains.coding.layout import SetFiles
from distillery.domains.coding.records import Exclusion, Language, Problem
from distillery.domains.coding.stages import dataset, solve, summarise, verify
from distillery.domains.coding.stages.dataset import NOTHING_TO_TRAIN_ON
from distillery.domains.coding.stages.summarise import UNSUMMARISED, summary_prompt
from distillery.domains.coding.stages.verify import UNSOLVED
from distillery.domains.coding.suite import prompt
from distillery.domains.coding.testing import (
    SOLUTION,
    SOLVERS,
    TESTS,
    WRONG_SOLUTION,
    asked_models,
    sample_problem,
    solution_answer,
)
from distillery.domains.coding.training import (
    COMPLETIONS_FILE,
    Chat,
    Solved,
    read_solutions,
    write_solutions,
)

SUMMARISER = "teacher/summariser"
LONGER_SOLUTION = "import sys\n" + SOLUTION
type Run = Callable[[StageContext, StageChannel], int]


def _problem(problem_id: str) -> Problem:
    """A problem with a statement of its own, so that each is asked a prompt of its own."""
    return sample_problem(problem_id, statement=f"# {problem_id}\n\nAdd two integers.\n")


def _given(tmp_path: Path, problems: Sequence[Problem]) -> SetFiles:
    given = SetFiles(tmp_path / "given")
    given.write_problems(problems)
    for problem in problems:
        given.write_tests(problem.id, TESTS)
    given.write_excluded([Exclusion(id="codeforces-1-z", reason="interactive problem")])
    return given


def _run(
    tmp_path: Path,
    run: Run,
    given: SetFiles,
    params: dict[str, JsonValue],
    resume_from: Path | None = None,
    *,
    stopping: bool = False,
) -> tuple[int, SetFiles, list[StageMessage]]:
    context = stage_context(tmp_path, params, inputs={"given": given.root}, resume_from=resume_from)
    code, messages = run_stage(run, context, stopping=stopping)
    return code, SetFiles(context.output_dir), messages


def _asking(*models: str, **params: JsonValue) -> dict[str, JsonValue]:
    """The params of a stage that asks ``models``, all served by one teacher, within $10."""
    teachers: dict[str, JsonValue] = {
        "free": {"plugin": {"kind": "openai_compatible"}, "models": list[JsonValue](models)}
    }
    return {"teachers": teachers, "models": asked_models(*models), "budget_usd": "10", **params}


def _excluded(files: SetFiles) -> dict[str, str]:
    return {exclusion.id: exclusion.reason for exclusion in files.read_excluded()}


def _solve_teacher(problems: Sequence[Problem]) -> EchoTeacher:
    """The first solver solves every problem; the second fails the last one."""
    replies: dict[tuple[str, str], Reply] = {
        (model, prompt(problem)): solution_answer(Language.PYTHON)
        for problem in problems
        for model in SOLVERS
    }
    replies[SOLVERS[1], prompt(problems[-1])] = TeacherError("provider down", REPLY_COST)
    return EchoTeacher(replies)


def _solve(teacher: EchoTeacher) -> Run:
    return lambda context, channel: solve.run(context, channel, teacher)


def test_solve_asks_each_solver_for_samples_of_each_problem(tmp_path: Path) -> None:
    problems = [_problem("codeforces-1-a"), _problem("codeforces-1-b")]
    given = _given(tmp_path, problems)
    teacher = _solve_teacher(problems)
    params = _asking(*SOLVERS, samples=2, concurrency=1)
    code, files, messages = _run(tmp_path, _solve(teacher), given, params)
    assert code == 0
    assert list(files.read_problems(Problem)) == problems
    assert _excluded(files) == {"codeforces-1-z": "interactive problem"}
    assert Carried(paths=tuple(given.tests_file(p.id) for p in problems)) in messages
    completions = list(read_records(files.root / COMPLETIONS_FILE, Completion))
    assert [c.id for c in completions] == [
        Call(problem_id=p.id, model=model, part=Language.PYTHON, sample=sample).id
        for p in problems
        for model in SOLVERS
        for sample in range(2)
    ]
    assert [c.failure for c in completions].count("provider down") == 2
    assert {c.reasoning for c in completions if c.failure is None} == {"Thinking it over."}
    assert len({(r.model, r.sample) for r in teacher.requests}) == 4


def test_solve_resumes_from_the_completions_it_received(tmp_path: Path) -> None:
    problems = [_problem("codeforces-1-a"), _problem("codeforces-1-b")]
    given = _given(tmp_path, problems)
    teacher = _solve_teacher(problems)
    params = _asking(*SOLVERS, samples=1, concurrency=1)
    code, _, messages = _run(tmp_path / "first", _solve(teacher), given, params, stopping=True)
    assert code == EXIT_RESUMABLE
    saved = messages[-1]
    assert isinstance(saved, CheckpointSaved)
    [checkpointed] = saved.path.rglob("*.jsonl.gz")
    assert b"Thinking it over." in gzip.decompress(checkpointed.read_bytes())
    code, files, _ = _run(tmp_path / "second", _solve(teacher), given, params, saved.path)
    assert code == 0
    assert len(teacher.requests) == 4
    assert len(list(read_records(files.root / COMPLETIONS_FILE, Completion))) == 4


def _completion(
    problem_id: str, source: str, sample: int, *, reasoning: str = "Thinking.", failure: str = ""
) -> Completion:
    call = Call(problem_id=problem_id, model=SOLVERS[0], part=Language.PYTHON, sample=sample)
    return Completion(
        id=call.id,
        call=call,
        text=f"Here it is:\n\n```python\n{source}```\n",
        reasoning=reasoning,
        failure=failure or None,
        cost_usd=Decimal(0),
    )


def _verify_input(tmp_path: Path) -> tuple[SetFiles, list[Completion]]:
    """A problem solved by the same program twice, a longer one and a wrong one; a problem only
    solved wrongly; and one whose only completion failed."""
    given = _given(tmp_path, [_problem(p) for p in ("codeforces-1-a", "codeforces-1-b", "c-1-c")])
    completions = [
        _completion("codeforces-1-a", SOLUTION, 0),
        _completion("codeforces-1-a", SOLUTION.replace("\n", "\n\n", 1), 1),
        _completion("codeforces-1-a", LONGER_SOLUTION, 2, reasoning=""),
        _completion("codeforces-1-a", WRONG_SOLUTION, 3),
        _completion("codeforces-1-b", WRONG_SOLUTION, 0),
        _completion("c-1-c", SOLUTION, 0, failure="cut short"),
    ]
    write_records(given.root / COMPLETIONS_FILE, completions)
    return given, completions


def _verify(context: StageContext, channel: StageChannel) -> int:
    return verify.run(context, channel, SubprocessPool())


SANDBOX: dict[str, JsonValue] = {"sandbox": {"kind": "local"}}


def test_verify_keeps_the_shortest_distinct_programs_that_pass(tmp_path: Path) -> None:
    given, completions = _verify_input(tmp_path)
    code, files, _ = _run(tmp_path, _verify, given, SANDBOX)
    assert code == 0
    assert [problem.id for problem in files.read_problems(Problem)] == ["codeforces-1-a"]
    assert list(read_solutions(files.root)) == [
        Solved(
            id=completions[0].id,
            problem_id="codeforces-1-a",
            model=SOLVERS[0],
            program=SOLUTION,
            reasoning="Thinking.",
        ),
        Solved(
            id=completions[2].id,
            problem_id="codeforces-1-a",
            model=SOLVERS[0],
            program=LONGER_SOLUTION,
            reasoning=completions[2].text,
        ),
    ]
    excluded = _excluded(files)
    assert excluded["c-1-c"] == UNSOLVED
    assert excluded["codeforces-1-b"].startswith("no solution passes: test 1: wrong answer")


def test_verify_resumes_from_the_programs_it_judged(tmp_path: Path) -> None:
    given, _ = _verify_input(tmp_path)
    code, _, messages = _run(tmp_path / "first", _verify, given, SANDBOX, stopping=True)
    assert code == EXIT_RESUMABLE
    saved = messages[-1]
    assert isinstance(saved, CheckpointSaved)
    assert saved.step == 1
    code, files, _ = _run(tmp_path / "second", _verify, given, SANDBOX, saved.path)
    assert code == 0
    assert len(list(read_solutions(files.root))) == 2


def _solved(problem_id: str, number: int, summary: str | None = None) -> Solved:
    return Solved(
        id=f"{problem_id}#{number}",
        problem_id=problem_id,
        model=SOLVERS[0],
        program=SOLUTION,
        reasoning=f"Hmm, wait, {number}.",
        summary=summary,
    )


def _summarise_input(
    tmp_path: Path, replies: Mapping[str, Reply]
) -> tuple[SetFiles, list[Solved], EchoTeacher]:
    """Solutions of two problems, each summarised with its reply in ``replies``."""
    problems = {p: _problem(p) for p in ("codeforces-1-a", "codeforces-1-b")}
    given = _given(tmp_path, list(problems.values()))
    solutions = [_solved(p, n) for p, n in (("codeforces-1-a", 1), ("codeforces-1-a", 2))]
    solutions.append(_solved("codeforces-1-b", 1))
    write_solutions(given.root, solutions)
    teacher = EchoTeacher(
        {(SUMMARISER, summary_prompt(problems[s.problem_id], s)): replies[s.id] for s in solutions}
    )
    return given, solutions, teacher


def test_summarise_keeps_the_solutions_it_summarised(tmp_path: Path) -> None:
    replies: dict[str, Reply] = {
        "codeforces-1-a#1": "  I add the two numbers.\n",
        "codeforces-1-a#2": TeacherError("provider down", REPLY_COST),
        "codeforces-1-b#1": "   ",
    }
    given, solutions, teacher = _summarise_input(tmp_path, replies)
    code, files, _ = _run(
        tmp_path,
        lambda context, channel: summarise.run(context, channel, teacher),
        given,
        _asking(SUMMARISER),
    )
    assert code == 0
    assert list(read_solutions(files.root)) == [
        solutions[0].model_copy(update={"summary": "I add the two numbers."})
    ]
    assert [problem.id for problem in files.read_problems(Problem)] == ["codeforces-1-a"]
    assert _excluded(files)["codeforces-1-b"] == UNSUMMARISED
    assert len(teacher.requests) == 3


def test_summarise_asks_one_model_for_its_summaries() -> None:
    with pytest.raises(ValidationError, match="exactly one model"):
        summarise.SummariseParams.model_validate(_asking(SUMMARISER, SOLVERS[0]))


def test_summary_prompt_holds_the_problem_reasoning_and_program() -> None:
    problem, solution = _problem("codeforces-1-a"), _solved("codeforces-1-a", 1)
    asked = summary_prompt(problem, solution)
    assert problem.statement.rstrip() in asked
    assert solution.reasoning in asked
    assert f"```python\n{SOLUTION}```" in asked


def test_dataset_writes_a_chat_per_summarised_solution(tmp_path: Path) -> None:
    problem = _problem("codeforces-1-a")
    given = _given(tmp_path, [problem])
    write_solutions(
        given.root,
        [_solved(problem.id, 2, "Add them, second."), _solved(problem.id, 1, "Add them.")],
    )
    code, files, _ = _run(tmp_path, dataset.run, given, {})
    assert code == 0
    chats = list(read_records(files.root / DATASET_FILE, Chat))
    assert chats[0] == Chat(
        messages=(
            ChatMessage(role=Role.USER, content=prompt(problem)),
            ChatMessage(
                role=Role.ASSISTANT,
                content=f"<think>\nAdd them.\n</think>\n\n```python\n{SOLUTION}```",
            ),
        )
    )
    assert "second" in chats[1].messages[1].content


def test_dataset_fails_without_a_solution_to_train_on(tmp_path: Path) -> None:
    given = _given(tmp_path, [])
    write_solutions(given.root, [])
    with pytest.raises(ValueError, match=NOTHING_TO_TRAIN_ON):
        _run(tmp_path, dataset.run, given, {})


def test_dataset_refuses_a_solution_without_a_summary() -> None:
    with pytest.raises(ValueError, match="has no summary"):
        dataset.chat(_problem("codeforces-1-a"), _solved("codeforces-1-a", 1))
