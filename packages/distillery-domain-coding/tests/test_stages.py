import io
import json
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from pydantic import JsonValue, ValidationError

from distillery.core.api import (
    EXIT_RESUMABLE,
    CheckpointSaved,
    Progress,
    StageChannel,
    StageKind,
    StageMessage,
    StageProgram,
)
from distillery.core.testing import (
    StoppingChannel,
    SubprocessPool,
    check_stage_entry_point,
    stage_context,
    stage_messages,
)
from distillery.domains.coding.codeforces import REQUEST_SECONDS
from distillery.domains.coding.layout import SetFiles
from distillery.domains.coding.records import Candidate, Exclusion, Problem, ValidatorJudge
from distillery.domains.coding.stages import collect, input_set, publish
from distillery.domains.coding.stages import filter as filter_stage
from distillery.domains.coding.stages.filter import FilterParams, Judged, decide
from distillery.domains.coding.stages.publish import (
    Published,
    PublishParams,
    choose_subsets,
    dataset_card,
)
from distillery.domains.coding.testing import (
    CODEFORCES_ROBOTS,
    RELEASED_AFTER,
    SAMPLE,
    SOLUTION,
    TESTS,
    WRONG_SOLUTION,
    CodeforcesProblem,
    Package,
    codeforces_site,
    contest_archive,
    sample_candidate,
    sample_problem,
    web_client,
)

SANDBOX: dict[str, JsonValue] = {"kind": "local"}


def _channel(stdout: io.StringIO, *, stopping: bool) -> StageChannel:
    return StoppingChannel(stdout) if stopping else StageChannel(io.StringIO(), stdout)


@pytest.mark.parametrize(
    ("kind", "program"),
    [
        (StageKind.COLLECT, collect.PROGRAM),
        (StageKind.FILTER, filter_stage.PROGRAM),
        (StageKind.PUBLISH, publish.PROGRAM),
    ],
)
def test_installs_the_builder_stages(kind: StageKind, program: StageProgram) -> None:
    check_stage_entry_point(kind, program)


def test_a_builder_stage_reads_exactly_one_input(tmp_path: Path) -> None:
    context = stage_context(tmp_path, inputs={"a": tmp_path / "a", "b": tmp_path / "b"})
    with pytest.raises(ValueError, match="expected one input stage"):
        input_set(context)


def _url(contest: str) -> str:
    return f"https://example.org/{contest}/solutions.zip"


def _source(contest: str) -> dict[str, JsonValue]:
    return {
        "kind": "archive",
        "url": _url(contest),
        "contest": contest,
        "difficulty": "easy",
    }


def _collect(
    tmp_path: Path,
    sources: Sequence[JsonValue],
    pages: Mapping[str, bytes],
    *,
    robots: str | None = None,
    sleeps: list[float] | None = None,
    stopping: bool = False,
) -> tuple[int, SetFiles, str]:
    stdout = io.StringIO()
    params: dict[str, JsonValue] = {
        "sources": list(sources),
        "released_after": RELEASED_AFTER.isoformat(),
    }
    context = stage_context(tmp_path, params)
    channel = _channel(stdout, stopping=stopping)
    code = collect.run(
        context,
        channel,
        lambda: web_client(pages, robots),
        (sleeps if sleeps is not None else []).append,
    )
    return code, SetFiles(context.output_dir), stdout.getvalue()


def _archives(archives: Mapping[str, bytes]) -> dict[str, bytes]:
    return {_url(contest): archive for contest, archive in archives.items()}


def test_collects_problems_of_contests_after_the_release(tmp_path: Path) -> None:
    archives = {
        "fpc2026": contest_archive(
            [
                Package(name="addition"),
                Package(name="drawing", figure=True),
                Package(name="talk", interactive=True),
            ]
        ),
        "old2025": contest_archive([Package(name="addition")], start=date(2026, 1, 1)),
    }
    sources = [_source(contest) for contest in ("fpc2026", "old2025", "gone2026")]
    code, files, stdout = _collect(tmp_path, sources, _archives(archives))
    assert code == 0
    candidates = list(files.read_problems(Candidate))
    assert [candidate.id for candidate in candidates] == [
        "icpc-fpc2026-addition",
        "icpc-fpc2026-drawing",
    ]
    assert [candidate.figure for candidate in candidates] == [False, True]
    assert tuple(files.read_tests("icpc-fpc2026-addition")) == TESTS
    excluded = {exclusion.id: exclusion.reason for exclusion in files.read_excluded()}
    assert excluded["icpc-fpc2026-talk"] == "interactive problem"
    assert excluded["icpc-old2025-addition"] == (
        "contest started on 2026-01-01, not after 2026-02-27"
    )
    assert excluded["icpc-gone2026"].startswith("source not fetched: cannot download")
    assert stage_messages(stdout)[-1] == Progress(step=5)


def test_collect_starts_over_when_asked_to_stop(tmp_path: Path) -> None:
    archives = {"fpc2026": contest_archive([Package(name="addition")])}
    code, files, _ = _collect(tmp_path, [_source("fpc2026")], _archives(archives), stopping=True)
    assert code == EXIT_RESUMABLE
    assert not files.root.exists()


def test_collects_codeforces_problems_requests_apart(tmp_path: Path) -> None:
    sleeps: list[float] = []
    site = codeforces_site([CodeforcesProblem(), CodeforcesProblem(index="B", rating=None)])
    code, files, _ = _collect(
        tmp_path, [{"kind": "codeforces"}], site, robots=CODEFORCES_ROBOTS, sleeps=sleeps
    )
    assert code == 0
    assert [candidate.id for candidate in files.read_problems(Candidate)] == ["codeforces-2290-a"]
    assert list(files.read_tests("codeforces-2290-a")) == [SAMPLE]
    assert [exclusion.id for exclusion in files.read_excluded()] == ["codeforces-2290-b"]
    assert sleeps == [REQUEST_SECONDS] * 3


@pytest.mark.parametrize(
    "source", [_source("fpc2026"), {"kind": "codeforces"}], ids=["archive", "codeforces"]
)
def test_each_source_is_a_different_one(source: dict[str, JsonValue]) -> None:
    with pytest.raises(ValidationError, match="different one"):
        collect.CollectParams.model_validate(
            {"sources": [source, source], "released_after": RELEASED_AFTER}
        )


def _judged(problem_id: str, seconds: float, passed: bool = True, number: int = 0) -> Judged:
    detail = "passed" if passed else "test 1: wrong answer"
    return Judged(
        id=f"{problem_id}#{number}",
        problem_id=problem_id,
        passed=passed,
        detail=detail,
        seconds=seconds,
    )


def _decide(
    candidates: Sequence[Candidate],
    judged: Sequence[Judged],
    broken: Mapping[str, str] | None = None,
    **params: Any,
) -> tuple[dict[str, float], dict[str, str]]:
    problems, excluded = decide(
        candidates,
        broken or {},
        judged,
        FilterParams.model_validate({"sandbox": SANDBOX, **params}),
    )
    return (
        {problem.id: problem.time_seconds for problem in problems},
        {exclusion.id: exclusion.reason for exclusion in excluded},
    )


def test_scales_stated_limits_by_one_factor_for_the_set() -> None:
    candidates = [
        sample_candidate("a", source_time_seconds=1.0),
        sample_candidate("b", source_time_seconds=2.0),
        sample_candidate("c", source_time_seconds=1.0),
    ]
    judged = [_judged("a", 2.0), _judged("b", 1.0), _judged("c", 5.0)]
    limits, excluded = _decide(candidates, judged, quantile=0.5)
    assert limits == {"a": 2.0, "b": 4.0}
    assert excluded == {"c": "fastest Python reference takes 5.00 s, over the 2.00 s limit"}


def test_never_shortens_a_stated_limit() -> None:
    candidates = [sample_candidate("a", source_time_seconds=3.0)]
    assert _decide(candidates, [_judged("a", 0.5)])[0] == {"a": 3.0}


def test_derives_a_missing_limit_from_the_slowest_passing_reference() -> None:
    candidates = [sample_candidate("a", source_time_seconds=None)]
    judged = [_judged("a", 0.6), _judged("a", 0.8, number=1), _judged("a", 9.0, False, 2)]
    assert _decide(candidates, judged)[0] == {"a": 1.6}


def test_no_limit_is_below_the_minimum() -> None:
    candidates = [sample_candidate("a", source_time_seconds=None)]
    assert _decide(candidates, [_judged("a", 0.1)], min_time_seconds=1.5)[0] == {"a": 1.5}


def test_keeps_a_stated_limit_without_references_unchecked() -> None:
    problems, _ = decide(
        [sample_candidate("a", references=())],
        {},
        [],
        FilterParams.model_validate({"sandbox": SANDBOX}),
    )
    assert [(problem.time_seconds, problem.reference_checked) for problem in problems] == [
        (1.0, False)
    ]


def test_excludes_problems_it_cannot_check() -> None:
    candidates = [
        sample_candidate("broken"),
        sample_candidate("failing"),
        sample_candidate("unlimited", source_time_seconds=None, references=()),
    ]
    judged = [_judged("failing", 0.1, passed=False)]
    _, excluded = _decide(candidates, judged, {"broken": "error: x"})
    assert excluded == {
        "broken": "output validator does not compile: error: x",
        "failing": "no Python reference passes: test 1: wrong answer",
        "unlimited": "no time limit, and no Python reference to derive one",
    }


def _filter_input(tmp_path: Path) -> Path:
    given = SetFiles(tmp_path / "collected")
    candidates = [
        sample_candidate("a-right"),
        sample_candidate("b-wrong", references=(WRONG_SOLUTION,)),
        sample_candidate("c-broken", judge=ValidatorJudge(sources={"validate.cpp": "int main( {"})),
        sample_candidate("d-legacy", source_time_seconds=None, references=(SOLUTION, SOLUTION)),
    ]
    given.write_problems(candidates)
    for candidate in candidates:
        given.write_tests(candidate.id, TESTS)
    given.write_excluded([Exclusion(id="a-interactive", reason="interactive problem")])
    return given.root


def _filter(
    tmp_path: Path, given: Path, resume_from: Path | None = None, *, stopping: bool = False
) -> tuple[int, SetFiles, list[StageMessage]]:
    stdout = io.StringIO()
    context = stage_context(
        tmp_path, {"sandbox": SANDBOX}, inputs={"collect": given}, resume_from=resume_from
    )
    code = filter_stage.run(context, _channel(stdout, stopping=stopping), SubprocessPool())
    return code, SetFiles(context.output_dir), stage_messages(stdout.getvalue())


def test_filters_candidates_by_running_their_references(tmp_path: Path) -> None:
    code, files, _ = _filter(tmp_path, _filter_input(tmp_path))
    assert code == 0
    problems = {problem.id: problem for problem in files.read_problems(Problem)}
    assert sorted(problems) == ["a-right", "d-legacy"]
    assert problems["a-right"].time_seconds == 1.0
    assert problems["d-legacy"].reference_checked
    assert tuple(files.read_tests("d-legacy")) == TESTS
    excluded = {exclusion.id: exclusion.reason for exclusion in files.read_excluded()}
    assert list(excluded) == ["a-interactive", "b-wrong", "c-broken"]
    assert excluded["b-wrong"].startswith("no Python reference passes: test 1: wrong answer")
    assert excluded["c-broken"].startswith("output validator does not compile: ")


def test_filter_resumes_from_the_references_it_judged(tmp_path: Path) -> None:
    given = _filter_input(tmp_path)
    code, _, messages = _filter(tmp_path / "first", given, stopping=True)
    assert code == EXIT_RESUMABLE
    saved = messages[-1]
    assert isinstance(saved, CheckpointSaved)
    assert saved.step == 1
    code, files, messages = _filter(tmp_path / "second", given, resume_from=saved.path)
    assert code == 0
    assert messages == [Progress(step=step) for step in (2, 3, 4)]
    assert sorted(problem.id for problem in files.read_problems(Problem)) == [
        "a-right",
        "d-legacy",
    ]


def _problems() -> list[Problem]:
    return [
        *(sample_problem(f"easy-{n}") for n in range(6)),
        *(sample_problem(f"hard-{n}", difficulty="hard") for n in range(2)),
    ]


def test_takes_the_fixed_subset_in_turn_from_each_difficulty() -> None:
    subsets = choose_subsets(_problems(), seed=7, fixed=4, intermediate=2)
    assert sum(problem.startswith("hard") for problem in subsets.fixed) == 2
    assert subsets.intermediate == subsets.fixed[:2]
    assert {subsets.intermediate[0][:4], subsets.intermediate[1][:4]} == {"easy", "hard"}
    assert choose_subsets(list(reversed(_problems())), 7, 4, 2) == subsets
    assert len(choose_subsets(_problems(), 7, 100, 100).fixed) == 8


def test_the_intermediate_subset_is_drawn_from_the_fixed_one() -> None:
    with pytest.raises(ValidationError, match="drawn from the fixed one"):
        PublishParams(repository="owner/set", seed=1, fixed=2, intermediate=3)


def test_the_card_counts_the_set_and_lists_what_was_left_out() -> None:
    subsets = choose_subsets(_problems(), seed=7, fixed=4, intermediate=2)
    card = dataset_card(_problems(), [Exclusion(id="x", reason="a | b\nc")], subsets)
    assert card.startswith("---\nlicense: other\nviewer: false\n---\n")
    assert "8 problems, 1 excluded" in card
    assert "| easy | 6 |\n| hard | 2 |" in card
    assert "| x | a \\| b c |" in card


def _publish_input(tmp_path: Path) -> Path:
    given = SetFiles(tmp_path / "filtered")
    given.write_problems(_problems())
    given.write_excluded([])
    return given.root


def _publish(
    tmp_path: Path, uploaded: list[tuple[Path, str]], *, stopping: bool = False
) -> tuple[int, Path]:
    params: dict[str, JsonValue] = {
        "repository": "owner/set",
        "seed": 7,
        "fixed": 4,
        "intermediate": 2,
    }
    context = stage_context(tmp_path, params, inputs={"filter": _publish_input(tmp_path)})

    def upload(directory: Path, repository: str) -> str:
        uploaded.append((directory, repository))
        return "c" * 40

    return publish.run(
        context, _channel(io.StringIO(), stopping=stopping), upload
    ), context.output_dir


def test_publishes_the_set_with_its_subsets_and_card(tmp_path: Path) -> None:
    uploaded: list[tuple[Path, str]] = []
    code, output = _publish(tmp_path, uploaded)
    assert code == 0
    dataset = output / publish.DATASET_DIR
    assert uploaded == [(dataset, "owner/set")]
    assert SetFiles(dataset).read_subsets() == choose_subsets(_problems(), 7, 4, 2)
    assert (dataset / publish.CARD_FILE).read_text().startswith("---\n")
    published = json.loads((output / publish.PUBLISHED_FILE).read_text())
    assert Published.model_validate(published) == Published(
        repository="owner/set", revision="c" * 40
    )


def test_publish_does_not_upload_when_asked_to_stop(tmp_path: Path) -> None:
    uploaded: list[tuple[Path, str]] = []
    code, output = _publish(tmp_path, uploaded, stopping=True)
    assert code == EXIT_RESUMABLE
    assert uploaded == []
    assert not (output / publish.PUBLISHED_FILE).exists()
