import hashlib
from collections.abc import Mapping
from io import BytesIO
from pathlib import Path

import pytest

from distillery.core.api import ArtifactStore, AttemptId, RunId, StageKey, StageKind, StageName
from distillery.core.run import (
    ArtifactCache,
    ArtifactManifest,
    Checkpoints,
    OlderCheckpointError,
    Plan,
    RunRepository,
    RunState,
    StageCheckpoint,
    StaleAttemptError,
)
from distillery.core.run import checkpoints as checkpoints_module
from distillery.core.run.artifacts import InputMissingError
from distillery.core.run.files import download_tree, upload_tree
from distillery.core.run.layout import RunLayout
from distillery.core.testing import FIRST, InMemoryStore, lose_attempt, start_attempt

KEY = StageKey("k1")


def _tree(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def _commit(
    cache: ArtifactCache,
    local: Path,
    key: StageKey = KEY,
    inputs: Mapping[StageName, ArtifactManifest] | None = None,
) -> ArtifactManifest:
    return cache.commit(
        key,
        local,
        kind=StageKind.NOOP,
        inputs=inputs or {},
        run_id=RunId("r1"),
        stage=FIRST,
    )


def test_commit_then_get_and_download(tmp_path: Path) -> None:
    cache = ArtifactCache(InMemoryStore())
    assert cache.get(KEY) is None
    inputs = {
        StageName(name): _commit(cache, _tree(tmp_path / name, {"x": name}), StageKey(name))
        for name in ("in1", "in2")
    }
    manifest = _commit(
        cache, _tree(tmp_path / "out", {"a.txt": "A", "sub/b.txt": "B"}), KEY, inputs
    )
    assert [f.path for f in manifest.files] == ["a.txt", "sub/b.txt"]
    assert manifest.input_hashes == tuple(sorted(m.content_hash for m in inputs.values()))
    assert cache.get(KEY) == manifest
    cache.download(manifest, tmp_path / "copy")
    assert (tmp_path / "copy" / "sub" / "b.txt").read_text() == "B"


def test_a_stages_inputs_are_the_committed_outputs_of_its_needs(tmp_path: Path, plan: Plan) -> None:
    cache = ArtifactCache(InMemoryStore())
    first, second = plan.graph.stages
    state = RunState.for_plan(plan)
    assert cache.inputs(first, state) == {}
    with pytest.raises(InputMissingError, match="no committed output for input 'first'"):
        cache.inputs(second, state)
    state = state.complete_from_cache(first.name, stage_key=KEY)
    with pytest.raises(InputMissingError):
        cache.inputs(second, state)
    manifest = _commit(cache, _tree(tmp_path / "out", {"a": "x"}))
    assert cache.inputs(second, state) == {first.name: manifest}


def test_content_hash_depends_on_content(tmp_path: Path) -> None:
    cache = ArtifactCache(InMemoryStore())
    one = _commit(cache, _tree(tmp_path / "1", {"a": "x"}), StageKey("k1"))
    same = _commit(cache, _tree(tmp_path / "2", {"a": "x"}), StageKey("k2"))
    other = _commit(cache, _tree(tmp_path / "3", {"a": "y"}), StageKey("k3"))
    assert one.content_hash == same.content_hash != other.content_hash


def test_second_commit_of_a_key_returns_the_first(tmp_path: Path) -> None:
    cache = ArtifactCache(InMemoryStore())
    first = _commit(cache, _tree(tmp_path / "1", {"a": "x"}))
    assert _commit(cache, _tree(tmp_path / "2", {"a": "x"})) == first


def test_download_refuses_paths_outside_target(tmp_path: Path) -> None:
    store = InMemoryStore()
    store.put("p/../../escape", BytesIO(b"x"))
    with pytest.raises(ValueError, match="outside"):
        download_tree(store, "p/", tmp_path / "t")


@pytest.fixture
def repo(plan: Plan) -> RunRepository:
    repo = RunRepository(InMemoryStore(), plan.run_id)
    repo.create(plan)
    return repo


def _checkpoints(repo: RunRepository) -> Checkpoints:
    return Checkpoints(repo, FIRST)


def _stored(repo: RunRepository) -> list[str]:
    """The checkpoint files in the store."""
    return [i.key for i in repo.store.list(RunLayout(repo.run_id).checkpoints(FIRST))]


def _key(repo: RunRepository, attempt: str, step: int) -> str:
    return f"{RunLayout(repo.run_id).checkpoint(FIRST, AttemptId(attempt), step)}state.json"


def test_checkpoints_keep_only_the_latest(repo: RunRepository, tmp_path: Path) -> None:
    checkpoints = _checkpoints(repo)
    a1 = start_attempt(repo, FIRST, "a1")
    assert checkpoints.latest() is None
    assert checkpoints.download_latest(tmp_path / "none") is None
    checkpoints.save(a1, 2, _tree(tmp_path / "c2", {"state.json": "2"}))
    checkpoints.save(a1, 2, _tree(tmp_path / "c2b", {"state.json": "2b"}))
    assert (repo.store.get(_key(repo, "a1", 2))[0].read()) == b"2"
    checkpoints.save(a1, 4, _tree(tmp_path / "c4", {"state.json": "4"}))
    assert checkpoints.latest() == StageCheckpoint(attempt_id=a1, step=4)
    assert _stored(repo) == [_key(repo, "a1", 4)]
    assert checkpoints.download_latest(tmp_path / "got") == 4
    assert (tmp_path / "got" / "state.json").read_text() == "4"


def test_a_new_attempt_replaces_the_checkpoint_it_continued_from(
    repo: RunRepository, tmp_path: Path
) -> None:
    checkpoints = _checkpoints(repo)
    checkpoints.save(start_attempt(repo, FIRST, "a1"), 4, _tree(tmp_path / "c4", {"s": "4"}))
    lose_attempt(repo, FIRST, "a1")
    a2 = start_attempt(repo, FIRST, "a2")
    assert checkpoints.download_latest(tmp_path / "resume") == 4
    checkpoints.save(a2, 6, _tree(tmp_path / "c6", {"state.json": "6"}))
    assert checkpoints.latest() == StageCheckpoint(attempt_id=a2, step=6)
    assert _stored(repo) == [_key(repo, "a2", 6)]


def test_an_attempt_that_started_over_never_replaces_the_newer_checkpoint(
    repo: RunRepository, tmp_path: Path
) -> None:
    """A new attempt that trained from scratch instead of resuming reports lower steps than the
    stored checkpoint; deleting that checkpoint for them would throw the trained weights away."""
    checkpoints = _checkpoints(repo)
    checkpoints.save(start_attempt(repo, FIRST, "a1"), 6, _tree(tmp_path / "c6", {"s": "6"}))
    lose_attempt(repo, FIRST, "a1")
    a2 = start_attempt(repo, FIRST, "a2")
    for step in (2, 6):
        assert not checkpoints.save(a2, step, _tree(tmp_path / f"a2-{step}", {"s": "x"}))
    assert checkpoints.latest() == StageCheckpoint(attempt_id=AttemptId("a1"), step=6)
    assert _stored(repo) == [f"{RunLayout(repo.run_id).checkpoint(FIRST, AttemptId('a1'), 6)}s"]
    with pytest.raises(OlderCheckpointError):
        repo.update(lambda s: s.record_checkpoint(FIRST, attempt_id=a2, step=6))
    assert checkpoints.save(a2, 7, _tree(tmp_path / "a2-7", {"state.json": "7"}))
    assert _stored(repo) == [_key(repo, "a2", 7)]


def test_a_superseded_attempt_uploads_nothing(repo: RunRepository, tmp_path: Path) -> None:
    checkpoints = _checkpoints(repo)
    a1 = start_attempt(repo, FIRST, "a1")
    checkpoints.save(a1, 4, _tree(tmp_path / "c4", {"state.json": "4"}))
    lose_attempt(repo, FIRST, "a1")
    start_attempt(repo, FIRST, "a2")
    with pytest.raises(StaleAttemptError):
        checkpoints.save(a1, 8, _tree(tmp_path / "c8", {"state.json": "8"}))
    assert checkpoints.latest() == StageCheckpoint(attempt_id=a1, step=4)
    assert _stored(repo) == [_key(repo, "a1", 4)]


def test_an_attempt_superseded_during_its_upload_never_replaces_the_latest(
    repo: RunRepository, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The race of a node that outlived its attempt: its upload ends after a new attempt
    started, so its checkpoint must neither become the latest nor delete the one the new
    attempt continues from."""
    checkpoints = _checkpoints(repo)
    a1 = start_attempt(repo, FIRST, "a1")
    checkpoints.save(a1, 4, _tree(tmp_path / "c4", {"state.json": "4"}))
    watcher = RunRepository(repo.store, repo.run_id)

    def upload_then_supersede(store: ArtifactStore, local: Path, prefix: str) -> object:
        uploaded = upload_tree(store, local, prefix)
        lose_attempt(watcher, FIRST, "a1")
        start_attempt(watcher, FIRST, "a2")
        return uploaded

    monkeypatch.setattr(checkpoints_module, "upload_tree", upload_then_supersede)
    with pytest.raises(StaleAttemptError):
        checkpoints.save(a1, 8, _tree(tmp_path / "c8", {"state.json": "8"}))
    assert checkpoints.latest() == StageCheckpoint(attempt_id=a1, step=4)
    assert _stored(repo) == [_key(repo, "a1", 4)]


def test_uploaded_files_are_hashed_and_sized_from_what_the_store_read(tmp_path: Path) -> None:
    store = InMemoryStore()
    body = bytes(range(256)) * 40_000
    (tmp_path / "big.bin").write_bytes(body)
    (entry,) = upload_tree(store, tmp_path, "p/")
    assert (entry.size, entry.sha256) == (len(body), hashlib.sha256(body).hexdigest())
    assert store.get("p/big.bin")[0].read() == body
