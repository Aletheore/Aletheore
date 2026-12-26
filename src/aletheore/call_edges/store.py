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


def _symbol_ranges(module: dict) -> list[tuple[int, int, str, int]]:
    """(start, end, name, which of the symbols with that name) for every function and class of a scanned module."""
    symbols = module.get("symbols") or {}
    seen: dict[str, int] = {}
    ranges = []
    entries = [*(symbols.get("functions") or []), *(symbols.get("classes") or [])]
    for entry in sorted(entries, key=lambda e: (e["start_line"], -e["end_line"])):
        nth = seen[entry["name"]] = seen.get(entry["name"], -1) + 1
        ranges.append((entry["start_line"], entry["end_line"], entry["name"], nth))
    return ranges


def _line_mover(before: dict, after: dict):
    """A function giving a line of `before` its place in `after`: it moves with the innermost function or class around it.
    None when that symbol is gone, since an edge from or to it no longer describes the code."""
    old = _symbol_ranges(before)
    new = {(name, nth): start for start, _end, name, nth in _symbol_ranges(after)}

    def move(line: int) -> int | None:
        inside = [r for r in old if r[0] <= line <= r[1]]
        if not inside:
            return line  # outside any symbol: nothing to follow, and nothing says it is gone
        start, _end, name, nth = min(inside, key=lambda r: r[1] - r[0])
        return line + new[(name, nth)] - start if (name, nth) in new else None

    return move


def carry_forward(section: dict, scanned_at: str | None, before: list[dict], after: list[dict]) -> dict:
    """The call graph of an earlier scan, made to fit a newer module list that no calls were extracted for.

    Edges from or to a file or symbol that is gone are dropped, and the lines of the rest follow functions that moved.
    Calls written or removed since are not known, so `carried_from` records when the calls were really read."""
    old, new = ({m["path"]: m for m in modules if m.get("path")} for modules in (before, after))
    files = section.get("files", [])
    movers = {}
    for path in files:
        if path not in new or path not in old:
            movers[path] = lambda _line: None
        elif (old[path].get("symbols") or {}) == (new[path].get("symbols") or {}):
            movers[path] = lambda line: line
        else:
            movers[path] = _line_mover(old[path], new[path])
    edges = []
    for caller_file, caller, line, callee_file, callee, callee_line, confidence in section.get("edges", []):
        moved, callee_moved = movers[files[caller_file]](line), movers[files[callee_file]](callee_line)
        if moved is not None and callee_moved is not None:
            edges.append([caller_file, caller, moved, callee_file, callee, callee_moved, confidence])
    return {**section, "edges": edges, "carried_from": section.get("carried_from") or scanned_at or "an earlier scan"}


def carried_note(evidence: dict | None) -> str | None:
    """What to say beside an answer whose call graph is older than the rest of the scan, or None when it is not."""
    since = (((evidence or {}).get("repository") or {}).get("call_graph") or {}).get("carried_from")
    return (f"calls are from the full scan of {since}: calls added or removed in files edited since then are not known; "
            "run `aletheore scan` to read them again") if since else None


def stored_edges(call_graph: dict) -> list[dict]:
    """Decode a stored section back into dicts."""
    files = call_graph.get("files", [])
    out = []
    for cf, caller, line, tf, callee, tline, conf in call_graph.get("edges", []):
        out.append({"caller_file": files[cf], "caller": caller, "line": line, "callee_file": files[tf], "callee": callee,
                    "callee_line": tline, "confidence": _CONF_NAME.get(conf, "inferred")})
    return out
