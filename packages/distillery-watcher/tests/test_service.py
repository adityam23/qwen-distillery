import asyncio
import os
import signal
from pathlib import Path

import pytest

from distillery.core.stages import builtin_programs
from distillery.core.testing import FakeBackend, InMemoryStore
from distillery.core.watch import RunWatcher
from distillery.watcher.service import main, serve


class _StopsAfterTwoPasses(RunWatcher):
    """Sends itself ``sig`` during its second pass."""

    def __init__(self, sig: signal.Signals) -> None:
        super().__init__(InMemoryStore(), FakeBackend(), programs=builtin_programs())
        self.passes = 0
        self._sig = sig

    def check_once(self) -> None:
        self.passes += 1
        if self.passes == 2:
            os.kill(os.getpid(), self._sig)


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_serve_stops_on_a_signal_and_restores_the_handlers(sig: signal.Signals) -> None:
    before = signal.getsignal(sig)
    watcher = _StopsAfterTwoPasses(sig)
    asyncio.run(asyncio.wait_for(serve(watcher, 0.001), timeout=10))
    assert watcher.passes == 2
    assert signal.getsignal(sig) == before


def test_main_reports_a_bad_config(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--config", str(tmp_path / "missing.yaml")]) == 2
    assert "distillery-watcher: cannot read" in capsys.readouterr().err


def test_main_reports_an_unknown_plugin(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = tmp_path / "config.yaml"
    config.write_text("store: {kind: nope}\nbackend: {kind: nope}\nsecrets: {kind: nope}\n")
    assert main(["--config", str(config)]) == 2
    assert "no distillery.secrets plugin 'nope'" in capsys.readouterr().err
