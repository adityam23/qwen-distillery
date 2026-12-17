import hashlib
from collections.abc import Mapping, Sequence
from io import BytesIO
from pathlib import Path
from typing import Any, BinaryIO

import pytest

from distillery.core.api import (
    AttemptId,
    ETag,
    RunId,
    StageKey,
    StageKind,
    StageName,
    files_under,
)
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
from distillery.core.run.artifacts import ArtifactFile, InputMissingError, carried_files
from distillery.core.run.checkpoints import CheckpointManifest
from distillery.core.run.files import download_file, upload_tree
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
    carried: Sequence[ArtifactFile] = (),
) -> ArtifactManifest:
    return cache.commit(
        key,
        local,
        kind=StageKind.NOOP,
        inputs=inputs or {},
        run_id=RunId("r1"),
        stage=FIRST,
        carried=carried,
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


def test_carried_input_files_are_outputs_kept_where_the_first_stage_stored_them(
    tmp_path: Path,
) -> None:
    store = InMemoryStore()
    cache = ArtifactCache(store)
    files = {"tests/a": "A", "tests/b": "B", "problems": "p"}
    first = _commit(cache, _tree(tmp_path / "first", files), StageKey("first"))
    copied = _commit(cache, _tree(tmp_path / "copied", files), StageKey("copied"))
    manifest = first
    for name in ("second", "third"):
        given = tmp_path / f"{name}-in"
        tests = [given / "tests" / "a", given / "tests" / "b"]
        carried = carried_files(tests, {"in": given}, {StageName("in"): manifest})
        manifest = _commit(
            cache, _tree(tmp_path / name, {"problems": "p"}), StageKey(name), carried=carried
        )
    assert manifest.content_hash == copied.content_hash
    assert {f.path: f.stored_in for f in manifest.files} == {
        "problems": None,
        "tests/a": StageKey("first"),
        "tests/b": StageKey("first"),
    }
    assert not list(store.list("artifacts/third/files/tests/"))
    cache.download(manifest, tmp_path / "all")
    assert (tmp_path / "all" / "tests" / "b").read_text() == "B"
    cache.download(manifest, tmp_path / "some", unread=("tests/*",))
    assert [p.name for p in (tmp_path / "some").rglob("*")] == ["problems"]


def test_only_input_files_can_be_carried_and_never_also_written(tmp_path: Path) -> None:
    cache = ArtifactCache(InMemoryStore())
    given = _commit(cache, _tree(tmp_path / "given", {"a": "x"}), StageKey("given"))
    manifests = {StageName("in"): given}
    for path in (tmp_path / "in" / "b", tmp_path / "elsewhere" / "a"):
        with pytest.raises(ValueError, match="not a file of an input"):
            carried_files([path], {"in": tmp_path / "in"}, manifests)
    carried = carried_files([tmp_path / "in" / "a"], {"in": tmp_path / "in"}, manifests)
    with pytest.raises(ValueError, match="both wrote and carried a"):
        _commit(cache, _tree(tmp_path / "out", {"a": "y"}), carried=carried)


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
        download_file(store, "p/../../escape", tmp_path / "t", "../../escape")


@pytest.fixture
def repo(plan: Plan) -> RunRepository:
    repo = RunRepository(InMemoryStore(), plan.run_id)
    repo.create(plan)
    return repo


def _checkpoints(repo: RunRepository) -> Checkpoints:
    return Checkpoints(repo, FIRST)


def _stored(repo: RunRepository) -> list[str]:
    """The checkpoint objects in the store."""
    return sorted(i.key for i in repo.store.list(RunLayout(repo.run_id).checkpoints(FIRST)))


def _held_by_latest(repo: RunRepository) -> list[str]:
    """The manifest of the latest checkpoint and the blobs it names."""
    latest = repo.state().stage(FIRST).checkpoint
    if latest is None:
        return []
    layout = RunLayout(repo.run_id)
    manifest_key = layout.checkpoint(FIRST, latest.attempt_id, latest.step)
    manifest = CheckpointManifest.model_validate_json(repo.store.get(manifest_key)[0].read())
    blobs = [layout.checkpoint_blob(FIRST, f.attempt_id, f.sha256) for f in manifest.files]
    return sorted({manifest_key, *blobs})


def _restored(checkpoints: Checkpoints, local: Path) -> dict[str, str]:
    checkpoints.download_latest(local)
    return {p.relative_to(local).as_posix(): p.read_text() for p in files_under(local)}


def _blob_puts(store: InMemoryStore) -> list[str]:
    return [key for method, key in store.requests if method == "put" and "/blobs/" in key]


def test_checkpoints_keep_only_the_latest(repo: RunRepository, tmp_path: Path) -> None:
    checkpoints = _checkpoints(repo)
    a1 = start_attempt(repo, FIRST, "a1")
    assert checkpoints.latest() is None
    assert checkpoints.download_latest(tmp_path / "none") is None
    checkpoints.save(a1, 2, _tree(tmp_path / "c2", {"state.json": "2"}))
    assert not checkpoints.save(a1, 2, _tree(tmp_path / "c2b", {"state.json": "2b"}))
    assert _restored(checkpoints, tmp_path / "got2") == {"state.json": "2"}
    checkpoints.save(a1, 4, _tree(tmp_path / "c4", {"state.json": "4", "d/x": "x"}))
    assert checkpoints.latest() == StageCheckpoint(attempt_id=a1, step=4)
    assert _stored(repo) == _held_by_latest(repo)
    assert checkpoints.download_latest(tmp_path / "got") == 4
    assert _restored(checkpoints, tmp_path / "got") == {"state.json": "4", "d/x": "x"}


def test_a_file_is_uploaded_once_however_many_checkpoints_hold_it(
    repo: RunRepository, tmp_path: Path
) -> None:
    store = repo.store
    assert isinstance(store, InMemoryStore)
    a1 = start_attempt(repo, FIRST, "a1")
    _checkpoints(repo).save(a1, 1, _tree(tmp_path / "c1", {"seg/1": "one"}))
    _checkpoints(repo).save(a1, 2, _tree(tmp_path / "c2", {"seg/1": "one", "seg/2": "two"}))
    lose_attempt(repo, FIRST, "a1")
    a2 = start_attempt(repo, FIRST, "a2")
    resumed = _checkpoints(repo)
    resumed.download_latest(tmp_path / "resume")
    resumed.save(a2, 3, _tree(tmp_path / "resume", {"seg/3": "three"}))
    assert len(_blob_puts(store)) == 3
    assert _stored(repo) == _held_by_latest(repo)
    assert _restored(resumed, tmp_path / "got") == {
        "seg/1": "one",
        "seg/2": "two",
        "seg/3": "three",
    }


def test_a_hard_linked_file_is_hashed_once(
    repo: RunRepository, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkpoints = _checkpoints(repo)
    a1 = start_attempt(repo, FIRST, "a1")
    _tree(tmp_path / "c1", {"seg": "one"})
    checkpoints.save(a1, 1, tmp_path / "c1")
    (tmp_path / "c2").mkdir()
    (tmp_path / "c2" / "seg").hardlink_to(tmp_path / "c1" / "seg")
    hashed: list[object] = []
    real = hashlib.file_digest

    def counting(*args: Any) -> Any:
        hashed.append(args)
        return real(*args)

    monkeypatch.setattr(hashlib, "file_digest", counting)
    checkpoints.save(a1, 2, tmp_path / "c2")
    assert hashed == []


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
    assert _stored(repo) == _held_by_latest(repo)
    assert _restored(checkpoints, tmp_path / "got") == {"state.json": "6"}


def test_an_attempt_that_started_over_never_replaces_the_newer_checkpoint(
    repo: RunRepository, tmp_path: Path
) -> None:
    """A new attempt that trained from scratch instead of resuming reports lower steps than the
    stored checkpoint; deleting that checkpoint for them would throw the trained weights away."""
    checkpoints = _checkpoints(repo)
    checkpoints.save(start_attempt(repo, FIRST, "a1"), 6, _tree(tmp_path / "c6", {"s": "6"}))
    lose_attempt(repo, FIRST, "a1")
    a2 = start_attempt(repo, FIRST, "a2")
    held = _held_by_latest(repo)
    for step in (2, 6):
        assert not checkpoints.save(a2, step, _tree(tmp_path / f"a2-{step}", {"s": "x"}))
    assert checkpoints.latest() == StageCheckpoint(attempt_id=AttemptId("a1"), step=6)
    assert _stored(repo) == held
    with pytest.raises(OlderCheckpointError):
        repo.update(lambda s: s.record_checkpoint(FIRST, attempt_id=a2, step=6))
    assert checkpoints.save(a2, 7, _tree(tmp_path / "a2-7", {"state.json": "7"}))
    assert _stored(repo) == _held_by_latest(repo)


def test_a_superseded_attempt_uploads_nothing(repo: RunRepository, tmp_path: Path) -> None:
    checkpoints = _checkpoints(repo)
    a1 = start_attempt(repo, FIRST, "a1")
    checkpoints.save(a1, 4, _tree(tmp_path / "c4", {"state.json": "4"}))
    held = _held_by_latest(repo)
    lose_attempt(repo, FIRST, "a1")
    start_attempt(repo, FIRST, "a2")
    with pytest.raises(StaleAttemptError):
        checkpoints.save(a1, 8, _tree(tmp_path / "c8", {"state.json": "8"}))
    assert checkpoints.latest() == StageCheckpoint(attempt_id=a1, step=4)
    assert _stored(repo) == held


def test_an_attempt_superseded_during_its_upload_never_replaces_the_latest(
    repo: RunRepository, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The race of a node that outlived its attempt: its upload ends after a new attempt
    started, so its checkpoint must neither become the latest nor delete the one the new
    attempt continues from, nor any blob that one holds."""
    checkpoints = _checkpoints(repo)
    a1 = start_attempt(repo, FIRST, "a1")
    checkpoints.save(a1, 4, _tree(tmp_path / "c4", {"kept": "k", "state.json": "4"}))
    held = _held_by_latest(repo)
    watcher = RunRepository(repo.store, repo.run_id)
    store = repo.store
    put = store.put

    def put_then_supersede(key: str, data: BinaryIO, **conditions: Any) -> ETag:
        etag = put(key, data, **conditions)
        if key.endswith(".json") and "/checkpoints/" in key:
            lose_attempt(watcher, FIRST, "a1")
            start_attempt(watcher, FIRST, "a2")
        return etag

    monkeypatch.setattr(store, "put", put_then_supersede)
    with pytest.raises(StaleAttemptError):
        checkpoints.save(a1, 8, _tree(tmp_path / "c8", {"kept": "k", "state.json": "8"}))
    assert checkpoints.latest() == StageCheckpoint(attempt_id=a1, step=4)
    assert _stored(repo) == held


def test_uploaded_files_are_hashed_and_sized_from_what_the_store_read(tmp_path: Path) -> None:
    store = InMemoryStore()
    body = bytes(range(256)) * 40_000
    (tmp_path / "big.bin").write_bytes(body)
    (entry,) = upload_tree(store, tmp_path, "p/")
    assert (entry.size, entry.sha256) == (len(body), hashlib.sha256(body).hexdigest())
    assert store.get("p/big.bin")[0].read() == body
