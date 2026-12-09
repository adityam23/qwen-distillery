import pytest

from distillery.domains.coding.files import FormatError
from distillery.domains.coding.generation import (
    Kit,
    checker_prompt,
    kit_prompt,
    read_kit,
    read_program,
    solution_prompt,
)
from distillery.domains.coding.records import Language
from distillery.domains.coding.testing import (
    CPP_SOLUTION,
    GENERATOR,
    INPUT_VALIDATOR,
    SOLUTION,
    VALIDATOR,
    generated_candidate,
    kit_answer,
    leetcode_call,
    solution_answer,
)


def test_prompts_hold_the_statement_and_the_limits() -> None:
    candidate = generated_candidate(source_time_seconds=2.5)
    prompts = (
        kit_prompt(candidate),
        checker_prompt(candidate),
        solution_prompt(candidate, Language.CPP),
    )
    for prompt in prompts:
        assert candidate.statement.strip() in prompt
        assert "Time limit: 2.5 seconds. Memory limit: 256 MB." in prompt
    assert "in C++17" in solution_prompt(candidate, Language.CPP)
    assert "```python code block" in solution_prompt(candidate, Language.PYTHON)


def test_a_checker_prompt_asks_for_the_checker_the_kit_prompt_does() -> None:
    candidate = generated_candidate()
    spec = "`checker.cpp`, a C++17 program using only the standard library"
    assert spec in kit_prompt(candidate)
    assert spec in checker_prompt(candidate)
    assert checker_prompt(candidate).endswith("in one ```cpp code block.")


def test_prompts_for_a_function_call_problem_give_the_class_and_the_test_format() -> None:
    candidate = generated_candidate(call=leetcode_call())
    kit = kit_prompt(candidate)
    assert "each as one line of JSON, in this order:\n\n- `a` (int)\n- `b` (int)" in kit
    cpp = solution_prompt(candidate, Language.CPP)
    assert "`#include <bits/stdc++.h>` and `using namespace std;`, `TreeNode`" in cpp
    assert "Start from this code:\n\n```cpp\nclass Solution {" in cpp
    python = solution_prompt(candidate, Language.PYTHON)
    assert "LeetCode's imports from the standard library" in python
    assert "```python\nclass Solution:\n    def sum(self, a: int, b: int) -> int:\n```" in python


def test_a_prompt_states_no_time_limit_the_source_does_not() -> None:
    prompt = kit_prompt(generated_candidate(source_time_seconds=None))
    assert "Time limit" not in prompt
    assert "Memory limit: 256 MB." in prompt


@pytest.mark.parametrize(
    ("answer", "checker"),
    [
        (kit_answer(), None),
        (kit_answer(checker=True), None),
        (kit_answer(any_answer=True), VALIDATOR),
        (kit_answer().replace("ANSWERS: unique", "**Answers:** Unique"), None),
    ],
    ids=["unique", "unique-with-checker", "any", "bold"],
)
def test_reads_a_kit(answer: str, checker: str | None) -> None:
    assert read_kit(answer) == Kit(
        generator=GENERATOR, input_validator=INPUT_VALIDATOR, checker=checker
    )


def test_a_heading_inside_a_code_block_names_no_file() -> None:
    generator = "### gen.py\nprint(1, 2)\n"
    answer = kit_answer().replace(GENERATOR, generator)
    assert read_kit(answer).generator == generator


@pytest.mark.parametrize(
    ("answer", "match"),
    [
        (kit_answer().replace("ANSWERS: unique", ""), "no ANSWERS line"),
        (kit_answer(any_answer=True, checker=False), "there is no checker.cpp"),
        (kit_answer().replace("### validate.py", "### check.py"), "no validate.py"),
    ],
    ids=["answers", "checker", "validator"],
)
def test_refuses_a_kit_without_what_was_asked_for(answer: str, match: str) -> None:
    with pytest.raises(FormatError, match=match):
        read_kit(answer)


@pytest.mark.parametrize(
    ("language", "source"), [(Language.PYTHON, SOLUTION), (Language.CPP, CPP_SOLUTION)]
)
def test_reads_the_last_solution_in_the_language(language: Language, source: str) -> None:
    draft = "```text\nnot code\n```\n\n```python\nprint('draft')\n```\n\n"
    assert read_program(draft + solution_answer(language), language) == source


def test_reads_a_solution_whose_block_names_its_language_otherwise() -> None:
    answer = f"```C++ (GNU)\n{CPP_SOLUTION}```\n"
    assert read_program(answer, Language.CPP) == CPP_SOLUTION


def test_refuses_an_answer_without_a_solution_in_the_language() -> None:
    with pytest.raises(FormatError, match="no cpp code block"):
        read_program(solution_answer(Language.PYTHON), Language.CPP)
