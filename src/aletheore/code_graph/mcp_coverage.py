"""Where each MCP tool gets its data from, and why.

Every registered tool needs a decision here; `tests/test_mcp_index_coverage.py` fails on an undecided or stale tool, and
checks the decision against what the tool's code actually does. Steps refer to `docs/code-graph-2026-12-14/TRACKER.md`.

status:
  index-direct  answers from index queries; loads no evidence
  index-fed     reads evidence through `read_evidence`, whose imports, call graph and fact sections come from the index
  air-json      reads a section the index does not hold; `step` says when (or why not)
  history       compares older scans, which only `air.json` snapshots hold
  not-graph     no scan evidence involved (skills, text search, live analysis, the scan itself)
"""
from __future__ import annotations


def _t(status: str, note: str = "", step: str | None = None) -> dict:
    return {"status": status, "note": note, "step": step}


_DIRECT, _FED = "index-direct", "index-fed"

MCP_COVERAGE: dict[str, dict] = {
    "aletheore_calls": _t(_DIRECT, "calls_matching over code_edges"),
    "aletheore_explain": _t(_DIRECT, "one symbol: edges, tests, signals, facts"),
    "aletheore_ask": _t(_FED), "aletheore_branch": _t(_FED), "aletheore_change_impact": _t(_FED, "calls from the index"),
    "aletheore_dead_code": _t(_FED, "facts"), "aletheore_endpoints": _t(_FED, "facts"),
    "aletheore_error_handling": _t(_FED, "facts"), "aletheore_secrets": _t(_FED, "facts"),
    "aletheore_static_analysis": _t(_FED, "facts"), "aletheore_find_evidence_for_dependency": _t(_FED),
    "aletheore_find_evidence_for_endpoint": _t(_FED), "aletheore_find_evidence_for_symbol": _t(_FED),
    "aletheore_get_blast_radius": _t(_FED, "import edges"), "aletheore_imported_by": _t(_FED, "import edges"),
    "aletheore_imports": _t(_FED, "import edges"), "aletheore_list": _t(_FED), "aletheore_locate": _t(_FED),
    "aletheore_neighborhood": _t(_FED), "aletheore_overview": _t(_FED), "aletheore_page": _t(_FED),
    "aletheore_runtime_error": _t(_FED, "frames resolved against indexed symbols' evidence"),
    "aletheore_symbol_path": _t(_FED), "aletheore_symbol_source": _t(_FED), "aletheore_symbols": _t(_FED),
    "aletheore_verify_citations": _t(_FED), "aletheore_index": _t(_FED, "builds the search index from modules"),
    "aletheore_healthcheck": _t(_FED, "reads the whole evidence; scan state is in the index"),
    "aletheore_dast": _t(_FED, "mapped endpoints from the evidence; probes a running app"),
    "aletheore_cluster": _t(_FED, "stored whole; the scan still computes it (step 2 moves that)"),
    "aletheore_layer_violations": _t(_FED, "stored whole; the scan still computes it (step 2 moves that)"),
    "aletheore_database": _t(_FED, "stored whole; schema tables as nodes are step 5"),
    "aletheore_hotspots": _t(_FED, "git.hotspots and git.high_risk_files as facts"),
    "aletheore_ownership": _t(_FED, "git.file_ownership as facts"),
    "aletheore_infrastructure": _t(_FED, "stored whole"),
    "aletheore_environment_variables": _t(_FED, "stored whole"),
    "aletheore_http_clients": _t(_FED, "stored whole"),
    "aletheore_licenses": _t(_FED, "stored whole (package-level)"),
    "aletheore_vulnerabilities": _t(_FED, "stored whole (package-level)"),
    "aletheore_dependencies": _t(_FED, "the dependency inventory section of the evidence"),
    "aletheore_changes": _t("history", "compares older scan snapshots"),
    "aletheore_add_custom_skill": _t("not-graph"), "aletheore_remove_custom_skill": _t("not-graph"),
    "aletheore_decisions": _t("not-graph", "ADR files, git log and comments, read on demand"),
    "aletheore_ast_pattern": _t("not-graph", "parses source on demand"), "aletheore_find_external_skills": _t("not-graph"),
    "aletheore_find_skill": _t("not-graph"), "aletheore_get_skill": _t("not-graph"), "aletheore_get_skill_file": _t("not-graph"),
    "aletheore_list_skills": _t("not-graph"), "aletheore_search_skills": _t("not-graph"),
    "aletheore_column_use": _t("not-graph", "reads migrations and source on demand"),
    "aletheore_scan": _t("not-graph", "writes the evidence and the index"), "aletheore_search": _t("not-graph", "literal text search"),
    "aletheore_search_codebase": _t("not-graph", "semantic search over its own store"),
    "aletheore_lsp_references": _t("not-graph", "live language-server analysis"),
    "aletheore_dast": _t(_FED, "reads mapped routes; sends bounded authorized HTTP requests and saves a report"),
}

# Tools that walk `repository.call_graph`, so they read the evidence with `read_evidence(..., calls=True)` (the ask tool only
# when it routes to tests-for). Every other tool skips rebuilding the call graph from the index, which was most of the
# first-call cost of a fresh server. `tests/test_mcp_index_coverage.py` checks this list against the tools' code.
READS_CALL_GRAPH = frozenset({"aletheore_ask", "aletheore_calls", "aletheore_change_impact"})
