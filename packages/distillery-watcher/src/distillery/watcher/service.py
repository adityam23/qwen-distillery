"""The ``distillery-watcher`` console script: the watcher of the user config, until stopped.

In M1 it runs on the operator's machine. It resolves the config's secrets there and hands each
node what it needs in the node's environment (``UserConfig.node_environment``).
"""

import argparse
import asyncio
import logging
import signal
import sys
from collections.abc import Sequence
from pathlib import Path

from distillery.core.config import ConfigError, UserConfig
from distillery.core.plugins import UnknownPluginError
from distillery.core.stages import builtin_programs
from distillery.core.watch import RunWatcher, WatcherSettings
from distillery.watcher.loop import watch

_log = logging.getLogger(__name__)


def build(config: UserConfig, settings: WatcherSettings | None = None) -> RunWatcher:
    """The watcher of ``config``: its store, backend, tracker, notifiers and node
    environment."""
    secrets = config.make_secrets()
    return RunWatcher(
        config.make_store(secrets),
        config.make_backend(secrets),
        settings,
        node_environment=config.node_environment(secrets),
        notifiers=config.make_notifiers(secrets),
        tracker=config.make_tracker(secrets),
        programs=builtin_programs(),
    )


async def serve(watcher: RunWatcher, interval: float) -> None:
    """Run the watch loop until SIGINT or SIGTERM; the pass in flight finishes first."""
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    try:
        await watch(watcher, interval, stop)
    finally:
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.remove_signal_handler(sig)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="distillery-watcher", description=__doc__)
    parser.add_argument("--config", type=Path, help="the user config (default: XDG config)")
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    settings = WatcherSettings()
    try:
        watcher = build(UserConfig.load(args.config), settings)
    except (ConfigError, UnknownPluginError) as error:
        print(f"distillery-watcher: {error}", file=sys.stderr)
        return 2
    _log.info("watching every %s", settings.poll_interval)
    asyncio.run(serve(watcher, settings.poll_interval.total_seconds()))
    _log.info("stopped")
    return 0
