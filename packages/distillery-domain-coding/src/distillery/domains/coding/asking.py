"""Asking teachers for the completions of a stage's calls, within a budget, checkpointed in a
``WorkLog``: the one loop of every coding stage that asks teachers (``generate``, ``solve`` and
``summarise``).

Up to ``concurrency`` completions are asked for at once. Once the completions have cost
``budget_usd``, no more are started; those in flight still finish, so the spend can pass the budget
by what they cost. Each completion's cost is reported, failed ones included, under ``<teacher name>
<model>`` before the completion is recorded, so a checkpoint never holds a completion whose cost was
not reported. A completion cut short at its ``max_tokens`` counts as a failure, which names the
provider and how many tokens it spent reasoning, and keeps neither text nor reasoning. A whole
completion's reasoning is kept only for a stage that asks for it. When a teacher's quota is spent
(``TeacherQuotaError``), no more calls are started, those in flight finish, and the stage
checkpoints and exits with ``EXIT_QUOTA_SPENT`` for the user to resume once the quota resets
(ADR-0069).
"""

import sys
from collections import deque
from collections.abc import Callable, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from decimal import Decimal
from typing import Annotated

from pydantic import Field

from distillery.core.api import (
    EXIT_QUOTA_SPENT,
    EXIT_RESUMABLE,
    CheckpointedParams,
    Done,
    FrozenModel,
    GenerationRequest,
    StageChannel,
    StageContext,
    TeacherClient,
    TeacherCost,
    TeacherError,
    TeacherParams,
    TeacherQuotaError,
    TeacherRejectedError,
    WorkLog,
)
from distillery.core.api.stage import NonSemantic


class AskingParams(CheckpointedParams, TeacherParams):
    """Settings of a stage that asks teachers for completions."""

    temperature: float = Field(default=0.6, ge=0)
    budget_usd: Decimal = Field(gt=0)
    """What the stage's completions may cost; free models' completions cost nothing."""
    concurrency: Annotated[int, NonSemantic, Field(ge=1)] = 16
    """How many completions are asked for at once."""


class Call(FrozenModel):
    """A completion asked of a teacher for a problem."""

    problem_id: str
    model: str
    part: str
    """What is asked for, such as a solution in a language or a test kit."""
    sample: int = Field(default=0, ge=0)
    """Which of several completions of the same part this is."""

    @property
    def id(self) -> str:
        return f"{self.problem_id}#{self.model}#{self.part}#{self.sample}"


class Completion(Done):
    """What a teacher answered a call with: ``id`` is the call's."""

    call: Call
    text: str
    reasoning: str
    failure: str | None
    """Why the teacher gave no usable answer, such as a completion cut short."""
    cost_usd: Decimal


def no_follow_up(completion: Completion) -> Sequence[Call]:  # noqa: ARG001
    """No completion leads to further calls."""
    return ()


class Asking:
    """Asks ``teacher``, or else the teachers ``params`` builds on the node, for the completions
    of calls, each as ``request`` builds it, within the budget of ``params``, recording them in
    ``work``, with their reasoning if ``keep_reasoning``."""

    def __init__(
        self,
        params: AskingParams,
        context: StageContext,
        channel: StageChannel,
        request: Callable[[Call], GenerationRequest],
        follow_up: Callable[[Completion], Sequence[Call]] = no_follow_up,
        *,
        teacher: TeacherClient | None = None,
        keep_reasoning: bool = False,
    ) -> None:
        self._teacher = params.node_teacher() if teacher is None else teacher
        self._params = params
        self._channel = channel
        self._request = request
        self._follow_up = follow_up
        self._keep_reasoning = keep_reasoning
        self.work = WorkLog(context, channel, Completion, params.checkpoint_interval)
        done = self.work.done.values()
        self._spent = sum((completion.cost_usd for completion in done), Decimal())

    def ask(self, calls: Sequence[Call]) -> int | None:
        """Make ``calls``, in order, and the calls ``follow_up`` gives for each completion, each
        before the next of ``calls``. ``None`` once every call is made or the budget is spent;
        otherwise, after checkpointing, the code the stage exits with: ``EXIT_RESUMABLE`` when
        it was asked to stop, ``EXIT_QUOTA_SPENT`` when a teacher's quota is spent. Raises
        ``TeacherRejectedError``, after checkpointing, when no call can succeed."""
        waiting = deque(calls)
        running: dict[Future[Completion], Call] = {}
        stopping = False
        refused: TeacherRejectedError | TeacherQuotaError | None = None
        with ThreadPoolExecutor(self._params.concurrency) as pool:
            while True:
                while waiting and len(running) < self._params.concurrency and not stopping:
                    if self._spent >= self._params.budget_usd:
                        break
                    call = waiting.popleft()
                    if (received := self.work.done.get(call.id)) is not None:
                        waiting.extendleft(reversed(self._follow_up(received)))
                        continue
                    future = pool.submit(self._complete, call)
                    running[future] = call
                if not running:
                    break
                finished, _ = wait(running, return_when=FIRST_COMPLETED)
                for future in finished:
                    call = running.pop(future)
                    try:
                        completion = future.result()
                    except (TeacherRejectedError, TeacherQuotaError) as error:
                        self._spend(call.model, error.cost)
                        refused, stopping = error, True
                        continue
                    self._record(completion)
                    waiting.extendleft(reversed(self._follow_up(completion)))
                stopping = stopping or self._channel.stop_requested()
        if stopping:
            self.work.save()
        if isinstance(refused, TeacherRejectedError):
            raise refused
        if refused is not None:
            print(refused, file=sys.stderr)
            return EXIT_QUOTA_SPENT
        return EXIT_RESUMABLE if stopping else None

    def _complete(self, call: Call) -> Completion:
        """The teacher's completion of ``call``. Raises ``TeacherRejectedError`` and
        ``TeacherQuotaError``, after which no call can succeed for now."""
        try:
            result = self._teacher.generate(self._request(call))
        except (TeacherRejectedError, TeacherQuotaError):
            raise
        except TeacherError as error:
            return _failed(call, str(error), error.cost)
        if result.truncated:
            failure = (
                f"cut short at max_tokens by {result.provider or 'the provider'} after "
                f"{result.reasoning_tokens} reasoning tokens"
            )
            return _failed(call, failure, result.cost)
        return Completion(
            id=call.id,
            call=call,
            text=result.text,
            reasoning=result.reasoning if self._keep_reasoning else "",
            failure=None,
            cost_usd=result.cost,
        )

    def _record(self, completion: Completion) -> None:
        self._spend(completion.call.model, completion.cost_usd)
        self.work.record(completion)

    def _spend(self, model: str, amount: Decimal) -> None:
        """Count ``amount`` against the budget and report it as what ``model`` cost."""
        self._spent += amount
        if amount:
            source = f"{self._params.teacher_of(model)} {model}"
            self._channel.report(TeacherCost(amount_usd=amount, source=source))


def _failed(call: Call, failure: str, cost: Decimal) -> Completion:
    return Completion(id=call.id, call=call, text="", reasoning="", failure=failure, cost_usd=cost)
