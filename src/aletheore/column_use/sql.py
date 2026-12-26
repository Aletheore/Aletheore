"""The queries inside a piece of SQL, and the tables each one reads."""

from __future__ import annotations

import re
from dataclasses import dataclass

_INNER = re.compile(r"\(\s*select\b", re.I)
_FROM = re.compile(r"\b(?:from|join)\s+([^()]*?)(?=\b(?:where|join|inner|left|right|full|cross|natural|on|using|group|order|having|limit|union|for)\b|[();]|$)", re.I)
_TABLE = re.compile(r"\s*(?:\w+\.)*(\w+)")


@dataclass(frozen=True)
class Subquery:
    start: int
    end: int
    tables: tuple[str, ...]  # empty when they could not be read


def subqueries(sql: str) -> list[Subquery]:
    """Every `(select ...)` in the text, in the order they start. One that the text does not close runs to its end."""
    if not _INNER.search(sql):
        return []
    brackets: list[list[int]] = []
    unclosed: list[list[int]] = []
    for m in re.finditer(r"[()]", sql):
        if m.group() == "(":
            brackets.append([m.start(), len(sql)])
            unclosed.append(brackets[-1])
        elif unclosed:
            unclosed.pop()[1] = m.start()
    tables: dict[int, list[str]] = {start: [] for start, _ in brackets if _INNER.match(sql, start)}
    for m in _FROM.finditer(sql):
        inside = [start for start, end in brackets if start < m.start() < end]
        if inside and inside[-1] in tables:  # not `extract(year from day)`
            tables[inside[-1]] += [found.group(1) for part in m.group(1).split(",") if (found := _TABLE.match(part))]
    return [Subquery(start, end, tuple(tables[start])) for start, end in brackets if start in tables]
