"""Questions answered from the code graph store alone."""
from __future__ import annotations

import difflib
from datetime import datetime, timezone

from aletheore.tests_for import _is_test_path
from aletheore.usages import parse_selector

from .model import EdgeRow, SymbolRow
from .store import CodeGraphStore

_RANK = {"inferred": 0, "resolved": 1, "exact": 2}
# What callers, callees, paths and neighbors walk unless asked for more. References (a base class, a type annotation, a
# function handed on as a value) are a different relation from a call, so they are opt-in and reported under their kind.
CALL_KINDS = ["calls", "imports"]
REF_KINDS = ["inherits", "type_ref", "value_ref"]


def _kinds(references: bool) -> list[str]:
    return CALL_KINDS + REF_KINDS if references else CALL_KINDS
_STALE_SECONDS = 120


class GraphQueryError(Exception):
    pass


def _path_of(symbol_id: str) -> str:
    return symbol_id.split("::", 1)[0]


def resolve_selector(store: CodeGraphStore, selector: str, repo: str | None = None) -> list[SymbolRow]:
    """Every stored symbol a selector names: `path::Qualified.name`, `name`, `Class.name`, `file:name`. An ambiguous
    selector returns all its definitions; the caller decides what to do, nothing is picked here."""
    exact = store.symbol(selector)
    if exact is not None:
        return [exact]
    whole = store.symbols_named(selector)
    if whole:
        return whole
    file, qualifier, name = parse_selector(selector)
    found = store.symbols_named(name)
    if file:
        file = file.replace("\\", "/").removeprefix("./")
        if repo:
            root = str(repo).replace("\\", "/").rstrip("/")
            if file.lower().startswith(root.lower() + "/"):
                file = file[len(root) + 1:]
        found = [s for s in found if s.path == file or s.path.endswith("/" + file)]
    if qualifier:
        found = [s for s in found if s.qualname == f"{qualifier}.{name}" or s.qualname.endswith(f".{qualifier}.{name}")]
    if found:
        return found
    close = difflib.get_close_matches(name, store.names(), n=3, cutoff=0.6)
    hint = f"; did you mean {', '.join(close)}?" if close else ""
    raise GraphQueryError(f"no symbol matches '{selector}'{hint}")


def _hop(e: EdgeRow) -> dict:
    return {"src": e.src_id, "dst": e.dst_id, "kind": e.kind, "confidence": e.confidence, "path": _path_of(e.src_id), "line": e.line}


def find_path(store: CodeGraphStore, src: str, dst: str, *, any_direction: bool = False, max_hops: int = 12,
              references: bool = False) -> dict:
    """Fewest hops from `src` to `dst`; among equal lengths, the path whose weakest hop is strongest, then the smaller ids.
    With `references`, a hop may also be a reference (each hop says its kind)."""
    kinds = _kinds(references)
    examined = 0
    depth = {src: 0}
    best = {src: 99}            # weakest-hop rank of the best path to a node
    parent: dict[str, tuple[str, EdgeRow]] = {}
    frontier = [src]
    level = 0
    while frontier and dst not in depth and level < max_hops:
        edges = store.edges_from(frontier, kinds)
        examined += len(edges)
        steps = [(e.src_id, e.dst_id, e) for e in edges if e.dst_id]
        if any_direction:
            back = store.edges_to(frontier, kinds)
            examined += len(back)
            steps += [(e.dst_id, e.src_id, e) for e in back if e.dst_id]
        nxt: set[str] = set()
        for a, b, e in sorted(steps, key=lambda t: (t[0], t[1] or "", t[2].line)):
            rank = min(best[a], _RANK.get(e.confidence, 0))
            if b not in depth:
                depth[b], best[b], parent[b] = level + 1, rank, (a, e)
                nxt.add(b)
            elif depth[b] == level + 1 and (rank > best[b] or (rank == best[b] and a < parent[b][0])):
                best[b], parent[b] = rank, (a, e)
        frontier = sorted(nxt)
        level += 1
    if dst not in depth:
        return {"found": False, "src": src, "dst": dst, "hops": [], "weakest": None, "searched": examined}
    if src == dst:
        return {"found": True, "src": src, "dst": dst, "hops": [], "weakest": None, "searched": examined}
    hops: list[dict] = []
    node = dst
    while node != src:
        a, e = parent[node]
        h = _hop(e)
        h["src"], h["dst"] = a, node
        hops.append(h)
        node = a
    hops.reverse()
    weakest = min(hops, key=lambda h: _RANK.get(h["confidence"], 0))
    return {"found": True, "src": src, "dst": dst, "hops": hops, "weakest": weakest, "searched": examined}


def _name_of(symbol_id: str) -> str:
    return symbol_id.split("::", 1)[1] if "::" in symbol_id else symbol_id


def _summary(edges: list[EdgeRow], other: str, limit: int = 20) -> dict:
    by: dict[str, int] = {}
    for e in edges:
        by[e.confidence] = by.get(e.confidence, 0) + 1
    rows = [{"id": getattr(e, other), "path": e.dst_path if other == "dst_id" else _path_of(e.src_id),
             "name": e.dst_name if other == "dst_id" else (e.src_name or _name_of(e.src_id)),
             "confidence": e.confidence, "line": e.line} for e in edges[:limit]]
    return {"total": len(edges), "by_confidence": by, "rows": rows, "left_out": max(0, len(edges) - limit)}


def _fact_summary(facts: list[dict], limit: int = 10) -> dict:
    by: dict[str, int] = {}
    for f in facts:
        by[f["kind"]] = by.get(f["kind"], 0) + 1
    return {"total": len(facts), "by_kind": by,
            "rows": [{"kind": f["kind"], "line": f["line"], "name": f["name"]} for f in facts[:limit]],
            "left_out": max(0, len(facts) - limit)}


def _ref_summary(edges: list[EdgeRow], other: str, limit: int = 20) -> dict:
    out = _summary(edges, other, limit)
    by: dict[str, int] = {}
    for e in edges:
        by[e.kind] = by.get(e.kind, 0) + 1
    out["by_kind"] = by
    for row, e in zip(out["rows"], edges):
        row["kind"] = e.kind
        if other == "src_id":
            row["name"] = e.src_name or _name_of(e.src_id)
    return out


def explain(store: CodeGraphStore, symbol: SymbolRow) -> dict:
    callers = store.edges_to([symbol.id], CALL_KINDS)
    callees = store.edges_from([symbol.id], CALL_KINDS)
    seen = {symbol.id}
    frontier = [symbol.id]
    tests: set[str] = set()
    for _ in range(2):
        edges = store.edges_to(frontier, CALL_KINDS)
        frontier = sorted({e.src_id for e in edges} - seen)
        seen.update(frontier)
        tests.update(_path_of(i) for i in frontier if _is_test_path(_path_of(i)))
        if not frontier:
            break
    language = store.languages().get(symbol.path, "")
    note = None
    if language and not store.edges_by_language().get(language):
        note = f"no call edges are stored for {language}; an empty caller list here does not mean nothing calls this"
    return {"symbol": {"id": symbol.id, "kind": symbol.kind, "path": symbol.path, "start_line": symbol.start_line,
                       "end_line": symbol.end_line, "public": symbol.is_public},
            "callers": _summary(callers, "src_id"), "callees": _summary(callees, "dst_id"), "tests": sorted(tests),
            "signals": store.file_signals(symbol.path), "facts": _fact_summary(store.facts_for_symbol(symbol.id)), "note": note,
            # who names it without calling it (subclasses, annotations, values handed on), and what it names that way
            "referenced_by": _ref_summary(store.edges_to([symbol.id], REF_KINDS), "src_id"),
            "references": _ref_summary(store.edges_from([symbol.id], REF_KINDS), "dst_id")}


def _record_confidence(found: dict[str, str], node_id: str, confidence: str) -> None:
    prev = found.get(node_id)
    if prev is None or _RANK.get(confidence, 0) > _RANK.get(prev, 0):
        found[node_id] = confidence


def neighbors(store: CodeGraphStore, symbol_id: str, depth: int, direction: str, limit: int = 200,
              references: bool = False) -> dict:
    kinds = _kinds(references)
    seen = {symbol_id}
    frontier = [symbol_id]
    levels = []
    for d in range(1, depth + 1):
        found: dict[str, str] = {}
        if direction in ("down", "both"):
            for e in store.edges_from(frontier, kinds):
                if e.dst_id and e.dst_id not in seen:
                    _record_confidence(found, e.dst_id, e.confidence)
        if direction in ("up", "both"):
            for e in store.edges_to(frontier, kinds):
                if e.src_id not in seen:
                    _record_confidence(found, e.src_id, e.confidence)
        if not found:
            break
        ids = sorted(found)
        seen.update(ids)
        levels.append({"depth": d, "total": len(ids), "nodes": [{"id": i, "confidence": found[i]} for i in ids[:limit]],
                       "left_out": max(0, len(ids) - limit)})
        frontier = ids
    return {"symbol": symbol_id, "direction": direction, "depth": depth, "levels": levels}


def freshness(store: CodeGraphStore, evidence: dict | None, repo_path=None) -> dict:
    meta = store.meta()
    if meta is None:
        return {"stale": True, "reason": "no code graph index"}
    if repo_path is not None:
        from aletheore.scan_state import scan_state

        live = scan_state(repo_path)
        if live.get("commit") and meta.head_sha and live["commit"] != meta.head_sha:
            return {"stale": True, "reason": "the repository is at a different commit than the one that was scanned"}
        scanned_dirty = (((evidence or {}).get("repository") or {}).get("scan_state") or {}).get("dirty")
        if live.get("dirty") and scanned_dirty is False:
            return {"stale": True, "reason": "files changed in the working tree since the scan"}
    if not evidence:
        return {"stale": False, "reason": None}
    commit = ((evidence.get("repository") or {}).get("scan_state") or {}).get("commit")
    if commit and meta.head_sha and commit != meta.head_sha:
        return {"stale": True, "reason": "the index was written for a different commit than the last scan"}
    try:
        scanned_at = datetime.fromisoformat(evidence["scanned_at"])
        meta_at = datetime.fromisoformat(meta.scanned_at)
        if scanned_at.tzinfo is None:
            scanned_at = scanned_at.replace(tzinfo=timezone.utc)
        if meta_at.tzinfo is None:
            meta_at = meta_at.replace(tzinfo=timezone.utc)
        gap = (scanned_at - meta_at).total_seconds()
    except (KeyError, TypeError, ValueError):
        return {"stale": False, "reason": None}
    if gap > _STALE_SECONDS:
        return {"stale": True, "reason": "the index is older than the last scan"}
    return {"stale": False, "reason": None}
