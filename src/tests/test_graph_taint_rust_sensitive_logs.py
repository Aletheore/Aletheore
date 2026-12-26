from aletheore.call_edges import build_call_graph
from aletheore.scanner.graph import build_module_graph
from aletheore.static_analysis import annotate_route_reachable_findings
from aletheore.static_analysis.graph_taint_rust import find_rust_graph_sql_candidates


def _repo(tmp_path, handler):
    (tmp_path / "Cargo.toml").write_text(
        '[package]\nname = "sample"\nversion = "0.1.0"\nedition = "2021"\n', encoding="utf-8",
    )
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "lib.rs").write_text("pub mod audit;\n" + handler, encoding="utf-8")
    (tmp_path / "src" / "audit.rs").write_text(
        'pub fn persist(value: &str) { tracing::info!("auth {}", value); }\n', encoding="utf-8",
    )
    return tmp_path


def _endpoint():
    return [{
        "file": "src/lib.rs", "handler": "handler", "path": "/login", "framework": "axum",
    }]


def test_rust_graph_tracks_sensitive_header_to_cross_file_tracing_macro_and_cli(tmp_path):
    repo = _repo(
        tmp_path,
        'pub async fn handler(req: Request) { let token = req.headers().get("Authorization").unwrap(); audit::persist(token); }\n',
    )
    modules, _module_graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, _endpoint(), repo, build_call_graph(repo, ["rust"]),
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "rust-graph-sensitive-data-in-logs"]
    path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == "rust-graph-sensitive-data-in-logs"]
    assert finding["cwe"] == ["CWE-532"]
    assert path["category"] == "request-input-to-sensitive-data-in-logs"
    assert path["source"]["file"] == "src/lib.rs"
    assert path["sink"]["file"] == "src/audit.rs"
    assert path["hops"]


def test_rust_graph_tracks_full_request_body_to_logger(tmp_path):
    repo = _repo(
        tmp_path,
        'pub async fn handler(req: Request) { let payload = req.body(); audit::persist(payload); }\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]), _endpoint(),
    )

    assert skipped == []
    assert any(item["rule_id"] == "rust-graph-sensitive-data-in-logs" for item in findings)


def test_rust_graph_keeps_query_and_overwritten_secret_quiet(tmp_path):
    repo = _repo(
        tmp_path,
        'pub async fn handler(req: Request) { audit::persist(req.uri().query().unwrap_or("")); '
        'let mut token = req.headers().get("Authorization").unwrap(); token = "[redacted]"; audit::persist(token); }\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]), _endpoint(),
    )

    assert skipped == []
    assert not any(item["rule_id"] == "rust-graph-sensitive-data-in-logs" for item in findings)
