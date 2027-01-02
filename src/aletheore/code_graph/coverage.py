"""Which scan sections the code graph index holds, and which it does not yet.

Every section a scan writes needs a decision here. `tests/test_code_graph_coverage.py` fails when a section appears that
is not listed, so the index and the evidence cannot drift apart unnoticed. The steps refer to
`docs/code-graph-2026-12-14/TRACKER.md`.

status: in-index (the index holds all of it), partly (some of it), not-yet (graph-shaped, planned: names a step),
not-graph (a flag, a list or a score with nothing to link; stays in `air.json`).
"""
from __future__ import annotations

UNDECIDED: list[str] = []


def _e(status: str, step: str | None = None, note: str = "", optional: bool = False) -> dict:
    return {"status": status, "step": step, "note": note, "optional": optional}


EVIDENCE_COVERAGE: dict[str, dict] = {
    "aletheore_version": _e("not-graph"), "cli_version": _e("not-graph"), "config_warnings": _e("not-graph"),
    "scanned_at": _e("in-index", note="code_meta.scanned_at"), "scan_state": _e("in-index", note="code_meta.head_sha"),
    "repo_path": _e("not-graph"),
    "repository.languages": _e("not-graph"), "repository.frameworks": _e("not-graph"), "repository.ai_usage": _e("not-graph"),
    "repository.policy_docs": _e("not-graph"), "repository.build_tools": _e("not-graph"), "repository.monorepo": _e("not-graph"),
    "repository.infrastructure": _e("in-index", note="stored whole"), "repository.environment_variables": _e("in-index", note="stored whole"),
    "repository.unparseable_files": _e("not-graph"), "repository.unreadable_files": _e("not-graph"),
    "repository.database": _e("in-index", note="stored whole; schema tables as nodes and edges are a later step (5)"),
    "repository.modules": _e("in-index", note="files, symbols, imports and imported_by"),
    "repository.dependency_graph": _e("in-index", note="imports edges, file to file"),
    "repository.api_endpoints": _e("in-index", note="endpoint facts by file and line"),
    "repository.error_handling": _e("in-index", note="error types, raise sites and handlers as facts linked to symbols; aggregates in the summary"),
    "repository.call_graph": _e("in-index", note="calls edges with confidence; summary in code_meta"),
    "repository.dead_code": _e("in-index", note="unreachable modules as facts; entry points in the summary"),
    # sections master gained after this stack branched: graph-shaped, so they get the same treatment as the other facts
    "repository.http_clients": _e("in-index", note="stored whole; the route edges are step 5"),
    "repository.api_protocol_clients": _e("not-yet", "5", "gRPC, GraphQL and similar client sites"),
    "repository.event_messaging": _e("not-yet", "5", "publishers and subscribers of a topic"),
    "repository.service_catalog": _e("not-yet", "5", "services and the places they are declared"),
    "git.symbol_intent": _e("not-yet", "5", "commit intent per symbol", optional=True),
    "git.available": _e("not-graph"), "git.reason": _e("not-graph", optional=True),
    "git.branches": _e("not-graph", optional=True), "git.commit_cadence": _e("not-graph", optional=True),
    "git.repo_age_days": _e("not-graph", optional=True), "git.total_commits": _e("not-graph", optional=True),
    "git.history_depth_limited": _e("not-graph", optional=True), "git.recently_updated": _e("not-graph", optional=True),
    "git.ownership": _e("in-index", note="graph.db git tables; `explain` joins owners", optional=True),
    "git.file_ownership": _e("in-index", note="graph.db git tables, and one fact per file for the evidence copy", optional=True),
    "git.hotspots": _e("in-index", note="one fact per hotspot file; churn also joined by `explain`", optional=True),
    "git.high_risk_files": _e("in-index", note="one fact per file", optional=True),
    "security.secrets": _e("in-index", note="findings as facts by file and line"),
    "security.dependency_vulnerabilities": _e("in-index", note="stored whole (package-level)", optional=True),
    "security.dependency_licenses": _e("in-index", note="stored whole (package-level)", optional=True),
    "security.dependency_inventory": _e("not-yet", "5", "packages and the manifests that declare them", optional=True),
    "security.static_analysis": _e("in-index", note="findings as facts by file and line"),
    "security.network_access_audit": _e("not-graph", optional=True),
    "architecture.clusters": _e("in-index", note="computed from the index's import edges and stored inputs (architecture_from_index)"),
    "architecture.cross_cluster_edges": _e("in-index", note="computed with the clusters"),
    "architecture.layer_violations": _e("in-index", note="computed from the index's import edges and the stored layer markers"),
    "architecture.config_applied": _e("not-graph"),
}
