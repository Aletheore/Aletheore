from aletheore.call_edges import build_call_graph
from aletheore.scanner.graph import build_module_graph
from aletheore.static_analysis import annotate_route_reachable_findings
from aletheore.static_analysis.graph_taint_csharp import find_csharp_graph_sql_candidates


def _repo(tmp_path, handler):
    (tmp_path / "Controller.cs").write_text(
        "using Microsoft.AspNetCore.Http;\n"
        "class Controller { public void Handler(HttpRequest request) { " + handler + " } }\n",
        encoding="utf-8",
    )
    (tmp_path / "Audit.cs").write_text(
        "class Audit { static ILogger logger; public static void Persist(string value) { logger.Info(value); } }\n",
        encoding="utf-8",
    )
    return tmp_path


def _endpoint():
    return [{
        "file": "Controller.cs", "handler": "Controller.Handler", "path": "/login", "framework": "aspnet",
    }]


def test_csharp_graph_tracks_sensitive_request_header_to_cross_file_logger_and_cli(tmp_path):
    repo = _repo(tmp_path, 'Audit.Persist(request.Headers["Authorization"]);')
    modules, _module_graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, _endpoint(), repo, build_call_graph(repo, ["csharp"]),
    )

    finding, = [
        item for item in evidence["findings"]
        if item["rule_id"] == "csharp-graph-sensitive-data-in-logs"
    ]
    path, = [
        item for item in evidence["dataflow_paths"]
        if item["rule_id"] == "csharp-graph-sensitive-data-in-logs"
    ]
    assert finding["cwe"] == ["CWE-532"]
    assert finding["confidence"] == "MEDIUM" and finding["route_taint_candidate"] is True
    assert path["category"] == "request-input-to-sensitive-data-in-logs"
    assert path["source"]["file"] == "Controller.cs"
    assert path["sink"]["file"] == "Audit.cs"
    assert path["hops"]


def test_csharp_graph_tracks_full_request_body_to_logger(tmp_path):
    repo = _repo(tmp_path, "Audit.Persist(request.Body.ToString());")

    findings, skipped = find_csharp_graph_sql_candidates(
        repo, build_call_graph(repo, ["csharp"]), _endpoint(),
    )

    assert skipped == []
    assert any(item["rule_id"] == "csharp-graph-sensitive-data-in-logs" for item in findings)


def test_csharp_graph_tracks_from_body_handler_parameter_to_logger(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        "class Controller { public void Handler([FromBody] LoginModel body) { Audit.Persist(body.ToString()); } }\n",
        encoding="utf-8",
    )
    (tmp_path / "Audit.cs").write_text(
        "class Audit { static ILogger logger; public static void Persist(string value) { logger.Info(value); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]), _endpoint(),
    )

    assert skipped == []
    assert any(item["rule_id"] == "csharp-graph-sensitive-data-in-logs" for item in findings)


def test_csharp_graph_keeps_ordinary_query_values_and_redacted_credentials_quiet(tmp_path):
    repo = _repo(
        tmp_path,
        'Audit.Persist(request.Query["search"]); '
        'var token = request.Headers["Authorization"]; token = "[redacted]"; Audit.Persist(token);',
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        repo, build_call_graph(repo, ["csharp"]), _endpoint(),
    )

    assert skipped == []
    assert not any(item["rule_id"] == "csharp-graph-sensitive-data-in-logs" for item in findings)
