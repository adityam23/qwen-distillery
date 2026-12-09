import json
from typing import Final

import pytest
from pydantic import JsonValue

from distillery.core.testing import SubprocessPool
from distillery.domains.coding.files import FormatError
from distillery.domains.coding.harness import (
    cpp_type,
    kit_format,
    parameter_type,
    runnable,
    written,
)
from distillery.domains.coding.judge import Judging, Limits, Run
from distillery.domains.coding.leetcode import read_call
from distillery.domains.coding.records import Call, Language, Program, python

TREES_CPP: Final = """class Solution {
public:
    TreeNode* mirror(TreeNode* root, vector<ListNode*>& lists, string word, char letter) {
        if (!root) return root;
        swap(root->left, root->right);
        mirror(root->left, lists, word, letter);
        mirror(root->right, lists, word, letter);
        return root;
    }
};
"""
TREES_PYTHON: Final = """class Solution:
    def mirror(
        self, root: Optional[TreeNode], lists: List[Optional[ListNode]], word: str, letter: str
    ) -> Optional[TreeNode]:
        if root:
            root.left, root.right = root.right, root.left
            self.mirror(root.left, lists, word, letter)
            self.mirror(root.right, lists, word, letter)
        return root
"""
LISTS_CPP: Final = """class Solution {
public:
    vector<ListNode*> split(ListNode* head, vector<vector<double>> weights, bool odd) {
        vector<ListNode*> parts{nullptr, nullptr};
        ListNode* ends[2] = {nullptr, nullptr};
        for (int i = 0; head; ++i, head = head->next) {
            ListNode* node = new ListNode(head->val);
            int part = i % 2 == odd ? 0 : 1;
            if (ends[part]) ends[part]->next = node; else parts[part] = node;
            ends[part] = node;
        }
        return parts;
    }
};
"""
LISTS_PYTHON: Final = """class Solution:
    def split(
        self, head: Optional[ListNode], weights: List[List[float]], odd: bool
    ) -> List[Optional[ListNode]]:
        values = []
        while head:
            values.append(head.val)
            head = head.next
        firsts = [v for i, v in enumerate(values) if (i % 2 == 0) == (not odd)]
        seconds = [v for i, v in enumerate(values) if (i % 2 == 0) != (not odd)]
        return [Driver.linked(firsts), Driver.linked(seconds)]
"""
DESIGN_CPP: Final = """class Ledger {
    long long sum;
    int count = 0;
public:
    Ledger(long long start, const string& name) {
        sum = start;
    }

    void add(int x) { sum += x; ++count; }

    long long total() { return sum; }

    double average() { return count ? double(sum) / count : 0.0; }

    vector<string> names(vector<char> letters) {
        vector<string> out;
        for (char c : letters) out.push_back(string(2, c) + "\\"");
        return out;
    }
};
"""
DESIGN_PYTHON: Final = """class Ledger:
    def __init__(self, start: int, name: str):
        self.sum, self.count = start, 0

    def add(self, x: int) -> None:
        self.sum += x
        self.count += 1

    def total(self) -> int:
        return self.sum

    def average(self) -> float:
        return self.sum / self.count if self.count else 0.0

    def names(self, letters: List[str]) -> List[str]:
        return [c * 2 + '"' for c in letters]
"""


def _call(cpp: str) -> Call:
    return read_call(cpp, "")


def _outputs(call: Call, sources: dict[Language, str], given: str) -> dict[Language, str]:
    ran = Judging(SubprocessPool()).run(
        [
            Run(
                key=language,
                program=runnable(call, Program(language=language, source=source)),
                limits=Limits(time_seconds=10.0, memory_bytes=2**30),
                input=given,
            )
            for language, source in sources.items()
        ]
    )
    assert all(result.failure is None for result in ran.values()), ran
    return {Language(key): result.output.decode() for key, result in ran.items()}


CALLS: Final[list[tuple[str, str, list[JsonValue], JsonValue]]] = [
    (
        TREES_CPP,
        TREES_PYTHON,
        [[1, 2, 3, None, 4], [[1, 2], []], "é\n", "x"],
        [1, 3, 2, None, None, 4],
    ),
    (LISTS_CPP, LISTS_PYTHON, [[1, 2, 3, 4, 5], [[0.5]], False], [[1, 3, 5], [2, 4]]),
    (LISTS_CPP, LISTS_PYTHON, [[], [], True], [[], []]),
]


@pytest.mark.parametrize(("cpp", "python_source", "arguments", "returned"), CALLS)
def test_solutions_in_both_languages_write_what_they_return(
    cpp: str, python_source: str, arguments: list[JsonValue], returned: JsonValue
) -> None:
    call = _call(cpp)
    given = "\n".join(json.dumps(argument) for argument in arguments) + "\n"
    outputs = _outputs(call, {Language.CPP: cpp, Language.PYTHON: python_source}, given)
    assert set(outputs.values()) == {written(call, returned)}


def test_a_design_problem_writes_each_call_s_return_value() -> None:
    call = _call(DESIGN_CPP)
    names = ["Ledger", "add", "add", "total", "average", "names"]
    calls = [[10, "books"], [1], [2], [], [], [["a", "q"]]]
    given = f"{json.dumps(names)}\n{json.dumps(calls)}\n"
    outputs = _outputs(call, {Language.CPP: DESIGN_CPP, Language.PYTHON: DESIGN_PYTHON}, given)
    expected = written(call, [None, None, None, 13, 6.5, ['aa"', 'qq"']], names)
    assert expected == '[ null null null 13 6.5 [ "aa\\"" "qq\\"" ] ]\n'
    assert set(outputs.values()) == {expected}


def test_python_solutions_have_leetcode_s_imports_and_the_builtin_pow() -> None:
    call = _call("class Solution {\npublic:\n    int power(int a, int b) {\n    }\n};")
    source = (
        "class Solution:\n    def power(self, a: int, b: int) -> int:\n"
        "        return pow(a, b, 1000) + floor(sqrt(4)) + len(Counter('aa'))\n"
    )
    assert _outputs(call, {Language.PYTHON: source}, "3\n4\n") == {Language.PYTHON: "84\n"}


def test_a_program_without_a_call_runs_as_it_is() -> None:
    program = python("print(1)\n")
    assert runnable(None, program) is program


def test_writes_a_value_that_does_not_fit_as_an_error() -> None:
    call = _call(DESIGN_CPP)
    with pytest.raises(FormatError, match="does not fit"):
        written(call, [None, 1], ["Ledger", "unknown"])
    with pytest.raises(FormatError, match="does not fit"):
        written(call, 3, ["Ledger"])


@pytest.mark.parametrize(
    ("kind", "cpp"),
    [
        ("long", "long long"),
        ("list[list[TreeNode]]", "vector<vector<TreeNode*>>"),
        ("list[string]", "vector<string>"),
    ],
)
def test_parameter_types_are_the_inverse_of_cpp_types(kind: str, cpp: str) -> None:
    assert cpp_type(kind) == cpp
    assert parameter_type(cpp) == kind


@pytest.mark.parametrize("kind", ["map<int,int>", "vector<float>", "Node*"])
def test_a_type_the_drivers_do_not_read_is_an_error(kind: str) -> None:
    with pytest.raises(FormatError, match="not supported"):
        parameter_type(kind)
    with pytest.raises(FormatError, match="not supported"):
        cpp_type(kind)


def test_the_test_format_lists_the_arguments_or_the_calls() -> None:
    plain = kit_format(_call(TREES_CPP))
    assert "- `root` (TreeNode)\n- `lists` (list[ListNode])" in plain
    design = kit_format(_call(DESIGN_CPP))
    assert "the constructor `Ledger` first" in design
    assert "- `Ledger(start: long, name: string)`\n- `add(x: int)`" in design
