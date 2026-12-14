"""Merge SCIP edges into a tree-sitter `CallGraph`, one file at a time."""
from __future__ import annotations

from pathlib import Path

from ..call_edges.model import CallGraph
from .convert import convert_index
from .reader import ScipError, read_index
from .validate import validate_documents

MAX_INDEX_BYTES = 256 * 1024 * 1024  # a repo-controlled file must not be able to exhaust memory


def merge_scip(graph: CallGraph, repo: Path, index_paths: list[Path]) -> dict | None:
    """Replace the tree-sitter edges of every file an accepted SCIP document covers with that document's exact
    edges. Files no index covers keep their tree-sitter edges. Returns the `scip` evidence object, or None when no
    index was given. A bad index is reported in its entry and changes nothing; the first index to cover a file wins."""
    if not index_paths:
        return None
    covered: set[str] = set()
    languages: set[str] = set()
    entries: list[dict] = []
    for path in index_paths:
        entry = {"tool": "", "version": "", "path": Path(path).name, "files": 0, "edges": 0, "rejected": [], "stale": False, "error": None,
                 "call_sites": 0, "external": 0, "unresolved": 0}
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
        result = convert_index(index, repo, accepted)
        graph.edges = {e for e in graph.edges if e.caller_file not in accepted} | result.edges
        entry["edges"] = len(result.edges)
        entry["call_sites"], entry["external"], entry["unresolved"] = result.call_sites, result.external, result.unresolved
        covered |= accepted
        languages |= {d.language for d in index.documents if d.path in accepted and d.language}
    exact = sum(1 for e in graph.edges if e.confidence == "exact")
    return {"indexes": entries, "files_covered": len(covered), "languages": sorted(languages),
            "edges_by_source": {"scip": exact, "tree-sitter": len(graph.edges) - exact}}
