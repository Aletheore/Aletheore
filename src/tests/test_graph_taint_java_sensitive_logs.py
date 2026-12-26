from aletheore.call_edges import build_call_graph
from aletheore.scanner.graph import build_module_graph
from aletheore.static_analysis import annotate_route_reachable_findings
from aletheore.static_analysis.graph_taint_java import find_java_graph_sql_candidates


def _repo(tmp_path, handler):
    (tmp_path / "Controller.java").write_text(
        "class Controller {\n"
        "  void handler(HttpServletRequest request) { " + handler + " }\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "Audit.java").write_text(
        "class Audit {\n"
        "  static Logger logger;\n"
        "  static void persist(String value) { logger.info(value); }\n"
        "}\n",
        encoding="utf-8",
    )
    return tmp_path


def _endpoint():
    return [{
        "file": "Controller.java", "handler": "Controller.handler", "path": "/login", "framework": "servlet",
    }]


def test_java_graph_tracks_sensitive_request_header_to_cross_file_logger_and_cli(tmp_path):
    repo = _repo(tmp_path, 'Audit.persist(request.getHeader("Authorization"));')
    modules, _module_graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, _endpoint(), repo, build_call_graph(repo, ["java"]),
    )

    finding, = [
        item for item in evidence["findings"]
        if item["rule_id"] == "java-graph-sensitive-data-in-logs"
    ]
    path, = [
        item for item in evidence["dataflow_paths"]
        if item["rule_id"] == "java-graph-sensitive-data-in-logs"
    ]
    assert finding["cwe"] == ["CWE-532"]
    assert finding["confidence"] == "MEDIUM" and finding["route_taint_candidate"] is True
    assert path["category"] == "request-input-to-sensitive-data-in-logs"
    assert path["source"]["file"] == "Controller.java"
    assert path["sink"]["file"] == "Audit.java"
    assert path["hops"]


def test_java_graph_tracks_request_body_reader_to_logger(tmp_path):
    repo = _repo(tmp_path, "Audit.persist(request.getReader().toString());")

    findings, skipped = find_java_graph_sql_candidates(
        repo, build_call_graph(repo, ["java"]), _endpoint(),
    )

    assert skipped == []
    assert any(item["rule_id"] == "java-graph-sensitive-data-in-logs" for item in findings)


def test_java_graph_tracks_spring_request_body_parameter_to_logger(tmp_path):
    (tmp_path / "Controller.java").write_text(
        "class Controller {\n"
        "  void handler(@RequestBody LoginRequest body) { Audit.persist(body.toString()); }\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "Audit.java").write_text(
        "class Audit { static Logger logger; static void persist(String value) { logger.info(value); } }\n",
        encoding="utf-8",
    )
    endpoint = [{
        "file": "Controller.java", "handler": "Controller.handler", "path": "/login", "framework": "spring",
    }]

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]), endpoint,
    )

    assert skipped == []
    assert any(item["rule_id"] == "java-graph-sensitive-data-in-logs" for item in findings)


def test_java_graph_keeps_ordinary_request_values_and_redacted_credentials_quiet(tmp_path):
    repo = _repo(
        tmp_path,
        'Audit.persist(request.getParameter("search")); '
        'String token = request.getHeader("Authorization"); token = "[redacted]"; Audit.persist(token);',
    )

    findings, skipped = find_java_graph_sql_candidates(
        repo, build_call_graph(repo, ["java"]), _endpoint(),
    )

    assert skipped == []
    assert not any(item["rule_id"] == "java-graph-sensitive-data-in-logs" for item in findings)
