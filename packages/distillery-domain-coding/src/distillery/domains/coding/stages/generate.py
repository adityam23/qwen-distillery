"""The ``generate`` stage: has teachers write what makes the tests of each problem whose source
publishes none (ADR-0042, ADR-0043, ADR-0054).

For each such problem, ``kit_model`` writes its test kit (``distillery.domains.coding.
generation``), and once the kit is read, each of ``solvers`` writes one solution in each
language. Problems are taken in turn from each source and difficulty in a seeded order, and
only the first ``sample`` of them when it is set. Up to ``concurrency`` completions are asked
for at once. A completion cut short at ``max_tokens`` counts as a failure, and its reasoning is
never kept.

A problem is excluded when its kit is not written or cannot be read, when a checker is needed
and missing, or when fewer than two solutions are written. Once the completions have cost
``budget_usd``, no more are started; those in flight still finish, so the spend can pass the
budget by what they cost, and the problems left unfinished are excluded. A problem with
official tests is passed on unchanged.

The stage checkpoints its completions every ``checkpoint_every`` completions and when asked to
stop, reports what they cost with each checkpoint and before it exits, and asks again only for
the completions it has not received when it resumes. The ``filter`` stage runs what the
teachers wrote; this stage runs nothing.
"""

import sys
from collections import deque
from collections.abc import Collection, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from decimal import Decimal
from typing import Annotated, Final

from pydantic import Field

from distillery.core.api import (
    EXIT_RESUMABLE,
    ChatMessage,
    FrozenModel,
    GenerationRequest,
    PluginGroup,
    PluginSection,
    Progress,
    Role,
    StageChannel,
    StageContext,
    TeacherClient,
    TeacherCost,
    TeacherError,
    TeacherRejectedError,
)
from distillery.core.api.stage import NonSemantic
from distillery.domains.coding.files import FormatError
from distillery.domains.coding.generation import (
    CHECKER_FILE,
    kit_prompt,
    read_kit,
    read_solution,
    solution_prompt,
)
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
    BuilderParams,
    Done,
    balanced_order,
    builder_program,
    checkpoint,
    input_set,
    main,
    node_plugin,
    resumed,
    write_set,
)

BUDGET_SPENT: Final = "the teacher budget was spent before its tests were generated"
OUTSIDE_SAMPLE: Final = "not in the sample of problems tests were generated for"


class GenerateParams(BuilderParams):
    teacher: Annotated[PluginSection, NonSemantic]
    """The teacher plugin the completions are asked of, such as ``openai_compatible``."""
    kit_model: str = Field(min_length=1)
    """The teacher model that writes each problem's test kit."""
    solvers: tuple[str, ...] = Field(min_length=MIN_SOLUTIONS)
    """The teacher models that each write one solution in each language."""
    max_tokens: int = Field(default=16384, ge=2)
    reasoning_tokens: int = Field(default=8192, ge=1)
    temperature: float = Field(default=0.6, ge=0)
    budget_usd: Decimal = Field(gt=0)
    seed: int
    """Orders the problems, and so chooses the sample."""
    sample: int | None = Field(default=None, ge=1)
    """How many problems to generate tests for, at most; all of them when unset."""
    concurrency: Annotated[int, NonSemantic, Field(ge=1)] = 16
    """How many completions are asked for at once."""
    checkpoint_every: Annotated[int, NonSemantic, Field(ge=1)] = 100
    """How many completions are received between checkpoints."""


PROGRAM: Final = builder_program("distillery.domains.coding.stages.generate", GenerateParams)
"""What the ``generate`` entry point names."""


class Call(FrozenModel):
    """A completion asked of a teacher for a problem."""

    problem_id: str
    model: str
    language: Language | None
    """The language of the solution asked for; ``None`` asks for the problem's test kit."""

    @property
    def id(self) -> str:
        return f"{self.problem_id}#{self.model}#{self.language or 'kit'}"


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
        teacher = node_plugin(TeacherClient, PluginGroup.TEACHERS, params.teacher)
    given = input_set(context)
    candidates = list(given.read_problems(Candidate))
    generated = [candidate for candidate in candidates if candidate.tests is TestKind.GENERATED]
    chosen = balanced_order(generated, params.seed)[: params.sample]
    asking = _Asking(teacher, params, context, channel, {c.id: c for c in generated})
    if not asking.ask(chosen):
        return EXIT_RESUMABLE
    problems, excluded = decide(candidates, set(chosen), asking.done, params)
    write_set(given, context.output_dir, problems, excluded)
    asking.report_costs()
    return 0


def decide(
    candidates: Sequence[Candidate],
    chosen: Collection[str],
    done: Mapping[str, Completion],
    params: GenerateParams,
) -> tuple[list[Candidate], list[Exclusion]]:
    """The candidates kept, those without official tests with what the teachers wrote, and
    those excluded."""
    kept: list[Candidate] = []
    excluded: list[Exclusion] = []
    for candidate in candidates:
        if candidate.tests is TestKind.OFFICIAL:
            kept.append(candidate)
            continue
        made = _generated(candidate, done, params) if candidate.id in chosen else OUTSIDE_SAMPLE
        if isinstance(made, str):
            excluded.append(Exclusion(id=candidate.id, reason=made))
        else:
            kept.append(made)
    return kept, excluded


def _generated(
    candidate: Candidate, done: Mapping[str, Completion], params: GenerateParams
) -> Candidate | str:
    """The candidate with what the teachers wrote, or why it is excluded."""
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
        completion = done.get(Call(problem_id=candidate.id, model=model, language=language).id)
        if completion is None:
            return BUDGET_SPENT
        try:
            if completion.failure is not None:
                raise FormatError(completion.failure)
            source = read_solution(completion.text, language)
        except FormatError as error:
            failures.append(f"{model} {language}: {error}")
            continue
        solutions.append(Solution(model=model, language=language, source=source))
    if len(solutions) < MIN_SOLUTIONS:
        return f"fewer than {MIN_SOLUTIONS} solutions written: {'; '.join(failures)}"
    judge = (
        candidate.judge
        if kit.checker is None
        else ValidatorJudge(sources={CHECKER_FILE: kit.checker})
    )
    generation = Generation(
        generator=kit.generator, input_validator=kit.input_validator, solutions=tuple(solutions)
    )
    return candidate.model_copy(update={"judge": judge, "generation": generation})


def _kit_call(problem_id: str, params: GenerateParams) -> Call:
    return Call(problem_id=problem_id, model=params.kit_model, language=None)


def _solving(params: GenerateParams) -> list[tuple[str, Language]]:
    """Each solver with each language it writes a solution in."""
    return [(model, language) for model in params.solvers for language in Language]


def _solution_calls(problem_id: str, params: GenerateParams) -> list[Call]:
    return [
        Call(problem_id=problem_id, model=model, language=language)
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
        self._context = context
        self._channel = channel
        self._candidates = candidates
        self.done = resumed(context, Completion)
        self._spent = sum((completion.cost_usd for completion in self.done.values()), Decimal())
        self._unreported: dict[str, Decimal] = {}

    def ask(self, problem_ids: Sequence[str]) -> bool:
        """Ask for each problem's kit, in order, and for its solutions once its kit is read,
        each solution before the next kit. ``True`` once every call is made or the budget is
        spent; ``False`` when the stage was asked to stop, after checkpointing."""
        waiting = deque(_kit_call(problem_id, self._params) for problem_id in problem_ids)
        running: dict[Future[Completion], Call] = {}
        stopping = False
        rejected: TeacherRejectedError | None = None
        with ThreadPoolExecutor(self._params.concurrency) as pool:
            while True:
                while waiting and len(running) < self._params.concurrency and not stopping:
                    if self._spent >= self._params.budget_usd:
                        break
                    call = waiting.popleft()
                    if call.id in self.done:
                        waiting.extendleft(reversed(self._follow_up(self.done[call.id])))
                        continue
                    request = self._request(call)
                    running[pool.submit(_complete, self._teacher, call, request)] = call
                if not running:
                    break
                finished, _ = wait(running, return_when=FIRST_COMPLETED)
                for future in finished:
                    del running[future]
                    try:
                        completion = future.result()
                    except TeacherRejectedError as error:
                        rejected, stopping = error, True
                        continue
                    self._record(completion)
                    waiting.extendleft(reversed(self._follow_up(completion)))
                stopping = stopping or self._channel.stop_requested()
        if rejected is not None:
            self._save()
            raise rejected
        if stopping:
            self._save()
        return not stopping

    def report_costs(self) -> None:
        """Report what the completions received since the last report cost, by model."""
        for model, amount in sorted(self._unreported.items()):
            source = f"{self._params.teacher.kind} {model}"
            self._channel.report(TeacherCost(amount_usd=amount, source=source))
        self._unreported.clear()

    def _record(self, completion: Completion) -> None:
        self.done[completion.id] = completion
        self._spent += completion.cost_usd
        model = completion.call.model
        self._unreported[model] = self._unreported.get(model, Decimal()) + completion.cost_usd
        self._channel.report(Progress(step=len(self.done)))
        if len(self.done) % self._params.checkpoint_every == 0:
            self._save()

    def _save(self) -> None:
        self.report_costs()
        checkpoint(self._context, self._channel, self.done)

    def _follow_up(self, completion: Completion) -> list[Call]:
        """The calls a received completion leads to: a readable kit's solutions."""
        if completion.call.language is not None or completion.failure is not None:
            return []
        try:
            read_kit(completion.text)
        except FormatError:
            return []
        return _solution_calls(completion.call.problem_id, self._params)

    def _request(self, call: Call) -> GenerationRequest:
        candidate = self._candidates[call.problem_id]
        prompt = (
            kit_prompt(candidate)
            if call.language is None
            else solution_prompt(candidate, call.language)
        )
        return GenerationRequest(
            model=call.model,
            messages=(ChatMessage(role=Role.USER, content=prompt),),
            max_tokens=self._params.max_tokens,
            reasoning_tokens=self._params.reasoning_tokens,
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
        return Completion(id=call.id, call=call, text="", failure=str(error), cost_usd=Decimal())
    failure = "cut short at max_tokens" if result.truncated else None
    text = "" if result.truncated else result.text
    return Completion(id=call.id, call=call, text=text, failure=failure, cost_usd=result.cost)


if __name__ == "__main__":
    sys.exit(main(run, sys.argv[1:], prog="distillery-generate"))
