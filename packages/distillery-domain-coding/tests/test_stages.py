import gzip
import io
import json
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import Any, Final

import pytest
from pydantic import JsonValue, ValidationError

from distillery.core.api import (
    EXIT_QUOTA_SPENT,
    EXIT_RESUMABLE,
    Carried,
    CheckpointSaved,
    ModuleProgram,
    Progress,
    StageKind,
    StageMessage,
    StageProgram,
    TeacherCost,
    TeacherError,
    TeacherQuotaError,
    TeacherRejectedError,
    files_under,
)
from distillery.core.testing import (
    REPLY_COST,
    EchoTeacher,
    SubprocessPool,
    check_stage_entry_point,
    cut_short,
    run_stage,
    stage_channel,
    stage_context,
    stage_messages,
)
from distillery.core.testing.teacher import Reply
from distillery.domains.coding.generation import (
    CHECKER_FILE,
    checker_prompt,
    kit_prompt,
    solution_prompt,
)
from distillery.domains.coding.layout import SetFiles
from distillery.domains.coding.records import (
    Candidate,
    Exclusion,
    Generation,
    Language,
    Problem,
    Program,
    Solution,
    Test,
    ValidatorJudge,
    python,
)
from distillery.domains.coding.stages import (
    Judged,
    agree,
    collect,
    dataset,
    generate,
    input_set,
    publish,
    select,
    solve,
    summarise,
    verify,
)
from distillery.domains.coding.stages import filter as filter_stage
from distillery.domains.coding.stages.filter import FilterParams, decide
from distillery.domains.coding.stages.generate import BUDGET_SPENT, OUTSIDE_SAMPLE
from distillery.domains.coding.stages.publish import (
    Published,
    PublishParams,
    choose_subsets,
    dataset_card,
)
from distillery.domains.coding.testing import (
    CODEFORCES_ROBOTS,
    CPP_SOLUTION,
    NO_CHECKERS,
    RELEASED_AFTER,
    SAMPLE,
    SOLUTION,
    SOLVERS,
    TESTS,
    VALIDATOR,
    WRONG_SOLUTION,
    CodeforcesProblem,
    Package,
    asked_models,
    codeforces_site,
    contest_archive,
    generated_candidate,
    kit_answer,
    sample_candidate,
    sample_generation,
    sample_problem,
    solution_answer,
    web_client,
)
from distillery.domains.coding.web import REQUEST_SECONDS

SANDBOX: dict[str, JsonValue] = {"kind": "local"}


@pytest.mark.parametrize(
    ("kind", "program"),
    [
        (StageKind.COLLECT, collect.PROGRAM),
        (StageKind.GENERATE, generate.PROGRAM),
        (StageKind.AGREE, agree.PROGRAM),
        (StageKind.FILTER, filter_stage.PROGRAM),
        (StageKind.PUBLISH, publish.PROGRAM),
        (StageKind.SELECT, select.PROGRAM),
        (StageKind.SOLVE, solve.PROGRAM),
        (StageKind.VERIFY, verify.PROGRAM),
        (StageKind.SUMMARISE, summarise.PROGRAM),
        (StageKind.DATASET, dataset.PROGRAM),
    ],
)
def test_installs_the_builder_stages(kind: StageKind, program: StageProgram) -> None:
    check_stage_entry_point(kind, program)


def test_a_builder_stage_reads_exactly_one_input(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="expected one input stage, got none"):
        input_set(stage_context(tmp_path))
    two = stage_context(tmp_path, inputs={"a": tmp_path / "a", "b": tmp_path / "b"})
    with pytest.raises(ValueError, match="expected at most one input stage"):
        input_set(two)


@pytest.mark.parametrize(
    ("program", "takes", "refused"),
    [
        (collect.PROGRAM, [], StageKind.COLLECT),
        (generate.PROGRAM, [StageKind.COLLECT], StageKind.AGREE),
        (agree.PROGRAM, [StageKind.GENERATE], StageKind.COLLECT),
        (filter_stage.PROGRAM, [StageKind.AGREE], StageKind.GENERATE),
        (publish.PROGRAM, [StageKind.FILTER], StageKind.AGREE),
        (select.PROGRAM, [], StageKind.COLLECT),
        (solve.PROGRAM, [StageKind.SELECT], StageKind.VERIFY),
        (verify.PROGRAM, [StageKind.SOLVE], StageKind.SELECT),
        (summarise.PROGRAM, [StageKind.VERIFY], StageKind.SOLVE),
        (dataset.PROGRAM, [StageKind.SUMMARISE], StageKind.VERIFY),
    ],
)
def test_each_builder_stage_takes_the_set_of_the_stage_before_it(
    program: ModuleProgram[Any], takes: list[StageKind], refused: StageKind
) -> None:
    program.inputs.check(takes)
    with pytest.raises(ValueError, match=rf"cannot take the outputs of {refused}|at most 0"):
        program.inputs.check([refused])


def _url(contest: str) -> str:
    return f"https://example.org/{contest}/solutions.zip"


def _source(contest: str) -> dict[str, JsonValue]:
    return {
        "kind": "archive",
        "url": _url(contest),
        "contest": contest,
        "difficulty": "easy",
    }


def _collect(
    tmp_path: Path,
    sources: Sequence[JsonValue],
    pages: Mapping[str, bytes],
    *,
    robots: str | None = None,
    sleeps: list[float] | None = None,
    stopping: bool = False,
    resume_from: Path | None = None,
) -> tuple[int, SetFiles, str]:
    stdout = io.StringIO()
    params: dict[str, JsonValue] = {
        "sources": list(sources),
        "released_after": RELEASED_AFTER.isoformat(),
    }
    context = stage_context(tmp_path, params, resume_from=resume_from)
    channel = stage_channel(stdout, stopping=stopping)
    code = collect.run(
        context,
        channel,
        lambda: web_client(pages, robots),
        (sleeps if sleeps is not None else []).append,
    )
    return code, SetFiles(context.output_dir), stdout.getvalue()


def _archives(archives: Mapping[str, bytes]) -> dict[str, bytes]:
    return {_url(contest): archive for contest, archive in archives.items()}


def test_collects_problems_of_contests_after_the_release(tmp_path: Path) -> None:
    archives = {
        "fpc2026": contest_archive(
            [
                Package(name="addition"),
                Package(name="drawing", figure=True),
                Package(name="talk", interactive=True),
            ]
        ),
        "old2025": contest_archive([Package(name="addition")], start=date(2026, 1, 1)),
    }
    sources = [_source(contest) for contest in ("fpc2026", "old2025", "gone2026")]
    code, files, stdout = _collect(tmp_path, sources, _archives(archives))
    assert code == 0
    candidates = list(files.read_problems(Candidate))
    assert [candidate.id for candidate in candidates] == [
        "icpc-fpc2026-addition",
        "icpc-fpc2026-drawing",
    ]
    assert [candidate.figure for candidate in candidates] == [False, True]
    assert tuple(files.read_tests("icpc-fpc2026-addition")) == TESTS
    excluded = {exclusion.id: exclusion.reason for exclusion in files.read_excluded()}
    assert excluded["icpc-fpc2026-talk"] == "interactive problem"
    assert excluded["icpc-old2025-addition"] == (
        "contest started on 2026-01-01, not after 2026-02-27"
    )
    assert excluded["icpc-gone2026"].startswith("source not fetched: cannot download")
    assert stage_messages(stdout)[-1] == Progress(step=5)


def test_collect_resumes_without_fetching_the_problems_it_read(tmp_path: Path) -> None:
    site = codeforces_site([CodeforcesProblem(), CodeforcesProblem(index="C")])
    sources: list[JsonValue] = [{"kind": "codeforces"}]
    code, _, stdout = _collect(
        tmp_path / "first", sources, site, robots=CODEFORCES_ROBOTS, stopping=True
    )
    assert code == EXIT_RESUMABLE
    saved = stage_messages(stdout)[-1]
    assert isinstance(saved, CheckpointSaved)
    assert saved.step == 1
    sleeps: list[float] = []
    code, files, _ = _collect(
        tmp_path / "second",
        sources,
        site,
        robots=CODEFORCES_ROBOTS,
        sleeps=sleeps,
        resume_from=saved.path,
    )
    assert code == 0
    assert [candidate.id for candidate in files.read_problems(Candidate)] == [
        "codeforces-2290-a",
        "codeforces-2290-c",
    ]
    assert list(files.read_tests("codeforces-2290-a")) == [SAMPLE]
    assert sleeps == [REQUEST_SECONDS] * 3


def test_collects_codeforces_problems_requests_apart(tmp_path: Path) -> None:
    sleeps: list[float] = []
    site = codeforces_site([CodeforcesProblem(), CodeforcesProblem(index="B", rating=None)])
    code, files, _ = _collect(
        tmp_path, [{"kind": "codeforces"}], site, robots=CODEFORCES_ROBOTS, sleeps=sleeps
    )
    assert code == 0
    assert [candidate.id for candidate in files.read_problems(Candidate)] == ["codeforces-2290-a"]
    assert list(files.read_tests("codeforces-2290-a")) == [SAMPLE]
    assert [exclusion.id for exclusion in files.read_excluded()] == ["codeforces-2290-b"]
    assert sleeps == [REQUEST_SECONDS] * 3


@pytest.mark.parametrize(
    "source", [_source("fpc2026"), {"kind": "codeforces"}], ids=["archive", "codeforces"]
)
def test_each_source_is_a_different_one(source: dict[str, JsonValue]) -> None:
    with pytest.raises(ValidationError, match="different one"):
        collect.CollectParams.model_validate(
            {"sources": [source, source], "released_after": RELEASED_AFTER}
        )


KIT_MODEL = "teacher/kit"


def _statement(problem_id: str) -> str:
    """A statement of its own for each problem, so that each is asked a prompt of its own."""
    return f"# {problem_id}\n\nAdd two integers.\n"


def _generated(problem_id: str, **changes: Any) -> Candidate:
    return generated_candidate(problem_id, statement=_statement(problem_id), **changes)


def _script(
    candidate: Candidate,
    kit: Reply | None = None,
    solutions: Mapping[tuple[str, Language], Reply] | None = None,
) -> dict[tuple[str, str], Reply]:
    """What the teachers answer for ``candidate``: ``kit`` and ``solutions`` replace the
    default answers, a unique-answer kit and a correct solution from each solver in each
    language."""
    replies: dict[tuple[str, str], Reply] = {
        (KIT_MODEL, kit_prompt(candidate)): kit_answer() if kit is None else kit
    }
    for model in SOLVERS:
        for language in Language:
            answer = (solutions or {}).get((model, language), solution_answer(language))
            replies[model, solution_prompt(candidate, language)] = answer
    return replies


def _generate_input(tmp_path: Path, candidates: Sequence[Candidate]) -> Path:
    given = SetFiles(tmp_path / "collected")
    given.write_problems(sorted(candidates, key=lambda candidate: candidate.id))
    for candidate in candidates:
        given.write_tests(candidate.id, [SAMPLE])
    given.write_excluded([Exclusion(id="codeforces-2290-z", reason="interactive problem")])
    return given.root


def _teachers(models: Sequence[str]) -> dict[str, JsonValue]:
    """Generate's ``teachers`` param: ``free`` serves the second solver among ``models``, and
    ``paid`` the others."""
    sections: dict[str, JsonValue] = {
        name: {"plugin": {"kind": "openai_compatible"}, "models": list[JsonValue](served)}
        for name, served in (
            ("paid", [model for model in models if model != SOLVERS[1]]),
            ("free", [model for model in models if model == SOLVERS[1]]),
        )
        if served
    }
    return sections


def _generate_params(**params: JsonValue) -> dict[str, JsonValue]:
    """Generate's params: ``params`` over a kit model, two solvers, the teachers that serve
    ``models`` and a $10 budget."""
    models = params.pop("models", asked_models(KIT_MODEL, *SOLVERS))
    assert isinstance(models, dict)
    return {
        "teachers": _teachers(list(models)),
        "kit_model": KIT_MODEL,
        "solvers": list(SOLVERS),
        "models": models,
        "budget_usd": "10",
        "seed": 5,
        **params,
    }


def _generate(
    tmp_path: Path,
    given: Path,
    teacher: EchoTeacher,
    resume_from: Path | None = None,
    *,
    stopping: bool = False,
    **params: JsonValue,
) -> tuple[int, SetFiles, list[StageMessage]]:
    context = stage_context(
        tmp_path, _generate_params(**params), inputs={"collect": given}, resume_from=resume_from
    )
    code, messages = run_stage(
        lambda context, channel: generate.run(context, channel, teacher), context, stopping=stopping
    )
    return code, SetFiles(context.output_dir), messages


def _costs(messages: Sequence[StageMessage]) -> dict[str, Decimal]:
    costs: dict[str, Decimal] = {}
    for message in messages:
        if isinstance(message, TeacherCost):
            costs[message.source] = costs.get(message.source, Decimal()) + message.amount_usd
    return costs


def test_generates_what_makes_the_tests_of_problems_without_official_ones(
    tmp_path: Path,
) -> None:
    official = sample_candidate("icpc-fpc2026-addition")
    unique = _generated("codeforces-2290-a")
    any_answer = _generated("codeforces-2290-b")
    no_kit = _generated("codeforces-2290-c")
    unreadable = _generated("codeforces-2290-d")
    few = _generated("codeforces-2290-e")
    failing: dict[tuple[str, Language], Reply] = {
        (SOLVERS[0], Language.PYTHON): cut_short(9),
        (SOLVERS[0], Language.CPP): TeacherError("provider down", REPLY_COST),
        (SOLVERS[1], Language.CPP): "I cannot solve this.",
    }
    teacher = EchoTeacher(
        {
            **_script(unique),
            **_script(any_answer, kit=kit_answer(any_answer=True)),
            **_script(no_kit, kit=TeacherError("provider down")),
            **_script(unreadable, kit="No idea."),
            **_script(few, solutions=failing),
        }
    )
    candidates = [official, unique, any_answer, no_kit, unreadable, few]
    code, files, messages = _generate(tmp_path, _generate_input(tmp_path, candidates), teacher)
    assert code == 0
    kept = {candidate.id: candidate for candidate in files.read_problems(Candidate)}
    assert kept[official.id] == official
    generation = sample_generation()
    assert kept[unique.id] == unique.model_copy(update={"generation": generation})
    assert kept[any_answer.id].judge == ValidatorJudge(
        sources={CHECKER_FILE: VALIDATOR}, written_by=KIT_MODEL
    )
    assert list(kept) == [unique.id, any_answer.id, official.id]
    assert tuple(files.read_tests(unique.id)) == (SAMPLE,)
    excluded = {exclusion.id: exclusion.reason for exclusion in files.read_excluded()}
    assert excluded == {
        "codeforces-2290-c": "no test kit: provider down",
        "codeforces-2290-d": "test kit unreadable: no ANSWERS line",
        "codeforces-2290-e": "fewer than 2 solutions written: "
        "teacher/a python: cut short at max_tokens by echo after 9 reasoning tokens; "
        "teacher/a cpp: provider down; "
        "teacher/b cpp: no cpp code block",
        "codeforces-2290-z": "interactive problem",
    }
    assert len(teacher.requests) == 5 * 3 + 2
    assert _costs(messages) == {
        f"paid {KIT_MODEL}": 4 * REPLY_COST,
        f"paid {SOLVERS[0]}": 6 * REPLY_COST,
        f"free {SOLVERS[1]}": 6 * REPLY_COST,
    }


def test_generates_for_a_balanced_sample_only(tmp_path: Path) -> None:
    candidates = [
        *(_generated(f"codeforces-2290-{n}") for n in "abc"),
        *(_generated(f"codeforces-2291-{n}", difficulty="hard") for n in "abc"),
    ]
    teacher = EchoTeacher({key: reply for c in candidates for key, reply in _script(c).items()})
    given = _generate_input(tmp_path, candidates)
    code, files, _ = _generate(tmp_path, given, teacher, sample=2)
    assert code == 0
    kept = [candidate.difficulty for candidate in files.read_problems(Candidate)]
    assert sorted(kept) == ["easy", "hard"]
    reasons = [exclusion.reason for exclusion in files.read_excluded()]
    assert reasons.count(OUTSIDE_SAMPLE) == 4


def test_starts_no_completion_once_the_budget_is_spent(tmp_path: Path) -> None:
    candidates = [_generated(f"codeforces-2290-{n}") for n in "ab"]
    teacher = EchoTeacher({key: reply for c in candidates for key, reply in _script(c).items()})
    given = _generate_input(tmp_path, candidates)
    code, files, messages = _generate(
        tmp_path, given, teacher, budget_usd=str(7 * REPLY_COST), concurrency=1
    )
    assert code == 0
    assert len(teacher.requests) == 7
    assert len(list(files.read_problems(Candidate))) == 1
    assert [exclusion.reason for exclusion in files.read_excluded()] == [
        BUDGET_SPENT,
        "interactive problem",
    ]
    assert sum(_costs(messages).values()) == 7 * REPLY_COST


def test_asks_each_model_with_its_own_max_tokens_and_effort(tmp_path: Path) -> None:
    candidate = _generated("codeforces-2290-a")
    teacher = EchoTeacher(_script(candidate))
    models: dict[str, JsonValue] = {
        KIT_MODEL: {"max_tokens": 393216, "reasoning": "high"},
        SOLVERS[0]: {"max_tokens": 131072, "reasoning": "low"},
        SOLVERS[1]: {"max_tokens": 65536, "reasoning": "none"},
    }
    given = _generate_input(tmp_path, [candidate])
    code, _, _ = _generate(tmp_path, given, teacher, models=models)
    assert code == 0
    assert {(r.model, r.max_tokens, r.reasoning) for r in teacher.requests} == {
        (KIT_MODEL, 393216, "high"),
        (SOLVERS[0], 131072, "low"),
        (SOLVERS[1], 65536, "none"),
    }


@pytest.mark.parametrize(
    "names", [(KIT_MODEL, SOLVERS[0]), (KIT_MODEL, *SOLVERS, "teacher/c")], ids=["fewer", "more"]
)
def test_models_give_exactly_the_kit_model_and_solvers(names: tuple[str, ...]) -> None:
    with pytest.raises(ValidationError, match="exactly the kit model and solvers"):
        generate.GenerateParams.model_validate(_generate_params(models=asked_models(*names)))


def test_generate_resumes_from_the_completions_it_received(tmp_path: Path) -> None:
    candidates = [_generated(f"codeforces-2290-{n}") for n in "ab"]
    teacher = EchoTeacher({key: reply for c in candidates for key, reply in _script(c).items()})
    given = _generate_input(tmp_path, candidates)
    code, _, messages = _generate(tmp_path / "first", given, teacher, stopping=True, concurrency=1)
    assert code == EXIT_RESUMABLE
    assert messages[0] == TeacherCost(amount_usd=REPLY_COST, source=f"paid {KIT_MODEL}")
    assert messages[1] == Progress(step=1)
    saved = messages[-1]
    assert isinstance(saved, CheckpointSaved)
    assert saved.step == 1
    [completions] = saved.path.rglob("*.jsonl.gz")
    assert b"Thinking" not in gzip.decompress(completions.read_bytes())
    code, files, messages = _generate(tmp_path / "second", given, teacher, resume_from=saved.path)
    assert code == 0
    assert len(teacher.requests) == 10
    assert len(list(files.read_problems(Candidate))) == 2
    assert not [m for m in messages if isinstance(m, CheckpointSaved)]
    assert sum(_costs(messages).values()) == 9 * REPLY_COST


def test_generate_checkpoints_and_fails_when_the_teacher_refuses_every_call(
    tmp_path: Path,
) -> None:
    candidates = [_generated(f"codeforces-2290-{n}") for n in "ab"]
    rejected = TeacherRejectedError("credit spent", REPLY_COST)
    teacher = EchoTeacher({**_script(candidates[0]), **_script(candidates[1], kit=rejected)})
    stdout = io.StringIO()
    given = _generate_input(tmp_path, candidates)
    context = stage_context(tmp_path, _generate_params(concurrency=1), inputs={"collect": given})
    with pytest.raises(TeacherRejectedError, match="credit spent"):
        generate.run(context, stage_channel(stdout), teacher)
    messages = stage_messages(stdout.getvalue())
    saved = messages[-1]
    assert isinstance(saved, CheckpointSaved)
    assert saved.step == 5
    assert _costs(messages)[f"paid {KIT_MODEL}"] == 2 * REPLY_COST


def test_generate_checkpoints_and_stops_when_a_teacher_quota_is_spent(tmp_path: Path) -> None:
    candidates = [_generated(f"codeforces-2290-{n}") for n in "ab"]
    capped = TeacherQuotaError("free-models-per-day")
    teacher = EchoTeacher({**_script(candidates[0]), **_script(candidates[1], kit=capped)})
    given = _generate_input(tmp_path, candidates)
    code, _, messages = _generate(tmp_path / "first", given, teacher, concurrency=1)
    assert code == EXIT_QUOTA_SPENT
    saved = messages[-1]
    assert isinstance(saved, CheckpointSaved)
    assert saved.step == 5
    teacher = EchoTeacher({key: reply for c in candidates for key, reply in _script(c).items()})
    code, files, _ = _generate(tmp_path / "second", given, teacher, resume_from=saved.path)
    assert code == 0
    assert len(teacher.requests) == 5
    assert len(list(files.read_problems(Candidate))) == 2


def _checker_script(candidate: Candidate, **replies: Reply) -> dict[tuple[str, str], Reply]:
    """What the teachers answer when asked for ``candidate``'s checker: ``replies`` by model, and
    ``VALIDATOR`` from every other model."""
    return {
        (model, checker_prompt(candidate)): replies.get(
            model, solution_answer(Language.CPP, VALIDATOR)
        )
        for model in (KIT_MODEL, *SOLVERS)
    }


def _needs_checker(problem_id: str) -> Candidate:
    return sample_candidate(problem_id, statement=_statement(problem_id), needs_checker=True)


def test_asks_teachers_for_the_checkers_of_official_problems_that_need_one(
    tmp_path: Path,
) -> None:
    written = _needs_checker("coci-2026-contest5-a")
    unwritten = _needs_checker("coci-2026-contest5-b")
    teacher = EchoTeacher(
        {
            **_checker_script(written, **{SOLVERS[0]: "No idea."}),
            **_checker_script(
                unwritten,
                **{model: TeacherError("provider down") for model in (KIT_MODEL, *SOLVERS)},
            ),
        }
    )
    given = _generate_input(tmp_path, [written, unwritten])
    code, files, _ = _generate(tmp_path, given, teacher, sample=1)
    assert code == 0
    [kept] = files.read_problems(Candidate)
    assert kept == written.model_copy(
        update={
            "checkers": tuple(
                ValidatorJudge(sources={CHECKER_FILE: VALIDATOR}, written_by=model)
                for model in (KIT_MODEL, SOLVERS[1])
            )
        }
    )
    excluded = {exclusion.id: exclusion.reason for exclusion in files.read_excluded()}
    assert excluded[unwritten.id] == (
        "no checker written: teacher/kit: provider down; teacher/a: provider down; "
        "teacher/b: provider down"
    )


def test_asks_each_model_for_one_checker_before_any_test_kit(tmp_path: Path) -> None:
    checked = _needs_checker("coci-2026-contest5-a")
    generated = _generated("codeforces-2290-a")
    teacher = EchoTeacher({**_checker_script(checked), **_script(generated)})
    given = _generate_input(tmp_path, [checked, generated])
    code, files, _ = _generate(
        tmp_path,
        given,
        teacher,
        solvers=[KIT_MODEL, SOLVERS[0]],
        models=asked_models(KIT_MODEL, SOLVERS[0]),
        budget_usd=str(2 * REPLY_COST),
        concurrency=1,
    )
    assert code == 0
    assert [(request.model, request.messages[-1].content) for request in teacher.requests] == [
        (KIT_MODEL, checker_prompt(checked)),
        (SOLVERS[0], checker_prompt(checked)),
    ]
    assert [candidate.id for candidate in files.read_problems(Candidate)] == [checked.id]
    assert {e.id: e.reason for e in files.read_excluded()}[generated.id] == BUDGET_SPENT


DISAGREES: Final = "a, b = map(int, input().split())\nprint(3 if a == 1 else a * b)\n"
"""Passes the sample, and disagrees with ``SOLUTION`` on every generated input."""
SLOW_ON_LARGE: Final = (
    "import time\na, b = map(int, input().split())\nif a >= 25: time.sleep(3)\nprint(a + b)\n"
)
"""Passes the sample, and times out on the generated inputs of the largest indexes."""


def _solutions(*sources: tuple[Language, str]) -> Generation:
    return sample_generation(
        *(
            Solution(model=f"teacher/{number}", language=language, source=source)
            for number, (language, source) in enumerate(sources)
        )
    )


def _agree_input(tmp_path: Path, candidates: Sequence[Candidate]) -> Path:
    given = SetFiles(tmp_path / "generated")
    given.write_problems(sorted(candidates, key=lambda candidate: candidate.id))
    for candidate in candidates:
        given.write_tests(candidate.id, TESTS if candidate.generation is None else [SAMPLE])
    given.write_excluded([Exclusion(id="codeforces-2290-z", reason="interactive problem")])
    return given.root


def _agree(
    tmp_path: Path, given: Path, resume_from: Path | None = None, *, stopping: bool = False
) -> tuple[int, SetFiles, list[StageMessage]]:
    params: dict[str, JsonValue] = {"sandbox": SANDBOX}
    context = stage_context(tmp_path, params, inputs={"generate": given}, resume_from=resume_from)
    code, messages = run_stage(
        lambda context, channel: agree.run(context, channel, SubprocessPool()),
        context,
        stopping=stopping,
    )
    return code, SetFiles(context.output_dir), messages


def _generated_tests(files: SetFiles, problem_id: str) -> list[Test]:
    return [test for test in files.read_tests(problem_id) if test.name.startswith("generated-")]


def test_keeps_the_generated_tests_the_solutions_agree_on(tmp_path: Path) -> None:
    official = sample_candidate("icpc-fpc2026-addition")
    agreeing = _generated("codeforces-2290-a", generation=sample_generation())
    checked = _generated(
        "codeforces-2290-b",
        judge=ValidatorJudge(sources={CHECKER_FILE: VALIDATOR}),
        generation=sample_generation(),
    )
    slow = _generated(
        "codeforces-2290-c",
        source_time_seconds=0.2,
        generation=_solutions(
            (Language.PYTHON, SLOW_ON_LARGE),
            (Language.PYTHON, SOLUTION),
            (Language.CPP, CPP_SOLUTION),
        ),
    )
    unstated = _generated(
        "codeforces-2290-d",
        source_time_seconds=None,
        references=(python(SOLUTION), python(WRONG_SOLUTION)),
        generation=_solutions((Language.CPP, CPP_SOLUTION), (Language.CPP, CPP_SOLUTION)),
    )
    candidates = [official, agreeing, checked, slow, unstated]
    code, files, _ = _agree(tmp_path, _agree_input(tmp_path, candidates))
    assert code == 0
    kept = {candidate.id: candidate for candidate in files.read_problems(Candidate)}
    assert list(kept) == [agreeing.id, checked.id, slow.id, unstated.id, official.id]
    assert kept[official.id] == official
    assert tuple(files.read_tests(official.id)) == TESTS
    assert kept[agreeing.id].references == (python(SOLUTION), python(SOLUTION))
    assert kept[slow.id].references == (python(SLOW_ON_LARGE), python(SOLUTION))
    assert kept[unstated.id].references == (python(SOLUTION),)
    assert len(_generated_tests(files, unstated.id)) == 30
    tests = list(files.read_tests(agreeing.id))
    assert tests[0] == SAMPLE
    assert len(tests) == 31
    assert tests[5] == Test(name="generated-04", input="4 7\n", answer="11\n")
    assert len(_generated_tests(files, checked.id)) == 30
    assert len(_generated_tests(files, slow.id)) == 30
    assert [e.id for e in files.read_excluded()] == ["codeforces-2290-z"]


def test_excludes_problems_the_solutions_do_not_agree_on(tmp_path: Path) -> None:
    candidates = [
        _generated("codeforces-2290-a"),
        _generated(
            "codeforces-2290-b",
            generation=_solutions((Language.PYTHON, SOLUTION), (Language.PYTHON, WRONG_SOLUTION)),
        ),
        _generated(
            "codeforces-2290-c",
            generation=_solutions(
                (Language.PYTHON, SOLUTION),
                (Language.CPP, CPP_SOLUTION),
                (Language.PYTHON, DISAGREES),
            ),
        ),
        _generated(
            "codeforces-2290-d",
            references=(python(WRONG_SOLUTION),),
            generation=_solutions((Language.PYTHON, SOLUTION), (Language.PYTHON, WRONG_SOLUTION)),
        ),
        _generated(
            "codeforces-2290-e",
            generation=sample_generation().model_copy(
                update={"generator": "import sys\nsys.exit('broken')\n"}
            ),
        ),
    ]
    code, files, _ = _agree(tmp_path, _agree_input(tmp_path, candidates))
    assert code == 0
    assert list(files.read_problems(Candidate)) == []
    excluded = {exclusion.id: exclusion.reason for exclusion in files.read_excluded()}
    assert excluded == {
        "codeforces-2290-a": "no generated test kit",
        "codeforces-2290-b": "fewer than 2 solutions pass the samples: "
        "teacher/1 python: test 1: wrong answer: token 1 is '-1', expected '3'",
        "codeforces-2290-c": "the solutions agree on 0 of 30 generated inputs, fewer than 20",
        "codeforces-2290-e": "the solutions agree on 0 of 30 generated inputs, fewer than 20; "
        "the generator fails on 30 of 30 inputs, the first with runtime error (exit 1): broken",
        "codeforces-2290-d": "fewer than 2 solutions pass the samples: "
        "source python: test 1: wrong answer: token 1 is '-1', expected '3'; "
        "teacher/1 python: test 1: wrong answer: token 1 is '-1', expected '3'",
        "codeforces-2290-z": "interactive problem",
    }


REJECTS_ALL: Final = "int main() { return 43; }\n"
"""A checker that rejects every answer."""


def _checker(model: str, source: str) -> ValidatorJudge:
    return ValidatorJudge(sources={CHECKER_FILE: source}, written_by=model)


def test_judges_with_the_first_checker_that_accepts_every_official_answer(
    tmp_path: Path,
) -> None:
    accepting = _checker(SOLVERS[0], VALIDATOR)
    checked = sample_candidate(
        "coci-2026-contest5-a",
        needs_checker=True,
        checkers=(_checker(KIT_MODEL, REJECTS_ALL), accepting, _checker(SOLVERS[1], VALIDATOR)),
    )
    rejected = sample_candidate(
        "coci-2026-contest5-b", needs_checker=True, checkers=(_checker(KIT_MODEL, REJECTS_ALL),)
    )
    code, files, _ = _agree(tmp_path, _agree_input(tmp_path, [checked, rejected]))
    assert code == 0
    [kept] = files.read_problems(Candidate)
    assert kept == checked.model_copy(update={"judge": accepting, **NO_CHECKERS})
    assert tuple(files.read_tests(checked.id)) == TESTS
    excluded = {exclusion.id: exclusion.reason for exclusion in files.read_excluded()}
    assert excluded[rejected.id] == (
        "no checker accepts every official answer: teacher/kit rejects sample/1: wrong answer: "
    )


def test_agree_resumes_from_the_problems_it_finished(tmp_path: Path) -> None:
    candidates = [_generated(f"codeforces-2290-{n}", generation=sample_generation()) for n in "ab"]
    given = _agree_input(tmp_path, candidates)
    code, _, messages = _agree(tmp_path / "first", given, stopping=True)
    assert code == EXIT_RESUMABLE
    saved = messages[-1]
    assert isinstance(saved, CheckpointSaved)
    assert saved.step == 1
    code, files, messages = _agree(tmp_path / "second", given, resume_from=saved.path)
    assert code == 0
    assert messages == [Progress(step=2)]
    for candidate in candidates:
        assert len(_generated_tests(files, candidate.id)) == 30


def _judged(problem_id: str, seconds: float, passed: bool = True, number: int = 0) -> Judged:
    detail = "passed" if passed else "test 1: wrong answer"
    return Judged(
        id=f"{problem_id}#{number}",
        problem_id=problem_id,
        passed=passed,
        detail=detail,
        seconds=seconds,
    )


def _decide(
    candidates: Sequence[Candidate],
    judged: Sequence[Judged],
    broken: Mapping[str, str] | None = None,
    **params: Any,
) -> tuple[dict[str, float], dict[str, str]]:
    problems, excluded = decide(
        candidates,
        broken or {},
        judged,
        FilterParams.model_validate({"sandbox": SANDBOX, **params}),
    )
    return (
        {problem.id: problem.time_seconds for problem in problems},
        {exclusion.id: exclusion.reason for exclusion in excluded},
    )


def test_scales_stated_limits_by_one_factor_for_the_set() -> None:
    candidates = [
        sample_candidate("a", source_time_seconds=1.0),
        sample_candidate("b", source_time_seconds=2.0),
        sample_candidate("c", source_time_seconds=1.0),
    ]
    judged = [_judged("a", 2.0), _judged("b", 1.0), _judged("c", 5.0)]
    limits, excluded = _decide(candidates, judged, quantile=0.5)
    assert limits == {"a": 2.0, "b": 4.0}
    assert excluded == {"c": "fastest Python reference takes 5.00 s, over the 2.00 s limit"}


def test_never_shortens_a_stated_limit() -> None:
    candidates = [sample_candidate("a", source_time_seconds=3.0)]
    assert _decide(candidates, [_judged("a", 0.5)])[0] == {"a": 3.0}


def test_derives_a_missing_limit_from_the_slowest_passing_reference() -> None:
    candidates = [sample_candidate("a", source_time_seconds=None)]
    judged = [_judged("a", 0.6), _judged("a", 0.8, number=1), _judged("a", 9.0, False, 2)]
    assert _decide(candidates, judged)[0] == {"a": 1.6}


def test_no_limit_is_below_the_minimum() -> None:
    candidates = [sample_candidate("a", source_time_seconds=None)]
    assert _decide(candidates, [_judged("a", 0.1)], min_time_seconds=1.5)[0] == {"a": 1.5}


def test_keeps_a_stated_limit_without_references_unchecked() -> None:
    problems, _ = decide(
        [sample_candidate("a", references=())],
        {},
        [],
        FilterParams.model_validate({"sandbox": SANDBOX}),
    )
    assert [(problem.time_seconds, problem.reference_checked) for problem in problems] == [
        (1.0, False)
    ]


def test_excludes_problems_it_cannot_check() -> None:
    candidates = [
        sample_candidate("broken"),
        sample_candidate("failing"),
        sample_candidate("unlimited", source_time_seconds=None, references=()),
    ]
    judged = [_judged("failing", 0.1, passed=False)]
    _, excluded = _decide(candidates, judged, {"broken": "error: x"})
    assert excluded == {
        "broken": "output validator does not compile: error: x",
        "failing": "no Python reference passes: test 1: wrong answer",
        "unlimited": "no time limit, and no Python reference to derive one",
    }


def _filter_input(tmp_path: Path) -> Path:
    given = SetFiles(tmp_path / "collected")
    candidates = [
        sample_candidate("a-right"),
        sample_candidate("b-wrong", references=(python(WRONG_SOLUTION),)),
        sample_candidate("c-broken", judge=ValidatorJudge(sources={"validate.cpp": "int main( {"})),
        sample_candidate(
            "d-legacy",
            source_time_seconds=None,
            references=(
                python(SOLUTION),
                Program(language=Language.CPP, source=CPP_SOLUTION),
                python(SOLUTION),
            ),
        ),
    ]
    given.write_problems(candidates)
    for candidate in candidates:
        given.write_tests(candidate.id, TESTS)
    given.write_excluded([Exclusion(id="a-interactive", reason="interactive problem")])
    return given.root


def _filter(
    tmp_path: Path, given: Path, resume_from: Path | None = None, *, stopping: bool = False
) -> tuple[int, SetFiles, list[StageMessage]]:
    context = stage_context(
        tmp_path, {"sandbox": SANDBOX}, inputs={"collect": given}, resume_from=resume_from
    )
    code, messages = run_stage(
        lambda context, channel: filter_stage.run(context, channel, SubprocessPool()),
        context,
        stopping=stopping,
    )
    return code, SetFiles(context.output_dir), messages


def test_filters_candidates_by_running_their_references(tmp_path: Path) -> None:
    code, files, _ = _filter(tmp_path, _filter_input(tmp_path))
    assert code == 0
    problems = {problem.id: problem for problem in files.read_problems(Problem)}
    assert sorted(problems) == ["a-right", "d-legacy"]
    assert problems["a-right"].time_seconds == 1.0
    assert problems["d-legacy"].reference_checked
    assert tuple(files.read_tests("d-legacy")) == TESTS
    excluded = {exclusion.id: exclusion.reason for exclusion in files.read_excluded()}
    assert list(excluded) == ["a-interactive", "b-wrong", "c-broken"]
    assert excluded["b-wrong"].startswith("no Python reference passes: test 1: wrong answer")
    assert excluded["c-broken"].startswith("output validator does not compile: ")


def test_filter_resumes_from_the_references_it_judged(tmp_path: Path) -> None:
    given = _filter_input(tmp_path)
    code, _, messages = _filter(tmp_path / "first", given, stopping=True)
    assert code == EXIT_RESUMABLE
    saved = messages[-1]
    assert isinstance(saved, CheckpointSaved)
    assert saved.step == 1
    code, files, messages = _filter(tmp_path / "second", given, resume_from=saved.path)
    assert code == 0
    tests = SetFiles(given)
    assert messages == [
        *(Progress(step=step) for step in (2, 3, 4)),
        Carried(paths=(tests.tests_file("a-right"), tests.tests_file("d-legacy"))),
    ]
    assert sorted(problem.id for problem in files.read_problems(Problem)) == [
        "a-right",
        "d-legacy",
    ]


def _problems() -> list[Problem]:
    return [
        *(sample_problem(f"easy-{n}") for n in range(6)),
        *(sample_problem(f"hard-{n}", difficulty="hard") for n in range(2)),
    ]


def test_takes_the_fixed_subset_in_turn_from_each_difficulty() -> None:
    subsets = choose_subsets(_problems(), seed=7, fixed=4, intermediate=2)
    assert sum(problem.startswith("hard") for problem in subsets.fixed) == 2
    assert subsets.intermediate == subsets.fixed[:2]
    assert {subsets.intermediate[0][:4], subsets.intermediate[1][:4]} == {"easy", "hard"}
    assert choose_subsets(list(reversed(_problems())), 7, 4, 2) == subsets
    assert len(choose_subsets(_problems(), 7, 100, 100).fixed) == 8


def test_the_intermediate_subset_is_drawn_from_the_fixed_one() -> None:
    with pytest.raises(ValidationError, match="drawn from the fixed one"):
        PublishParams(repository="owner/set", seed=1, fixed=2, intermediate=3)


def test_the_card_counts_the_set_and_lists_what_was_left_out() -> None:
    subsets = choose_subsets(_problems(), seed=7, fixed=4, intermediate=2)
    card = dataset_card(_problems(), [Exclusion(id="x", reason="a | b\nc")], subsets)
    assert card.startswith("---\nlicense: other\nviewer: false\n---\n")
    assert "8 problems, 1 excluded" in card
    assert "| easy | 6 |\n| hard | 2 |" in card
    assert "| x | a \\| b c |" in card


def _publish_input(tmp_path: Path) -> Path:
    given = SetFiles(tmp_path / "filtered")
    given.write_problems(_problems())
    given.write_excluded([])
    return given.root


def _publish(
    tmp_path: Path, uploaded: list[tuple[list[str], str]], *, stopping: bool = False
) -> tuple[int, Path]:
    params: dict[str, JsonValue] = {
        "repository": "owner/set",
        "seed": 7,
        "fixed": 4,
        "intermediate": 2,
    }
    context = stage_context(tmp_path, params, inputs={"filter": _publish_input(tmp_path)})

    def upload(files: Mapping[str, Path], repository: str) -> str:
        uploaded.append((sorted(files), repository))
        return "c" * 40

    code, _ = run_stage(partial(publish.run, upload=upload), context, stopping=stopping)
    return code, context.output_dir


def test_publishes_the_set_with_its_subsets_and_card(tmp_path: Path) -> None:
    uploaded: list[tuple[list[str], str]] = []
    code, output = _publish(tmp_path, uploaded)
    assert code == 0
    written = SetFiles(output)
    assert written.read_subsets() == choose_subsets(_problems(), 7, 4, 2)
    assert list(written.read_problems(Problem)) == _problems()
    assert (output / publish.CARD_FILE).read_text().startswith("---\n")
    sent = [path.relative_to(output).as_posix() for path in files_under(output)]
    assert uploaded == [([name for name in sent if name != publish.PUBLISHED_FILE], "owner/set")]
    published = json.loads((output / publish.PUBLISHED_FILE).read_text())
    assert Published.model_validate(published) == Published(
        repository="owner/set", revision="c" * 40
    )


def test_publish_does_not_upload_when_asked_to_stop(tmp_path: Path) -> None:
    uploaded: list[tuple[list[str], str]] = []
    code, output = _publish(tmp_path, uploaded, stopping=True)
    assert code == EXIT_RESUMABLE
    assert uploaded == []
    assert not (output / publish.PUBLISHED_FILE).exists()
