"""Stored call-graph edges, attributed to the definition each one targets, for `aletheore usages`."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from aletheore.call_edges.store import language_for, stored_edges

# The callee name an extractor gives a constructor call: the edge points at the constructor, the class is the usage target.
_CONSTRUCTORS = {"__init__", "__new__", "<init>", "init", "constructor"}
_SEPARATORS = re.compile(r"[.:#]+")


@dataclass(frozen=True)
class ResolvedSite:
    path: str
    line: int
    caller: str
    confidence: str
    callee: str = field(default="", compare=False)  # the edge's qualified callee name, for `Class.method` selectors


def definition_state(call_graph: dict, path: str) -> str:
    """ok | skipped | unsupported | failed | no-edges: whether the call graph can answer for `path`.

    Reads only the stored summary (never the edges), so asking it once per definition costs nothing. A language that is
    present but produced no edges is `no-edges`: "0 resolved calls" there would read as "nothing calls this". A truncated
    graph is still `ok`: its resolved list may be incomplete, and the report says so, while the textual block covers the rest."""
    graph = call_graph or {}
    if not graph.get("checked"):
        return "skipped"
    language = language_for(path)
    if language is None:
        return "unsupported"
    if language in (graph.get("failed_languages") or []):
        return "failed"
    if language not in (graph.get("languages") or []):
        return "no-edges"
    by_language = (graph.get("stats") or {}).get("by_language") or {}
    if by_language and not (by_language.get(language) or {}).get("edges"):
        return "no-edges"
    return "ok"


def qualified_parts(callee: str) -> list[str]:
    return [p for p in _SEPARATORS.split(callee) if p]


def pick_definition(candidates: list, callee_line: int):
    """The definition an edge's callee line points into: the innermost range holding it (extractors point at the name line,
    the scanner's start line can be an annotation above it). With no callee line, the only candidate, else None: a homonym
    is never guessed at. Candidates are tuples whose first two items are (start, end)."""
    if callee_line:
        holding = [c for c in candidates if c[0] <= callee_line <= c[1]]
        return max(holding, key=lambda c: c[0]) if holding else None
    return candidates[0] if len(candidates) == 1 else None


def resolved_callers(
    call_graph: dict, definitions: list[tuple[str, str, int, int]], *, name: str | None = None, edges: list[dict] | None = None
) -> dict[tuple[str, int], list[ResolvedSite]]:
    """Call sites per definition, keyed (path, start_line). `definitions` are rows (path, kind, start, end) for one
    symbol name.

    An edge belongs to a definition when it targets that file, its callee line falls inside the definition's range
    (the innermost one when ranges nest: extractors point at the name line, the scanner's start line can be an
    annotation above it), and the callee's own name is the symbol's name. A class is also the target of the
    constructor edges of its own name (`Cache.__init__`). An edge with no callee line falls back to the name alone,
    and only when exactly one definition in the file carries it, so a homonym is never guessed at. A call inside the
    definition's own range (recursion) is not a usage. `edges` are stored-edge dicts already read from somewhere else (the
    index); without them the graph's own stored edges are decoded."""
    out: dict[tuple[str, int], list[ResolvedSite]] = {(p, s): [] for p, _k, s, _e in definitions}
    by_file: dict[str, list[tuple[int, int, str]]] = {}
    for path, kind, start, end in definitions:
        by_file.setdefault(path, []).append((start, end, kind))
    for edge in (edges if edges is not None else stored_edges(call_graph or {})):
        target = edge["callee_file"]
        candidates = by_file.get(target)
        if not candidates:
            continue
        parts = qualified_parts(edge["callee"])
        last = parts[-1] if parts else ""
        hit = pick_definition(candidates, edge["callee_line"])
        if hit is None:
            continue
        start, end, kind = hit
        is_constructor = kind == "class" and last in _CONSTRUCTORS and len(parts) >= 2 and parts[-2] == name
        if name is not None and last != name and not is_constructor:
            continue
        if edge["caller_file"] == target and start <= edge["line"] <= end:
            continue
        out[(target, start)].append(
            ResolvedSite(edge["caller_file"], edge["line"], edge["caller"], edge["confidence"], edge["callee"])
        )
    for sites in out.values():
        sites.sort(key=lambda x: (x.path, x.line))
    return out
