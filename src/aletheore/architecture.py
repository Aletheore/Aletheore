import json
from pathlib import Path

from aletheore.safe_io import read_text_lenient
from aletheore.repo_config import MAX_REPO_CONFIG_BYTES, load_repo_config
from aletheore.wiki_diagrams import _ambiguous_edges


def load_architecture_config(repo_path: Path) -> dict | None:
    # None (not a config with empty defaults) means "no usable config" - no
    # file, or a file that isn't valid JSON. load_repo_config itself is
    # deliberately never-erroring (falls back to defaults on bad JSON, since
    # its other callers need a config for every scan regardless), so the
    # malformed-JSON case is checked here first to preserve this function's
    # existing None-on-malformed contract.
    config_file = repo_path / ".aletheore.json"
    if not config_file.exists():
        return None
    try:
        data = json.loads(read_text_lenient(config_file, max_bytes=MAX_REPO_CONFIG_BYTES))
    except (json.JSONDecodeError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None

    config = load_repo_config(repo_path)
    result = {
        "layer_markers": config["layer_markers"],
        "cluster_resolution": config["cluster_resolution"],
    }
    if config["dead_code_entry_points"]:
        result["dead_code_entry_points"] = config["dead_code_entry_points"]
    return result


LAYER_FOLDER_MARKERS = {
    "domain": 0,
    "core": 0,
    "entities": 0,
    "application": 1,
    "services": 1,
    "use_cases": 1,
    "infrastructure": 2,
    "infra": 2,
    "adapters": 2,
    "api": 2,
    "routers": 2,
    "web": 2,
    "controllers": 2,
}


_CLUSTER_SEED = 20240601  # any fixed value: the clusters are then the same on every scan of the same graph


def build_clusters(
    dependency_graph: dict, resolution: float = 1.0, extra_edges: list[tuple[str, str]] | None = None
) -> tuple[list[dict], list[dict]]:
    """Group dependency_graph's modules into communities by import density.

    Test files are excluded before clustering, not after: they pollute
    architecture grouping the same way they polluted retrieval accuracy
    (see search_index._is_test_path's own measurement). Reproduced directly
    on AutoMapper/AutoMapper - 420 of 513 dependency-graph nodes (82%) are
    test files, and clustering them alongside real source produced 119
    subsystems for 512 files instead of a handful of meaningful ones,
    because modularity clustering has no notion of "this node doesn't count
    toward the architecture" - every test file becomes its own small
    community or drags a real one apart. Every consumer of these clusters
    (AIRview subsystems, the dashboard's dependency graph, aletheore_cluster)
    wants architecture, not a test suite's own internal structure.

    extra_edges: supplementary relations that are real but were never going
    to appear in a literal import graph - currently Rails model-to-model
    associations (see model_associations.rails_model_association_edges).
    Confirmed real, not hypothetical: a real Discourse scan (app/models +
    db, 3,051 files) produced 3,044 clusters from the import graph alone -
    almost exactly one cluster per file - because ActiveRecord associations
    (`belongs_to`, `has_many`) are declarative, never a literal Ruby
    require/import, so two obviously-related models (Post and User) share
    no import edge at all. These only influence which community a node
    joins - they are deliberately kept out of `edges` below (and so out of
    internal_edges/cross_cluster_edges), which report only real import
    density and must not silently start counting relations that aren't
    imports at all.
    """
    # Deferred: search_index.py pulls in lancedb/openai, which cli.py's
    # import-time footprint must not carry for every command - see
    # test_importing_cli_does_not_eagerly_load_heavy_dependencies.
    from aletheore.search_index import _is_test_path

    nodes = [n for n in dependency_graph["nodes"] if not _is_test_path(n)]
    kept = set(nodes)
    edges = [
        (a, b) for a, b in dependency_graph["edges"] if a in kept and b in kept
    ]

    import networkx as nx
    from networkx.algorithms.community import louvain_communities

    graph = nx.Graph()
    graph.add_nodes_from(nodes)
    graph.add_edges_from(edges)
    if extra_edges:
        graph.add_edges_from((a, b) for a, b in extra_edges if a in kept and b in kept)

    # Louvain, not greedy modularity (Clauset-Newman-Moore): CNM is pure Python and took 183 s on the 11,700 non-test
    # modules of Apache Camel, Louvain takes about a second there and scores higher modularity (0.61 against 0.55).
    # The seed makes the result repeatable; the sort gives stable ids (largest cluster first, ties by first module).
    communities = sorted(
        louvain_communities(graph, resolution=resolution, seed=_CLUSTER_SEED),
        key=lambda community: (-len(community), min(community)),
    )

    cluster_of: dict[str, int] = {}
    clusters = []
    for cluster_id, community in enumerate(communities):
        modules = sorted(community)
        for module in modules:
            cluster_of[module] = cluster_id
        clusters.append({"id": cluster_id, "modules": modules, "internal_edges": 0})

    for a, b in edges:
        if cluster_of.get(a) is not None and cluster_of.get(a) == cluster_of.get(b):
            clusters[cluster_of[a]]["internal_edges"] += 1

    cross_pairs: dict[tuple[int, int], list[list[str]]] = {}
    for a, b in edges:
        ca, cb = cluster_of.get(a), cluster_of.get(b)
        if ca is None or cb is None or ca == cb:
            continue
        cross_pairs.setdefault((ca, cb), []).append([a, b])

    cross_cluster_edges = [
        {"from_cluster": ca, "to_cluster": cb, "count": len(edges), "edges": edges}
        for (ca, cb), edges in sorted(cross_pairs.items())
    ]

    return clusters, cross_cluster_edges


def build_graph_summary(evidence: dict) -> dict:
    """Nodes/edges/clusters shape for an interactive dependency graph.

    Moved here from the CLI-only aletheore.dashboard so app_server (which
    cannot import that module) can reuse it for the hosted AIRview graph -
    it only ever needed evidence in, JSON out, plus this module's own
    build_clusters output and wiki_diagrams' ambiguous-edge detection.
    """
    dependency_graph = evidence["repository"]["dependency_graph"]
    clusters = evidence["architecture"]["clusters"]
    # Unlike wiki_diagrams.py's static mermaid builders (which exclude these
    # entirely - a rendered mermaid edge has no way to look "less certain"),
    # this graph is interactive, so an edge whose resolution was genuinely
    # uncertain (currently C# type-reference edges kept despite more than
    # one file declaring that type name - see scanner/graph.py's
    # _csharp_type_reference_targets) is still drawn, just marked so the
    # frontend can dim/dash it rather than presenting it identically to a
    # certain edge. A source-root/prefix tiebreak among real candidates
    # ("inferred") is not marked - that resolution is generally still
    # correct, unlike genuine which-of-several-files uncertainty.
    ambiguous = _ambiguous_edges(evidence["repository"].get("modules", []))

    node_to_cluster: dict[str, int] = {}
    for cluster in clusters:
        for module in cluster["modules"]:
            node_to_cluster[module] = cluster["id"]

    nodes = [
        {"id": node, "cluster": node_to_cluster.get(node)}
        for node in dependency_graph["nodes"]
    ]
    edges = [
        {
            "source": edge[0],
            "target": edge[1],
            **({"ambiguous": True} if (edge[0], edge[1]) in ambiguous else {}),
        }
        for edge in dependency_graph["edges"]
    ]

    return {"nodes": nodes, "edges": edges, "clusters": clusters}


def _classify_module_rank(rel_path: str, markers: dict[str, int]) -> tuple[str, int] | None:
    parts = Path(rel_path).parts
    for part in parts[:-1]:
        if part in markers:
            return part, markers[part]
    return None


def detect_layer_violations(
    dependency_graph: dict, custom_markers: dict[str, int] | None = None
) -> dict:
    effective_markers = {**LAYER_FOLDER_MARKERS, **(custom_markers or {})}

    classifications: dict[str, tuple[str, int]] = {}
    for node in dependency_graph["nodes"]:
        result = _classify_module_rank(node, effective_markers)
        if result is not None:
            classifications[node] = result

    distinct_ranks = {rank for _, rank in classifications.values()}

    layer_folders: dict[str, set[str]] = {}
    for node, (name, _rank) in classifications.items():
        parts = Path(node).parts
        idx = parts.index(name)
        folder = str(Path(*parts[: idx + 1]))
        layer_folders.setdefault(name, set()).add(folder)

    layers = [
        {"name": name, "rank": effective_markers[name], "folders": sorted(folders)}
        for name, folders in sorted(layer_folders.items())
    ]

    custom_markers_contributed = bool(custom_markers) and any(
        name in custom_markers for name in layer_folders
    )
    if len(distinct_ranks) < 2 and not custom_markers_contributed:
        return {"convention_detected": False, "layers": [], "violations": []}

    violations = []
    for from_node, to_node in dependency_graph["edges"]:
        from_info = classifications.get(from_node)
        to_info = classifications.get(to_node)
        if from_info is None or to_info is None:
            continue
        from_name, from_rank = from_info
        to_name, to_rank = to_info
        if from_rank < to_rank:
            violations.append(
                {
                    "from": from_node,
                    "to": to_node,
                    "reason": f"inner layer '{from_name}' imports outer layer '{to_name}'",
                }
            )

    return {"convention_detected": True, "layers": layers, "violations": violations}


# What detect_layer_violations would say had it run, plus why it did not: the shape a scan writes when architecture
# analysis is off (the watcher's quick rescans). Every reader expects convention_detected, layers and violations.
SKIPPED_LAYER_VIOLATIONS = {
    "convention_detected": False,
    "layers": [],
    "violations": [],
    "checked": False,
    "reason": "skipped (architecture analysis disabled)",
}


def architecture_inputs(config: dict | None, extra_edges: list[tuple[str, str]] | None, analyzed: bool = True) -> dict:
    """Everything the architecture sections depend on besides the module graph itself, as plain JSON: the clustering
    resolution, the repo's own layer markers, the non-import edges that sway clustering (Rails associations, read from
    the files at scan time) and whether the analysis ran at all. The code graph index stores this, so it can compute the
    sections from its own import edges instead of storing them."""
    return {
        "analyzed": bool(analyzed),
        "resolution": config["cluster_resolution"] if config else 1.0,
        "layer_markers": config["layer_markers"] if config else None,
        "extra_edges": [list(e) for e in extra_edges or []],
    }


def analyze_architecture(dependency_graph: dict, inputs: dict) -> dict:
    """The three architecture sections of the evidence (clusters, cross_cluster_edges, layer_violations) from a module
    graph and `architecture_inputs`. The scan and the code graph index both call this, so the two cannot disagree."""
    if not inputs.get("analyzed"):
        return {"clusters": [], "cross_cluster_edges": [], "layer_violations": dict(SKIPPED_LAYER_VIOLATIONS)}
    clusters, cross_cluster_edges = build_clusters(
        dependency_graph,
        resolution=inputs["resolution"],
        extra_edges=[tuple(e) for e in inputs["extra_edges"]] or None,
    )
    return {
        "clusters": clusters,
        "cross_cluster_edges": cross_cluster_edges,
        "layer_violations": detect_layer_violations(dependency_graph, custom_markers=inputs["layer_markers"]),
    }


def architecture_fingerprint(dependency_graph: dict, inputs: dict) -> str:
    """A hash of every input of analyze_architecture. Same fingerprint, same sections (the clustering is seeded)."""
    import hashlib

    payload = json.dumps([dependency_graph.get("nodes") or [], dependency_graph.get("edges") or [], inputs],
                         separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()
