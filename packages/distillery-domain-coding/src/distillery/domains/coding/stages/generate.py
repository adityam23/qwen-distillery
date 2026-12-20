"""The ``generate`` stage: has teachers write what makes the tests of each problem whose source
publishes none, and the checkers of problems with official tests that need one (ADR-0042,
ADR-0043, ADR-0054, ADR-0059).

For each such problem, ``kit_model`` writes its test kit (``distillery.domains.coding.
generation``), and once the kit is read, each of ``solvers`` writes one solution in each
language. ``models`` gives each of them its ``max_tokens`` and reasoning effort. Problems are
taken in turn from each source and difficulty in a seeded order, and only the first ``sample``
of them when it is set. Up to ``concurrency`` completions are asked for at once. A completion
cut short at its ``max_tokens`` counts as a failure, which names the provider and how many
tokens it spent reasoning; its reasoning is never kept.

For each problem with official tests that needs a checker, ``kit_model`` and each of ``solvers``
write one, before any test kit is asked for and whatever ``sample`` is. Such a problem is
excluded when no checker is written.

A problem is excluded when its kit is not written or cannot be read, when a checker is needed
and missing, or when fewer than two solutions are written. Once the completions have cost
``budget_usd``, no more are started; those in flight still finish, so the spend can pass the
budget by what they cost, and the problems left unfinished are excluded. Any other problem
with official tests is passed on unchanged.

The stage reports what each request cost as it ends, failed ones included, checkpoints its
completions every ``checkpoint_interval`` and when asked to stop, and asks again only for the
completions it has not received when it resumes. On a node, the teacher is a ``CachedTeacher``,
so a later run asks again only for the completions that failed or were cut short at a lower
``max_tokens`` (ADR-0066). The ``agree`` stage runs what the teachers wrote; this stage runs
nothing.
"""

import sys
from collections import deque
from collections.abc import Collection, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from decimal import Decimal
from typing import Annotated, Final, Literal, Self

from pydantic import Field, model_validator

from distillery.core.api import (
    EXIT_RESUMABLE,
    CachedTeacher,
    ChatMessage,
    CheckpointedParams,
    Done,
    FixedDurationParams,
    FrozenModel,
    GenerationRequest,
    PluginGroup,
    PluginSection,
    ReasoningEffort,
    Role,
    StageChannel,
    StageContext,
    StageKind,
    TeacherClient,
    TeacherCost,
    TeacherError,
    TeacherRejectedError,
    WorkLog,
    node_plugin,
    node_store,
    one_input,
    stage_main,
)
from distillery.core.api.stage import NonSemantic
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


class TeacherModel(FrozenModel):
    """How a teacher model is asked for its completions (ADR-0067)."""

    max_tokens: int = Field(ge=2)
    """The most tokens a completion may take, reasoning included: room for a test kit, whose
    files are long, after the model's reasoning, within what its providers allow."""
    reasoning: ReasoningEffort
    """How hard the model reasons, one of the efforts it accepts."""


class GenerateParams(FixedDurationParams, CheckpointedParams):
    teacher: Annotated[PluginSection, NonSemantic]
    """The teacher plugin the completions are asked of, such as ``openai_compatible``."""
    kit_model: str = Field(min_length=1)
    """The teacher model that writes each problem's test kit."""
    solvers: tuple[str, ...] = Field(min_length=MIN_SOLUTIONS)
    """The teacher models that each write one solution in each language."""
    models: dict[str, TeacherModel]
    """How each of ``kit_model`` and ``solvers`` is asked, and no other model."""
    temperature: float = Field(default=0.6, ge=0)
    budget_usd: Decimal = Field(gt=0)
    seed: int
    """Orders the problems, and so chooses the sample."""
    sample: int | None = Field(default=None, ge=1)
    """How many problems to generate tests for, at most; all of them when unset."""
    concurrency: Annotated[int, NonSemantic, Field(ge=1)] = 16
    """How many completions are asked for at once."""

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


class Call(FrozenModel):
    """A completion asked of a teacher for a problem."""

    problem_id: str
    model: str
    part: Language | Literal["kit", "checker"]
    """What is asked for: a solution in a language, the problem's test kit or its checker."""

    @property
    def id(self) -> str:
        return f"{self.problem_id}#{self.model}#{self.part}"


class Completion(Done):
    """What a teacher answered a call with: ``id`` is the call's."""

    call: Call
    text: str
    failure: str | None
    """Why the teacher gave no usable answer, such as a completion cut short."""
    cost_usd: Decimal


def run(context: StageContext, channel: StageChannel, teacher: TeacherClient | None = None) -> int:
    params = GenerateParams.model_validate(context.params)
    if teacher is None:
        teacher = CachedTeacher(
            node_plugin(TeacherClient, PluginGroup.TEACHERS, params.teacher), node_store()
        )
    given = input_set(context)
    candidates = list(given.read_problems(Candidate))
    generated = [candidate for candidate in candidates if candidate.tests is TestKind.GENERATED]
    checked = [candidate.id for candidate in candidates if candidate.needs_checker]
    chosen = balanced_order(generated, params.seed)[: params.sample]
    taught = {c.id: c for c in candidates if c.needs_teachers}
    asking = _Asking(teacher, params, context, channel, taught)
    calls = [
        *(call for problem_id in checked for call in _checker_calls(problem_id, params)),
        *(_kit_call(problem_id, params) for problem_id in chosen),
    ]
    if not asking.ask(calls):
        return EXIT_RESUMABLE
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


class _Asking:
    """Asks the teacher for the completions of the chosen problems, within the budget."""

    def __init__(
        self,
        teacher: TeacherClient,
        params: GenerateParams,
        context: StageContext,
        channel: StageChannel,
        candidates: Mapping[str, Candidate],
    ) -> None:
        self._teacher = teacher
        self._params = params
        self._channel = channel
        self._candidates = candidates
        self.work = WorkLog(context, channel, Completion, params.checkpoint_interval)
        done = self.work.done.values()
        self._spent = sum((completion.cost_usd for completion in done), Decimal())

    def ask(self, calls: Sequence[Call]) -> bool:
        """Make ``calls``, in order, and a kit's solution calls once the kit is read, each
        before the next of ``calls``. ``True`` once every call is made or the budget is spent;
        ``False`` when the stage was asked to stop, after checkpointing."""
        waiting = deque(calls)
        running: dict[Future[Completion], Call] = {}
        stopping = False
        rejected: TeacherRejectedError | None = None
        with ThreadPoolExecutor(self._params.concurrency) as pool:
            while True:
                while waiting and len(running) < self._params.concurrency and not stopping:
                    if self._spent >= self._params.budget_usd:
                        break
                    call = waiting.popleft()
                    if (received := self.work.done.get(call.id)) is not None:
                        waiting.extendleft(reversed(self._follow_up(received)))
                        continue
                    request = self._request(call)
                    running[pool.submit(_complete, self._teacher, call, request)] = call
                if not running:
                    break
                finished, _ = wait(running, return_when=FIRST_COMPLETED)
                for future in finished:
                    call = running.pop(future)
                    try:
                        completion = future.result()
                    except TeacherRejectedError as error:
                        self._spend(call.model, error.cost)
                        rejected, stopping = error, True
                        continue
                    self._record(completion)
                    waiting.extendleft(reversed(self._follow_up(completion)))
                stopping = stopping or self._channel.stop_requested()
        if rejected is not None:
            self.work.save()
            raise rejected
        if stopping:
            self.work.save()
        return not stopping

    def _record(self, completion: Completion) -> None:
        """Report what ``completion`` cost, then record it, so a checkpoint never holds a
        completion whose cost was not reported."""
        self._spend(completion.call.model, completion.cost_usd)
        self.work.record(completion)

    def _spend(self, model: str, amount: Decimal) -> None:
        """Count ``amount`` against the budget and report it as what ``model`` cost."""
        self._spent += amount
        if amount:
            source = f"{self._params.teacher.kind} {model}"
            self._channel.report(TeacherCost(amount_usd=amount, source=source))

    def _follow_up(self, completion: Completion) -> list[Call]:
        """The calls a received completion leads to: a readable kit's solutions."""
        if completion.call.part != "kit" or completion.failure is not None:
            return []
        try:
            read_kit(completion.text)
        except FormatError:
            return []
        return _solution_calls(completion.call.problem_id, self._params)

    def _request(self, call: Call) -> GenerationRequest:
        candidate = self._candidates[call.problem_id]
        match call.part:
            case "kit":
                prompt = kit_prompt(candidate)
            case "checker":
                prompt = checker_prompt(candidate)
            case language:
                prompt = solution_prompt(candidate, language)
        model = self._params.models[call.model]
        return GenerationRequest(
            model=call.model,
            messages=(ChatMessage(role=Role.USER, content=prompt),),
            max_tokens=model.max_tokens,
            reasoning=model.reasoning,
            temperature=self._params.temperature,
        )


def _complete(teacher: TeacherClient, call: Call, request: GenerationRequest) -> Completion:
    """The teacher's completion of ``call``, without its reasoning. Raises
    ``TeacherRejectedError`` when no call can succeed."""
    try:
        result = teacher.generate(request)
    except TeacherRejectedError:
        raise
    except TeacherError as error:
        return Completion(id=call.id, call=call, text="", failure=str(error), cost_usd=error.cost)
    failure = (
        f"cut short at max_tokens by {result.provider or 'the provider'} after "
        f"{result.reasoning_tokens} reasoning tokens"
        if result.truncated
        else None
    )
    text = "" if result.truncated else result.text
    return Completion(id=call.id, call=call, text=text, failure=failure, cost_usd=result.cost)


if __name__ == "__main__":
    sys.exit(stage_main(run, sys.argv[1:], prog="distillery-generate"))
