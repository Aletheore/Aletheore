"""`aletheore query calls`: callers and callees of a file or symbol, computed on demand from source."""
from __future__ import annotations

from pathlib import Path

from . import build_call_graph

_LIMIT = 200


def _matches(file: str, qual: str, want_file: str, want_symbol: str | None) -> bool:
    if file != want_file:
        return False
    return want_symbol is None or qual == want_symbol or qual.endswith(("." + want_symbol, "::" + want_symbol))


def calls_from_index(repo: Path, target: str, symbol: str | None = None) -> dict | None:
    """The `find_calls` answer straight from the code graph index, or None when it cannot be used (no index, a different
    scan than `air.json`, kill switch). Same fields as `find_calls`; the edges are the index's, so it is complete even when air.json was cut at its cap."""
    import os

    from aletheore.code_graph.store import CodeGraphUnavailable, SQLiteCodeGraphStore, default_code_graph_path

    if os.environ.get("ALETHEORE_NO_CODE_GRAPH_READS"):
        return None
    if symbol is None and ":" in target:
        target, _, symbol = target.partition(":")
        symbol = symbol or None
    try:
        store = SQLiteCodeGraphStore(default_code_graph_path(repo), read_only=True)
    except CodeGraphUnavailable:
        return None
    try:
        with store.snapshot():
            meta = store.meta()
            summary = store.call_graph_summary()
            if meta is None or not summary.get("checked") or not _same_scan(repo, meta.scanned_at):
                return None
            callers = store.calls_matching(target, symbol, "callers")
            callees = store.calls_matching(target, symbol, "callees")
    except Exception:  # noqa: BLE001 - any read problem means: use air.json
        return None
    finally:
        store.close()
    return _answer(target, symbol, callers, callees, "scan")


def _same_scan(repo: Path, scanned_at: str) -> bool:
    import json

    try:
        with open(repo / ".aletheore" / "air.json", "rb") as fh:
            head = fh.read(4096).decode("utf-8", "ignore")
    except OSError:
        return False
    marker = head.find('"scanned_at"')
    if marker < 0:
        return False
    try:
        return json.loads("{" + head[marker:].split(",", 1)[0] + "}")["scanned_at"] == scanned_at
    except (ValueError, KeyError):
        return False


def _answer(target: str, symbol: str | None, callers: list[dict], callees: list[dict], source: str) -> dict:
    order = lambda d: (d["caller_file"], d["line"])
    callers, callees = sorted(callers, key=order), sorted(callees, key=order)
    row = lambda d: {"from": f"{d['caller_file']}:{d['line']}", "caller": d["caller"], "to": f"{d['callee_file']}:{d['callee_line']}",
                     "callee": d["callee"], "confidence": d["confidence"]}
    return {
        "target": target if symbol is None else f"{target}:{symbol}",
        "callers": [row(d) for d in callers[:_LIMIT]],
        "callees": [row(d) for d in callees[:_LIMIT]],
        "total_callers": len(callers),
        "total_callees": len(callees),
        "truncated": len(callers) > _LIMIT or len(callees) > _LIMIT,
        "source": source,
        "note": _NOTE,
    }


_NOTE = "resolved edges only (Python, Go, TypeScript/JavaScript, Java, C#, Rust, C, C++, Kotlin, Swift, Ruby, PHP); calls that cannot be pinned to one definition are not listed"


def find_calls(repo: Path, target: str, symbol: str | None = None, evidence: dict | None = None) -> dict:
    """Edges into (callers) and out of (callees) `target`, a repo-relative file, optionally narrowed to one symbol.
    `target` may also be written FILE:SYMBOL. Edges are resolved only: a call that cannot be pinned to one
    definition is not listed, so absence is not proof that nothing calls the symbol."""
    if symbol is None and ":" in target:
        target, _, symbol = target.partition(":")
        symbol = symbol or None
    section = ((evidence or {}).get("repository") or {}).get("call_graph") or {}
    if section.get("checked"):
        from .store import carried_note, stored_edges
        from .model import CallEdge

        edges = {CallEdge(d["caller_file"], d["caller"], d["line"], d["callee_file"], d["callee"], d["confidence"], d["callee_line"]) for d in stored_edges(section)}
        source = "scan" + (" (truncated)" if section.get("truncated") else "")
        carried = carried_note(evidence)
    else:
        carried = None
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
        "note": _NOTE + (f"; {carried}" if carried else ""),
    }
