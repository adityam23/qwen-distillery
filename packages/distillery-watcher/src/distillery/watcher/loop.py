"""The watcher service loop: one pass over the active runs every poll interval."""

import asyncio
import contextlib

from distillery.core.watch import RunWatcher


async def watch(watcher: RunWatcher, interval: float, stop: asyncio.Event) -> None:
    """Run ``watcher.check_once``, which logs its own failures, every ``interval`` seconds
    until ``stop`` is set."""
    while not stop.is_set():
        await asyncio.to_thread(watcher.check_once)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=interval)
