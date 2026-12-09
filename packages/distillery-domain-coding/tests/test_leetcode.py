from datetime import date
from pathlib import Path

import pytest

from distillery.domains.coding.contest_sites import RefusedError
from distillery.domains.coding.files import FormatError
from distillery.domains.coding.leetcode import (
    LICENSE,
    MEMORY_BYTES,
    TIME_MULTIPLIER,
    TOLERANCE,
    read_call,
    read_examples,
    references,
)
from distillery.domains.coding.records import (
    Collected,
    DefaultJudge,
    Language,
    Method,
    Parameter,
    Program,
    Test,
    TestKind,
    python,
)
from distillery.domains.coding.testing import (
    CONTEST_DATE,
    LEETCODE_CPP_SOLUTION,
    LEETCODE_SOLUTION,
    NO_CHECKERS,
    RELEASED_AFTER,
    LeetCodeProblem,
    collect_from,
    leetcode_source,
    outcomes,
)

STATEMENT = """# Add Two Integers

Return the sum of `a` and `b`.

**Example 1:**

**Input:** a = 1, b = 2

**Output:** 3
"""

DESIGN = """class Ledger {
public:
    Ledger(long long start) {

    }

    void add(vector<int>& amounts) {

    }

    double average() {

    }
};"""

DESIGN_EXAMPLE = """<p><strong>Input:</strong><br />
<span class="example-io">[&quot;Ledger&quot;, &quot;add&quot;, &quot;average&quot;]<br />
[[1], [[2, 3]], []]</span></p>
<p><strong>Output:</strong><br />
<span class="example-io">[null, null, 2.0] </span></p>
"""


def _collect(tmp_path: Path, problems: list[LeetCodeProblem]) -> list[Collected]:
    source = leetcode_source(tmp_path / "repository", problems)
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    return collect_from(source, {}, [], directory=checkout)


def test_collects_a_problem_with_its_solutions_and_examples(tmp_path: Path) -> None:
    [read] = _collect(tmp_path, [LeetCodeProblem()])
    assert isinstance(read, tuple)
    candidate, samples = read
    revision = candidate.credits.split("/blob/")[1].split("/")[0]
    assert candidate.model_dump(exclude={"generation", "call", "references"}) == {
        "id": "leetcode-weekly-contest-500-q1",
        "source": "leetcode",
        "contest": "weekly-contest-500",
        "name": "Add Two Integers",
        "date": CONTEST_DATE,
        "difficulty": "easy",
        "statement": STATEMENT,
        "figure": False,
        "tests": TestKind.GENERATED,
        "judge": DefaultJudge(case_sensitive=True).model_dump(),
        "memory_bytes": MEMORY_BYTES,
        "license": LICENSE,
        "credits": "Contest weekly-contest-500, problem Q1: "
        "https://leetcode.com/problems/add-two-integers; solutions: "
        f"https://github.com/doocs/leetcode/blob/{revision}"
        "/solution/add-two-integers%20problem/README_EN.md",
        "source_time_seconds": None,
        "time_multiplier": TIME_MULTIPLIER,
        **NO_CHECKERS,
    }
    assert candidate.references == (
        python(LEETCODE_SOLUTION),
        Program(language=Language.CPP, source=LEETCODE_CPP_SOLUTION),
    )
    assert candidate.call is not None
    assert candidate.call.methods == (
        Method(
            name="sum",
            parameters=(Parameter(name="a", type="int"), Parameter(name="b", type="int")),
            returns="int",
        ),
    )
    assert samples == [Test(name="sample/1", input="1\n2\n", answer="3\n")]


def test_difficulty_is_the_position_in_the_contest_and_old_contests_are_left_out(
    tmp_path: Path,
) -> None:
    newer = date(2026, 5, 2)
    problems = [
        LeetCodeProblem(slug="old", contest="weekly-contest-400", started=RELEASED_AFTER),
        *(
            LeetCodeProblem(slug=f"q{n}", contest="weekly-contest-501", started=newer)
            for n in "1234"
        ),
        LeetCodeProblem(slug="first"),
    ]
    assert outcomes(_collect(tmp_path, problems)) == [
        ("leetcode-weekly-contest-500-q1", "easy"),
        ("leetcode-weekly-contest-501-q1", "easy"),
        ("leetcode-weekly-contest-501-q2", "medium"),
        ("leetcode-weekly-contest-501-q3", "medium-hard"),
        ("leetcode-weekly-contest-501-q4", "hard"),
    ]


def test_excludes_problems_it_cannot_judge(tmp_path: Path) -> None:
    void = "class Solution {\npublic:\n    void sort(vector<int>& numbers) {\n    }\n};"
    mapped = "class Solution {\npublic:\n    int count(map<int, int> seen) {\n    }\n};"
    problems = [
        LeetCodeProblem(slug="paid", paid_only=True),
        LeetCodeProblem(slug="in-place", cpp=void),
        LeetCodeProblem(slug="mapped", cpp=mapped),
        LeetCodeProblem(slug="unread", examples=(("x = 1", "3"),)),
    ]
    assert outcomes(_collect(tmp_path, problems)) == [
        ("leetcode-weekly-contest-500-q1", "paid problem"),
        (
            "leetcode-weekly-contest-500-q2",
            "the solution returns nothing and changes its arguments in place",
        ),
        ("leetcode-weekly-contest-500-q3", "type map<int, int> is not supported"),
        (
            "leetcode-weekly-contest-500-q4",
            "example input 'x = 1' does not give a, b",
        ),
    ]


def test_an_unreadable_repository_excludes_the_source(tmp_path: Path) -> None:
    source = leetcode_source(tmp_path / "repository", [LeetCodeProblem()])
    (tmp_path / "repository" / "solution" / "contest.json").write_text("{")
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    broken = source.model_copy(update={"revision": "0" * 40})
    [excluded] = collect_from(broken, {}, [], directory=checkout)
    assert outcomes([excluded])[0][1].startswith("source not fetched: git fetch failed")


def test_reads_a_design_problem_and_its_examples() -> None:
    call = read_call(DESIGN, "class Ledger:\n    pass")
    assert call.class_name == "Ledger"
    assert call.constructor == (Parameter(name="start", type="long"),)
    assert [(m.name, m.returns) for m in call.methods] == [("add", "void"), ("average", "double")]
    assert call.starters[Language.PYTHON] == "class Ledger:\n    pass"
    assert read_examples(DESIGN_EXAMPLE, call) == [
        Test(
            name="sample/1",
            input='["Ledger", "add", "average"]\n[[1], [[2, 3]], []]\n',
            answer="[ null null 2 ]\n",
        )
    ]


def test_a_float_answer_is_judged_within_the_tolerance(tmp_path: Path) -> None:
    cpp = "class Solution {\npublic:\n    double half(int a, int b) {\n    }\n};"
    [read] = _collect(tmp_path, [LeetCodeProblem(cpp=cpp, examples=(("a = 1, b = 2", "1.5"),))])
    assert isinstance(read, tuple)
    assert read[0].judge == DefaultJudge(
        case_sensitive=True, float_absolute_tolerance=TOLERANCE, float_relative_tolerance=TOLERANCE
    )
    assert read[1] == [Test(name="sample/1", input="1\n2\n", answer="1.5\n")]


@pytest.mark.parametrize(
    ("cpp", "error", "message"),
    [
        ("int sum(int a) {}", FormatError, "has no class"),
        (
            "class Solution {\npublic:\n    int a() {\n    }\n    int b() {\n    }\n};",
            FormatError,
            "Solution has 2 methods",
        ),
        ("class Ledger {\npublic:\n    int a() {\n    }\n};", FormatError, "has no constructor"),
        ("class Solution {\npublic:\n    char* a() {\n    }\n};", FormatError, "not supported"),
        (
            "class Solution {\npublic:\n    void a(vector<int>& v) {\n    }\n};",
            RefusedError,
            "returns nothing",
        ),
    ],
)
def test_a_call_it_cannot_make_is_an_error(cpp: str, error: type[Exception], message: str) -> None:
    with pytest.raises(error, match=message):
        read_call(cpp, "")


def test_an_example_that_is_not_json_is_an_error() -> None:
    call = read_call(DESIGN, "")
    text = DESIGN_EXAMPLE.replace("[null, null, 2.0]", "[null, null, two]")
    with pytest.raises(FormatError, match="is not JSON"):
        read_examples(text, call)
    with pytest.raises(FormatError, match="is not two lines"):
        read_examples("<p><strong>Input:</strong> [1]</p>", call)


def test_a_missing_readme_has_no_references(tmp_path: Path) -> None:
    assert references(tmp_path / "README_EN.md") == ()
