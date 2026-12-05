"""The watcher service loop: one pass over the active runs every poll interval."""

import asyncio
import contextlib
import logging

from distillery.core.watch import RunWatcher

_log = logging.getLogger(__name__)


async def watch(watcher: RunWatcher, interval: float, stop: asyncio.Event) -> None:
    """Run ``watcher.check_once`` every ``interval`` seconds until ``stop`` is set.

    A pass that raises is logged and the loop carries on: a broken pass must never stop the
    watcher, because nothing else starts stages or ends nodes.
    """
    while not stop.is_set():
        try:
            await asyncio.to_thread(watcher.check_once)
        except Exception:
            _log.exception("watcher pass failed")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=interval)
