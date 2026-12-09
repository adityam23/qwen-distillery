"""Running a function-call problem's solution as a program (ADR-0057).

A solution of a function-call problem is a class, as on LeetCode. To run it as a program that
reads standard input and writes standard output, it is put between a driver and a call of it:
``driver.py`` for Python, after the imports LeetCode makes for Python solutions, and
``driver.hpp`` for C++, followed by a ``main`` written for the problem's ``Call``. Both drivers
write values the same way, so the default judge compares their outputs token by token, floats
within the problem's tolerance.
"""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from pydantic import JsonValue

from distillery.domains.coding import driver
from distillery.domains.coding.driver import Driver
from distillery.domains.coding.files import FormatError
from distillery.domains.coding.records import Call, Language, Method, Parameter, Program

PYTHON_IMPORTS: Final = """\
from typing import *
from collections import *
from heapq import *
from bisect import *
from itertools import *
from functools import *
from math import *
from builtins import pow
import collections, heapq, bisect, itertools, functools, math, string, re, random, operator
"""
"""What LeetCode imports for a Python solution, from the standard library, with the builtin
``pow``, which ``math`` would hide."""

_PYTHON_DRIVER: Final = Path(driver.__file__).read_text()
_CPP_DRIVER: Final = Path(driver.__file__).with_suffix(".hpp").read_text()

_CPP_TYPES: Final = {
    "int": "int",
    "long": "long long",
    "double": "double",
    "bool": "bool",
    "char": "char",
    "string": "string",
    "TreeNode": "TreeNode*",
    "ListNode": "ListNode*",
}


def runnable(call: Call | None, program: Program) -> Program:
    """``program`` as a program that reads a test's input and writes its output: itself when
    ``call`` is ``None``, and else between the driver of its language and a call of it."""
    if call is None:
        return program
    if program.language is Language.PYTHON:
        source = (
            f"{PYTHON_IMPORTS}\n{_PYTHON_DRIVER}\n\n{program.source}\n\n"
            f"Driver.run(globals(), {json.dumps(_signature(call))!r})\n"
        )
    else:
        source = f"{_CPP_DRIVER}\n{program.source}\n\n{_cpp_main(call)}"
    return Program(language=program.language, source=source)


def written(call: Call, value: JsonValue, names: Sequence[str] = ()) -> str:
    """What a solution writes when it returns ``value``, or, for a design problem, the calls
    ``names`` return the values of ``value``. Raises ``FormatError`` when ``value`` does not
    fit."""
    try:
        if call.constructor is None:
            return " ".join(Driver.tokens(value, call.methods[0].returns)) + "\n"
        if not isinstance(value, list):
            raise ValueError("a design problem's output is a list")
        returns = {method.name: method.returns for method in call.methods}
        tokens = ["[", *Driver.tokens(None, "void")]
        for name, result in zip(names[1:], value[1:], strict=True):
            tokens.extend(Driver.tokens(result, returns[name]))
        return " ".join([*tokens, "]"]) + "\n"
    except (KeyError, TypeError, ValueError) as error:
        raise FormatError(f"output {value!r} does not fit the signature: {error}") from None


def parameter_type(cpp: str) -> str:
    """The parameter type of the C++ type ``cpp``, as ``cpp_type`` writes it. Raises
    ``FormatError`` for one the drivers do not read."""
    if cpp.startswith("vector<") and cpp.endswith(">"):
        return f"list[{parameter_type(cpp[7:-1])}]"
    kinds = {written: kind for kind, written in _CPP_TYPES.items()}
    if cpp not in kinds:
        raise FormatError(f"type {cpp} is not supported")
    return kinds[cpp]


def cpp_type(kind: str) -> str:
    """The C++ type of the parameter type ``kind``. Raises ``FormatError`` for one the drivers
    do not read."""
    if kind.startswith("list[") and kind.endswith("]"):
        return f"vector<{cpp_type(kind[5:-1])}>"
    if kind not in _CPP_TYPES:
        raise FormatError(f"type {kind} is not supported")
    return _CPP_TYPES[kind]


def kit_format(call: Call) -> str:
    """How a test's input and answer are written, for a teacher writing a test kit."""
    return f"""{_input_format(call)}

`long` is a 64-bit integer, `char` a one-character string, a `TreeNode` LeetCode's level-order \
list with `null` for a missing child, and a `ListNode` the list of its values.

An answer is the return value written as tokens separated by single spaces: a list as `[`, its \
items and `]`, a string or character as a JSON string, a boolean as `true` or `false`, nothing \
as `null`, and a tree or linked list as its list. A design problem's answer is the list of each \
call's return value, `null` for the constructor and for methods that return nothing."""


def _input_format(call: Call) -> str:
    if call.constructor is None:
        method = call.methods[0]
        listed = "\n".join(f"- `{p.name}` ({p.type})" for p in method.parameters)
        return (
            "A test's input is the arguments of `Solution."
            f"{method.name}`, each as one line of JSON, in this order:\n\n{listed}"
        )
    calls = "\n".join(
        f"- `{_shown(name, parameters)}`"
        for name, parameters in [
            (call.class_name, call.constructor),
            *((m.name, m.parameters) for m in call.methods),
        ]
    )
    return (
        "A test's input is two lines of JSON: the list of the calls' names, the constructor "
        f"`{call.class_name}` first, and the list of each call's list of arguments. The calls "
        f"are:\n\n{calls}"
    )


def _shown(name: str, parameters: Sequence[Parameter]) -> str:
    return f"{name}({', '.join(f'{p.name}: {p.type}' for p in parameters)})"


def _signature(call: Call) -> dict[str, JsonValue]:
    return {
        "class": call.class_name,
        "constructor": None
        if call.constructor is None
        else [parameter.type for parameter in call.constructor],
        "methods": {
            method.name: {
                "parameters": [parameter.type for parameter in method.parameters],
                "returns": method.returns,
            }
            for method in call.methods
        },
    }


def _cpp_main(call: Call) -> str:
    if call.constructor is None:
        method = call.methods[0]
        body = [
            "    vector<string> lines = distillery::lines();",
            f"    if (lines.size() != {len(method.parameters)}) "
            'throw runtime_error("wrong number of arguments");',
            *_cpp_arguments(method.parameters, "distillery::Json::parse(lines[{}])"),
            "    distillery::Tokens tokens;",
            f"    Solution solution;\n{_cpp_call(method, 'solution.', '    ')}",
            "    tokens.print();",
        ]
        return "int main() {\n" + "\n".join(body) + "\n}\n"
    branches = "\n".join(
        f'        }} else if (names[i] == "{method.name}") {{\n'
        + "\n".join(
            "    " + line
            for line in _cpp_arguments(method.parameters, "calls.items[i].items.at({})")
        )
        + "\n"
        + _cpp_call(method, "object->", "            ")
        for method in call.methods
    )
    constructor = _cpp_arguments(call.constructor, "calls.items[0].items.at({})")
    names = ", ".join(f"a{index}" for index in range(len(call.constructor)))
    return f"""int main() {{
    vector<string> lines = distillery::lines();
    if (lines.size() != 2) throw runtime_error("expected two lines");
    vector<string> names = distillery::from<vector<string>>(distillery::Json::parse(lines[0]));
    distillery::Json calls = distillery::Json::parse(lines[1]);
    if (names.empty() || calls.items.size() != names.size()) throw runtime_error("calls differ");
    distillery::Tokens tokens;
    tokens.out.push_back("[");
{chr(10).join(constructor)}
    {call.class_name}* object = new {call.class_name}({names});
    tokens.null();
    for (size_t i = 1; i < names.size(); ++i) {{
        if (false) {{
{branches}
        }} else {{
            throw runtime_error("unknown call " + names[i]);
        }}
    }}
    tokens.out.push_back("]");
    tokens.print();
}}
"""


def _cpp_arguments(parameters: Sequence[Parameter], argument: str) -> list[str]:
    """Declarations of each parameter's argument, read from the JSON ``argument`` gives for
    its index."""
    return [
        f"    auto a{index} = distillery::from<{cpp_type(parameter.type)}>"
        f"({argument.format(index)});"
        for index, parameter in enumerate(parameters)
    ]


def _cpp_call(method: Method, target: str, indent: str) -> str:
    arguments = ", ".join(f"a{index}" for index in range(len(method.parameters)))
    called = f"{target}{method.name}({arguments})"
    if method.returns == "void":
        return f"{indent}{called};\n{indent}tokens.null();"
    return f"{indent}tokens.add({called});"
