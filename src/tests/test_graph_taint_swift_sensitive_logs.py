from aletheore.call_edges import build_call_graph
from aletheore.scanner.graph import build_module_graph
from aletheore.static_analysis import annotate_route_reachable_findings
from aletheore.static_analysis.graph_taint_swift import find_swift_graph_sql_candidates


def _repo(tmp_path, handler):
    (tmp_path / "Controller.swift").write_text(handler, encoding="utf-8")
    (tmp_path / "Audit.swift").write_text(
        "class Audit { static let logger = Logger(); static func persist(value: String) { logger.info(value) } }\n",
        encoding="utf-8",
    )
    return tmp_path


def _endpoint():
    return [{
        "file": "Controller.swift", "handler": "Controller.handler", "path": "/login", "framework": "vapor",
    }]


def test_swift_graph_tracks_sensitive_header_to_cross_file_logger_and_cli(tmp_path):
    repo = _repo(
        tmp_path,
        'import Foundation\nstruct Controller { func handler(request: URLRequest) { '
        'let credential = request.allHTTPHeaderFields?["Authorization"] ?? ""; Audit.persist(value: credential) } }\n',
    )
    modules, _module_graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, _endpoint(), repo, build_call_graph(repo, ["swift"]),
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "swift-graph-sensitive-data-in-logs"]
    path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == "swift-graph-sensitive-data-in-logs"]
    assert finding["cwe"] == ["CWE-532"]
    assert path["category"] == "request-input-to-sensitive-data-in-logs"
    assert path["source"]["file"] == "Controller.swift"
    assert path["sink"]["file"] == "Audit.swift"
    assert path["hops"]


def test_swift_graph_tracks_full_vapor_request_body_to_logger(tmp_path):
    repo = _repo(
        tmp_path,
        'import Vapor\nstruct Controller { func handler(req: Request) { '
        'let body = req.content; Audit.persist(value: body) } }\n',
    )
    (tmp_path / "Audit.swift").write_text(
        "class Audit { static let logger = Logger(); static func persist(value: ByteBuffer) { logger.info(value) } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]), _endpoint(),
    )

    assert skipped == []
    assert any(item["rule_id"] == "swift-graph-sensitive-data-in-logs" for item in findings)


def test_swift_graph_keeps_ordinary_search_and_overwritten_secret_quiet(tmp_path):
    repo = _repo(
        tmp_path,
        'import Foundation\nstruct Controller { func handler(request: URLRequest) { '
        'Audit.persist(value: request.url?.query ?? ""); '
        'var token = request.allHTTPHeaderFields?["Authorization"] ?? ""; '
        'token = "[redacted]"; Audit.persist(value: token) } }\n',
    )

    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]), _endpoint(),
    )

    assert skipped == []
    assert not any(item["rule_id"] == "swift-graph-sensitive-data-in-logs" for item in findings)
