"""`aletheore query calls`: callers and callees of a file or symbol, computed on demand from source."""
from __future__ import annotations

from pathlib import Path

from . import build_call_graph

_LIMIT = 200


def _matches(file: str, qual: str, want_file: str, want_symbol: str | None) -> bool:
    if file != want_file:
        return False
    return want_symbol is None or qual == want_symbol or qual.endswith("." + want_symbol)


def find_calls(repo: Path, target: str, symbol: str | None = None, evidence: dict | None = None) -> dict:
    """Edges into (callers) and out of (callees) `target`, a repo-relative file, optionally narrowed to one symbol.
    `target` may also be written FILE:SYMBOL. Edges are resolved only: a call that cannot be pinned to one
    definition is not listed, so absence is not proof that nothing calls the symbol."""
    if symbol is None and ":" in target:
        target, _, symbol = target.partition(":")
        symbol = symbol or None
    section = ((evidence or {}).get("repository") or {}).get("call_graph") or {}
    if section.get("checked"):
        from .store import stored_edges
        from .model import CallEdge

        edges = {CallEdge(d["caller_file"], d["caller"], d["line"], d["callee_file"], d["callee"], d["confidence"], d["callee_line"]) for d in stored_edges(section)}
        source = "scan" + (" (truncated)" if section.get("truncated") else "")
    else:
        edges = build_call_graph(repo).edges
        source = "computed now (no stored call graph; run `aletheore scan`)"
    row = lambda e: {"from": f"{e.caller_file}:{e.line}", "caller": e.caller, "to": f"{e.callee_file}:{e.callee_line}", "callee": e.callee, "confidence": e.confidence}
    callers = sorted((e for e in edges if _matches(e.callee_file, e.callee, target, symbol)), key=lambda e: (e.caller_file, e.line))
    callees = sorted((e for e in edges if _matches(e.caller_file, e.caller, target, symbol)), key=lambda e: (e.caller_file, e.line))
    return {
        "target": target if symbol is None else f"{target}:{symbol}",
        "callers": [row(e) for e in callers[:_LIMIT]],
        "callees": [row(e) for e in callees[:_LIMIT]],
        "total_callers": len(callers),
        "total_callees": len(callees),
        "truncated": len(callers) > _LIMIT or len(callees) > _LIMIT,
        "source": source,
        "note": "resolved edges only (Python, Go, TypeScript/JavaScript, Java, C#, Rust, C, C++, Kotlin, Swift, Ruby, PHP); calls that cannot be pinned to one definition are not listed",
    }
