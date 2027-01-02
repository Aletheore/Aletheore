"""Search over a scan for the dashboard map: subsystems, files, functions and endpoints, each result carrying where to
jump to. Pure function over the evidence dict; ranking is exact name, then prefix, then substring, then shorter first."""

from __future__ import annotations

from aletheore.map_model import assign_nodes

DEFAULT_LIMIT = 30
_KIND_ORDER = {"subsystem": 0, "file": 1, "function": 2, "endpoint": 3, "http_client": 4}


def _rank(query: str, name: str) -> int | None:
    """0 exact, 1 prefix, 2 word-start, 3 substring; None when it does not match."""
    low = name.lower()
    if low == query:
        return 0
    if low.startswith(query):
        return 1
    at = low.find(query)
    if at < 0:
        return None
    return 2 if at > 0 and not low[at - 1].isalnum() else 3


def search_map(evidence: dict, query: str, *, include_tests: bool = False, limit: int = DEFAULT_LIMIT) -> list[dict]:
    needle = (query or "").strip().lower()
    if not needle:
        return []
    assignment = assign_nodes(evidence, include_tests=include_tests)
    repository = evidence.get("repository") or {}
    scored: list[tuple[tuple, dict]] = []

    def add(kind: str, label: str, haystack: str, hit: dict) -> None:
        rank = _rank(needle, haystack)
        if rank is not None:
            scored.append(((rank, _KIND_ORDER[kind], len(label), label), {"kind": kind, "label": label, **hit}))

    for node_id in sorted(set(assignment.values())):
        add("subsystem", node_id.rsplit("/", 1)[-1], node_id, {"subsystem": node_id, "detail": node_id})
    for module in repository.get("modules") or []:
        path = module.get("path")
        node = assignment.get(path) if path else None
        if node is None:
            continue
        name = path.rsplit("/", 1)[-1]
        add("file", name, name, {"path": path, "subsystem": node, "detail": path})
        for fn in (module.get("symbols") or {}).get("functions") or []:
            if not fn.get("name"):
                continue
            add("function", fn["name"], fn["name"],
                {"path": path, "line": fn.get("start_line"), "subsystem": node, "detail": path})
    for endpoint in (repository.get("api_endpoints") or {}).get("endpoints") or []:
        if endpoint.get("is_test"):
            continue
        node = assignment.get(endpoint.get("file"))
        if node is None:
            continue
        label = f"{endpoint.get('method', '')} {endpoint.get('path', '')}".strip()
        add("endpoint", label, label, {"path": endpoint["file"], "line": endpoint.get("line"), "subsystem": node, "detail": endpoint["file"]})
    clients = repository.get('http_clients') or {}
    if clients.get('checked'):
        for call in clients.get('calls') or []:
            path = call.get('file')
            node = assignment.get(path)
            if node is None:
                continue
            label = f"{call.get('method', '')} {call.get('path', '')}".strip()
            add('http_client', label, label, {'path': path, 'line': call.get('line'), 'subsystem': node,
                 'detail': f"{path}:{call.get('line', '?')}", 'confidence': call.get('confidence')})
    scored.sort(key=lambda pair: pair[0])
    return [hit for _, hit in scored[:limit]]
