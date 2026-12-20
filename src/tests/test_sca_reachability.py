from aletheore.call_edges import CallEdge, CallGraph
from aletheore.sca_reachability import annotate_sca_reachability, _reachable_functions
from aletheore.vulnerabilities import _go_affected_imports


def _finding():
    return {
        "ecosystem": "Go",
        "package": "example.com/vuln",
        "installed_version": "v1.2.3",
        "advisory_id": "GO-2026-1234",
        "go_affected_imports": [{
            "package": "example.com/vuln",
            "path": "example.com/vuln/parser",
            "symbols": ["Parse"],
        }],
    }


def _repo(tmp_path, include_live_call=True):
    (tmp_path / "main.go").write_text(
        'package main\nimport "example.com/vuln/parser"\n'
        "func main() { helper() }\n"
        "func helper() { parser.Parse() }\n"
        + ("func unused() { parser.Parse() }\n" if not include_live_call else ""),
        encoding="utf-8",
    )
    return tmp_path


def _graph():
    return CallGraph(edges={CallEdge(
        caller_file="main.go", caller="main", line=3,
        callee_file="main.go", callee="helper", confidence="resolved", callee_line=4,
    )})


def test_go_osv_symbol_reachability_uses_internal_call_graph(tmp_path):
    repo = _repo(tmp_path)
    result = {"findings": [_finding()]}

    annotate_sca_reachability(result, repo, _graph())

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "reachable"
    assert reachability["calls"] == [{"path": "main.go", "line": 4, "symbol": "Parse"}]


def test_go_symbol_in_unreachable_function_is_reported_without_suppressing_advisory(tmp_path):
    repo = _repo(tmp_path, include_live_call=False)
    (repo / "main.go").write_text(
        'package main\nimport "example.com/vuln/parser"\n'
        "func main() {}\nfunc unused() { parser.Parse() }\n",
        encoding="utf-8",
    )
    result = {"findings": [_finding()]}

    annotate_sca_reachability(result, repo, CallGraph())

    assert result["findings"][0]["reachability"]["status"] == "referenced_unresolved"
    assert result["findings"][0]["advisory_id"] == "GO-2026-1234"


def test_go_symbol_absence_is_distinguished_from_unknown_entrypoint(tmp_path):
    (tmp_path / "main.go").write_text("package main\nfunc main() {}\n", encoding="utf-8")
    result = {"findings": [_finding()]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    assert result["findings"][0]["reachability"]["status"] == "no_static_reference"


def test_go_symbol_absence_is_unknown_for_inferred_package_name(tmp_path):
    (tmp_path / "main.go").write_text(
        'package main\nimport "example.com/vuln/parser"\nfunc main() {}\n',
        encoding="utf-8",
    )
    result = {"findings": [_finding()]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "unknown"
    assert "inferred" in reachability["basis"]


def test_go_symbol_absence_is_unknown_for_dot_imported_affected_package(tmp_path):
    (tmp_path / "main.go").write_text(
        'package main\nimport . "example.com/vuln/parser"\nfunc main() {}\nfunc helper() { Parse() }\n',
        encoding="utf-8",
    )
    result = {"findings": [_finding()]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "unknown"
    assert "inferred or dot-imported" in reachability["basis"]


def test_go_symbol_absence_is_unknown_when_source_was_skipped(tmp_path):
    (tmp_path / "main.go").write_bytes(b"package main\n" + b" " * (2 * 1024 * 1024 + 10))
    result = {"findings": [_finding()]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    assert result["findings"][0]["reachability"]["status"] == "unknown"
    assert result["findings"][0]["reachability_scan_skips"][0]["path"] == "main.go"


def test_sca_reachability_stays_unknown_without_symbol_metadata(tmp_path):
    result = {"findings": [{"ecosystem": "Maven", "package": "example:lib"}]}

    annotate_sca_reachability(result, tmp_path, CallGraph())

    assert result["findings"][0]["reachability"]["status"] == "unknown"


def test_go_advisory_symbols_are_scoped_to_the_exact_affected_module():
    detail = {
        "affected": [
            {
                "package": {"ecosystem": "Go", "name": "example.com/vuln"},
                "ecosystem_specific": {"imports": [{
                    "path": "example.com/vuln/parser", "symbols": ["Parse", 3],
                }]},
            },
            {
                "package": {"ecosystem": "Go", "name": "example.com/other"},
                "ecosystem_specific": {"imports": [{
                    "path": "example.com/other", "symbols": ["Run"],
                }]},
            },
        ]
    }

    assert _go_affected_imports(detail, "example.com/vuln") == [{
        "package": "example.com/vuln",
        "path": "example.com/vuln/parser",
        "symbols": ["Parse"],
        "goos": [],
        "goarch": [],
    }]


def test_go_platform_scoped_symbol_is_conditionally_reachable(tmp_path):
    repo = _repo(tmp_path)
    finding = _finding()
    finding["go_affected_imports"][0]["goos"] = ["linux"]
    result = {"findings": [finding]}

    annotate_sca_reachability(result, repo, _graph())

    reachability = result["findings"][0]["reachability"]
    assert reachability["status"] == "conditionally_reachable"
    assert reachability["platform_constraints"] == [{"goos": ["linux"], "goarch": []}]


def test_only_package_main_and_unique_route_handlers_are_graph_roots():
    functions = [
        {"file": "lib.go", "name": "main", "kind": "function_declaration", "package": "lib"},
        {"file": "web.go", "name": "Service.serve", "kind": "method_declaration", "package": "web"},
        {"file": "web.go", "name": "Other.serve", "kind": "method_declaration", "package": "web"},
    ]

    reached, reason = _reachable_functions(
        CallGraph(), functions, [{"file": "web.go", "handler": "serve", "path": "/"}]
    )

    assert reached == set()
    assert reason.startswith("No Go main or uniquely mapped route handler")
