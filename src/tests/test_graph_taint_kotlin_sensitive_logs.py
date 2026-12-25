from aletheore.call_edges import build_call_graph
from aletheore.scanner.graph import build_module_graph
from aletheore.static_analysis import annotate_route_reachable_findings
from aletheore.static_analysis.graph_taint_kotlin import find_kotlin_graph_sql_candidates


def _repo(tmp_path, handler):
    (tmp_path / "Controller.kt").write_text(
        "class Controller { fun handler(call: ApplicationCall) { " + handler + " } }\n",
        encoding="utf-8",
    )
    (tmp_path / "Audit.kt").write_text(
        "object Audit { val logger: Logger? = null; fun persist(value: String) { logger?.info(value) } }\n",
        encoding="utf-8",
    )
    return tmp_path


def _endpoint():
    return [{
        "file": "Controller.kt", "handler": "Controller.handler", "path": "/login", "framework": "ktor",
    }]


def test_kotlin_graph_tracks_sensitive_header_to_cross_file_logger_and_cli(tmp_path):
    repo = _repo(tmp_path, 'Audit.persist(call.request.headers["Authorization"].toString());')
    modules, _module_graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, _endpoint(), repo, build_call_graph(repo, ["kotlin"]),
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "kotlin-graph-sensitive-data-in-logs"]
    path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == "kotlin-graph-sensitive-data-in-logs"]
    assert finding["cwe"] == ["CWE-532"]
    assert path["category"] == "request-input-to-sensitive-data-in-logs"
    assert path["source"]["file"] == "Controller.kt"
    assert path["sink"]["file"] == "Audit.kt"
    assert path["hops"]


def test_kotlin_graph_tracks_full_request_body_to_logger(tmp_path):
    repo = _repo(tmp_path, "Audit.persist(call.receive<LoginRequest>().toString());")

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]), _endpoint(),
    )

    assert skipped == []
    assert any(item["rule_id"] == "kotlin-graph-sensitive-data-in-logs" for item in findings)


def test_kotlin_graph_keeps_ordinary_search_and_overwritten_secret_quiet(tmp_path):
    repo = _repo(
        tmp_path,
        'Audit.persist(call.request.queryParameters["search"]); '
        'var token = call.request.headers["Authorization"]; token = "[redacted]"; Audit.persist(token);',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]), _endpoint(),
    )

    assert skipped == []
    assert not any(item["rule_id"] == "kotlin-graph-sensitive-data-in-logs" for item in findings)
