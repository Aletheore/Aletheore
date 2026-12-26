from aletheore.call_edges import build_call_graph
from aletheore.scanner.graph import build_module_graph
from aletheore.static_analysis import annotate_route_reachable_findings
from aletheore.static_analysis.graph_taint_go import find_go_graph_sql_candidates


def _repo(tmp_path, handler):
    (tmp_path / "go.mod").write_text("module example.test/app\n\ngo 1.22\n", encoding="utf-8")
    (tmp_path / "api.go").write_text(
        'package app\nimport ("net/http"; "example.test/app/db")\n' + handler,
        encoding="utf-8",
    )
    (tmp_path / "db").mkdir()
    (tmp_path / "db" / "db.go").write_text(
        'package db\nimport "log"\n'
        'func Persist(value string) { log.Printf("credential=%s", value) }\n',
        encoding="utf-8",
    )
    return tmp_path


def _endpoint():
    return [{
        "file": "api.go", "handler": "Handler", "path": "/login", "framework": "net_http",
    }]


def test_go_graph_tracks_sensitive_request_header_to_cross_file_logger_and_cli(tmp_path):
    repo = _repo(
        tmp_path,
        'func Handler(w http.ResponseWriter, r *http.Request) { db.Persist(r.Header.Get("Authorization")) }\n',
    )
    modules, _module_graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, _endpoint(), repo, build_call_graph(repo, ["go"]),
    )

    finding, = [
        item for item in evidence["findings"]
        if item["rule_id"] == "go-graph-sensitive-data-in-logs"
    ]
    path, = [
        item for item in evidence["dataflow_paths"]
        if item["rule_id"] == "go-graph-sensitive-data-in-logs"
    ]
    assert finding["cwe"] == ["CWE-532"]
    assert finding["confidence"] == "MEDIUM" and finding["route_taint_candidate"] is True
    assert path["category"] == "request-input-to-sensitive-data-in-logs"
    assert path["source"]["file"] == "api.go"
    assert path["sink"]["file"] == "db/db.go"
    assert path["hops"]


def test_go_graph_tracks_full_request_body_to_logger(tmp_path):
    repo = _repo(
        tmp_path,
        'func Handler(w http.ResponseWriter, r *http.Request) { db.Persist(string(r.Body)) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]), _endpoint(),
    )

    assert skipped == []
    assert any(item["rule_id"] == "go-graph-sensitive-data-in-logs" for item in findings)


def test_go_graph_keeps_search_values_and_redacted_credentials_quiet(tmp_path):
    repo = _repo(
        tmp_path,
        'func Handler(w http.ResponseWriter, r *http.Request) { '
        'db.Persist(r.URL.Query().Get("search")); '
        'token := r.Header.Get("Authorization"); token = "[redacted]"; db.Persist(token) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]), _endpoint(),
    )

    assert skipped == []
    assert not any(item["rule_id"] == "go-graph-sensitive-data-in-logs" for item in findings)
