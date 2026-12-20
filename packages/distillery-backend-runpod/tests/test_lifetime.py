"""The lifetime guard that makes an outlived pod delete itself."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from distillery.backends.runpod import lifetime
from distillery.backends.runpod.lifetime import guard, main, own_pod_deleter
from distillery.backends.runpod.rest import RestApi, RunpodApiError
from distillery.backends.runpod.settings import RunpodSettings
from distillery.backends.runpod.testing import FakeRunpod
from distillery.core.api import BackendError


def _python(code: str) -> list[str]:
    return [sys.executable, "-c", code]


def _in(seconds: float) -> datetime:
    return datetime.now(UTC) + timedelta(seconds=seconds)


_STUBBORN = _python(
    "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"
)
_NO_GRACE = timedelta(0)


class _Deleter:
    def __init__(self, failures: int = 0) -> None:
        self.calls = 0
        self._failures = failures

    def __call__(self) -> None:
        self.calls += 1
        if self.calls <= self._failures:
            raise RunpodApiError("DELETE /v2/pods/p: 500")


@pytest.mark.parametrize("code", [0, 3])
def test_a_command_that_ends_in_time_keeps_its_exit_code_and_the_pod_is_deleted(
    code: int,
) -> None:
    deleter = _Deleter()
    assert guard(_python(f"raise SystemExit({code})"), _in(3600), deleter) == code
    assert deleter.calls == 1


def test_the_command_is_asked_to_stop_before_the_deadline_and_keeps_its_exit_code(
    tmp_path: Path,
) -> None:
    marker = tmp_path / "stopped"
    command = _python(
        "import signal, sys, time\n"
        "def stop(*_):\n"
        f"    open({str(marker)!r}, 'w')\n"
        "    sys.exit(0)\n"
        "signal.signal(signal.SIGTERM, stop)\n"
        "time.sleep(60)\n"
    )
    deleter = _Deleter()
    assert guard(command, _in(30), deleter, stop_grace=timedelta(seconds=29.5)) == 0
    assert marker.exists()
    assert deleter.calls == 1


def test_a_command_that_ignores_the_stop_is_killed_at_the_deadline() -> None:
    deleter = _Deleter()
    stop_grace = timedelta(seconds=0.2)
    assert guard(_STUBBORN, _in(0.5), deleter, stop_grace=stop_grace) == 124
    assert deleter.calls == 1


def test_a_restart_past_the_deadline_deletes_the_pod_without_running(tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    deleter = _Deleter()
    command = _python(f"open({str(marker)!r}, 'w')")
    assert guard(command, _in(-1), deleter) == 124
    assert not marker.exists()
    assert deleter.calls == 1


def test_a_failed_delete_is_retried() -> None:
    deleter = _Deleter(failures=2)
    waits: list[float] = []
    guard(_STUBBORN, _in(0.2), deleter, stop_grace=_NO_GRACE, retry_every=7, sleep=waits.append)
    assert deleter.calls == 3
    assert waits == [7, 7]


def test_the_guard_gives_up_after_its_attempts() -> None:
    deleter = _Deleter(failures=99)
    waits: list[float] = []
    assert (
        guard(_STUBBORN, _in(0.2), deleter, stop_grace=_NO_GRACE, attempts=3, sleep=waits.append)
        == 124
    )
    assert deleter.calls == 3
    assert len(waits) == 2


def test_the_pod_deletes_itself_with_its_own_key() -> None:
    runpod = FakeRunpod()
    runpod.pods["p1"] = {"id": "p1", "name": "distillery.r.s.a", "status": "RUNNING"}
    keys: list[str] = []

    def connect(settings: RunpodSettings) -> RestApi:
        keys.append(settings.api_key.get_secret_value())
        return runpod.rest()

    delete = own_pod_deleter({"RUNPOD_POD_ID": "p1", "RUNPOD_API_KEY": "pod-key"}, connect)
    delete()
    assert runpod.pods == {}
    assert keys == ["pod-key"]


@pytest.mark.parametrize("missing", ["RUNPOD_POD_ID", "RUNPOD_API_KEY"])
def test_the_guard_needs_the_pod_env(missing: str) -> None:
    environ = {"RUNPOD_POD_ID": "p1", "RUNPOD_API_KEY": "k"}
    del environ[missing]
    with pytest.raises(BackendError, match=f"{missing} is not set"):
        own_pod_deleter(environ)


def test_main_runs_the_command_after_the_separator(monkeypatch: pytest.MonkeyPatch) -> None:
    deleter = _Deleter()

    def own_pod_deleter(_environ: object) -> _Deleter:
        return deleter

    monkeypatch.setattr(lifetime, "own_pod_deleter", own_pod_deleter)
    until = _in(3600).isoformat()
    assert main(["--until", until, "--", *_python("raise SystemExit(5)")]) == 5
    assert deleter.calls == 1


def test_main_refuses_to_run_off_a_pod(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RUNPOD_POD_ID", raising=False)
    with pytest.raises(SystemExit):
        main(["--until", _in(30).isoformat(), "--", "true"])


def test_main_needs_a_command() -> None:
    with pytest.raises(SystemExit):
        main(["--until", _in(30).isoformat(), "--"])
