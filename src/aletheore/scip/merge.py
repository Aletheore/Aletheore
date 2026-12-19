"""Merge SCIP edges into a tree-sitter `CallGraph`, one call site at a time.

SCIP wins wherever it has an answer: an exact edge at a site replaces the tree-sitter edge there, and a reference the
index resolves to a definition in the repo overrides the target of a tree-sitter edge at that site (the tree-sitter
caller name is kept). Where the index is silent, or only points outside the repo, the tree-sitter edge stays: an
indexer that does not mark a call as a call (scip-typescript types arrow functions as properties) must never cost
edges that were right.
"""
from __future__ import annotations

from pathlib import Path

from ..call_edges.model import CallEdge, CallGraph
from .convert import convert_index
from .reader import ScipError, read_index
from .validate import validate_documents

MAX_INDEX_BYTES = 256 * 1024 * 1024  # a repo-controlled file must not be able to exhaust memory


def merge_scip(graph: CallGraph, repo: Path, index_paths: list[Path]) -> dict | None:
    """Merge exact edges from the given SCIP indexes into `graph` for the files accepted documents cover; other files
    are untouched. Returns the `scip` evidence object, or None when no index was given. A bad index is reported in its
    entry and changes nothing; the first index to cover a file wins."""
    if not index_paths:
        return None
    covered: set[str] = set()
    languages: set[str] = set()
    entries: list[dict] = []
    for path in index_paths:
        entry = {"tool": "", "version": "", "path": Path(path).name, "files": 0, "edges": 0, "replaced": 0, "kept": 0, "rejected": [], "stale": False,
                 "error": None, "call_sites": 0, "external": 0, "unresolved": 0, "languages": []}
        entries.append(entry)
        try:
            mtime = Path(path).stat().st_mtime
            if Path(path).stat().st_size > MAX_INDEX_BYTES:
                entry["error"] = "index too large to read"
                continue
            index = read_index(Path(path))
        except (ScipError, OSError) as exc:
            entry["error"] = str(exc) or "unreadable index"
            continue
        entry["tool"], entry["version"] = index.tool_name, index.tool_version
        accepted, rejected, stale = validate_documents(index, repo, mtime)
        accepted -= covered
        entry["rejected"] = [{"path": r.path, "reason": r.reason} for r in rejected]
        entry["stale"] = stale
        entry["files"] = len(accepted)
        try:
            result = convert_index(index, repo, accepted)
        except ScipError as exc:
            entry["error"] = str(exc)
            entry["files"] = 0
            continue
        merged, entry["replaced"], entry["kept"] = _merge_sites(graph.edges, result, accepted)
        graph.edges = merged
        entry["edges"] = sum(1 for e in merged if e.confidence == "exact" and e.caller_file in accepted)
        entry["call_sites"], entry["external"], entry["unresolved"] = result.call_sites, result.external, result.unresolved
        covered |= accepted
        found = {d.language for d in index.documents if d.path in accepted and d.language}
        entry["languages"] = sorted(found)
        languages |= found
    exact = sum(1 for e in graph.edges if e.confidence == "exact")
    return {"indexes": entries, "files_covered": len(covered), "languages": sorted(languages),
            "edges_by_source": {"exact": exact, "tree-sitter": len(graph.edges) - exact}}


def _merge_sites(edges: set[CallEdge], result, accepted: set[str]) -> tuple[set[CallEdge], int, int]:
    """(merged edges, tree-sitter edges replaced by SCIP, tree-sitter edges kept) for the accepted files."""
    exact_sites = {(e.caller_file, e.line, e.col) for e in result.edges}
    merged = {e for e in edges if e.caller_file not in accepted} | set(result.edges)
    replaced = kept = 0
    for e in edges:
        if e.caller_file not in accepted:
            continue
        site = (e.caller_file, e.line, e.col)
        ref = result.references.get(e.caller_file, {}).get((e.line, e.col))
        if site in exact_sites:
            replaced += 1
        elif ref is not None and site in getattr(result, "type_sites", ()) and ref[0] == e.callee_file:
            merged.add(e)
            kept += 1
        elif ref is not None:
            merged.add(CallEdge(e.caller_file, e.caller, e.line, ref[0], ref[1], "exact", ref[2], e.col))
            replaced += 1
        else:
            merged.add(e)
            kept += 1
    return merged, replaced, kept
