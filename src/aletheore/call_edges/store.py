"""Call edges as an evidence section: compact, capped, optional."""
from __future__ import annotations

import os
from pathlib import Path

from . import build_call_graph

CALL_GRAPH_VERSION = 3
MAX_STORED_EDGES = 150_000
_EXT_LANG = {".py": "python", ".go": "go", ".ts": "typescript", ".tsx": "typescript", ".mts": "typescript", ".cts": "typescript",
             ".js": "typescript", ".jsx": "typescript", ".mjs": "typescript", ".cjs": "typescript", ".java": "java", ".cs": "csharp", ".rs": "rust", ".c": "c", ".h": "c", ".cc": "cpp", ".cpp": "cpp", ".cxx": "cpp", ".hpp": "cpp", ".hh": "cpp", ".hxx": "cpp", ".kt": "kotlin", ".kts": "kotlin", ".swift": "swift", ".php": "php", ".rb": "ruby"}
_CONF = {"resolved": 0, "inferred": 1, "exact": 2}
_CONF_NAME = {code: name for name, code in _CONF.items()}


def language_for(path: str) -> str | None:
    """The call-edge language for a repository path, or None when no extractor handles that suffix."""
    from pathlib import PurePosixPath

    return _EXT_LANG.get(PurePosixPath(path).suffix.lower())


def map_call_graph(repo_path: Path, ignored_paths: list[str] | None = None, scip_paths: list[Path] | None = None) -> dict:
    """The stored call-graph section; see `build_call_section`, which also hands back the uncapped graph."""
    return build_call_section(repo_path, ignored_paths, scip_paths)[0]


def build_call_section(repo_path: Path, ignored_paths: list[str] | None = None, scip_paths: list[Path] | None = None):
    """(the stored section, the uncapped CallGraph or None when nothing was extracted).

    Resolved call edges for every supported language present in the repo.

    `edges` rows are [caller_file, caller, call_line, callee_file, callee, callee_line, confidence] with the two file
    columns as indexes into `files` (confidence 0 = resolved, 1 = inferred, 2 = exact, from a SCIP index). A call that cannot be pinned to one
    definition has no row, so absence of an edge is not evidence that nothing calls a symbol. `scip_paths` are SCIP
    index files whose edges replace the tree-sitter edges of the files they cover."""
    if os.environ.get("ALETHEORE_NO_CALL_GRAPH"):
        return {"checked": False, "reason": "skipped (ALETHEORE_NO_CALL_GRAPH)"}, None
    from ..scanner.graph import _iter_source_files

    present = sorted({_EXT_LANG[p.suffix] for p in _iter_source_files(repo_path, ignored_paths) if p.suffix in _EXT_LANG})
    if not present:
        return {"checked": True, "version": CALL_GRAPH_VERSION, "languages": [], "files": [], "edges": [], "truncated": False,
                "stats": {"call_sites": 0, "edges": 0, "external": 0, "unresolved": 0}}, None
    graph = build_call_graph(repo_path, present, ignored_paths=ignored_paths)
    scip = None
    if scip_paths:
        try:
            from ..scip.merge import merge_scip

            scip = merge_scip(graph, Path(repo_path), [Path(p) for p in scip_paths])
        except Exception as exc:  # noqa: BLE001 - a bad exact-edge index must never fail the scan; tree-sitter edges stand
            scip = {"indexes": [], "files_covered": 0, "languages": [], "edges_by_source": {}, "error": f"exact-edge merge failed: {exc.__class__.__name__}"}
    section = encode_graph(graph, present)
    if scip is not None:
        section["exact_edges"] = scip
    return section, graph


def encode_graph(graph, present: list[str]) -> dict:
    """The stored evidence section for a built graph (shared with the SCIP merge path)."""
    ordered = sorted(graph.edges, key=lambda e: (e.caller_file, e.line, e.col, e.callee_file, e.callee_line))
    truncated = len(ordered) > MAX_STORED_EDGES
    ordered = ordered[:MAX_STORED_EDGES]
    files: list[str] = []
    index: dict[str, int] = {}

    def fid(name: str) -> int:
        if name not in index:
            index[name] = len(files)
            files.append(name)
        return index[name]

    edges = [[fid(e.caller_file), e.caller, e.line, fid(e.callee_file), e.callee, e.callee_line, _CONF.get(e.confidence, 1)] for e in ordered]
    section = {
        "checked": True,
        "version": CALL_GRAPH_VERSION,
        "languages": present,
        "files": files,
        "edges": edges,
        "truncated": truncated,
        "stats": {"call_sites": graph.call_sites, "edges": len(graph.edges), "external": graph.external, "unresolved": graph.unresolved,
                  "by_language": graph.by_language},
        # a language whose extraction raised has no edges here: say so, so its absence is not read as "nothing calls anything"
        **({"failed_languages": sorted(graph.failed_languages)} if graph.failed_languages else {}),
    }
    return section


def stored_edges(call_graph: dict) -> list[dict]:
    """Decode a stored section back into dicts."""
    files = call_graph.get("files", [])
    out = []
    for cf, caller, line, tf, callee, tline, conf in call_graph.get("edges", []):
        out.append({"caller_file": files[cf], "caller": caller, "line": line, "callee_file": files[tf], "callee": callee,
                    "callee_line": tline, "confidence": _CONF_NAME.get(conf, "inferred")})
    return out
