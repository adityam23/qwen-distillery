"""The ``generate`` stage: has teachers write what makes the tests of each problem whose source
publishes none, and the checkers of problems with official tests that need one (ADR-0042,
ADR-0043, ADR-0054, ADR-0059).

For each such problem, ``kit_model`` writes its test kit (``distillery.domains.coding.
generation``), and once the kit is read, each of ``solvers`` writes one solution in each
language. ``models`` gives each of them its ``max_tokens`` and reasoning effort. Problems are
taken in turn from each source and difficulty in a seeded order, and only the first ``sample``
of them when it is set. Each model is asked of the teacher plugin in ``teachers`` that serves
it, so free tiers can join paid ones (ADR-0064), through the loop of
``distillery.domains.coding.asking``, within ``budget_usd``.

For each problem with official tests that needs a checker, ``kit_model`` and each of ``solvers``
write one, before any test kit is asked for and whatever ``sample`` is. Such a problem is
excluded when no checker is written.

A problem is excluded when its kit is not written or cannot be read, when a checker is needed
and missing, or when fewer than two solutions are written. Once the budget is spent, the
problems left unfinished are excluded. Any other problem with official tests is passed on
unchanged.

The stage checkpoints its completions every ``checkpoint_interval``, when asked to stop and when
a teacher's quota is spent, and asks again only for the completions it has not received when it
resumes. On a node, the teachers are kept in a ``CachedTeacher``, so a later run asks again only
for the completions that failed or were cut short at a lower ``max_tokens`` (ADR-0066). The
``agree`` stage runs what the teachers wrote; this stage runs nothing.
"""

import sys
from collections.abc import Collection, Mapping, Sequence
from functools import partial
from typing import Final, Self

from pydantic import Field, model_validator

from distillery.core.api import (
    ChatMessage,
    FixedDurationParams,
    GenerationRequest,
    Role,
    StageChannel,
    StageContext,
    StageKind,
    TeacherClient,
    one_input,
    stage_main,
)
from distillery.domains.coding.asking import Asking, AskingParams, Call, Completion
from distillery.domains.coding.files import FormatError
from distillery.domains.coding.generation import (
    CHECKER_FILE,
    checker_prompt,
    kit_prompt,
    read_kit,
    read_program,
    solution_prompt,
)
from distillery.domains.coding.layout import TESTS_DIR
from distillery.domains.coding.records import (
    MIN_SOLUTIONS,
    Candidate,
    Exclusion,
    Generation,
    Language,
    Solution,
    TestKind,
    ValidatorJudge,
)
from distillery.domains.coding.stages import (
    balanced_order,
    builder_program,
    decide_generated,
    input_set,
    write_set,
)

BUDGET_SPENT: Final = "the teacher budget was spent before its tests were generated"
OUTSIDE_SAMPLE: Final = "not in the sample of problems tests were generated for"


class GenerateParams(FixedDurationParams, AskingParams):
    """``models`` must give exactly ``kit_model`` and ``solvers``, and the kit model's
    ``max_tokens`` room for a test kit, whose files are long, after its reasoning."""

    kit_model: str = Field(min_length=1)
    """The teacher model that writes each problem's test kit."""
    solvers: tuple[str, ...] = Field(min_length=MIN_SOLUTIONS)
    """The teacher models that each write one solution in each language."""
    seed: int
    """Orders the problems, and so chooses the sample."""
    sample: int | None = Field(default=None, ge=1)
    """How many problems to generate tests for, at most; all of them when unset."""

    @model_validator(mode="after")
    def _names_every_model_once(self) -> Self:
        named = {self.kit_model, *self.solvers}
        if set(self.models) != named:
            raise ValueError(f"models must give exactly the kit model and solvers: {sorted(named)}")
        return self


PROGRAM: Final = builder_program(
    "distillery.domains.coding.stages.generate",
    GenerateParams,
    one_input(StageKind.COLLECT, unread=(f"{TESTS_DIR}/*",)),
)
"""What the ``generate`` entry point names."""


def run(context: StageContext, channel: StageChannel, teacher: TeacherClient | None = None) -> int:
    params = GenerateParams.model_validate(context.params)
    given = input_set(context)
    candidates = list(given.read_problems(Candidate))
    generated = [candidate for candidate in candidates if candidate.tests is TestKind.GENERATED]
    checked = [candidate.id for candidate in candidates if candidate.needs_checker]
    chosen = balanced_order(generated, params.seed)[: params.sample]
    taught = {c.id: c for c in candidates if c.needs_teachers}
    asking = Asking(
        params,
        context,
        channel,
        partial(_request, taught, params),
        partial(_follow_up, params),
        teacher=teacher,
    )
    calls = [
        *(call for problem_id in checked for call in _checker_calls(problem_id, params)),
        *(_kit_call(problem_id, params) for problem_id in chosen),
    ]
    if (code := asking.ask(calls)) is not None:
        return code
    problems, excluded = decide(candidates, {*checked, *chosen}, asking.work.done, params)
    write_set(given, context.output_dir, channel, problems, excluded)
    return 0


def decide(
    candidates: Sequence[Candidate],
    chosen: Collection[str],
    done: Mapping[str, Completion],
    params: GenerateParams,
) -> tuple[list[Candidate], list[Exclusion]]:
    """The candidates kept, those teachers write for with what they wrote, and those
    excluded."""
    return decide_generated(
        candidates,
        lambda candidate: (
            _generated(candidate, done, params) if candidate.id in chosen else OUTSIDE_SAMPLE
        ),
    )


def _generated(
    candidate: Candidate, done: Mapping[str, Completion], params: GenerateParams
) -> Candidate | str:
    """The candidate with what the teachers wrote, or why it is excluded."""
    if candidate.needs_checker:
        return _checked(candidate, done, params)
    kit_completion = done.get(_kit_call(candidate.id, params).id)
    if kit_completion is None:
        return BUDGET_SPENT
    if kit_completion.failure is not None:
        return f"no test kit: {kit_completion.failure}"
    try:
        kit = read_kit(kit_completion.text)
    except FormatError as error:
        return f"test kit unreadable: {error}"
    solutions: list[Solution] = []
    failures: list[str] = []
    for model, language in _solving(params):
        completion = done.get(Call(problem_id=candidate.id, model=model, part=language).id)
        if completion is None:
            return BUDGET_SPENT
        try:
            source = _program(completion, language)
        except FormatError as error:
            failures.append(f"{model} {language}: {error}")
            continue
        solutions.append(Solution(model=model, language=language, source=source))
    if len(solutions) < MIN_SOLUTIONS:
        return f"fewer than {MIN_SOLUTIONS} solutions written: {'; '.join(failures)}"
    judge = (
        candidate.judge
        if kit.checker is None
        else ValidatorJudge(sources={CHECKER_FILE: kit.checker}, written_by=params.kit_model)
    )
    generation = Generation(
        generator=kit.generator, input_validator=kit.input_validator, solutions=tuple(solutions)
    )
    return candidate.model_copy(update={"judge": judge, "generation": generation})


def _checked(
    candidate: Candidate, done: Mapping[str, Completion], params: GenerateParams
) -> Candidate | str:
    """The candidate with the checkers the teachers wrote, or why it is excluded."""
    checkers: list[ValidatorJudge] = []
    failures: list[str] = []
    for call in _checker_calls(candidate.id, params):
        completion = done.get(call.id)
        if completion is None:
            return BUDGET_SPENT
        try:
            source = _program(completion, Language.CPP)
        except FormatError as error:
            failures.append(f"{call.model}: {error}")
            continue
        checkers.append(ValidatorJudge(sources={CHECKER_FILE: source}, written_by=call.model))
    if not checkers:
        return f"no checker written: {'; '.join(failures)}"
    return candidate.model_copy(update={"checkers": tuple(checkers)})


def _program(completion: Completion, language: Language) -> str:
    """The program in ``language`` a completion holds. Raises ``FormatError`` when it holds
    none, or when the teacher gave no usable answer."""
    if completion.failure is not None:
        raise FormatError(completion.failure)
    return read_program(completion.text, language)


def _kit_call(problem_id: str, params: GenerateParams) -> Call:
    return Call(problem_id=problem_id, model=params.kit_model, part="kit")


def _checker_calls(problem_id: str, params: GenerateParams) -> list[Call]:
    """The calls for a problem's checkers: one from the kit model, then one from each solver."""
    models = dict.fromkeys((params.kit_model, *params.solvers))
    return [Call(problem_id=problem_id, model=model, part="checker") for model in models]


def _solving(params: GenerateParams) -> list[tuple[str, Language]]:
    """Each solver with each language it writes a solution in."""
    return [(model, language) for model in params.solvers for language in Language]


def _solution_calls(problem_id: str, params: GenerateParams) -> list[Call]:
    return [
        Call(problem_id=problem_id, model=model, part=language)
        for model, language in _solving(params)
    ]


def _follow_up(params: GenerateParams, completion: Completion) -> list[Call]:
    """The calls a received completion leads to: a readable kit's solutions."""
    if completion.call.part != "kit" or completion.failure is not None:
        return []
    try:
        read_kit(completion.text)
    except FormatError:
        return []
    return _solution_calls(completion.call.problem_id, params)


def _request(
    candidates: Mapping[str, Candidate], params: GenerateParams, call: Call
) -> GenerationRequest:
    candidate = candidates[call.problem_id]
    match call.part:
        case "kit":
            prompt = kit_prompt(candidate)
        case "checker":
            prompt = checker_prompt(candidate)
        case language:
            prompt = solution_prompt(candidate, Language(language))
    message = ChatMessage(role=Role.USER, content=prompt)
    return params.request(call.model, (message,), params.temperature)


if __name__ == "__main__":
    sys.exit(stage_main(run, sys.argv[1:], prog="distillery-generate"))
