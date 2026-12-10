"""The store layout is a compatibility contract: stores written by one release are read by the
next. This pins every key; change it only together with a migration."""

from distillery.core.api import AttemptId, RunId, StageKey
from distillery.core.run import layout
from distillery.core.run.layout import RunLayout
from distillery.core.testing import FIRST


def test_every_key_of_the_layout() -> None:
    run, stage = RunLayout(RunId("r1")), FIRST
    assert [
        layout.active_marker(RunId("r1")),
        layout.manifest(StageKey("k")),
        layout.artifact_files(StageKey("k")),
        run.plan,
        run.state,
        run.event(7),
        run.ledger,
        run.notified,
        run.lease(stage, AttemptId("a1")),
        run.checkpoint(stage, AttemptId("a1"), 4),
        run.checkpoint_blob(stage, AttemptId("a1"), "ab12"),
    ] == [
        "active/r1",
        "cache/k.json",
        "artifacts/k/files/",
        "runs/r1/plan.json",
        "runs/r1/state.json",
        "runs/r1/events/0000000007.json",
        "runs/r1/ledger/",
        "runs/r1/notified.json",
        "runs/r1/leases/first/a1",
        "runs/r1/stages/first/checkpoints/a1/000000000004.json",
        "runs/r1/stages/first/checkpoints/a1/blobs/ab12",
    ]


def test_active_markers_round_trip() -> None:
    assert layout.run_of_active_marker(layout.active_marker(RunId("r1"))) == "r1"
