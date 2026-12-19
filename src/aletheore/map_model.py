"""The architecture map: files grouped into named subsystems, laid out left to right by who imports whom, with the
scan's evidence (secrets, churn, dead code, endpoints) counted per subsystem. Pure functions over an evidence dict;
nothing here reads the repo or writes anything."""

from __future__ import annotations

from collections import Counter, defaultdict

from aletheore.search_index import _is_test_path

OTHER = "other"
BIG_PACKAGE = 60  # a monorepo package with more files than this is split by its inner directories
CAP_SLACK = 4   # prior subsystems this far below the cap keep their box
MIN_SPLIT = 3   # a leftover top-level directory needs this many files to earn its own node
MAX_SPLIT = 8   # and at most this many such nodes are added beyond the usual cap
_NOISE_ROOTS = {"benchmarks", "benchmark"}


def _is_noise(path: str) -> bool:
    """Test code and benchmark harnesses import the whole product, so left in they sit in the first column and
    swamp the architecture; the map hides them unless asked."""
    return _is_test_path(path) or path.split("/")[0].lower() in _NOISE_ROOTS


def _subsystem_of(path: str) -> str:
    """src/<pkg>/<dir>/... groups at three levels (the package's own subpackages); everything else at two."""
    parts = path.split("/")
    if parts[0] == "src" and len(parts) > 3:
        return "/".join(parts[:3])
    if len(parts) > 2:
        return "/".join(parts[:2])
    return "/".join(parts[:-1]) or "(root)"


def _packages(evidence: dict) -> dict[str, str]:
    """Package directory -> package name for a monorepo (two or more packages, the root one excluded)."""
    found = [p for p in ((evidence.get("repository") or {}).get("monorepo") or {}).get("packages") or [] if p.get("path")]
    if len(found) < 2:
        return {}
    names = {p["path"]: p.get("name") or p["path"].rsplit("/", 1)[-1] for p in found if p["path"] != "."}
    repeated = {n for n, c in Counter(names.values()).items() if c > 1}
    return {path: (path if name in repeated else name) for path, name in names.items()}  # same name twice: tell them apart by path


def _owner_package(path: str, packages: dict[str, str]) -> str | None:
    """The deepest package directory that contains `path`, found by walking its parent directories (a dict lookup each)
    instead of scanning every package, which is what made a 40,000-file monorepo take seconds."""
    parts = path.split("/")
    for i in range(len(parts) - 1, 0, -1):
        candidate = "/".join(parts[:i])
        if candidate in packages:
            return candidate
    return None


def _package_subsystem(path: str, packages: dict[str, str], package_sizes: Counter) -> str | None:
    """Subsystem for a file inside a monorepo package: the package itself, or for a big one its inner directories
    (skipping a leading src/) so one 117-file package does not hide its structure. None when no package owns it."""
    owner = _owner_package(path, packages)
    if owner is None:
        return None
    if package_sizes[owner] <= BIG_PACKAGE:
        return owner
    inner = path[len(owner) + 1:].split("/")[:-1]
    prefix = owner
    if inner[:1] == ["src"]:
        inner = inner[1:]
        prefix = owner + "/src"
    return prefix + "/" + "/".join(inner[:2]) if inner else owner


def _layer_columns(ids: list[str], edge_pairs: list[tuple[str, str]]) -> dict[str, int]:
    """Column per subsystem: an importer sits left of what it imports. Cycles are broken by ignoring the edge that
    closes them (depth-first in sorted order, so the result never depends on input order)."""
    adjacent: dict[str, list[str]] = defaultdict(list)
    for a, b in edge_pairs:
        adjacent[a].append(b)
    state: dict[str, int] = {}
    forward: dict[str, set[str]] = defaultdict(set)

    def visit(node: str) -> None:
        state[node] = 1
        for nxt in sorted(adjacent[node]):
            if state.get(nxt) == 1:
                continue
            forward[node].add(nxt)
            if nxt not in state:
                visit(nxt)
        state[node] = 2

    for node in sorted(ids):
        if node not in state:
            visit(node)
    column = {node: 0 for node in ids}
    for _ in range(len(ids)):
        changed = False
        for node, targets in forward.items():
            for nxt in targets:
                if column[nxt] < column[node] + 1:
                    column[nxt] = column[node] + 1
                    changed = True
        if not changed:
            break
    return column


def _apply_prior(ids: list[str], edge_counts, column: dict[str, int], row: dict[str, int], prior: dict):
    """Keep every subsystem where the person last saw it. Columns from `prior` are used only if every arrow still
    points rightward; a subsystem that was not there before goes just right of what imports it; rows are kept unless
    two subsystems would collide, in which case the newcomer takes the first free row. Otherwise the fresh layout wins."""
    known = {n: (int(prior[n][0]), int(prior[n][1])) for n in ids
             if isinstance(prior.get(n), (list, tuple)) and len(prior[n]) == 2 and all(isinstance(v, int) for v in prior[n])}
    if not known:
        return column, row
    # Arrows that must keep pointing right: every one the fresh layout points right (the ones it dropped to break a
    # cycle are exempt). If an import flipped since last time, the old columns no longer satisfy this and the fresh layout wins.
    forward = [(a, b) for a, b in edge_counts if column[a] < column[b]]
    new_col = {n: known[n][0] for n in known}
    for n in sorted((n for n in ids if n not in known), key=lambda n: (column[n], n)):
        lo = max((new_col[a] + 1 for a, b in forward if b == n and a in new_col), default=0)
        hi = min((new_col[b] - 1 for a, b in forward if a == n and b in new_col), default=lo)
        if lo > hi:
            return column, row
        new_col[n] = lo
    if any(new_col[a] >= new_col[b] for a, b in forward):
        return column, row
    new_row: dict[str, int] = {}
    taken: dict[int, set[int]] = defaultdict(set)
    for n in sorted(known, key=lambda n: (known[n][1], n)):
        c, r = new_col[n], known[n][1]
        if r in taken[c]:
            continue                                                        # collision: placed below with the newcomers
        new_row[n] = r
        taken[c].add(r)
    for n in sorted((n for n in ids if n not in new_row), key=lambda n: (n == OTHER, n)):
        r = 0
        while r in taken[new_col[n]]:
            r += 1
        new_row[n] = r
        taken[new_col[n]].add(r)
    return new_col, new_row


def assign_nodes(evidence: dict, *, max_nodes: int = 20, include_tests: bool = False) -> dict[str, str]:
    """Which map node each scanned file belongs to. build_map and node_detail both go through this, so a click on a
    card always lists exactly the files that were counted into it."""
    modules = [
        m["path"]
        for m in (evidence.get("repository") or {}).get("modules") or []
        if m.get("path") and (include_tests or not _is_noise(m["path"]))
    ]
    packages = _packages(evidence)
    package_sizes = Counter(_owner_package(p, packages) or "" for p in modules)

    raw = {p: _package_subsystem(p, packages, package_sizes) or _subsystem_of(p) for p in modules}
    raw_sizes = Counter(raw.values())

    resolved: dict[str, str] = {}

    def subsystem(path: str) -> str:
        node = raw[path]
        if node not in resolved:
            resolved[node] = node
            if node not in packages:
                owner = _owner_package(node + "/x", packages)
                if owner and raw_sizes[node] < MIN_SPLIT:
                    resolved[node] = owner  # a one- or two-file inner directory is noise beside its package
        return resolved[node]

    sizes = Counter(subsystem(p) for p in modules)
    ranked = [name for name, _ in sorted(sizes.items(), key=lambda kv: (-kv[1], kv[0]))]
    prior = evidence.get("_map_prior") or {}
    # A subsystem the person already sees keeps its box while it stays within a few places of the cap, so one file
    # more or less on the border does not make it vanish into "other" and reappear on the next scan.
    kept = set(ranked[:max_nodes]) | {n for n in ranked[max_nodes:max_nodes + CAP_SLACK] if n in prior}
    assignment = {p: (subsystem(p) if subsystem(p) in kept else OTHER) for p in modules}
    # A catch-all holding a fifth of the repo hides structure: give each sizeable top-level directory in it its own node.
    leftovers = [p for p, node in assignment.items() if node == OTHER]
    if len(leftovers) > 3:
        groups: dict[str, list[str]] = defaultdict(list)
        for p in leftovers:
            groups[p.split("/")[0] if "/" in p else "(root)"].append(p)
        taken = set(kept)
        sizeable = sorted(((g, ps) for g, ps in groups.items()
                           if (len(ps) >= MIN_SPLIT or (g in prior and len(ps) >= MIN_SPLIT - 1)) and g not in taken and g != OTHER),
                          key=lambda kv: (-len(kv[1]), kv[0]))[:MAX_SPLIT]
        for group, paths in sizeable:
            for p in paths:
                assignment[p] = group
    return assignment


def build_map(evidence: dict, *, max_nodes: int = 20, include_tests: bool = False, prior_layout: dict | None = None) -> dict:
    if prior_layout and not evidence.get("_map_prior"):
        evidence = {**evidence, "_map_prior": prior_layout}  # node membership and positions use the same prior
    repository = evidence.get("repository") or {}
    all_modules = {m["path"]: m for m in repository.get("modules") or [] if m.get("path")}
    assignment = assign_nodes(evidence, max_nodes=max_nodes, include_tests=include_tests)
    modules = {p: all_modules[p] for p in assignment}

    def node_of(path: str) -> str:
        return assignment[path]

    files: Counter = Counter()
    funcs: Counter = Counter()
    for path, module in modules.items():
        node = node_of(path)
        files[node] += 1
        funcs[node] += len((module.get("symbols") or {}).get("functions") or [])

    edge_counts: Counter = Counter()
    for pair in (repository.get("dependency_graph") or {}).get("edges") or []:
        a, b = pair[0], pair[1]
        if a in modules and b in modules and node_of(a) != node_of(b):
            edge_counts[(node_of(a), node_of(b))] += 1

    churn: Counter = Counter()
    for hotspot in (evidence.get("git") or {}).get("hotspots") or []:
        if hotspot.get("path") in modules:
            churn[node_of(hotspot["path"])] += hotspot.get("churn_count", 0)
    secrets: Counter = Counter()
    for finding in ((evidence.get("security") or {}).get("secrets") or {}).get("findings") or []:
        if finding.get("path") in modules and not finding.get("likely_placeholder") and not finding.get("accepted"):
            secrets[node_of(finding["path"])] += 1
    dead: Counter = Counter()
    for entry in (repository.get("dead_code") or {}).get("unreachable_modules") or []:
        if entry.get("path") in modules:
            dead[node_of(entry["path"])] += 1
    endpoints: Counter = Counter()
    for endpoint in (repository.get("api_endpoints") or {}).get("endpoints") or []:
        if endpoint.get("is_test"):
            continue
        if endpoint.get("file") in modules:
            endpoints[node_of(endpoint["file"])] += 1

    ids = sorted(files)
    strongest = {pair for pair, _n in sorted(edge_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:MAX_STRONG_EDGES]}
    column = _layer_columns(ids, sorted(edge_counts))
    in_column: dict[int, list[str]] = defaultdict(list)
    for node in ids:
        in_column[column[node]].append(node)
    row: dict[str, int] = {}
    for members in in_column.values():
        # Alphabetical, with the catch-all last: a row never changes because two subsystems swapped size rank, so a
        # rescan after a small commit leaves every box where the person last saw it.
        for index, node in enumerate(sorted(members, key=lambda n: (n == OTHER, n))):
            row[node] = index

    leaf = Counter(n.rsplit("/", 1)[-1] for n in ids)

    packages = _packages(evidence)

    def display_name(node: str) -> str:
        if node == OTHER:
            return OTHER
        if node in packages:
            return packages[node]
        owner = max((p for p in packages if node.startswith(p + "/")), key=len, default=None)
        if owner:
            inner = node[len(owner) + 1:]
            return f"{packages[owner]}: {inner[4:] if inner.startswith('src/') else inner}"
        # Two subsystems called "core" are told apart by their parent directory.
        return "/".join(node.split("/")[-2:]) if leaf[node.rsplit("/", 1)[-1]] > 1 else node.rsplit("/", 1)[-1]

    prior_layout = prior_layout or evidence.get("_map_prior")
    if prior_layout:
        column, row = _apply_prior(ids, edge_counts, column, row, prior_layout)

    nodes = [
        {
            "id": node,
            "name": display_name(node),
            "path": node,
            "col": column[node],
            "row": row[node],
            "files": files[node],
            "funcs": funcs[node],
            "churn": churn[node],
            "secrets": secrets[node],
            "dead": dead[node],
            "endpoints": endpoints[node],
        }
        for node in ids
    ]
    nodes.sort(key=lambda n: (n["col"], n["row"]))
    return {
        "scanned_at": evidence.get("scanned_at"),
        "nodes": nodes,
        "edges": [{"a": a, "b": b, "n": n, "top": (a, b) in strongest} for (a, b), n in sorted(edge_counts.items())],
        "pruned": len(edge_counts) > MAX_STRONG_EDGES,
        "totals": {
            "files": len(modules),
            "hidden": len(all_modules) - len(modules),
            "secrets": sum(secrets.values()),
            "endpoints": sum(endpoints.values()),
            "endpoints_checked": bool((repository.get("api_endpoints") or {}).get("checked", True)),
            "git_available": bool((evidence.get("git") or {}).get("hotspots")),
        },
    }


MAX_STRONG_EDGES = 60  # past this many links a map is a hairball: the page draws these plus the selection's own


LENSES = ("risk", "hot", "dead", "endpoints", "changed")
_LENS_FIELD = {"hot": "churn", "dead": "dead", "endpoints": "endpoints", "changed": "changed"}


def _normalise(raw: dict[str, float]) -> dict[str, float]:
    top = max(raw.values(), default=0.0)
    return {k: (round(v / top, 3) if top > 0 else 0.0) for k, v in raw.items()}


def lens_scores(map_model: dict, lens: str) -> dict:
    """Score every subsystem 0..1 for one lens so the page can colour by it. Risk blends secrets, churn and dead code;
    the others are a single signal. `available` is False when the scan lacks the data (no git history for hot)."""
    if lens not in LENSES:
        raise ValueError(f"lens must be one of {', '.join(LENSES)}")
    nodes = map_model["nodes"]
    if lens == "risk":
        raw = {n["id"]: n["secrets"] * 6 + n["churn"] / 150 + n["dead"] * 0.6 for n in nodes}
    else:
        raw = {n["id"]: float(n.get(_LENS_FIELD[lens], 0)) for n in nodes}
    result = {"name": lens, "scores": _normalise(raw), "available": True}
    if lens == "endpoints" and not (map_model.get("totals") or {}).get("endpoints_checked", True):
        result.update(available=False, reason="Endpoint mapping was skipped in this scan, so none are known.",
                      scores={k: 0.0 for k in raw})
    unavailable = (map_model.get("changes") or {}).get("unavailable")
    if lens == "changed" and unavailable:
        result.update(available=False, reason=unavailable, scores={k: 0.0 for k in raw})
    if lens == "hot" and not (map_model.get("totals") or {}).get("git_available", True):
        result.update(available=False, reason="No git history in this scan, so churn is unknown.",
                      scores={k: 0.0 for k in raw})
    return result
