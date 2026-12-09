"""Calls a function-call problem's Python solution on one test, as LeetCode does (ADR-0057).

``distillery.domains.coding.harness`` puts this module's source before a solution's and a call
of ``Driver.run`` after it, so the solution can use ``TreeNode`` and ``ListNode`` as LeetCode
defines them. ``Driver.run`` reads the test's input on standard input, calls the solution, and
writes what it returns as ``Driver.tokens`` does: a list as ``[``, its items and ``]``, a string
as JSON, a float to 17 significant digits, a boolean as ``true`` or ``false``, nothing as
``null``, a tree as LeetCode's level-order list and a linked list as a list, each token after a
single space.
"""

import json
import sys
from collections import deque
from collections.abc import Mapping
from typing import Any


class TreeNode:
    def __init__(
        self, val: int = 0, left: "TreeNode | None" = None, right: "TreeNode | None" = None
    ):
        self.val = val
        self.left = left
        self.right = right


class ListNode:
    def __init__(self, val: int = 0, next: "ListNode | None" = None):  # noqa: A002
        self.val = val
        self.next = next


class Driver:
    """Converts arguments and return values by their types, as ``Parameter.type`` names
    them."""

    @staticmethod
    def run(namespace: Mapping[str, Any], signature: str) -> None:
        """Call the solution in ``namespace`` on the input on standard input, by the
        ``signature`` the harness wrote, and write what it returns."""
        called: dict[str, Any] = json.loads(signature)
        lines = [line for line in sys.stdin.read().splitlines() if line.strip()]
        values = [json.loads(line) for line in lines]
        target = namespace[called["class"]]
        methods: dict[str, Any] = called["methods"]
        if called["constructor"] is None:
            [(name, method)] = methods.items()
            arguments = Driver.arguments(values, method["parameters"])
            result = getattr(target(), name)(*arguments)
            print(" ".join(Driver.tokens(result, method["returns"])))
            return
        names, calls = values
        instance = target(*Driver.arguments(calls[0], called["constructor"]))
        results: list[str] = ["["]
        results.extend(Driver.tokens(None, "void"))
        for name, given in zip(names[1:], calls[1:], strict=True):
            method = methods[name]
            result = getattr(instance, name)(*Driver.arguments(given, method["parameters"]))
            results.extend(Driver.tokens(result, method["returns"]))
        results.append("]")
        print(" ".join(results))

    @staticmethod
    def arguments(values: list[Any], types: list[str]) -> list[Any]:
        if len(values) != len(types):
            raise ValueError(f"{len(values)} arguments, expected {len(types)}")
        return [Driver.value(value, kind) for value, kind in zip(values, types, strict=True)]

    @staticmethod
    def value(value: Any, kind: str) -> Any:
        """The argument ``value``, decoded from JSON, as a value of the type ``kind``."""
        if kind == "TreeNode":
            return Driver.tree(value)
        if kind == "ListNode":
            return Driver.linked(value)
        if kind == "double":
            return float(value)
        if kind.startswith("list["):
            return [Driver.value(item, kind[5:-1]) for item in value]
        return value

    @staticmethod
    def tokens(value: Any, kind: str) -> list[str]:
        """The tokens ``value`` of the type ``kind`` is written as."""
        if kind == "TreeNode":
            return Driver.tokens(Driver.levels(value), "list[int]")
        if kind == "ListNode":
            return Driver.tokens(Driver.items(value), "list[int]")
        if value is None:
            return ["null"]
        if kind.startswith("list["):
            return [
                "[",
                *(token for item in value for token in Driver.tokens(item, kind[5:-1])),
                "]",
            ]
        if isinstance(value, bool):
            return ["true" if value else "false"]
        if kind == "double" or isinstance(value, float):
            return [format(float(value), ".17g")]
        if isinstance(value, str):
            return [json.dumps(value, ensure_ascii=False)]
        return [str(int(value))]

    @staticmethod
    def tree(values: list[int | None]) -> TreeNode | None:
        """The tree LeetCode's level-order list ``values`` describes."""
        if not values or values[0] is None:
            return None
        root = TreeNode(values[0])
        waiting = deque([root])
        given = iter(values[1:])
        while waiting:
            node = waiting.popleft()
            left, right = next(given, None), next(given, None)
            if left is not None:
                node.left = TreeNode(left)
                waiting.append(node.left)
            if right is not None:
                node.right = TreeNode(right)
                waiting.append(node.right)
        return root

    @staticmethod
    def levels(root: Any) -> list[int | None]:
        """LeetCode's level-order list of the tree ``root``, without trailing nulls; a list
        already is one."""
        if isinstance(root, list):
            return root  # pyright: ignore[reportUnknownVariableType]
        values: list[int | None] = []
        waiting: deque[TreeNode | None] = deque([root] if root is not None else [])
        while waiting:
            node = waiting.popleft()
            values.append(None if node is None else node.val)
            if node is not None:
                waiting.extend((node.left, node.right))
        while values and values[-1] is None:
            values.pop()
        return values

    @staticmethod
    def linked(values: list[int]) -> ListNode | None:
        head: ListNode | None = None
        for value in reversed(values):
            head = ListNode(value, head)
        return head

    @staticmethod
    def items(head: Any) -> list[int]:
        """The values of the linked list ``head``; a list already is them."""
        if isinstance(head, list):
            return head  # pyright: ignore[reportUnknownVariableType]
        values: list[int] = []
        while head is not None:
            values.append(head.val)
            head = head.next
        return values
