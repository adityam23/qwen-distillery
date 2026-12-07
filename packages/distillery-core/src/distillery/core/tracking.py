"""Best-effort tracking for the supervisor and the watcher (ADR-0018, ADR-0034).

A tracker that fails or is slow never holds up a stage or a watcher pass. A failed write is
logged and dropped: nothing is buffered, and the store stays the record. A stage's metrics
are sent from a background task, so the stage's output is read at its own pace.
"""

import asyncio
import contextlib
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Self

from distillery.core.api.ids import RunId
from distillery.core.api.stage import StageStatus
from distillery.core.api.tracker import RunOutcome, StageRunInfo, TrackedStage, Tracker

_log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _Metrics:
    metrics: Mapping[str, float]
    step: int
    time: datetime


class StageTracking:
    """A stage's tracked run as its supervisor uses it, or nothing if it is not tracked.

    Metrics wait in a queue of ``max_pending`` for the background sender; while the queue is
    full, new metrics are dropped.
    """

    def __init__(self, tracked: TrackedStage | None = None, *, max_pending: int = 1000) -> None:
        self._tracked = tracked
        self._queue: asyncio.Queue[_Metrics] = asyncio.Queue(max_pending)
        self._dropping = False
        self._sender = asyncio.create_task(self._send(tracked)) if tracked is not None else None

    @classmethod
    async def open(cls, tracker: Tracker | None, info: StageRunInfo) -> Self:
        """The stage's tracked run, or an untracked stage if there is no tracker or it
        cannot be reached."""
        if tracker is None:
            return cls()
        try:
            return cls(await asyncio.to_thread(tracker.start_stage, info))
        except Exception as error:
            _log.warning("not tracking %s/%s: %s", info.run_id, info.stage, error)
            return cls()

    def log(self, metrics: Mapping[str, float], *, step: int, time: datetime) -> None:
        if self._sender is None or not metrics:
            return
        try:
            self._queue.put_nowait(_Metrics(dict(metrics), step, time))
        except asyncio.QueueFull:
            if not self._dropping:
                _log.warning("the tracker is behind; dropping metrics from step %s", step)
            self._dropping = True
        else:
            self._dropping = False

    async def end(self, status: StageStatus, *, timeout: float = 30) -> None:
        """Send the metrics still queued, waiting at most ``timeout`` seconds, then close the
        tracked run with ``status``."""
        if self._tracked is None:
            return
        try:
            await asyncio.wait_for(self._queue.join(), timeout)
        except TimeoutError:
            _log.warning("gave up sending %s queued metrics", self._queue.qsize())
        await self.close()
        try:
            await asyncio.to_thread(self._tracked.end, status)
        except Exception as error:
            _log.warning("could not end the tracked run: %s", error)

    async def close(self) -> None:
        """Stop the background sender. Queued metrics are dropped."""
        if self._sender is not None:
            self._sender.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._sender

    async def _send(self, tracked: TrackedStage) -> None:
        while True:
            item = await self._queue.get()
            try:
                await asyncio.to_thread(
                    tracked.log_metrics, item.metrics, step=item.step, time=item.time
                )
            except Exception as error:
                _log.warning("could not send the metrics of step %s: %s", item.step, error)
            finally:
                self._queue.task_done()


def end_run(tracker: Tracker | None, run_id: RunId, outcome: RunOutcome) -> None:
    """Close the run's tracked run, logging a tracker that fails."""
    if tracker is None:
        return
    try:
        tracker.end_run(run_id, outcome)
    except Exception as error:
        _log.warning("could not end the tracked run of %s: %s", run_id, error)
