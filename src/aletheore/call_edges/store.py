"""Call edges as an evidence section: compact, capped, optional."""
from __future__ import annotations

from collections import Counter
import re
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


def _symbol_ranges(module: dict) -> list[tuple[int, int, tuple, int]]:
    """(start, end, names of the enclosing symbols and its own, which of those with the same names) for every function
    and class of a scanned module. The enclosing names keep `A.get` from being taken for `B.get`."""
    symbols = module.get("symbols") or {}
    seen: dict[tuple, int] = {}
    ranges: list[tuple[int, int, tuple, int]] = []
    open_ranges: list[tuple[int, int, tuple, int]] = []
    entries = [*(symbols.get("functions") or []), *(symbols.get("classes") or [])]
    for entry in sorted(entries, key=lambda e: (e["start_line"], -e["end_line"])):
        while open_ranges and open_ranges[-1][1] < entry["end_line"]:
            open_ranges.pop()
        chain = (*(open_ranges[-1][2] if open_ranges else ()), entry["name"])
        nth = seen[chain] = seen.get(chain, -1) + 1
        found = (entry["start_line"], entry["end_line"], chain, nth)
        ranges.append(found)
        open_ranges.append(found)
    return ranges


def _innermost(ranges: list, line: int) -> tuple | None:
    inside = [r for r in ranges if r[0] <= line <= r[1]]
    return min(inside, key=lambda r: r[1] - r[0]) if inside else None


def _line_mover(before: dict, after: dict):
    """A function giving a line of `before` its place in `after`: it moves with the innermost function or class around it.
    None when that symbol is gone, since an edge from or to it no longer describes the code."""
    old = _symbol_ranges(before)
    new = {(chain, nth): start for start, _end, chain, nth in _symbol_ranges(after)}

    def move(line: int) -> int | None:
        found = _innermost(old, line)
        if found is None:
            return line  # outside any symbol: nothing to follow, and nothing says it is gone
        start, _end, chain, nth = found
        return line + new[(chain, nth)] - start if (chain, nth) in new else None

    return move


def _call_line(lines: list[str], line: int, callee: str, before: dict, after: dict, old_line: int) -> int | None:
    """Where the call is now. An edit inside a function shifts its lines without moving its start, so the line is checked
    against the callee's name, and looked for in the rest of the function when it is not there."""
    names = [n for n in re.split(r"\.|::|#", callee)[-2:] if n]
    wanted = re.compile("|".join(rf"(?<!\w){re.escape(n)}(?!\w)" for n in names))
    if 0 < line <= len(lines) and wanted.search(lines[line - 1]):
        return line
    was = _innermost(_symbol_ranges(before), old_line)
    if was is None:
        return line
    now = next((r for r in _symbol_ranges(after) if r[2:] == was[2:]), None)
    if now is None:
        return None
    hits = [n for n in range(now[0] + 1, min(now[1], len(lines)) + 1) if wanted.search(lines[n - 1])]
    if hits:
        return min(hits, key=lambda n: abs(n - line))
    # Not written by name (an import alias): trust the offset only if the function kept its length.
    return line if now[1] - now[0] == was[1] - was[0] else None


def carry_forward(section: dict, scanned_at: str | None, before: list[dict], after: list[dict],
                  repo_path: Path | None = None) -> dict:
    """The call graph of an earlier scan, made to fit a newer module list that no calls were extracted for.

    Edges from or to a file or symbol that is gone are dropped, and the lines of the rest follow the code that moved.
    Calls written since are not known, so `carried_from` records when the calls were really read."""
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
    texts: dict[str, list[str] | None] = {}

    def text(path: str) -> list[str] | None:
        if path not in texts:
            try:
                texts[path] = (repo_path / path).read_text(encoding="utf-8", errors="replace").split("\n") if repo_path else None
            except OSError:
                texts[path] = None
        return texts[path]

    edges = []
    for caller_file, caller, line, callee_file, callee, callee_line, confidence in section.get("edges", []):
        path = files[caller_file]
        moved, callee_moved = movers[path](line), movers[files[callee_file]](callee_line)
        if moved is None or callee_moved is None:
            continue
        if (lines := text(path)) is not None:
            moved = _call_line(lines, moved, callee, old[path], new[path], line)
        if moved is not None:
            edges.append([caller_file, caller, moved, callee_file, callee, callee_moved, confidence])
    carried = {**section, "edges": edges, "carried_from": section.get("carried_from") or scanned_at or "an earlier scan"}
    stats = section.get("stats") or {}
    if by_language := stats.get("by_language"):
        left = Counter(language_for(files[e[0]]) for e in edges)
        carried["stats"] = {**stats, "edges": len(edges), "by_language": {
            language: {**counts, "edges": left.get(language, 0)} for language, counts in by_language.items()}}
    return carried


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
