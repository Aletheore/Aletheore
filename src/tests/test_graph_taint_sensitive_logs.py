import pytest

from aletheore.call_edges import build_call_graph
from aletheore.scanner.graph import build_module_graph
from aletheore.static_analysis import annotate_route_reachable_findings
from aletheore.static_analysis.graph_taint import find_python_graph_sql_candidates


def _repo(tmp_path, handler, helper):
    (tmp_path / "app.py").write_text("from db import run_query\n" + handler, encoding="utf-8")
    (tmp_path / "db.py").write_text(helper, encoding="utf-8")
    return tmp_path


def _route():
    return [{"file": "app.py", "handler": "handler", "path": "/items"}]


def test_python_native_graph_tracks_sensitive_request_data_to_cross_file_logger(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    token = request.headers.get("Authorization")\n    run_query(token)\n',
        'def run_query(value):\n    logger.info("credential=%s", value)\n',
    )
    modules, _module_graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(evidence, modules, _route(), repo, build_call_graph(repo))

    finding, = [
        item for item in evidence["findings"]
        if item["rule_id"] == "python-graph-sensitive-data-in-logs"
    ]
    path, = [
        item for item in evidence["dataflow_paths"]
        if item["rule_id"] == "python-graph-sensitive-data-in-logs"
    ]
    assert finding["cwe"] == ["CWE-532"]
    assert finding["confidence"] == "MEDIUM" and finding["route_taint_candidate"] is True
    assert path["category"] == "request-input-to-sensitive-data-in-logs"
    assert path["source"]["file"] == "app.py"
    assert path["sink"]["file"] == "db.py"
    assert path["hops"]


@pytest.mark.parametrize("expression", ['request.json.get("password")', "request.get_json()"])
def test_python_native_graph_tracks_sensitive_fields_and_whole_bodies(tmp_path, expression):
    repo = _repo(
        tmp_path,
        f"def handler(request):\n    value = {expression}\n    run_query(value)\n",
        'def run_query(value):\n    logger.info("body=%s", value)\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    finding, = [
        item for item in findings
        if item["rule_id"] == "python-graph-sensitive-data-in-logs"
    ]
    assert finding["cwe"] == ["CWE-532"]


@pytest.mark.parametrize("source", ['request.args.get("search")', 'request.headers.get("X-Request-Id")'])
def test_python_native_sensitive_log_flow_ignores_non_sensitive_request_values(tmp_path, source):
    repo = _repo(
        tmp_path,
        f"def handler(request):\n    value = {source}\n    run_query(value)\n",
        'def run_query(value):\n    logger.info("request=%s", value)\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    assert not any(item["rule_id"] == "python-graph-sensitive-data-in-logs" for item in findings)


def test_python_native_sensitive_log_flow_ignores_value_overwritten_before_logging(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    token = request.headers.get("Authorization")\n'
        '    token = "redacted"\n    run_query(token)\n',
        'def run_query(value):\n    logger.info("credential=%s", value)\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    assert not any(item["rule_id"] == "python-graph-sensitive-data-in-logs" for item in findings)
