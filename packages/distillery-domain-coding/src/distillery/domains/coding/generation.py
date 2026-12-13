"""What teachers are asked to write to make a problem's tests, and reading their answers
(ADR-0054, ADR-0057, ADR-0059).

One teacher writes the problem's test kit: a generator, an input validator, whether any valid
answer is accepted and, if so, a checker. Others each write a solution in each language. For a
problem with official tests that needs a checker, teachers write only the checker. An
answer is read from its Markdown code blocks; one that does not hold what was asked for raises
``FormatError``.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final

from distillery.domains.coding.files import FormatError
from distillery.domains.coding.harness import kit_format
from distillery.domains.coding.records import Call, Candidate, Language

GENERATED_TESTS: Final = 30
"""How many inputs a generator is asked for: a third small, a third medium and a third as large
as the constraints allow."""

GENERATOR_FILE: Final = "gen.py"
INPUT_VALIDATOR_FILE: Final = "validate.py"
CHECKER_FILE: Final = "checker.cpp"

_THIRD: Final = GENERATED_TESTS // 3

_NAMES: Final = {Language.PYTHON: "Python 3", Language.CPP: "C++17"}
FENCES: Final = {Language.PYTHON: "python", Language.CPP: "cpp"}
"""The info string of a code block in each language."""
ALIASES: Final = {
    Language.PYTHON: frozenset({"python", "python3", "py"}),
    Language.CPP: frozenset({"cpp", "c++", "cc", "cxx"}),
}
"""The info strings, lower case, that mark a code block in each language."""

_PIECE: Final = re.compile(
    r"^```[ \t]*(?P<info>[^\n]*)\n(?P<code>.*?)^```[ \t]*$"
    r"|^\#{1,6}[ \t]+`?(?P<name>[\w.-]+)`?[ \t]*$",
    re.MULTILINE | re.DOTALL,
)
"""A fenced code block, or a heading that names the file the next block holds. A heading
inside a block is part of the block, since the block starts first."""

_GIVEN: Final = {
    Language.PYTHON: "LeetCode's imports from the standard library",
    Language.CPP: "`#include <bits/stdc++.h>` and `using namespace std;`",
}

_CHECKER: Final = f"""`{CHECKER_FILE}`, a C++17 program using only the standard library, run as \
`checker <input file> <answer file> <feedback dir>` with a contestant's output on standard \
input. The answer file holds one correct output. The checker exits with status 42 if the \
contestant's output is correct and 43 if not."""
"""The checker teachers are asked for, in the test kit and on its own."""

_ANSWERS: Final = re.compile(r"^\W*answers\W+(unique|any)\b", re.IGNORECASE | re.MULTILINE)


@dataclass(frozen=True)
class Kit:
    """A problem's test kit: ``checker`` is set when any valid answer is accepted."""

    generator: str
    input_validator: str
    checker: str | None


def kit_prompt(candidate: Candidate) -> str:
    """What the teacher that writes the problem's test kit is asked."""
    return f"""You are preparing test data for the programming problem below.

{_problem(candidate)}{_kit_format(candidate.call)}

Write the following.

1. `{GENERATOR_FILE}`: a Python 3 program, run as `python3 {GENERATOR_FILE} <index> <seed>`, that \
prints one valid input of the problem to standard output and nothing else. `<index>` runs from \
0 to {GENERATED_TESTS - 1}: indexes 0 to {_THIRD - 1} ask for small inputs, {_THIRD} to \
{2 * _THIRD - 1} for medium ones, and {2 * _THIRD} to {GENERATED_TESTS - 1} for inputs as large \
as the constraints allow, built to make slow or wrong solutions fail. Use only the standard \
library, seed `random` with `random.seed(sys.argv[1] + " " + sys.argv[2])`, and finish within \
10 seconds.
2. `{INPUT_VALIDATOR_FILE}`: a Python 3 program that reads one input on standard input and exits \
with status 0 if it meets every constraint and the exact format of the statement, and with \
status 1 if not.
3. Whether a correct output is unique. Answer `unique` if every correct program prints the same \
output, numbers compared within any tolerance the statement allows. Answer `any` if the \
statement accepts several different outputs, for example "print any of them".
4. Only if you answered `any`: {_CHECKER}

Reply in exactly this form:

ANSWERS: unique or any

### {GENERATOR_FILE}
```python
...
```

### {INPUT_VALIDATOR_FILE}
```python
...
```

### {CHECKER_FILE}
```cpp
...
```
"""


def checker_prompt(candidate: Candidate) -> str:
    """What a teacher that writes the checker of a problem with official tests is asked."""
    return f"""The programming problem below accepts any of several correct outputs. Write \
{_CHECKER}

{_problem(candidate)}{_kit_format(candidate.call)}

Reply with the complete program in one ```{FENCES[Language.CPP]} code block."""


def solution_prompt(candidate: Candidate, language: Language) -> str:
    """What a teacher that writes a solution in ``language`` is asked."""
    return f"""Solve the programming problem below in {_NAMES[language]}. \
{how_called(candidate.call, language)} It must stay within the limits on the largest inputs.

{_problem(candidate)}{starter(candidate.call, language)}

Reply with the complete program in one ```{FENCES[language]} code block."""


def how_called(call: Call | None, language: Language) -> str:
    """How a solution in ``language`` gets a test's input and gives its answer."""
    if call is None:
        return "The program reads standard input and writes standard output."
    return (
        "The solution is a class that LeetCode's judge calls on each test; it reads and writes "
        f"nothing. {_GIVEN[language]}, `TreeNode` and `ListNode` come before it, as on LeetCode."
    )


def starter(call: Call | None, language: Language) -> str:
    """The code a solution in ``language`` starts from, after a blank line, or nothing for a
    program that reads standard input."""
    if call is None:
        return ""
    code = call.starters[language].strip()
    return f"\n\nStart from this code:\n\n```{FENCES[language]}\n{code}\n```"


def read_kit(answer: str) -> Kit:
    """The test kit in a teacher's ``answer`` to ``kit_prompt``."""
    answers = _ANSWERS.search(answer)
    if answers is None:
        raise FormatError("no ANSWERS line")
    files = _files(answer)
    checker = files.get(CHECKER_FILE) if answers[1].lower() == "any" else None
    if answers[1].lower() == "any" and checker is None:
        raise FormatError(f"any valid answer is accepted, but there is no {CHECKER_FILE}")
    return Kit(
        generator=_file(files, GENERATOR_FILE),
        input_validator=_file(files, INPUT_VALIDATOR_FILE),
        checker=checker,
    )


def read_program(answer: str, language: Language) -> str:
    """The program in a teacher's ``answer`` to ``solution_prompt`` or ``checker_prompt``: its
    last code block in ``language``."""
    blocks = [code for info, code in code_blocks(answer) if info in ALIASES[language]]
    if not blocks:
        raise FormatError(f"no {FENCES[language]} code block")
    return blocks[-1]


def code_blocks(answer: str) -> Iterator[tuple[str, str]]:
    """The fenced code blocks of a Markdown ``answer``, in order: each one's first word of its
    info string, lower case and empty when there is none, and its code."""
    for piece in _PIECE.finditer(answer):
        if piece["code"] is not None:
            words = piece["info"].split()
            yield (words[0].lower() if words else ""), piece["code"]


def _problem(candidate: Candidate) -> str:
    limits = [f"Memory limit: {candidate.memory_bytes // 2**20} MB."]
    if candidate.source_time_seconds is not None:
        limits.insert(0, f"Time limit: {candidate.source_time_seconds:g} seconds.")
    return f"{candidate.statement.strip()}\n\n{' '.join(limits)}"


def _kit_format(call: Call | None) -> str:
    return "" if call is None else f"\n\n{kit_format(call)}"


def _files(answer: str) -> dict[str, str]:
    """The first code block after each heading that names a file, by the file's name."""
    files: dict[str, str] = {}
    name: str | None = None
    for piece in _PIECE.finditer(answer):
        if piece["name"] is not None:
            name = piece["name"]
        elif name is not None:
            files.setdefault(name, piece["code"])
            name = None
    return files


def _file(files: dict[str, str], name: str) -> str:
    if name not in files:
        raise FormatError(f"no {name}")
    return files[name]
