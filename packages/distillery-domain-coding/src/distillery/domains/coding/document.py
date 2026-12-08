"""Pandoc's JSON document tree, and the walks statements make over it.

An element is a JSON object with its kind in ``t`` and its contents in ``c``, such as a ``Div``
whose contents are its attributes and its blocks.
"""

from collections.abc import Callable

from pydantic import JsonValue

type Replace = Callable[[JsonValue], list[JsonValue] | None]
"""What an element of a list becomes: the elements to put in its place, or ``None`` to keep it."""


def splice(node: JsonValue, replace: Replace) -> JsonValue:
    """``node`` with each element of its lists that ``replace`` maps to a list replaced by that
    list's elements, walked in turn, and every other element walked into."""
    if isinstance(node, list):
        spliced: list[JsonValue] = []
        for item in node:
            replacement = replace(item)
            if replacement is None:
                spliced.append(splice(item, replace))
            else:
                spliced.extend(elements(splice(replacement, replace)))
        return spliced
    if isinstance(node, dict):
        return {key: splice(value, replace) for key, value in node.items()}
    return node


def matching(node: JsonValue, wanted: Callable[[JsonValue], bool]) -> list[JsonValue]:
    """Every node in ``node`` that is ``wanted``, in document order, outside one another."""
    if wanted(node):
        return [node]
    children = node if isinstance(node, list) else node.values() if isinstance(node, dict) else []
    return [found for child in children for found in matching(child, wanted)]


def text(node: JsonValue) -> str:
    """The plain text of ``node``, with math and code as their source."""
    if isinstance(node, list):
        return "".join(text(item) for item in node)
    if not isinstance(node, dict):
        return ""
    kind, content = node.get("t"), node.get("c")
    if kind == "Str" and isinstance(content, str):
        return content
    if kind in {"Space", "SoftBreak", "LineBreak"}:
        return " "
    if kind in {"Math", "Code"} and isinstance(content, list):
        return str(content[1])
    if kind in {"Para", "Plain", "Header", "Div"}:
        return text(content) + " "
    return text(content)


def is_element(node: JsonValue, kind: str) -> bool:
    """Whether ``node`` is an element of ``kind``, such as ``Div``."""
    return isinstance(node, dict) and node.get("t") == kind


def parts(node: JsonValue) -> list[JsonValue]:
    """The contents of an element that has several, such as a Div's attributes and blocks."""
    assert isinstance(node, dict)
    return elements(node["c"])


def attributes(node: JsonValue) -> list[JsonValue]:
    """A Div's, Span's or CodeBlock's identifier, classes and key-value pairs."""
    return elements(parts(node)[0])


def classes(node: JsonValue) -> list[str]:
    """The classes of a Div or Span; any other node has none."""
    if not (is_element(node, "Div") or is_element(node, "Span")):
        return []
    return [str(name) for name in elements(attributes(node)[1])]


def children(node: JsonValue) -> list[JsonValue]:
    """The blocks of a Div, or the inlines of a Span."""
    return elements(parts(node)[1])


def elements(value: JsonValue) -> list[JsonValue]:
    """``value``, which must be a list."""
    assert isinstance(value, list)
    return value
