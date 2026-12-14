"""Stored call-graph edges, attributed to the definition each one targets, for `aletheore usages`."""
from __future__ import annotations

from dataclasses import dataclass

from aletheore.call_edges.store import stored_edges
from aletheore.tests_for import CallGraphIndex


@dataclass(frozen=True)
class ResolvedSite:
    path: str
    line: int
    caller: str
    confidence: str


def definition_state(call_graph: dict, path: str) -> str:
    """ok | skipped | unsupported | failed | no-edges | truncated: whether the call graph can answer for `path`.

    A truncated graph is reported as such even where the language state is ok: the missing edges could be any."""
    state = CallGraphIndex(call_graph).state(path)
    if state == "ok" and (call_graph or {}).get("truncated"):
        return "truncated"
    return state


def resolved_callers(
    call_graph: dict, definitions: list[tuple[str, str, int, int]], *, name: str | None = None
) -> dict[tuple[str, int], list[ResolvedSite]]:
    """Call sites per definition, keyed (path, start_line). `definitions` are rows (path, kind, start, end) for one
    symbol name.

    An edge belongs to a definition when it targets that file and that definition's start line. An edge with no
    callee line falls back to the callee's name, and only when exactly one definition in the file carries it, so a
    homonym is never guessed at. A call inside the definition's own range (recursion) is not a usage."""
    out: dict[tuple[str, int], list[ResolvedSite]] = {(p, s): [] for p, _k, s, _e in definitions}
    by_file: dict[str, list[tuple[int, int]]] = {}
    for path, _kind, start, end in definitions:
        by_file.setdefault(path, []).append((start, end))
    for edge in stored_edges(call_graph or {}):
        target = edge["callee_file"]
        ranges = by_file.get(target)
        if not ranges:
            continue
        if edge["callee_line"]:
            hit = next(((s, e) for s, e in ranges if s == edge["callee_line"]), None)
        else:
            same_name = name is not None and (edge["callee"] == name or edge["callee"].endswith("." + name))
            hit = ranges[0] if same_name and len(ranges) == 1 else None
        if hit is None:
            continue
        start, end = hit
        if edge["caller_file"] == target and start <= edge["line"] <= end:
            continue
        out[(target, start)].append(ResolvedSite(edge["caller_file"], edge["line"], edge["caller"], edge["confidence"]))
    for sites in out.values():
        sites.sort(key=lambda x: (x.path, x.line))
    return out
