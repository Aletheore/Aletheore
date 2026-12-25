import pytest

from aletheore.call_edges import build_call_graph
from aletheore.scanner.graph import build_module_graph
from aletheore.static_analysis import annotate_route_reachable_findings
from aletheore.static_analysis.graph_taint_javascript import find_javascript_graph_sql_candidates


@pytest.mark.parametrize("extension", [".js", ".ts"])
def test_javascript_graph_tracks_sensitive_request_value_into_cross_file_logger(tmp_path, extension):
    (tmp_path / f"app{extension}").write_text(
        'const { persist } = require("./logging");\n'
        'function handler(req) { const token = req.headers.authorization; persist(token); }\n',
        encoding="utf-8",
    )
    (tmp_path / f"logging{extension}").write_text(
        'function persist(value) { logger.info("credential=%s", value); }\n'
        'module.exports = { persist };\n',
        encoding="utf-8",
    )
    endpoint = [{"file": f"app{extension}", "handler": "handler", "path": "/login", "framework": "express"}]
    modules, _module_graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, endpoint, tmp_path, build_call_graph(tmp_path, ["javascript"]),
    )

    finding, = [
        item for item in evidence["findings"]
        if item["rule_id"] == "javascript-graph-sensitive-data-in-logs"
    ]
    path, = [
        item for item in evidence["dataflow_paths"]
        if item["rule_id"] == "javascript-graph-sensitive-data-in-logs"
    ]
    assert finding["cwe"] == ["CWE-532"]
    assert finding["confidence"] == "MEDIUM" and finding["route_taint_candidate"] is True
    assert path["category"] == "request-input-to-sensitive-data-in-logs"
    assert path["source"]["file"] == f"app{extension}"
    assert path["sink"]["file"] == f"logging{extension}"
    assert path["hops"]


@pytest.mark.parametrize("expression", [
    'req.body.password',
    'req.body',
    'req.headers.get("x-api-key")',
])
def test_javascript_graph_tracks_sensitive_fields_and_full_request_body(tmp_path, expression):
    (tmp_path / "app.js").write_text(
        f'function handler(req) {{ const value = {expression}; logValue(value); }}\n'
        'function logValue(value) { logger.warn("input", value); }\n',
        encoding="utf-8",
    )
    endpoint = [{"file": "app.js", "handler": "handler", "path": "/login", "framework": "express"}]

    findings, skipped = find_javascript_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["javascript"]), endpoint,
    )

    assert skipped == []
    assert any(item["rule_id"] == "javascript-graph-sensitive-data-in-logs" for item in findings)


@pytest.mark.parametrize("expression", [
    'req.query.search',
    'req.headers["x-request-id"]',
])
def test_javascript_sensitive_log_flow_ignores_ordinary_request_values(tmp_path, expression):
    (tmp_path / "app.js").write_text(
        f'function handler(req) {{ const value = {expression}; logger.info("request", value); }}\n',
        encoding="utf-8",
    )
    endpoint = [{"file": "app.js", "handler": "handler", "path": "/search", "framework": "express"}]

    findings, skipped = find_javascript_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["javascript"]), endpoint,
    )

    assert skipped == []
    assert not any(item["rule_id"] == "javascript-graph-sensitive-data-in-logs" for item in findings)


def test_javascript_sensitive_log_flow_clears_after_constant_redaction(tmp_path):
    (tmp_path / "app.js").write_text(
        'function handler(req) { let token = req.headers.authorization; token = "[redacted]"; logger.info(token); }\n',
        encoding="utf-8",
    )
    endpoint = [{"file": "app.js", "handler": "handler", "path": "/login", "framework": "express"}]

    findings, skipped = find_javascript_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["javascript"]), endpoint,
    )

    assert skipped == []
    assert not any(item["rule_id"] == "javascript-graph-sensitive-data-in-logs" for item in findings)
