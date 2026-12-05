from io import BytesIO
from pathlib import Path

import pytest

from distillery.core.api import RunId, StageKey, StageKind, StageName
from distillery.core.run import ArtifactCache, ArtifactManifest, Checkpoints, Plan, RunState
from distillery.core.run.artifacts import InputMissingError
from distillery.core.run.files import download_tree
from distillery.core.run.layout import RunLayout
from distillery.core.testing import InMemoryStore

KEY = StageKey("k1")


def _tree(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def _commit(cache: ArtifactCache, local: Path, key: StageKey = KEY) -> ArtifactManifest:
    return cache.commit(
        key,
        local,
        kind=StageKind.NOOP,
        input_hashes=["b", "a"],
        run_id=RunId("r1"),
        stage=StageName("first"),
    )


def test_commit_then_get_and_download(tmp_path: Path) -> None:
    cache = ArtifactCache(InMemoryStore())
    assert cache.get(KEY) is None
    manifest = _commit(cache, _tree(tmp_path / "out", {"a.txt": "A", "sub/b.txt": "B"}))
    assert [f.path for f in manifest.files] == ["a.txt", "sub/b.txt"]
    assert manifest.input_hashes == ("a", "b")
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


def test_checkpoints_keep_only_the_latest(tmp_path: Path) -> None:
    store = InMemoryStore()
    checkpoints = Checkpoints(store, RunId("r1"), StageName("first"))
    assert checkpoints.latest() is None
    assert checkpoints.download_latest(tmp_path / "none") is None
    checkpoints.save(2, _tree(tmp_path / "c2", {"state.json": "2"}))
    checkpoints.save(2, _tree(tmp_path / "c2b", {"state.json": "2b"}))
    checkpoints.save(4, _tree(tmp_path / "c4", {"state.json": "4"}))
    assert checkpoints.latest() == 4
    layout = RunLayout(RunId("r1"))
    keys = [i.key for i in store.list(layout.checkpoints(StageName("first")))]
    assert keys == [
        f"{layout.checkpoint(StageName('first'), 4)}state.json",
        layout.latest_checkpoint(StageName("first")),
    ]
    assert checkpoints.download_latest(tmp_path / "got") == 4
    assert (tmp_path / "got" / "state.json").read_text() == "4"
