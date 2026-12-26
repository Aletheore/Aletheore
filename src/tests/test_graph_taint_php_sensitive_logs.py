from aletheore.call_edges import build_call_graph
from aletheore.scanner.graph import build_module_graph
from aletheore.static_analysis import annotate_route_reachable_findings
from aletheore.static_analysis.graph_taint_php import find_php_graph_sql_candidates


def _repo(tmp_path, handler):
    (tmp_path / "Controller.php").write_text(
        "<?php\nclass Controller { public function handler() { " + handler + " } }\n",
        encoding="utf-8",
    )
    (tmp_path / "Emitter.php").write_text(
        "<?php\nclass Emitter { public static function send($value) { error_log($value); } }\n",
        encoding="utf-8",
    )
    return tmp_path


def _endpoint():
    return [{
        "file": "Controller.php", "handler": "Controller::handler", "path": "/login",
    }]


def test_php_graph_tracks_sensitive_request_field_to_cross_file_logger_and_cli(tmp_path):
    repo = _repo(tmp_path, "Emitter::send($_POST['password']);")
    modules, _module_graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, _endpoint(), repo, build_call_graph(repo, ["php"]),
    )

    finding, = [
        item for item in evidence["findings"]
        if item["rule_id"] == "php-graph-sensitive-data-in-logs"
    ]
    path, = [
        item for item in evidence["dataflow_paths"]
        if item["rule_id"] == "php-graph-sensitive-data-in-logs"
    ]
    assert finding["cwe"] == ["CWE-532"]
    assert finding["confidence"] == "MEDIUM" and finding["route_taint_candidate"] is True
    assert path["category"] == "request-input-to-sensitive-data-in-logs"
    assert path["source"]["file"] == "Controller.php"
    assert path["sink"]["file"] == "Emitter.php"
    assert path["hops"]


def test_php_graph_tracks_full_request_body_to_logger(tmp_path):
    repo = _repo(tmp_path, "Emitter::send(file_get_contents('php://input'));")

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]), _endpoint(),
    )

    assert skipped == []
    assert any(item["rule_id"] == "php-graph-sensitive-data-in-logs" for item in findings)


def test_php_graph_keeps_ordinary_request_fields_and_redacted_credentials_quiet(tmp_path):
    repo = _repo(
        tmp_path,
        "Emitter::send($_GET['search']); $token = $_POST['token']; "
        "$token = '[redacted]'; Emitter::send($token);",
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]), _endpoint(),
    )

    assert skipped == []
    assert not any(item["rule_id"] == "php-graph-sensitive-data-in-logs" for item in findings)
