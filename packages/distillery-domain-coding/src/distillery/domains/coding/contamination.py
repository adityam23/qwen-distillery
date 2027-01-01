"""Whether a training problem could be one of the eval set's (ADR-0070).

A problem is contaminated when it has the id of a problem of the set, when its contest started on
or after the earliest contest of the set, or when its statement shares a run of ``NGRAM`` words
with a statement of the set. Words are compared in lower case, ignoring punctuation and
formatting.
"""

import re
from collections.abc import Iterable
from datetime import date
from typing import Final

from distillery.domains.coding.records import ProblemBase

NGRAM: Final = 13
"""How many words in a row two statements must share to count as the same problem."""

_WORD: Final = re.compile(r"\w+")


class Contamination:
    """Tells the problems that could be among ``problems``, the eval set's."""

    def __init__(self, problems: Iterable[ProblemBase]) -> None:
        self._ids: set[str] = set()
        self._ngrams: set[int] = set()
        self._earliest: date = date.max
        for problem in problems:
            self._ids.add(problem.id)
            self._ngrams |= _ngrams(problem.statement)
            self._earliest = min(self._earliest, problem.date)

    def reason(self, problem_id: str, started: date, statement: str) -> str | None:
        """Why the problem ``problem_id`` could be one of the set's, or ``None`` when it cannot."""
        if problem_id in self._ids:
            return "the eval set has a problem with its id"
        if started >= self._earliest:
            return f"its contest started on or after {self._earliest}, the eval set's earliest"
        if not self._ngrams.isdisjoint(_ngrams(statement)):
            return f"its statement shares {NGRAM} words in a row with one of the eval set's"
        return None


def _ngrams(text: str) -> set[int]:
    words = _WORD.findall(text.lower())
    return {hash(" ".join(words[i : i + NGRAM])) for i in range(len(words) - NGRAM + 1)}
