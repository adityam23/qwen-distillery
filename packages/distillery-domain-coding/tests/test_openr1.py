from datetime import date, timedelta
from pathlib import Path
from typing import Any

from pydantic import JsonValue

from distillery.core.testing import run_stage, stage_context
from distillery.domains.coding.contamination import NGRAM, Contamination
from distillery.domains.coding.domain import CodingDomainSettings
from distillery.domains.coding.layout import SetFiles
from distillery.domains.coding.openr1 import NO_TESTS, listed, problem_id, problems
from distillery.domains.coding.records import CheckerJudge, DefaultJudge, Problem, Test, TestKind
from distillery.domains.coding.stages import select
from distillery.domains.coding.testing import (
    CHECKER,
    OPENR1_STARTED,
    SAMPLE,
    SAMPLE_MARKDOWN,
    TESTS,
    LocalDataset,
    LocalHub,
    openr1_row,
    sample_problem,
)

EVAL_SET = CodingDomainSettings(repository="owner/set", revision="c" * 40)
EVAL_STARTED = OPENR1_STARTED + timedelta(days=30)
COPIED = " ".join(f"word{n}" for n in range(NGRAM))
"""A statement of the eval set, which a training problem that shares it must not copy."""
GENERATED = (Test(name="generated/0", input="2 2\n", answer="4\n"),)


def _eval_problems() -> list[Problem]:
    return [
        sample_problem("codeforces-2000-g", date=EVAL_STARTED, statement=f"# G\n\n{COPIED}\n"),
        sample_problem("icpc-later", date=EVAL_STARTED + timedelta(days=99)),
    ]


def _rows() -> list[dict[str, Any]]:
    """Two problems to choose, one rated harder with tests the dataset lacks, one with no
    samples, and problems the eval set or the filter rules out, among them problems not stated
    in text."""
    return [
        openr1_row("2000/A"),
        openr1_row(
            "2000/B",
            official_tests_complete=False,
            generated_tests=1,
            generated_checker=CHECKER,
            note="Two and two make four.",
        ),
        openr1_row("2000/C", interaction_format="Talk to the jury."),
        openr1_row("2000/D", rating=None),
        openr1_row("2000/E", examples=[]),
        openr1_row("2000/F", official_tests_complete=False, generated_tests=1, rating=3000),
        openr1_row("2000/G"),
        openr1_row("2000/H", input_mode="file"),
        openr1_row("2000/I", executable=False),
        openr1_row("2000/J", official_tests_complete=False),
        openr1_row("2000/K", description=None),
        openr1_row("2000/L", input_format=None),
        openr1_row("2000/M", output_format=""),
        openr1_row(
            "2100/A",
            contest_start=openr1_row()["contest_start"] + 30 * 86400,
        ),
        openr1_row("1900/A", description=f"Read this: {COPIED.upper()}, then answer."),
    ]


def _select(tmp_path: Path, **params: JsonValue) -> tuple[int, SetFiles]:
    evaluated = SetFiles(tmp_path / "eval")
    evaluated.write_problems(_eval_problems())
    hub = LocalHub(evaluated.root, EVAL_SET)
    dataset = LocalDataset(tmp_path / "dataset", _rows(), {"2000/B": GENERATED})
    context = stage_context(
        tmp_path,
        {"revision": "f" * 40, "eval_set": EVAL_SET.model_dump(), "seed": 3, **params},
    )
    code, _ = run_stage(
        lambda context, channel: select.run(context, channel, lambda _: dataset, hub.download),
        context,
    )
    assert hub.asked == [["problems/*"]]
    return code, SetFiles(context.output_dir)


def test_selects_problems_the_eval_set_cannot_hold(tmp_path: Path) -> None:
    code, files = _select(tmp_path, size=2)
    assert code == 0
    chosen = {problem.id: problem for problem in files.read_problems(Problem)}
    assert list(chosen) == ["codeforces-2000-a", "codeforces-2000-b"]
    excluded = {exclusion.id: exclusion.reason for exclusion in files.read_excluded()}
    assert excluded == {
        "codeforces-1900-a": f"its statement shares {NGRAM} words in a row with one of the "
        "eval set's",
        "codeforces-2000-e": "its samples cannot be read: 0 sample inputs and 0 outputs",
        "codeforces-2000-f": NO_TESTS,
        "codeforces-2000-g": "the eval set has a problem with its id",
        "codeforces-2100-a": f"its contest started on or after {EVAL_STARTED}, the eval set's "
        "earliest",
    }
    assert tuple(files.read_tests("codeforces-2000-a")) == tuple(
        test.model_copy(update={"name": f"official/{n}"}) for n, test in enumerate(TESTS, 1)
    )
    assert tuple(files.read_tests("codeforces-2000-b")) == GENERATED


def test_states_a_problem_as_the_eval_set_does(tmp_path: Path) -> None:
    _, files = _select(tmp_path, size=2, time_factor=2.5)
    chosen = {problem.id: problem for problem in files.read_problems(Problem)}
    official, generated = chosen["codeforces-2000-a"], chosen["codeforces-2000-b"]
    assert official.statement == (
        "# Addition\n\nAdd two integers.\n\n## Input\n\nTwo integers $a$ and $b$.\n\n"
        f"## Output\n\nTheir sum.\n\n{SAMPLE_MARKDOWN}"
    )
    assert "## Note\n\nTwo and two make four.\n\n## Sample 1" in generated.statement
    assert (official.tests, official.judge) == (TestKind.OFFICIAL, DefaultJudge())
    assert (generated.tests, generated.judge) == (TestKind.GENERATED, CheckerJudge(source=CHECKER))
    assert official.time_seconds == 2.5
    assert official.memory_bytes == 256 * 2**20
    assert official.date == OPENR1_STARTED
    assert (official.difficulty, official.contest) == ("easy", "2000")
    assert not official.reference_checked


def test_lists_only_problems_judged_on_the_tests_the_dataset_holds(tmp_path: Path) -> None:
    dataset = LocalDataset(tmp_path, _rows(), {})
    ids = [problem.id for problem in listed(dataset)]
    assert ids == [
        problem_id(dataset_id)
        for dataset_id in ("2000/A", "2000/B", "2000/E", "2000/F", "2000/G", "2100/A", "1900/A")
    ]


def test_reads_generated_tests_in_their_order(tmp_path: Path) -> None:
    tests = tuple(Test(name=f"generated/{n}", input=f"{n} 0\n", answer=f"{n}\n") for n in range(3))
    row = openr1_row(official_tests_complete=False, generated_tests=3)
    dataset = LocalDataset(tmp_path, [row], {"2000/A": tests})
    [(_, read)] = problems(dataset, list(listed(dataset)), 1.0)
    assert read == list(tests)


def test_names_problems_as_the_eval_set_does() -> None:
    assert problem_id("1234/B1") == "codeforces-1234-b1"


def test_tells_problems_the_eval_set_could_hold() -> None:
    contamination = Contamination(_eval_problems())
    before = EVAL_STARTED - timedelta(days=1)
    assert contamination.reason("codeforces-1-a", before, "Add two integers.") is None
    assert contamination.reason("codeforces-1-a", before, COPIED[: -len("word12")]) is None
    assert contamination.reason("codeforces-1-a", before, f"Punctuated: {COPIED}!") is not None
    assert contamination.reason("codeforces-1-a", EVAL_STARTED, "Add.") is not None


def test_nothing_is_contaminated_by_an_empty_eval_set() -> None:
    assert Contamination([]).reason("codeforces-1-a", date(2099, 1, 1), SAMPLE.input) is None
