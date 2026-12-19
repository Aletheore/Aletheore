"""Questions asked of the architecture map once it is on screen: what is affected if a subsystem changes, what it
depends on. Pure functions over the map model; nothing here reads the repo."""

from __future__ import annotations

from collections import defaultdict, deque
from pathlib import Path, PurePosixPath

from aletheore.map_model import _layer_columns, assign_nodes
from aletheore.usages import UsagesError, usage_hits

DIRECTIONS = ("breaks", "depends_on")


def subsystem_impact(map_model: dict, target: str, direction: str) -> dict:
    """Subsystems reached from `target` over import edges. "breaks": everything that imports it, directly or not
    (what a change here can break). "depends_on": everything it imports, directly or not. Exact: it follows the
    scan's import graph, not a name search."""
    if direction not in DIRECTIONS:
        raise ValueError(f"direction must be one of {', '.join(DIRECTIONS)}, got {direction!r}")
    ids = {n["id"] for n in map_model["nodes"]}
    if target not in ids:
        raise ValueError(f"unknown subsystem {target!r}")

    forward: dict[str, list[str]] = defaultdict(list)
    for edge in map_model["edges"]:
        near, far = (edge["b"], edge["a"]) if direction == "breaks" else (edge["a"], edge["b"])
        forward[near].append(far)

    distance: dict[str, int] = {}
    queue = deque([(target, 0)])
    seen = {target}
    while queue:
        node, hops = queue.popleft()
        for nxt in sorted(forward[node]):
            if nxt not in seen:
                seen.add(nxt)
                distance[nxt] = hops + 1
                queue.append((nxt, hops + 1))

    edges = [
        {"a": e["a"], "b": e["b"], "n": e["n"]} for e in map_model["edges"] if e["a"] in seen and e["b"] in seen
    ]
    return {
        "target": target,
        "direction": direction,
        "nodes": sorted(distance, key=lambda n: (distance[n], n)),
        "distance": distance,
        "edges": edges,
        "exact": True,
    }


# ---------------------------------------------------------------------------------------------------------------
# Node detail: the files of one subsystem, their functions, and the findings pinned to lines.

MAX_DETAIL_FILES = 300
GRAPH_FILE_LIMIT = 28
MAX_SOURCE_BYTES = 2_000_000


class SourceError(Exception):
    """The requested file cannot be shown; the message is safe to show to the user."""


def _owner_name(ownership: list | None) -> str | None:
    # A name, never the email address: the dashboard is for reading code, not for contacting people.
    if not ownership:
        return None
    names = ownership[0].get("names") or []
    return max(names, key=len) if names else None


def _spans(module: dict) -> list[dict]:
    symbols = module.get("symbols") or {}
    out = []
    for kind, key in (("function", "functions"), ("class", "classes")):
        for item in symbols.get(key) or []:
            if item.get("start_line") is None or item.get("end_line") is None:
                continue
            out.append(
                {
                    "name": item["name"],
                    "kind": kind,
                    "l0": item["start_line"],
                    "l1": item["end_line"],
                    "params": item.get("params") or "",
                }
            )
    return sorted(out, key=lambda s: (s["l0"], -s["l1"]))


def _innermost(spans: list[dict], line: int) -> str | None:
    inside = [s for s in spans if s["l0"] <= line <= s["l1"]]
    return min(inside, key=lambda s: s["l1"] - s["l0"])["name"] if inside else None


def _findings_by_path(evidence: dict) -> dict[str, list[dict]]:
    """Secrets and code findings keyed by file. Findings appear under Aletheore's own name: the scanner that
    produced one and its rule id are deliberately left out."""
    out: dict[str, list[dict]] = defaultdict(list)
    security = evidence.get("security") or {}
    for f in (security.get("secrets") or {}).get("findings") or []:
        if f.get("path") and f.get("line") and not f.get("likely_placeholder") and not f.get("accepted"):
            out[f["path"]].append({"kind": "secret", "line": f["line"], "label": f.get("pattern") or "secret"})
    for f in (security.get("static_analysis") or {}).get("findings") or []:
        if f.get("path") and f.get("line"):
            out[f["path"]].append(
                {
                    "kind": "code",
                    "line": f["line"],
                    "label": f.get("type") or "finding",
                    "severity": f.get("severity"),
                    "message": f.get("message") or "",
                }
            )
    return out


def node_detail(
    evidence: dict, node_id: str, *, include_tests: bool = False, graph_limit: int = GRAPH_FILE_LIMIT
) -> dict:
    assignment = assign_nodes(evidence, include_tests=include_tests)
    paths = [p for p, node in assignment.items() if node == node_id]
    if not paths:
        raise ValueError(f"unknown subsystem {node_id!r}")
    modules = {m["path"]: m for m in (evidence.get("repository") or {}).get("modules") or [] if m.get("path")}
    churn = {h["path"]: h.get("churn_count", 0) for h in (evidence.get("git") or {}).get("hotspots") or [] if h.get("path")}
    ownership = (evidence.get("git") or {}).get("file_ownership") or {}
    findings = _findings_by_path(evidence)
    endpoints_by_file: dict[str, list[dict]] = defaultdict(list)
    for ep in ((evidence.get("repository") or {}).get("api_endpoints") or {}).get("endpoints") or []:
        if ep.get("is_test"):
            continue
        if ep.get("file"):
            # A route whose handler the scan could not name is unresolved: it exists, but what runs is a guess.
            endpoints_by_file[ep["file"]].append({
                "method": ep.get("method") or "", "path": ep.get("path") or "", "handler": ep.get("handler") or "",
                "confidence": "unresolved" if ep.get('unresolved') or not ep.get('handler') else "approximate" if ep.get('confidence') == 'inferred' or ep.get('framework') == 'openapi' else "exact"})

    http = (evidence.get('repository') or {}).get('http_clients') or {}
    http_by_file = defaultdict(list)
    if http.get('checked'):
        for link in http.get('matches') or []:
            for direction, own, other, line in (
                ('outgoing', link['call_file'], link['endpoint_file'], link['endpoint_line']),
                ('incoming', link['endpoint_file'], link['call_file'], link['call_line']),
            ):
                http_by_file[own].append({'direction': direction, 'method': link['method'], 'path': link['literal_path'],
                                          'other_file': other, 'other_line': line, 'confidence': link.get('confidence'),
                                          'ambiguous': bool(link.get('ambiguous')), 'contract': link.get('evidence_type') == 'contract-candidate'})

    files = []
    for path in paths:
        module = modules[path]
        spans = _spans(module)
        pinned = [dict(f, fn=_innermost(spans, f["line"])) for f in sorted(findings.get(path, []), key=lambda f: f["line"])]
        files.append(
            {
                "path": path,
                "name": path.rsplit("/", 1)[-1],
                "churn": churn.get(path, 0),
                "owner": _owner_name(ownership.get(path)),
                "owner_confidence": "known" if _owner_name(ownership.get(path)) else "unknown",
                "endpoints": endpoints_by_file.get(path, []),
                "http_candidates": http_by_file[path][:50],
                "http_candidate_count": len(http_by_file[path]),
                "imports": len(module.get("imports") or []),
                "imported_by": len(module.get("imported_by") or []),
                "funcs": spans,
                "findings": pinned,
            }
        )
    files.sort(key=lambda f: (-f["churn"], -len(f["findings"]), f["path"]))
    graph = _file_graph(evidence, assignment, node_id, files, graph_limit)
    # The first MAX_DETAIL_FILES by churn, plus any file the graph drew, so every card on the page has its details.
    drawn = {n["path"] for n in graph["nodes"]}
    returned = [f for i, f in enumerate(files) if i < MAX_DETAIL_FILES or f["path"] in drawn]
    return {
        "id": node_id,
        "files": returned,
        "file_count": len(files),
        "truncated": len(files) > MAX_DETAIL_FILES,
        "findings_total": sum(len(f["findings"]) for f in files),
        "graph": graph,
    }


def _file_graph(evidence: dict, assignment: dict[str, str], node_id: str, files: list[dict], limit: int) -> dict:
    """The subsystem's own map: its most important files laid out left to right by import direction, files with no
    links among the shown ones flagged as standalone, and how the subsystem connects to the rest of the repo."""
    inside = {f["path"] for f in files}
    internal: list[tuple[str, str]] = []
    used_by: dict[str, int] = defaultdict(int)
    uses: dict[str, int] = defaultdict(int)
    for pair in ((evidence.get("repository") or {}).get("dependency_graph") or {}).get("edges") or []:
        a, b = pair[0], pair[1]
        if a in inside and b in inside:
            internal.append((a, b))
        elif a in inside and b in assignment:
            uses[assignment[b]] += 1
        elif b in inside and a in assignment:
            used_by[assignment[a]] += 1

    degree: dict[str, int] = defaultdict(int)
    for a, b in internal:
        degree[a] += 1
        degree[b] += 1
    score = {f["path"]: 3 * len(f["findings"]) + f["churn"] / 10 + 2 * degree[f["path"]] for f in files}
    shown = sorted(inside, key=lambda p: (-score[p], p))[:limit]
    visible = set(shown)
    edges = sorted({(a, b) for a, b in internal if a in visible and b in visible})
    linked = {p for e in edges for p in e}

    column = _layer_columns(sorted(linked), edges)
    by_column: dict[int, list[str]] = defaultdict(list)
    for path in linked:
        by_column[column[path]].append(path)
    nodes = []
    for col in sorted(by_column):
        for row, path in enumerate(sorted(by_column[col], key=lambda p: (-score[p], p))):
            nodes.append({"path": path, "col": col, "row": row, "standalone": False})
    for path in sorted(visible - linked, key=lambda p: (-score[p], p)):
        nodes.append({"path": path, "col": 0, "row": 0, "standalone": True})
    ranked = lambda d: [{"id": k, "n": v} for k, v in sorted(d.items(), key=lambda kv: (-kv[1], kv[0])) if k != node_id]
    return {
        "nodes": nodes,
        "edges": [{"a": a, "b": b} for a, b in edges],
        "hidden": len(inside) - len(visible),
        "used_by": ranked(used_by),
        "uses": ranked(uses),
    }


def read_source(repo_path: Path, rel: str, *, allowed: set[str] | None = None, max_lines: int = 2000) -> dict:
    """The text of one file under the repo, for the source pane. Rejects anything that is not a plain relative path
    to a regular file inside the repo (traversal, absolute and drive paths, symlinks that leave it) and, when
    `allowed` is given, anything the scan does not know about."""
    if not rel or "\0" in rel or "\\" in rel or rel.startswith("/") or (len(rel) > 1 and rel[1] == ":"):
        raise SourceError("not a valid file path")
    if ".." in PurePosixPath(rel).parts:
        raise SourceError("not a valid file path")
    if allowed is not None and rel not in allowed:
        raise SourceError("that file is not part of the scan")
    root = Path(repo_path).resolve()
    target = (root / rel).resolve()
    if not target.is_relative_to(root):
        raise SourceError("that file is outside the repository")
    if not target.is_file():
        raise SourceError("file not found")
    with open(target, "rb") as handle:
        data = handle.read(MAX_SOURCE_BYTES + 1)
    if b"\0" in data[:8192]:
        raise SourceError("binary file")
    too_big = len(data) > MAX_SOURCE_BYTES
    lines = data[:MAX_SOURCE_BYTES].decode("utf-8", errors="replace").splitlines()
    return {"path": rel, "lines": lines[:max_lines], "truncated": too_big or len(lines) > max_lines}


IMPACT_KINDS = ("subsystem", "file", "function")


def _distances(start: set[str], neighbours: dict[str, list[str]]) -> dict[str, int]:
    """Breadth-first hop count from `start` (excluded) along `neighbours`; cycles terminate."""
    seen = {s: 0 for s in start}
    queue = sorted(start)
    while queue:
        nxt = []
        for node in queue:
            for other in sorted(neighbours.get(node, [])):
                if other not in seen:
                    seen[other] = seen[node] + 1
                    nxt.append(other)
        queue = nxt
    return {k: v for k, v in seen.items() if k not in start}


MAX_CALLERS = 200  # a name like "get" can match thousands of lines; the panel shows 15 and links the rest


def _exact_callers(evidence: dict, name: str, file: str | None = None) -> dict[tuple[str, int], str]:
    """{(caller file, line): "file::definition"} for calls the scan resolved to one definition (evidence call_graph,
    confidence 0). Inferred edges (confidence 1) need a type step, so they stay approximate here. With `file`, only
    calls the scan resolved into that file count, so a call to another file's same-named method is not claimed."""
    graph = (evidence.get("repository") or {}).get("call_graph") or {}
    files = graph.get("files") or []
    out = {}
    for row in graph.get("edges") or []:
        try:
            caller_file, _caller, line, callee_file, callee, _cline, confidence = row[:7]
            if confidence != 0:
                continue
            last = str(callee).rsplit(".", 1)[-1]
            if file is not None and files[callee_file] != file:
                continue
            if last == name or (last == "__init__" and str(callee).split(".")[0] == name):
                out[(files[caller_file], line)] = f"{files[callee_file]}::{callee}"
        except (IndexError, TypeError, ValueError):
            continue
    return out


def impact(evidence: dict, repo_path, *, kind: str, target: str, direction: str, file: str | None = None) -> dict:
    """Blast radius of one file or function. Files use the import graph (exact); a function is found by name, so its
    callers are approximate and a name defined in several files lists each definition instead of merging them."""
    if kind not in ("file", "function"):
        raise ValueError(f"kind must be one of file, function (got {kind!r})")
    if direction not in DIRECTIONS:
        raise ValueError(f"direction must be one of {', '.join(DIRECTIONS)}")
    if kind == "function":
        if direction != "breaks":
            raise ValueError("function impact only supports direction 'breaks'")
        try:
            found = usage_hits(evidence, repo_path, target)
        except UsagesError as exc:
            raise ValueError(f"unknown function {target!r}") from exc
        assignment = assign_nodes(evidence, include_tests=True)
        known = {m["path"] for m in (evidence.get("repository") or {}).get("modules") or [] if m.get("path")}
        in_code = [c for c in found["callers"] if c["path"] in known]
        callers = [{**c, "subsystem": assignment.get(c["path"])} for c in in_code]
        exact = _exact_callers(evidence, target, file)
        callers = [{**c, "confidence": "exact" if (c["path"], c["line"]) in exact else "approximate"} for c in callers]
        for c in callers:
            if c["confidence"] == "exact":
                c["definition"] = exact[(c["path"], c["line"])]
        exact_n = sum(1 for c in callers if c["confidence"] == "exact")
        callers_total = len(callers)
        callers.sort(key=lambda c: (c["confidence"] != "exact", c["path"], c["line"]))
        callers = callers[:MAX_CALLERS]
        return {"kind": kind, "target": target, "direction": direction, "nodes": [], "exact": bool(callers) and exact_n == callers_total,
                "confidence": "exact" if callers and exact_n == callers_total else "approximate", "callers": callers,
                "exact_callers": exact_n, "callers_total": callers_total, "other_mentions": len(found["callers"]) - len(in_code), "definitions": found["definitions"],
                "ambiguous": len(found["definitions"]) > 1}
    modules = {m["path"]: m for m in (evidence.get("repository") or {}).get("modules") or [] if m.get("path")}
    if target not in modules:
        raise ValueError(f"unknown file {target!r}")
    key = "imported_by" if direction == "breaks" else "imports"
    graph = {path: list(m.get(key) or []) for path, m in modules.items()}
    hops = _distances({target}, graph)
    assignment = assign_nodes(evidence, include_tests=True)
    nodes = [{"path": p, "distance": d, "subsystem": assignment.get(p), "confidence": "exact"} for p, d in sorted(hops.items(), key=lambda kv: (kv[1], kv[0]))]
    return {"kind": kind, "target": target, "direction": direction, "nodes": nodes, "exact": True, "confidence": "exact", "callers": []}
