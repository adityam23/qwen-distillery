"""The stage protocol's side of a training run: what the trainer reports to the supervisor, and
when it checkpoints and stops (ADR-0038).

It imports neither Axolotl nor transformers. The trainer callback in
``distillery.engines.axolotl.trainer`` only forwards the trainer's events here.
"""

from collections.abc import Generator, Mapping
from contextlib import contextmanager
from pathlib import Path

from distillery.core.api import CheckpointSaved, CommandName, Progress, StageChannel


class TrainingControl:
    """Reports a training run's metrics and checkpoints to the supervisor, and stops the run
    when the supervisor asks it to checkpoint and exit."""

    def __init__(self, channel: StageChannel) -> None:
        self._channel = channel
        self._stop_requested = False

    @property
    def stop_requested(self) -> bool:
        """The supervisor asked the run to checkpoint and exit."""
        return self._stop_requested

    def logged(self, step: int, logs: Mapping[str, object]) -> None:
        """Reports the numbers among the trainer's ``logs`` at optimizer step ``step``."""
        metrics = {
            name: float(value)
            for name, value in logs.items()
            if isinstance(value, int | float) and not isinstance(value, bool)
        }
        self._channel.report(Progress(step=step, metrics=metrics))

    def step_ended(self) -> bool:
        """Whether the trainer should save a checkpoint and stop after the step that just
        ended, because the supervisor asked it to."""
        if self._channel.command() is CommandName.CHECKPOINT_AND_EXIT:
            self._stop_requested = True
        return self._stop_requested

    def saved(self, step: int, path: Path) -> None:
        """Hands the complete checkpoint of optimizer step ``step`` in ``path`` to the
        supervisor."""
        self._channel.report(CheckpointSaved(step=step, path=path))


_attached: list[TrainingControl] = []


@contextmanager
def attached(control: TrainingControl) -> Generator[None]:
    """Makes ``control`` the one the trainer plugin connects to while the block runs. Axolotl
    builds its plugins itself, from class paths in the config, so the plugin finds the
    control here."""
    if _attached:
        raise RuntimeError("a training control is already attached")
    _attached.append(control)
    try:
        yield
    finally:
        _attached.clear()


def attached_control() -> TrainingControl:
    """The training control of the run in progress."""
    if not _attached:
        raise RuntimeError("no training control is attached; train through the runtime")
    return _attached[0]
