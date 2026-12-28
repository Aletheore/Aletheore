from dataclasses import replace
from pathlib import Path

import pytest
from tree_sitter import Parser

from aletheore.call_edges import build_call_graph
from aletheore.call_edges.model import CallEdge, CallGraph
from aletheore.endpoints import map_api_endpoints
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION, PHP_LANGUAGE, SWIFT_LANGUAGE, build_module_graph
from aletheore.scip.merge import merge_scip
from aletheore.scip.reader import ROLE_DEFINITION, ROLE_IMPORT
from aletheore.static_analysis import annotate_route_reachable_findings
from aletheore.static_analysis.graph_taint import find_python_graph_sql_candidates
from aletheore.static_analysis.graph_taint_javascript import find_javascript_graph_sql_candidates, _js_functions, _js_is_path_sanitizer, _js_ssrf_sink
from aletheore.static_analysis.graph_taint_java import find_java_graph_sql_candidates, _java_standard_collection_kind
from aletheore.static_analysis.graph_taint_csharp import find_csharp_graph_sql_candidates
from aletheore.static_analysis.graph_taint_go import find_go_graph_sql_candidates, _go_functions
from aletheore.static_analysis.graph_taint_php import find_php_graph_sql_candidates, _php_functions, _php_is_path_sanitizer
from aletheore.static_analysis.graph_taint_ruby import find_ruby_graph_sql_candidates
from aletheore.static_analysis.graph_taint_rust import find_rust_graph_sql_candidates, _rust_functions
from aletheore.static_analysis.graph_taint_kotlin import find_kotlin_graph_sql_candidates, _kotlin_is_path_sanitizer
from aletheore.static_analysis.graph_taint_swift import find_swift_graph_sql_candidates, _parse_source, _swift_functions
from aletheore.static_analysis.graph_taint_c_cpp import (
    filter_proven_c_cpp_sql_findings,
    find_c_cpp_memory_candidates,
    proven_c_cpp_sql_sinks,
)
import aletheore.static_analysis.graph_taint as graph_taint
from tests.scip_fixture import doc, encode_index, occ, sym


def _repo(tmp_path: Path, handler: str, helper: str) -> Path:
    (tmp_path / "app.py").write_text(
        "from db import run_query\n" + handler,
        encoding="utf-8",
    )
    (tmp_path / "db.py").write_text(helper, encoding="utf-8")
    return tmp_path


def _route():
    return [{"file": "app.py", "handler": "handler", "path": "/items"}]


def _assert_route_local_path_dataflow(repo: Path, language: str, endpoint: dict, rule_id: str) -> None:
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    annotate_route_reachable_findings(
        evidence, modules, [endpoint], repo, build_call_graph(repo, [language]),
    )

    finding, = evidence["findings"]
    assert finding["rule_id"] == rule_id
    path, = evidence["dataflow_paths"]
    assert path["category"] == "request-input-to-path-traversal"
    assert path["source"]["file"] == endpoint["file"]
    assert path["sink"]["file"] == endpoint["file"]


def _assert_path_traversal_candidate(findings: list[dict]) -> dict:
    path_findings = [item for item in findings if item.get("cwe") == ["CWE-22"]]
    finding, = path_findings
    assert finding["rule_id"].endswith("path-traversal")
    return finding


def _walk_test_nodes(root):
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.named_children))


def test_internal_graph_taint_follows_request_input_to_cross_file_dynamic_sql(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    item = request.args.get("id")\n    run_query(item)\n',
        'def run_query(value):\n    cursor.execute("SELECT * FROM items WHERE id=" + value)\n',
    )
    graph = build_call_graph(repo)

    findings, skipped = find_python_graph_sql_candidates(repo, graph, _route())

    assert skipped == []
    finding, = findings
    assert finding["tool"] == "aletheore_graph"
    assert finding["evidence_type"] == "internal_graph_taint_candidate"
    assert finding["confidence"] == "LOW" and finding["hint"] is True
    assert finding["flow_source"] == {"file": "app.py", "line": 3}
    assert finding["flow_hops"] == [{"file": "app.py", "line": 4, "callee": "run_query"}]
    assert finding["path"] == "db.py" and finding["line"] == 2


@pytest.mark.parametrize("method,expected", [("warning", True), ("render", False), ("log", False)])
@pytest.mark.parametrize("sanitize,expect_flow", [(False, True), (True, False)])
def test_python_native_graph_follows_request_data_to_cross_file_logger(tmp_path, method, expected, sanitize, expect_flow):
    value = 'value.replace("\\r", "").replace("\\n", "")' if sanitize else "value"
    repo = _repo(
        tmp_path,
        'def handler(request):\n    message = request.args.get("message")\n    run_query(message)\n',
        'def run_query(value):\n    logger.log(value, "fixed")\n'
        if method == "log" else f'def run_query(value):\n    logger.{method}({value})\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    candidates = [item for item in findings if item["rule_id"] == "python-graph-cross-file-header-log-injection"]
    assert bool(candidates) is (expected and expect_flow), (findings, skipped)
    if expected and expect_flow:
        finding, = candidates
        assert finding["cwe"] == ["CWE-117"]
        assert finding["flow_source"]["file"] == "app.py"
        assert finding["flow_hops"]


@pytest.mark.parametrize("method", ["set", "add"])
@pytest.mark.parametrize("sanitize,expected", [(False, True), (True, False)])
def test_python_native_graph_follows_request_data_to_cross_file_response_header(
    tmp_path, method, sanitize, expected,
):
    value = 'value.replace("\\r", "").replace("\\n", "")' if sanitize else "value"
    repo = _repo(
        tmp_path,
        'def handler(request):\n    value = request.args.get("message")\n    run_query(value)\n',
        f'def run_query(value):\n    response.headers.{method}("X-Message", {value})\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    candidates = [
        item for item in findings
        if item["rule_id"] == "python-graph-cross-file-header-log-injection"
    ]
    assert bool(candidates) is expected, (findings, skipped)
    if expected:
        finding, = candidates
        assert finding["cwe"] == ["CWE-113"]
        assert finding["flow_source"]["file"] == "app.py"
        assert finding["flow_hops"]


@pytest.mark.parametrize(
    ("origin_value", "credentials", "include_credentials", "expected"),
    [
        ('request.headers.get("Origin")', '"true"', True, True),
        ('request.headers["origin"]', "True", True, True),
        ('"https://trusted.example"', '"true"', True, False),
        ('request.headers.get("Origin")', '"false"', True, False),
        ('request.args.get("origin")', '"true"', True, False),
        ('request.headers.get("Origin")', '"true"', False, False),
    ],
)
def test_python_native_graph_detects_only_credentialed_cors_origin_reflection(
    tmp_path, origin_value, credentials, include_credentials, expected,
):
    handler = (
        "def handler(request):\n"
        "    response = {}\n"
        f'    response["Access-Control-Allow-Origin"] = {origin_value}\n'
        + (f'    response["Access-Control-Allow-Credentials"] = {credentials}\n' if include_credentials else "")
    )
    repo = _repo(tmp_path, handler, "")

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    cors = [item for item in findings if item["rule_id"] == "python-graph-cors-origin-reflection"]
    assert bool(cors) is expected
    if expected:
        assert cors[0]["cwe"] == ["CWE-942"]
        assert cors[0]["flow_source"] == {"file": "app.py", "line": 4}
        assert cors[0]["flow_hops"] == []


@pytest.mark.parametrize(
    ("guard_body", "expected_status"),
    [
        (
            '    if origin not in {"https://trusted.example", "https://app.example"}:\n'
            '        return {}\n',
            "proven",
        ),
        (
            '    if origin in {"https://trusted.example", "https://app.example"}:\n'
            '        note = "allowed"\n',
            "unguarded",
        ),
    ],
)
def test_python_cors_origin_allowlist_proof_requires_a_dominating_check(
    tmp_path, guard_body, expected_status,
):
    handler = (
        'def handler(request):\n'
        '    origin = request.headers.get("Origin")\n'
        + guard_body
        + '    response = {}\n'
        + '    response["Access-Control-Allow-Origin"] = origin\n'
        + '    response["Access-Control-Allow-Credentials"] = "true"\n'
        + '    return response\n'
    )
    repo = _repo(
        tmp_path,
        handler,
        "",
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    cors, = [item for item in findings if item["rule_id"] == "python-graph-cors-origin-reflection"]
    assert cors["guard"]["sink_class"] == "cors_origin"
    assert cors["guard"]["status"] == expected_status, cors["guard"]
    if expected_status == "proven":
        assert any(check["kind"] == "allowlist" and check["dominates_sink"] == "yes" for check in cors["guard"]["checks"])


def test_python_cors_candidate_requires_credentials_on_same_response(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n'
        '    response = {}\n'
        '    other = {}\n'
        '    response["Access-Control-Allow-Origin"] = request.headers.get("Origin")\n'
        '    other["Access-Control-Allow-Credentials"] = "true"\n',
        "",
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    assert not any(item["rule_id"] == "python-graph-cors-origin-reflection" for item in findings)


@pytest.mark.parametrize(
    "origin_source,overwrite,expected",
    [
        ('request.headers.get("Origin")', "", True),
        ('request.args.get("origin")', "", False),
        ('request.headers.get("Origin")', '    origin = "https://trusted.example"\n', False),
        ('request.headers.get("Origin")', '    if condition:\n        origin = "https://trusted.example"\n', True),
        ('"https://trusted.example"', '    if condition:\n        origin = request.headers.get("Origin")\n', True),
    ],
)
def test_python_cors_reflection_tracks_local_origin_alias_and_overwrite(
    tmp_path, origin_source, overwrite, expected,
):
    repo = _repo(
        tmp_path,
        "def handler(request):\n"
        f"    origin = {origin_source}\n"
        + overwrite
        + '    response = {}\n'
        + '    response["Access-Control-Allow-Origin"] = origin\n'
        + '    response["Access-Control-Allow-Credentials"] = "true"\n',
        "",
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    assert any(item["rule_id"] == "python-graph-cors-origin-reflection" for item in findings) is expected


@pytest.mark.parametrize(
    "origin_expression,expected",
    [
        ('request.headers.get("Origin")', True),
        ('request.args.get("origin")', False),
    ],
)
def test_python_cors_origin_alias_flows_through_resolved_helper(tmp_path, origin_expression, expected):
    repo = tmp_path
    (repo / "app.py").write_text(
        "from cors import set_cors\n"
        "def handler(request, response):\n"
        f"    origin = {origin_expression}\n"
        "    set_cors(response, origin)\n",
        encoding="utf-8",
    )
    (repo / "cors.py").write_text(
        "def set_cors(response, origin):\n"
        '    response["Access-Control-Allow-Origin"] = origin\n'
        '    response["Access-Control-Allow-Credentials"] = "true"\n',
        encoding="utf-8",
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    assert any(item["rule_id"] == "python-graph-cors-origin-reflection" for item in findings) is expected


@pytest.mark.parametrize(
    "returned_expression,expected",
    [
        ('request.headers.get("Origin")', True),
        ('request.args.get("origin")', False),
    ],
)
def test_python_cors_origin_provenance_flows_through_resolved_helper_return(
    tmp_path, returned_expression, expected,
):
    repo = tmp_path
    (repo / "app.py").write_text(
        "from cors import get_origin\n"
        "def handler(request):\n"
        "    origin = get_origin(request)\n"
        "    response = {}\n"
        '    response["Access-Control-Allow-Origin"] = origin\n'
        '    response["Access-Control-Allow-Credentials"] = "true"\n',
        encoding="utf-8",
    )
    (repo / "cors.py").write_text(
        "def get_origin(request):\n"
        f"    return {returned_expression}\n",
        encoding="utf-8",
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    assert any(item["rule_id"] == "python-graph-cors-origin-reflection" for item in findings) is expected


def test_python_cors_reflection_is_mapped_to_cli_dataflow(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n'
        '    response = {}\n'
        '    response["Access-Control-Allow-Origin"] = request.headers.get("Origin")\n'
        '    response["Access-Control-Allow-Credentials"] = "true"\n',
        "",
    )
    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(result, [], _route(), repo, build_call_graph(repo))

    finding, = [item for item in result["findings"] if item["rule_id"] == "python-graph-cors-origin-reflection"]
    path, = [item for item in result["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "request-input-to-cors-origin-reflection"
    assert path["source"] == {"file": "app.py", "line": 4}
    assert path["sink"] == {"file": "app.py", "line": 4}


@pytest.mark.parametrize("target", ['response.headers["X-Message"]', 'response["X-Message"]'])
@pytest.mark.parametrize("sanitize,expected", [(False, True), (True, False)])
def test_python_native_graph_follows_request_data_to_cross_file_header_assignment(
    tmp_path, target, sanitize, expected,
):
    value = 'value.replace("\\r", "").replace("\\n", "")' if sanitize else "value"
    repo = _repo(
        tmp_path,
        'def handler(request):\n    value = request.args.get("message")\n    run_query(value)\n',
        f'def run_query(value):\n    {target} = {value}\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    candidates = [
        item for item in findings
        if item["rule_id"] == "python-graph-cross-file-header-log-injection"
    ]
    assert bool(candidates) is expected, (findings, skipped)
    if expected:
        finding, = candidates
        assert finding["cwe"] == ["CWE-113"]
        assert finding["flow_source"]["file"] == "app.py"
        assert finding["flow_hops"]


def test_python_native_graph_does_not_treat_arbitrary_mapping_as_response_header(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    value = request.args.get("message")\n    run_query(value)\n',
        'def run_query(value):\n    config["X-Message"] = value\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    assert not any(
        item["rule_id"] == "python-graph-cross-file-header-log-injection"
        for item in findings
    )


@pytest.mark.parametrize("call", ["logger.log(20, value)", "logger.log(level=20, msg=value)"])
def test_python_native_graph_tracks_log_message_but_not_level(tmp_path, call):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    message = request.args.get("message")\n    run_query(message)\n',
        f'def run_query(value):\n    {call}\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    finding, = [
        item for item in findings
        if item["rule_id"] == "python-graph-cross-file-header-log-injection"
    ]
    assert finding["flow_source"]["file"] == "app.py"


def test_python_native_header_log_flow_reaches_cli_dataflow_output(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    message = request.args.get("message")\n    run_query(message)\n',
        'def run_query(value):\n    logger.warning(value)\n',
    )
    modules, _module_graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, _route(), repo, build_call_graph(repo),
    )

    finding, = [
        item for item in evidence["findings"]
        if item["rule_id"] == "python-graph-cross-file-header-log-injection"
    ]
    path, = [
        item for item in evidence["dataflow_paths"]
        if item["rule_id"] == "python-graph-cross-file-header-log-injection"
    ]
    assert finding["confidence"] == "MEDIUM"
    assert finding["route_taint_candidate"] is True
    assert path["category"] == "request-input-to-header-log-injection"
    assert path["source"]["file"] == "app.py"
    assert path["sink"]["file"] == "db.py"
    assert path["hops"]


def test_python_graph_taint_follows_helper_return_to_route_local_sql_sink(tmp_path):
    (tmp_path / "app.py").write_text(
        "from input_values import read_value\n"
        'def handler(request):\n    item_id = read_value(request)\n'
        '    cursor.execute("SELECT * FROM items WHERE id=" + item_id)\n', encoding="utf-8",
    )
    (tmp_path / "input_values.py").write_text(
        'def read_value(request):\n    return request.args.get("id")\n', encoding="utf-8",
    )

    findings, skipped = find_python_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path), _route(),
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "python-graph-cross-file-sql-injection"]
    assert finding["flow_source"]["file"] == "input_values.py"
    assert finding["flow_hops"] == [{"file": "app.py", "line": 3, "callee": "read_value"}]
    assert finding["path"] == "app.py"


def test_internal_graph_taint_analyzes_python_source_over_previous_byte_cap(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("id"))\n',
        '# large source padding\n' * 115_000
        + '\ndef run_query(value):\n    cursor.execute("SELECT * FROM items WHERE id=" + value)\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "python-graph-cross-file-sql-injection"
    assert finding["path"] == "db.py"


def test_internal_graph_taint_follows_request_input_to_cross_file_http_url(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("url"))\n',
        'import requests\ndef run_query(url):\n    return requests.get(url, timeout=3)\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "python-graph-cross-file-ssrf"
    assert finding["cwe"] == ["CWE-918"]
    assert finding["flow_source"] == {"file": "app.py", "line": 3}
    assert finding["flow_hops"] == [{"file": "app.py", "line": 3, "callee": "run_query"}]
    assert finding["path"] == "db.py" and finding["line"] == 3


def test_internal_graph_taint_keeps_fixed_outbound_http_url_quiet(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("url"))\n',
        'import requests\ndef run_query(_url):\n    return requests.get("https://api.example.test/status", timeout=3)\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert findings == []
    assert skipped == []


def test_python_graph_taint_follows_route_input_to_cross_file_file_open(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("name"))\n',
        'def run_query(name):\n    with open("/srv/items/" + name) as handle:\n        return handle.read()\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "python-graph-cross-file-path-traversal"]
    assert finding["cwe"] == ["CWE-22"]
    assert finding["flow_hops"] == [{"file": "app.py", "line": 3, "callee": "run_query"}]
    assert finding["path"] == "db.py" and finding["line"] == 2


def test_python_graph_reports_route_local_request_path_to_file_open_in_cli_dataflow(tmp_path):
    (tmp_path / "app.py").write_text(
        'def handler(request):\n    return open(request.args.get("path")).read()\n',
        encoding="utf-8",
    )
    endpoint = {"file": "app.py", "handler": "handler", "path": "/files/<path:path>"}
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, [endpoint], tmp_path, build_call_graph(tmp_path, ["python"]),
    )

    finding, = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-22"]]
    assert finding["rule_id"] == "python-graph-route-path-traversal"
    path, = evidence["dataflow_paths"]
    assert path["category"] == "request-input-to-path-traversal"
    assert path["source"]["file"] == "app.py" and path["sink"]["file"] == "app.py"


def test_python_graph_keeps_route_local_resolved_commonpath_guard_quiet(tmp_path):
    (tmp_path / "app.py").write_text(
        'import os\n'
        'def handler(request):\n'
        '    root = os.path.realpath("/srv/items")\n'
        '    candidate = os.path.realpath(request.args.get("path"))\n'
        '    if os.path.commonpath([root, candidate]) == root:\n'
        '        return open(candidate).read()\n',
        encoding="utf-8",
    )
    endpoint = {"file": "app.py", "handler": "handler", "path": "/files/<path:path>"}
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, [endpoint], tmp_path, build_call_graph(tmp_path, ["python"]),
    )

    assert not any(item.get("cwe") == ["CWE-22"] for item in evidence["findings"])


def test_python_graph_taint_keeps_safe_join_path_quiet(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("name"))\n',
        'from werkzeug.utils import safe_join\n'
        'def run_query(name):\n    path = safe_join("/srv/items", name)\n    with open(path) as handle:\n        return handle.read()\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert findings == []
    assert skipped == []


def test_python_graph_taint_does_not_trust_local_safe_join_name(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("name"))\n',
        'def safe_join(root, value):\n    return value\n'
        'def run_query(name):\n'
        '    path = safe_join("/srv/items", name)\n'
        '    return open(path).read()\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    finding, = findings
    assert finding["rule_id"] == "python-graph-cross-file-path-traversal"
    assert skipped == []


def test_python_graph_taint_does_not_trust_safe_join_overridden_after_import(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("name"))\n',
        'from werkzeug.utils import safe_join\n'
        'def safe_join(root, value):\n    return value\n'
        'def run_query(name):\n'
        '    path = safe_join("/srv/items", name)\n'
        '    return open(path).read()\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    finding, = findings
    assert finding["rule_id"] == "python-graph-cross-file-path-traversal"
    assert skipped == []


def test_python_graph_taint_keeps_cross_file_safe_join_return_quiet(tmp_path):
    repo = _repo(
        tmp_path,
        'from db import normalize\n'
        'def handler(request):\n    run_query(normalize(request.args.get("name")))\n',
        'from werkzeug.utils import safe_join\n'
        'def normalize(name):\n    return safe_join("/srv/items", name)\n'
        'def run_query(name):\n    return open(name).read()\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert findings == []
    assert skipped == []


def test_python_graph_taint_keeps_aliased_django_safe_join_quiet(tmp_path):
    repo = _repo(
        tmp_path,
        'from db import run_query\n'
        'def handler(request):\n    run_query(request.GET.get("name"))\n',
        'from django.utils._os import safe_join as contained_path\n'
        'def run_query(name):\n'
        '    path = contained_path("/srv/items", name)\n'
        '    return open(path).read()\n',
    )
    endpoints = [{"file": "app.py", "handler": "handler", "path": "/items", "framework": "django"}]

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), endpoints)

    assert findings == []
    assert skipped == []


def test_python_graph_taint_keeps_mixed_cross_file_path_return_tainted(tmp_path):
    repo = _repo(
        tmp_path,
        'from db import normalize\n'
        'def handler(request):\n    run_query(normalize(request.args.get("name"), True))\n',
        'from werkzeug.utils import safe_join\n'
        'def normalize(name, trusted):\n'
        '    if trusted:\n        return safe_join("/srv/items", name)\n'
        '    return name\n'
        'def run_query(name):\n    return open(name).read()\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    finding, = [item for item in findings if item["rule_id"] == "python-graph-cross-file-path-traversal"]
    assert finding["path"] == "db.py"
    assert skipped == []


def test_python_graph_taint_keeps_resolved_relative_to_guard_quiet(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("name"))\n',
        'from pathlib import Path\n'
        'def run_query(name):\n'
        '    root = Path("/srv/items").resolve()\n'
        '    candidate = (root / name).resolve()\n'
        '    if candidate.is_relative_to(root):\n'
        '        return open(candidate).read()\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert findings == []
    assert skipped == []


def test_python_graph_taint_keeps_resolved_relative_to_try_guard_quiet(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("name"))\n',
        'from pathlib import Path\n'
        'def run_query(name):\n'
        '    root = Path("/srv/items").resolve()\n'
        '    candidate = (root / name).resolve()\n'
        '    try:\n'
        '        candidate.relative_to(root)\n'
        '    except ValueError:\n'
        '        return None\n'
        '    return open(candidate).read()\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert findings == []
    assert skipped == []


@pytest.mark.parametrize(
    ("validation", "expected"),
    [
        ("candidate.relative_to(root)", False),
        (
            'root = Path(request.args.get("root")).resolve()\n    candidate.relative_to(root)',
            True,
        ),
        (
            "candidate.relative_to(root)\n    candidate = Path(request.args.get(\"other\")).resolve()",
            True,
        ),
        (
            "if request.args.get(\"check\"):\n        candidate.relative_to(root)",
            True,
        ),
    ],
)
def test_python_graph_relative_to_exception_proof_respects_dominance_and_overwrites(
    tmp_path, validation, expected,
):
    (tmp_path / "app.py").write_text(
        "from pathlib import Path\n"
        "def handler(request):\n"
        '    root = Path("/srv/items").resolve()\n'
        '    candidate = (root / request.args.get("path")).resolve()\n'
        + "    " + validation.replace("\n", "\n    ") + "\n"
        + "    return open(candidate).read()\n",
        encoding="utf-8",
    )
    findings, skipped = find_python_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["python"]),
        [{"file": "app.py", "handler": "handler", "path": "/files/{path}"}],
    )

    path_findings = [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert bool(path_findings) is expected
    assert skipped == []


@pytest.mark.parametrize(
    "operation",
    [
        'os.remove(name)',
        'os.unlink(name)',
        'os.mkdir(name)',
        'os.open(name, os.O_RDONLY)',
        'Path(name).open().read()',
    ],
)
def test_python_graph_reports_request_paths_at_os_and_path_open_sinks(tmp_path, operation):
    (tmp_path / "app.py").write_text(
        "import os\n"
        "from pathlib import Path\n"
        "def handler(request):\n"
        '    name = request.args.get("name")\n'
        f"    return {operation}\n",
        encoding="utf-8",
    )

    findings, skipped = find_python_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["python"]),
        [{"file": "app.py", "handler": "handler", "path": "/files/{name}"}],
    )

    path_findings = [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert len(path_findings) == 1
    assert path_findings[0]["path"] == "app.py"
    assert skipped == []


@pytest.mark.parametrize("operation", ["os.remove(candidate)", "candidate.open().read()"])
def test_python_graph_path_containment_stays_quiet_for_os_and_path_open(tmp_path, operation):
    (tmp_path / "app.py").write_text(
        "import os\n"
        "from pathlib import Path\n"
        "def handler(request):\n"
        '    root = Path("/srv/items").resolve()\n'
        '    candidate = (root / request.args.get("name")).resolve()\n'
        "    if candidate.is_relative_to(root):\n"
        f"        return {operation}\n",
        encoding="utf-8",
    )

    findings, skipped = find_python_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["python"]),
        [{"file": "app.py", "handler": "handler", "path": "/files/{name}"}],
    )

    assert not [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert skipped == []


@pytest.mark.parametrize(
    ("imports", "operation"),
    [
        ("from os import remove as delete_path\n", 'delete_path(name)'),
        ("import os as filesystem\n", 'filesystem.unlink(name)'),
        ("from builtins import open as file_open\n", 'file_open(name).read()'),
    ],
)
def test_python_graph_path_flow_resolves_standard_library_import_aliases(tmp_path, imports, operation):
    (tmp_path / "app.py").write_text(
        imports
        + "def handler(request):\n"
        + '    name = request.args.get("name")\n'
        + f"    return {operation}\n",
        encoding="utf-8",
    )

    findings, skipped = find_python_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["python"]),
        [{"file": "app.py", "handler": "handler", "path": "/files/{name}"}],
    )

    assert len([item for item in findings if item.get("cwe") == ["CWE-22"]]) == 1
    assert skipped == []


def test_python_graph_path_flow_keeps_import_aliased_os_sink_quiet_after_containment(tmp_path):
    (tmp_path / "app.py").write_text(
        "import os as filesystem\n"
        "from pathlib import Path\n"
        "def handler(request):\n"
        '    root = Path("/srv/items").resolve()\n'
        '    candidate = (root / request.args.get("name")).resolve()\n'
        "    if candidate.is_relative_to(root):\n"
        "        filesystem.remove(candidate)\n",
        encoding="utf-8",
    )

    findings, skipped = find_python_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["python"]),
        [{"file": "app.py", "handler": "handler", "path": "/files/{name}"}],
    )

    assert not [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert skipped == []


def test_python_graph_path_flow_does_not_rewrite_shadowed_import_alias(tmp_path):
    (tmp_path / "app.py").write_text(
        "from os import remove as delete_path\n"
        "def handler(request):\n"
        '    name = request.args.get("name")\n'
        "    delete_path = lambda value: print(value)\n"
        "    return delete_path(name)\n",
        encoding="utf-8",
    )

    findings, skipped = find_python_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["python"]),
        [{"file": "app.py", "handler": "handler", "path": "/files/{name}"}],
    )

    assert not [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert skipped == []



@pytest.mark.parametrize(
    ("trailing_statement", "expected_ssrf"),
    [
        ("fetch = custom_fetch\n", False),
        ("client.fetch = custom_fetch\n", True),
        ("cache[fetch] = custom_fetch\n", True),
        ("for fetch in callbacks:\n        pass\n", False),
        ("with context as fetch:\n        pass\n", False),
        ("from custom_client import fetch\n", False),
    ],
)
def test_python_graph_import_alias_uses_python_local_binding_targets(
    tmp_path, trailing_statement, expected_ssrf,
):
    (tmp_path / "app.py").write_text(
        "from client import dispatch\n"
        "def handler(request):\n"
        '    value = request.args.get("url")\n'
        "    return dispatch(value)\n",
        encoding="utf-8",
    )
    (tmp_path / "client.py").write_text(
        "from requests import get as fetch\n"
        "def dispatch(value):\n"
        "    fetch(value)\n"
        f"    {trailing_statement}",
        encoding="utf-8",
    )

    findings, skipped = find_python_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["python"]),
        [{"file": "app.py", "handler": "handler", "path": "/fetch"}],
    )

    ssrf = [item for item in findings if item.get("cwe") == ["CWE-918"]]
    assert bool(ssrf) is expected_ssrf
    assert skipped == []


@pytest.mark.parametrize(
    ("imports", "unsafe_call", "safe_call", "cwe"),
    [
        (
            "from requests import get as fetch\n",
            "fetch(value)",
            "fetch('https://service.example/health')",
            "CWE-918",
        ),
        (
            "import httpx as outbound\n",
            "outbound.get(value)",
            "outbound.get('https://service.example/health')",
            "CWE-918",
        ),
        (
            "from os import system as execute\n",
            "execute(value)",
            "execute('echo fixed')",
            "CWE-78",
        ),
        (
            "from subprocess import run as execute\n",
            "execute(value, shell=True)",
            "execute([value], shell=False)",
            "CWE-78",
        ),
    ],
)
def test_python_graph_taint_resolves_import_aliases_for_ssrf_and_command_sinks(
    tmp_path, imports, unsafe_call, safe_call, cwe,
):
    (tmp_path / "app.py").write_text(
        "from client import dispatch\n"
        "def handler(request):\n"
        + '    value = request.args.get("value")\n'
        + "    return dispatch(value)\n",
        encoding="utf-8",
    )
    (tmp_path / "client.py").write_text(
        imports + "def dispatch(value):\n" + f"    return {unsafe_call}\n",
        encoding="utf-8",
    )
    findings, skipped = find_python_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["python"]),
        [{"file": "app.py", "handler": "handler", "path": "/run"}],
    )
    assert len([item for item in findings if item.get("cwe") == [cwe]]) == 1
    assert skipped == []

    (tmp_path / "client.py").write_text(
        imports + "def dispatch(value):\n" + f"    return {safe_call}\n",
        encoding="utf-8",
    )
    safe_findings, safe_skipped = find_python_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["python"]),
        [{"file": "app.py", "handler": "handler", "path": "/run"}],
    )
    assert not [item for item in safe_findings if item.get("cwe") == [cwe]]
    assert safe_skipped == []


def test_python_graph_taint_keeps_relative_to_try_guard_alert_when_exception_is_ignored(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("name"))\n',
        'from pathlib import Path\n'
        'def run_query(name):\n'
        '    root = Path("/srv/items").resolve()\n'
        '    candidate = (root / name).resolve()\n'
        '    try:\n'
        '        candidate.relative_to(root)\n'
        '    except ValueError:\n'
        '        pass\n'
        '    return open(candidate).read()\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    finding, = findings
    assert finding["rule_id"] == "python-graph-cross-file-path-traversal"
    assert skipped == []


def test_python_graph_taint_keeps_relative_to_try_guard_alert_after_path_overwrite(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("name"))\n',
        'from pathlib import Path\n'
        'def run_query(name):\n'
        '    root = Path("/srv/items").resolve()\n'
        '    candidate = (root / name).resolve()\n'
        '    try:\n'
        '        candidate.relative_to(root)\n'
        '    except ValueError:\n'
        '        return None\n'
        '    candidate = Path(name)\n'
        '    return open(candidate).read()\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    finding, = findings
    assert finding["rule_id"] == "python-graph-cross-file-path-traversal"
    assert skipped == []


def test_python_graph_taint_keeps_inline_relative_to_alert_with_request_controlled_root(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n'
        '    run_query(request.args.get("root"), request.args.get("name"))\n',
        'from pathlib import Path\n'
        'def run_query(root, name):\n'
        '    candidate = Path(name).resolve().relative_to(Path(root).resolve())\n'
        '    return open(candidate).read()\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    finding, = findings
    assert finding["rule_id"] == "python-graph-cross-file-path-traversal"
    assert skipped == []


def test_python_graph_taint_keeps_inline_relative_to_quiet_with_fixed_root(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("name"))\n',
        'from pathlib import Path\n'
        'def run_query(name):\n'
        '    candidate = Path("/srv/items", name).resolve().relative_to(Path("/srv/items").resolve())\n'
        '    return open(candidate).read()\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert findings == []
    assert skipped == []


def test_python_graph_taint_does_not_reuse_stale_resolved_root_after_overwrite(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("name"))\n',
        'from pathlib import Path\n'
        'def run_query(name):\n'
        '    root = Path("/srv/items").resolve()\n'
        '    root = Path("/srv/items")\n'
        '    candidate = Path(name).resolve().relative_to(root)\n'
        '    return open(candidate).read()\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    finding, = findings
    assert finding["rule_id"] == "python-graph-cross-file-path-traversal"
    assert skipped == []


def test_python_graph_taint_keeps_relative_to_guard_alert_after_augmented_path_write(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("name"))\n',
        'from pathlib import Path\n'
        'def run_query(name):\n'
        '    root = Path("/srv/items").resolve()\n'
        '    candidate = (root / name).resolve()\n'
        '    try:\n'
        '        candidate.relative_to(root)\n'
        '    except ValueError:\n'
        '        return None\n'
        '    candidate /= name\n'
        '    return open(candidate).read()\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    finding, = findings
    assert finding["rule_id"] == "python-graph-cross-file-path-traversal"
    assert skipped == []


def test_python_graph_taint_keeps_realpath_commonpath_guard_quiet(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("name"))\n',
        'import os\n'
        'def run_query(name):\n'
        '    root = os.path.realpath("/srv/items")\n'
        '    candidate = os.path.realpath(name)\n'
        '    if os.path.commonpath([root, candidate]) == root:\n'
        '        return open(candidate).read()\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert findings == []
    assert skipped == []


def test_python_graph_taint_does_not_trust_request_controlled_commonpath_root(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("root"), request.args.get("name"))\n',
        'import os\n'
        'def run_query(requested_root, name):\n'
        '    root = os.path.realpath("/srv/items")\n'
        '    root = os.path.realpath(requested_root)\n'
        '    candidate = os.path.realpath(name)\n'
        '    if os.path.commonpath([root, candidate]) == root:\n'
        '        return open(candidate).read()\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    finding, = [item for item in findings if item["rule_id"] == "python-graph-cross-file-path-traversal"]
    assert finding["path"] == "db.py"
    assert skipped == []


def test_python_graph_taint_does_not_trust_conditionally_overwritten_root(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("root"), request.args.get("name"))\n',
        'import os\n'
        'def run_query(requested_root, name):\n'
        '    root = os.path.realpath(requested_root)\n'
        '    if name:\n'
        '        root = os.path.realpath("/srv/items")\n'
        '    candidate = os.path.realpath(name)\n'
        '    if os.path.commonpath([root, candidate]) == root:\n'
        '        return open(candidate).read()\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    finding, = [item for item in findings if item["rule_id"] == "python-graph-cross-file-path-traversal"]
    assert finding["path"] == "db.py"
    assert skipped == []


@pytest.mark.parametrize("condition", [
    'os.path.commonpath([root, candidate]) != root',
    'os.path.commonpath([root, candidate]) == root or candidate == "/public"',
    'not os.path.commonpath([root, candidate]) == root',
])
def test_python_graph_taint_does_not_treat_non_proving_branch_as_containment(tmp_path, condition):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("name"))\n',
        'import os\n'
        'def run_query(name):\n'
        '    root = os.path.realpath("/srv/items")\n'
        '    candidate = os.path.realpath(name)\n'
        f'    if {condition}:\n'
        '        return open(candidate).read()\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    finding, = [item for item in findings if item["rule_id"] == "python-graph-cross-file-path-traversal"]
    assert finding["path"] == "db.py"
    assert skipped == []


def test_python_graph_taint_does_not_trust_unresolved_commonpath_check(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("name"))\n',
        'import os\n'
        'def run_query(name):\n'
        '    if os.path.commonpath(["/srv/items", name]) == "/srv/items":\n'
        '        return open(name).read()\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    finding, = findings
    assert finding["rule_id"] == "python-graph-cross-file-path-traversal"
    assert skipped == []


def test_python_graph_taint_keeps_original_path_alert_after_realpath_check(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("name"))\n',
        'import os\n'
        'def run_query(name):\n'
        '    root = os.path.realpath("/srv/items")\n'
        '    candidate = os.path.realpath(name)\n'
        '    if os.path.commonpath([root, candidate]) == root:\n'
        '        return open(name).read()\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    finding, = findings
    assert finding["rule_id"] == "python-graph-cross-file-path-traversal"
    assert skipped == []


def test_python_graph_taint_does_not_suppress_raw_open_after_inline_realpath_check(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("name"))\n',
        'import os\n'
        'def run_query(name):\n'
        '    root = os.path.realpath("/srv/items")\n'
        '    if os.path.commonpath([root, os.path.realpath(name)]) == root:\n'
        '        return open(name).read()\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    finding, = findings
    assert finding["rule_id"] == "python-graph-cross-file-path-traversal"
    assert skipped == []


def test_internal_graph_taint_seeds_fastapi_query_handler_parameter(tmp_path):
    (tmp_path / "app.py").write_text(
        "from fastapi import FastAPI, Query\nfrom db import run_query\n"
        "app = FastAPI()\n@app.get('/items')\n"
        "def handler(item: str = Query(...)):\n    run_query(item)\n",
        encoding="utf-8",
    )
    (tmp_path / "db.py").write_text(
        'def run_query(value):\n    cursor.execute("SELECT * FROM items WHERE id=" + value)\n',
        encoding="utf-8",
    )
    endpoint = [{"file": "app.py", "handler": "handler", "path": "/items", "framework": "fastapi"}]

    findings, skipped = find_python_graph_sql_candidates(tmp_path, build_call_graph(tmp_path), endpoint)

    assert skipped == []
    finding, = findings
    assert finding["flow_source"] == {"file": "app.py", "line": 5}
    assert finding["path"] == "db.py" and finding["line"] == 2


def test_internal_graph_taint_seeds_implicit_fastapi_scalar_query_parameter(tmp_path):
    (tmp_path / "app.py").write_text(
        "from fastapi import FastAPI\nfrom db import run_query\n"
        "app = FastAPI()\n@app.get('/items')\n"
        "def handler(item: str):\n    run_query(item)\n",
        encoding="utf-8",
    )
    (tmp_path / "db.py").write_text(
        'def run_query(value):\n    cursor.execute("SELECT * FROM items WHERE id=" + value)\n',
        encoding="utf-8",
    )
    endpoint = [{"file": "app.py", "handler": "handler", "path": "/items", "framework": "fastapi"}]

    findings, skipped = find_python_graph_sql_candidates(tmp_path, build_call_graph(tmp_path), endpoint)

    assert [finding["rule_id"] for finding in findings] == ["python-graph-cross-file-sql-injection"]
    assert skipped == []


def test_internal_graph_taint_does_not_seed_fastapi_dependency_parameter(tmp_path):
    (tmp_path / "app.py").write_text(
        "from fastapi import Depends, FastAPI\nfrom db import run_query\n"
        "app = FastAPI()\n@app.get('/items')\n"
        "def handler(item: str = Depends(load_internal_item)):\n    run_query(item)\n",
        encoding="utf-8",
    )
    (tmp_path / "db.py").write_text(
        'def run_query(value):\n    cursor.execute("SELECT * FROM items WHERE id=" + value)\n',
        encoding="utf-8",
    )
    endpoint = [{"file": "app.py", "handler": "handler", "path": "/items", "framework": "fastapi"}]

    findings, skipped = find_python_graph_sql_candidates(tmp_path, build_call_graph(tmp_path), endpoint)

    assert findings == []
    assert skipped == []


@pytest.mark.parametrize(
    ("parameter", "expected_rule"),
    [
        ("url: str", "python-graph-cross-file-ssrf"),
        ("url: str = Depends(internal_url)", None),
    ],
)
def test_fastapi_parameter_source_reaches_ssrf_but_not_dependency_value(tmp_path, parameter, expected_rule):
    (tmp_path / "app.py").write_text(
        "from fastapi import Depends, FastAPI\nfrom helper import fetch_url\n"
        "app = FastAPI()\n@app.get('/proxy')\n"
        f"def handler({parameter}):\n    return fetch_url(url)\n",
        encoding="utf-8",
    )
    (tmp_path / "helper.py").write_text(
        "import requests\ndef fetch_url(url):\n    return requests.get(url)\n",
        encoding="utf-8",
    )
    endpoints = [{"file": "app.py", "handler": "handler", "path": "/proxy", "framework": "fastapi"}]

    findings, skipped = find_python_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path), endpoints
    )

    assert skipped == []
    assert [finding["rule_id"] for finding in findings] == ([expected_rule] if expected_rule else [])


@pytest.mark.parametrize(
    ("handler_source", "route_path", "framework"),
    [
        (
            "from flask import Flask\napp = Flask(__name__)\n"
            "@app.get('/files/<path:name>')\ndef handler(name):\n    return read_file(name)\n",
            "/files/<path:name>",
            "flask",
        ),
        (
            "from fastapi import FastAPI, Path\napp = FastAPI()\n"
            "@app.get('/files/{name}')\ndef handler(name: str = Path(...)):\n    return read_file(name)\n",
            "/files/{name}",
            "fastapi",
        ),
    ],
)
def test_framework_path_parameter_reaches_cross_file_file_read(
    tmp_path, handler_source, route_path, framework
):
    (tmp_path / "app.py").write_text(
        "from files import read_file\n" + handler_source,
        encoding="utf-8",
    )
    (tmp_path / "files.py").write_text(
        "def read_file(name):\n    return open(name, encoding='utf-8').read()\n",
        encoding="utf-8",
    )
    endpoints = [{"file": "app.py", "handler": "handler", "path": route_path, "framework": framework}]

    findings, skipped = find_python_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path), endpoints
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "python-graph-cross-file-path-traversal"]
    assert finding["flow_source"]["file"] == "app.py"
    assert finding["path"] == "files.py"


def test_internal_graph_taint_transfers_django_request_object_to_helper(tmp_path):
    (tmp_path / "app.py").write_text(
        "from django.urls import path\nfrom db import run_query\n"
        "def handler(request):\n    run_query(request)\n"
        "urlpatterns = [path('items/', handler)]\n",
        encoding="utf-8",
    )
    (tmp_path / "db.py").write_text(
        'def run_query(req):\n    cursor.execute("SELECT * FROM items WHERE id=" + req.GET["id"])\n',
        encoding="utf-8",
    )
    endpoint = [{"file": "app.py", "handler": "handler", "path": "/items", "framework": "django"}]

    findings, skipped = find_python_graph_sql_candidates(tmp_path, build_call_graph(tmp_path), endpoint)

    assert [finding["rule_id"] for finding in findings] == ["python-graph-cross-file-sql-injection"]
    assert skipped == []


@pytest.mark.parametrize(
    ("source", "path", "framework"),
    [
        ("from flask import Flask\napp = Flask(__name__)\n@app.get('/items/<path:item>')\ndef handler(item):\n    run_query(item)\n", "/items/<path:item>", "flask"),
        ("from fastapi import FastAPI, Path\napp = FastAPI()\n@app.get('/items/{item}')\ndef handler(item: str = Path(...)):\n    run_query(item)\n", "/items/{item}", "fastapi"),
        ("from django.urls import path\ndef handler(request, **kwargs):\n    run_query(kwargs['item'])\n", "/items/<int:item>", "django"),
        ("from django.urls import path\ndef handler(request, **kwargs):\n    run_query(kwargs.get('item'))\n", "/items/<int:item>", "django"),
    ],
)
def test_python_graph_taint_seeds_framework_route_parameters(tmp_path, source, path, framework):
    (tmp_path / "app.py").write_text("from db import run_query\n" + source, encoding="utf-8")
    (tmp_path / "db.py").write_text(
        'def run_query(value):\n    cursor.execute("SELECT * FROM items WHERE id=" + value)\n',
        encoding="utf-8",
    )
    endpoint = [{"file": "app.py", "handler": "handler", "path": path, "framework": framework}]

    findings, skipped = find_python_graph_sql_candidates(tmp_path, build_call_graph(tmp_path), endpoint)

    assert skipped == []
    finding, = findings
    assert finding["cwe"] == ["CWE-89"]
    assert finding["flow_source"]["file"] == "app.py"
    assert finding["path"] == "db.py"


def test_python_graph_taint_does_not_seed_non_route_handler_parameters(tmp_path):
    (tmp_path / "app.py").write_text(
        "from flask import Flask\nfrom db import run_query\napp = Flask(__name__)\n"
        "@app.get('/items/<path:item>')\ndef handler(item, internal_id):\n    run_query(internal_id)\n",
        encoding="utf-8",
    )
    (tmp_path / "db.py").write_text(
        'def run_query(value):\n    cursor.execute("SELECT * FROM items WHERE id=" + value)\n',
        encoding="utf-8",
    )
    endpoint = [{"file": "app.py", "handler": "handler", "path": "/items/<path:item>", "framework": "flask"}]

    findings, skipped = find_python_graph_sql_candidates(tmp_path, build_call_graph(tmp_path), endpoint)

    assert findings == []
    assert skipped == []


def test_internal_graph_taint_keeps_parameterized_sql_quiet(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("id"))\n',
        'def run_query(value):\n    cursor.execute("SELECT * FROM items WHERE id = ?", (value,))\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert findings == []
    assert skipped == []


def test_python_graph_taint_follows_route_input_to_cross_file_shell_command(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("name"))\n',
        'import os\ndef run_query(value):\n    os.system("tool " + value)\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "python-graph-cross-file-command-injection"
    assert finding["cwe"] == ["CWE-78"]
    assert finding["path"] == "db.py" and finding["line"] == 3


def test_python_graph_taint_keeps_argument_based_subprocess_quiet(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("name"))\n',
        'import subprocess\ndef run_query(value):\n    subprocess.run(["tool", value], check=True)\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert findings == []
    assert skipped == []


def test_python_graph_taint_keeps_shlex_quoted_shell_argument_quiet(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("name"))\n',
        'import os\nimport shlex\ndef run_query(value):\n    os.system("tool " + shlex.quote(value))\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert findings == []
    assert skipped == []


def test_internal_graph_taint_does_not_propagate_numeric_sanitizer(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(int(request.args.get("id")))\n',
        'def run_query(value):\n    cursor.execute("SELECT * FROM items WHERE id=" + str(value))\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert findings == []
    assert skipped == []


def test_internal_graph_taint_does_not_include_source_assigned_after_the_call(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query("fixed")\n    value = request.args.get("id")\n',
        'def run_query(value):\n    cursor.execute("SELECT * FROM items WHERE id=" + value)\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert findings == []
    assert skipped == []


def test_internal_graph_taint_does_not_attribute_nested_function_sink_to_handler(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    def nested(value):\n        cursor.execute("SELECT * FROM items WHERE id=" + value)\n    run_query("fixed")\n',
        'def run_query(value):\n    cursor.execute("SELECT * FROM items WHERE id=" + value)\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert findings == []
    assert skipped == []


def test_internal_graph_taint_tracks_dynamic_sql_assigned_before_sink(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("id"))\n',
        'def run_query(value):\n    query = "SELECT * FROM items WHERE id=" + value\n    cursor.execute(query)\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    finding, = findings
    assert finding["path"] == "db.py" and finding["line"] == 3


def test_internal_graph_taint_tracks_explicit_object_field_alias_to_sql_sink(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("id"))\n',
        'def run_query(value):\n'
        '    state.query = value\n'
        '    cursor.execute("SELECT * FROM items WHERE id=" + state.query)\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    finding, = findings
    assert finding["path"] == "db.py" and finding["line"] == 3


def test_internal_graph_taint_drops_numeric_sanitizer_assigned_to_object_field(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("id"))\n',
        'def run_query(value):\n'
        '    state.query = int(value)\n'
        '    cursor.execute("SELECT * FROM items WHERE id=" + str(state.query))\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert findings == []
    assert skipped == []


def test_python_object_field_graph_flow_is_mapped_into_cli_dataflow(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("id"))\n',
        'def run_query(value):\n'
        '    state.query = value\n'
        '    cursor.execute("SELECT * FROM items WHERE id=" + state.query)\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(evidence, modules, _route(), repo, build_call_graph(repo))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "python-graph-cross-file-sql-injection"
    assert finding["route_taint_candidate"] is True
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-sql"
    assert evidence["dataflow_paths"][0]["sink"] == {"file": "db.py", "line": 3}


def test_internal_graph_taint_follows_two_resolved_call_edges(tmp_path):
    (tmp_path / "app.py").write_text(
        'from service import forward\ndef handler(request):\n    forward(request.args.get("id"))\n',
        encoding="utf-8",
    )
    (tmp_path / "service.py").write_text(
        'from db import run_query\ndef forward(value):\n    run_query(value)\n', encoding="utf-8"
    )
    (tmp_path / "db.py").write_text(
        'def run_query(value):\n    cursor.execute("SELECT * FROM items WHERE id=" + value)\n',
        encoding="utf-8",
    )

    findings, skipped = find_python_graph_sql_candidates(tmp_path, build_call_graph(tmp_path), _route())

    assert skipped == []
    finding, = findings
    assert [hop["file"] for hop in finding["flow_hops"]] == ["app.py", "service.py"]
    assert finding["path"] == "db.py"


def test_internal_graph_taint_is_integrated_into_route_annotation_and_dataflow(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("id"))\n',
        'def run_query(value):\n    cursor.execute("SELECT * FROM items WHERE id=" + value)\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    semgrep = {
        "tool": "semgrep", "rule_id": "sql-injection-python", "severity": "major",
        "type": "vulnerability", "category": "security", "cwe": ["CWE-89"],
        "path": "db.py", "line": 2, "column": 5, "message": "SQL input reaches execute",
        "confidence": "LOW", "hint": True,
    }
    evidence = {"findings": [semgrep], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(evidence, modules, _route(), repo, build_call_graph(repo))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "sql-injection-python"
    assert finding["also_matched_by"] == ["python-graph-cross-file-sql-injection"]
    assert finding["corroborating_evidence"][0]["tool"] == "aletheore_graph"
    assert finding["corroborating_evidence"][0]["request_input_flow"] is True
    assert finding["confidence"] == "MEDIUM"
    assert finding["hint"] is False
    assert finding["route_call_context"] is True
    path, = evidence["dataflow_paths"]
    assert path["source"] == finding["corroborating_evidence"][0]["flow_source"]
    assert path["sink"] == {"file": "db.py", "line": 2}


def test_internal_graph_ssrf_is_integrated_into_dataflow_paths(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("url"))\n',
        'import requests\ndef run_query(url):\n    return requests.get(url, timeout=3)\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(evidence, modules, _route(), repo, build_call_graph(repo))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "python-graph-cross-file-ssrf"
    assert finding["confidence"] == "MEDIUM"
    assert finding["route_taint_candidate"] is True
    path, = evidence["dataflow_paths"]
    assert path["category"] == "request-input-to-ssrf"


def test_python_path_traversal_graph_flow_is_integrated_into_dataflow_paths(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("name"))\n',
        'def run_query(name):\n    with open("/srv/items/" + name) as handle:\n        return handle.read()\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(evidence, modules, _route(), repo, build_call_graph(repo))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "python-graph-cross-file-path-traversal"
    path, = evidence["dataflow_paths"]
    assert path["category"] == "request-input-to-path-traversal"
    assert path["sink"] == {"file": "db.py", "line": 2}


def test_internal_graph_taint_follows_exact_scip_call_edges(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("id"))\n',
        'def run_query(value):\n    cursor.execute("SELECT * FROM items WHERE id=" + value)\n',
    )
    graph = build_call_graph(repo)
    exact_graph = CallGraph(edges={replace(edge, confidence="exact") for edge in graph.edges})

    findings, skipped = find_python_graph_sql_candidates(repo, exact_graph, _route())

    assert len(findings) == 1
    assert findings[0]["rule_id"] == "python-graph-cross-file-sql-injection"
    assert skipped == []


def test_internal_graph_taint_uses_merged_scip_exact_edges(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    item = request.args.get("id")\n    run_query(item)\n',
        'def run_query(value):\n    cursor.execute("SELECT * FROM items WHERE id=" + value)\n',
    )
    package = "scip-python pypi sample 0 "
    handler = package + "`app.py`/handler()."
    run_query = package + "`db.py`/run_query()."
    app_doc = doc("app.py", [
        occ(1, 4, 11, handler, ROLE_DEFINITION, enclosing=(1, 0, 3, 18)),
        occ(3, 4, 13, run_query),
        occ(0, 15, 24, run_query, ROLE_IMPORT),
    ], [sym(handler, 17), sym(run_query, 17)])
    db_doc = doc("db.py", [
        occ(0, 4, 13, run_query, ROLE_DEFINITION, enclosing=(0, 0, 1, 0)),
    ], [sym(run_query, 17)])
    index = tmp_path / "index.scip"
    index.write_bytes(encode_index(tool="scip-python", version="0.4", documents=[app_doc, db_doc]))
    graph = build_call_graph(repo)
    merged = merge_scip(graph, repo, [index])

    findings, skipped = find_python_graph_sql_candidates(repo, graph, _route())

    assert merged["indexes"][0]["edges"] == 1, repr(merged)
    assert any(edge.confidence == "exact" and edge.caller == "handler" for edge in graph.edges)
    assert [finding["rule_id"] for finding in findings] == ["python-graph-cross-file-sql-injection"]
    assert skipped == []


def test_internal_graph_taint_ignores_inferred_call_edges(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("id"))\n',
        'def run_query(value):\n    cursor.execute("SELECT * FROM items WHERE id=" + value)\n',
    )
    graph = CallGraph(edges={CallEdge(
        caller_file="app.py", caller="handler", line=2, callee_file="db.py", callee="run_query",
        confidence="inferred", callee_line=1,
    )})

    findings, skipped = find_python_graph_sql_candidates(repo, graph, _route())

    assert findings == []
    assert skipped == []


def test_internal_graph_taint_reports_ast_size_limit(tmp_path, monkeypatch):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("id"))\n',
        'def run_query(value):\n    cursor.execute("SELECT * FROM items WHERE id=" + value)\n',
    )
    monkeypatch.setattr(graph_taint, "_MAX_AST_NODES_PER_FILE", 1)

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert findings == []
    assert skipped and "AST exceeded" in skipped[0]["reason"]


def _js_repo(tmp_path: Path, extension: str, route: str, helper: str) -> Path:
    (tmp_path / f"app{extension}").write_text(route, encoding="utf-8")
    (tmp_path / f"db{extension}").write_text(helper, encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("extension,language", [(".js", "javascript"), (".ts", "typescript")])
@pytest.mark.parametrize(("option", "expected"), [("noent: true", True), ("noent: false", False), ("", False)])
def test_javascript_graph_traces_route_xml_to_libxmljs_with_entity_substitution(
    tmp_path, extension, language, option, expected,
):
    repo = _js_repo(
        tmp_path, extension,
        'const { parseXml } = require("./db");\n'
        'function handler(req) { return parseXml(req.body.xml); }\n',
        'const libxmljs = require("libxmljs");\n'
        'function parseXml(xml) { return libxmljs.parseXmlString(xml, {' + option + '}); }\n'
        'module.exports = { parseXml };\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, [language]),
        [{"file": f"app{extension}", "handler": "handler", "path": "/xml", "framework": "express"}],
    )

    xxe = [item for item in findings if item["cwe"] == ["CWE-611"]]
    assert bool(xxe) is expected
    assert skipped == []
    if expected:
        assert xxe[0]["rule_id"] == "javascript-graph-cross-file-xxe"
        evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
        endpoints = [{"file": f"app{extension}", "handler": "handler", "path": "/xml", "framework": "express"}]
        annotate_route_reachable_findings(
            evidence, build_module_graph(repo)[0], endpoints, repo, build_call_graph(repo, [language]),
        )
        path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == xxe[0]["rule_id"]]
        assert path["category"] == "external-input-to-xxe"


def test_javascript_graph_rejects_shadowed_libxmljs_receiver(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { parseXml } = require("./db");\n'
        'function handler(req) { return parseXml(req.body.xml); }\n',
        'const libxmljs = require("libxmljs");\n'
        'function parseXml(xml) { const libxmljs = fakeParser; '
        'return libxmljs.parseXmlString(xml, { noent: true }); }\n'
        'module.exports = { parseXml };\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/xml", "framework": "express"}],
    )

    assert skipped == []
    assert not any(item["cwe"] == ["CWE-611"] for item in findings)


def test_javascript_graph_tracks_request_path_to_lodash_set_in_same_function(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'function handler(req) {\n'
        '  const path = req.query.path;\n'
        '  _.set(settings, path, "x");\n'
        '  _.setWith(settings, path, "x", Object);\n'
        '  store.set(settings, path, "x");\n'
        '  _.set(settings, "theme", "dark");\n'
        '}\n',
        "",
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/settings", "framework": "express"}],
    )

    assert skipped == []
    assert [finding["rule_id"] for finding in findings] == [
        "javascript-graph-prototype-pollution", "javascript-graph-prototype-pollution",
    ]
    assert all(finding["cwe"] == ["CWE-1321"] for finding in findings)
    assert [finding["line"] for finding in findings] == [3, 4]
    assert all(finding["path"] == "app.js" for finding in findings)


def test_javascript_graph_prototype_pollution_is_mapped_to_cli_dataflow(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'function handler(req) { const path = req.query.path; _.set(settings, path, "x"); }\n',
        "",
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "app.js", "handler": "handler", "path": "/settings", "framework": "express"}],
        repo, build_call_graph(repo, ["javascript"]),
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "javascript-graph-prototype-pollution"]
    path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "request-input-to-prototype-pollution"


def test_javascript_graph_tracks_request_path_to_cross_file_lodash_set(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { setUserSetting } = require("./db");\nfunction handler(req) { setUserSetting(req.query.path); }\n',
        'function setUserSetting(path) { _.set(settings, path, "x"); _.set(settings, "theme", "dark"); }\nmodule.exports = { setUserSetting };\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/settings", "framework": "express"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "javascript-graph-prototype-pollution"
    assert finding["cwe"] == ["CWE-1321"]
    assert finding["path"] == "db.js" and finding["line"] == 1
    assert finding["flow_source"] == {"file": "app.js", "line": 2}


@pytest.mark.parametrize("reexport", [
    "export type * from './types.js';",
    "export type * as Types from './types.js';",
])
def test_typescript_type_star_reexports_do_not_hide_runtime_graph_functions(tmp_path, reexport):
    (tmp_path / "barrel.ts").write_text(
        reexport + "\nexport function handler(value: string) { return value; }\n",
        encoding="utf-8",
    )

    functions, skipped = _js_functions(tmp_path)

    assert skipped == []
    assert ("barrel.ts", "handler") in functions


def test_typescript_graph_taint_parses_type_only_variance_annotations(tmp_path):
    repo = _js_repo(
        tmp_path,
        ".ts",
        'import { runQuery } from "./db";\n'
        'interface RequestEnvelope<out T> { body: T }\n'
        'function handler(c: HonoContext) { runQuery(c.req.query("id")); }\n',
        'export function runQuery(value: string) { db.query("SELECT * FROM items WHERE id = " + value); }\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo,
        build_call_graph(repo, ["typescript"]),
        [{"file": "app.ts", "handler": "handler", "path": "/items", "framework": "hono"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "javascript-graph-cross-file-sql-injection"
    assert finding["path"] == "db.ts"


def test_javascript_graph_taint_seeds_nest_query_parameter_to_cross_file_sql(tmp_path):
    repo = _js_repo(
        tmp_path,
        ".ts",
        "import { Controller, Get, Query } from '@nestjs/common';\n"
        "import { run } from './db';\n"
        "@Controller('items') class ItemsController {\n"
        "  @Get() handler(@Query('name') name: string) { run(name); }\n"
        "  @Get('safe') safe(@Query('name') name: string) { run('fixed'); }\n"
        "}\n",
        'export function run(value: string) { db.query("SELECT * FROM items WHERE name = " + value); }\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["typescript"]),
        [
            {"file": "app.ts", "handler": "ItemsController.handler", "path": "/items", "framework": "nestjs"},
            {"file": "app.ts", "handler": "ItemsController.safe", "path": "/items/safe", "framework": "nestjs"},
        ],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "javascript-graph-cross-file-sql-injection"
    assert finding["flow_source"]["file"] == "app.ts"
    assert finding["path"] == "db.ts"


@pytest.mark.parametrize(
    ("sink", "expected"),
    [
        ("logger.warn(value)", True),
        ("logger.log('info', value)", True),
        ("console.error(value)", True),
        ("console.log(value)", True),
        ("logger.log(value, 'constant message')", False),
        ("logger.render(value)", False),
        ("response.setHeader('X-Name', value)", True),
        ("response.headers.set('X-Name', value)", True),
    ],
)
@pytest.mark.parametrize("sanitize,expect_flow", [(False, True), (True, False)])
def test_javascript_native_graph_tracks_cross_file_header_log_flows(tmp_path, sink, expected, sanitize, expect_flow):
    value = 'value.replaceAll("\\r", "").replaceAll("\\n", "")' if sanitize else "value"
    sink = sink.replace("value", value)
    repo = _js_repo(
        tmp_path, ".js",
        'const { write } = require("./db");\nfunction handler(req) { write(req.query.message); }\n',
        f'function write(value) {{ {sink}; }}\nmodule.exports = {{ write }};\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/log", "framework": "express"}],
    )

    assert skipped == []
    candidates = [
        item for item in findings
        if item["rule_id"] == "javascript-graph-cross-file-header-log-injection"
    ]
    assert bool(candidates) is (expected and expect_flow)
    if expected and expect_flow:
        assert candidates[0]["cwe"] == (["CWE-117"] if sink.startswith(("logger.", "console.")) else ["CWE-113"])
        assert candidates[0]["flow_source"]["file"] == "app.js"
        assert candidates[0]["flow_hops"]


def test_javascript_native_header_log_flow_maps_to_cli_dataflow(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { write } = require("./db");\nfunction handler(req) { write(req.query.message); }\n',
        'function write(value) { logger.warn(value); }\nmodule.exports = { write };\n',
    )
    modules, _module_graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "app.js", "handler": "handler", "path": "/log", "framework": "express"}],
        repo, build_call_graph(repo, ["javascript"]),
    )

    finding, = [
        item for item in evidence["findings"]
        if item["rule_id"] == "javascript-graph-cross-file-header-log-injection"
    ]
    path, = [
        item for item in evidence["dataflow_paths"]
        if item["rule_id"] == "javascript-graph-cross-file-header-log-injection"
    ]
    assert finding["confidence"] == "MEDIUM"
    assert path["category"] == "request-input-to-header-log-injection"
    assert path["source"]["file"] == "app.js"
    assert path["sink"]["file"] == "db.js"


@pytest.mark.parametrize(
    ("origin_value", "credentials", "include_credentials", "expected"),
    [
        ("req.headers.origin", '"true"', True, True),
        ("req.headers.origin", "true", True, True),
        ('"https://trusted.example"', '"true"', True, False),
        ("req.headers.origin", '"false"', True, False),
        ("req.query.origin", '"true"', True, False),
        ("req.headers.origin", '"true"', False, False),
    ],
)
def test_javascript_native_graph_detects_only_credentialed_cors_origin_reflection(
    tmp_path, origin_value, credentials, include_credentials, expected,
):
    response_setup = (
        f'res.setHeader("Access-Control-Allow-Origin", {origin_value});\n'
        + (f'res.setHeader("Access-Control-Allow-Credentials", {credentials});\n' if include_credentials else "")
    )
    repo = _js_repo(
        tmp_path, ".js",
        "function handler(req, res) {\n" + response_setup + "}\n",
        "module.exports = {};\n",
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/cors", "framework": "express"}],
    )

    assert skipped == []
    cors = [item for item in findings if item["rule_id"] == "javascript-graph-cors-origin-reflection"]
    assert bool(cors) is expected
    if expected:
        assert cors[0]["cwe"] == ["CWE-942"]
        assert cors[0]["path"] == "app.js"
        assert cors[0]["request_input_flow"] is True


def test_javascript_cors_reflection_is_mapped_to_cli_dataflow(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'function handler(req, res) {\n'
        '  res.setHeader("Access-Control-Allow-Origin", req.headers.origin);\n'
        '  res.setHeader("Access-Control-Allow-Credentials", "true");\n'
        '}\n',
        "module.exports = {};\n",
    )
    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        result, build_module_graph(repo)[0],
        [{"file": "app.js", "handler": "handler", "path": "/cors", "framework": "express"}],
        repo, build_call_graph(repo, ["javascript"]),
    )

    finding, = [item for item in result["findings"] if item["rule_id"] == "javascript-graph-cors-origin-reflection"]
    path, = [item for item in result["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "request-input-to-cors-origin-reflection"
    assert path["source"]["file"] == "app.js"
    assert path["sink"] == {"file": "app.js", "line": 2}


def test_javascript_cors_candidate_requires_credentials_on_same_response(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'function handler(req, res, response) {\n'
        '  res.setHeader("Access-Control-Allow-Origin", req.headers.origin);\n'
        '  response.setHeader("Access-Control-Allow-Credentials", "true");\n'
        '}\n',
        "module.exports = {};\n",
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/cors", "framework": "express"}],
    )

    assert skipped == []
    assert not any(item["rule_id"] == "javascript-graph-cors-origin-reflection" for item in findings)


@pytest.mark.parametrize(
    "origin_source,overwrite,expected",
    [
        ("req.headers.origin", "", True),
        ("req.query.origin", "", False),
        ("req.headers.origin", '  origin = "https://trusted.example";\n', False),
        ("req.headers.origin", '  if (condition) { origin = "https://trusted.example"; }\n', True),
        ('"https://trusted.example"', '  if (condition) { origin = req.headers.origin; }\n', True),
    ],
)
def test_javascript_cors_reflection_tracks_local_origin_alias_and_overwrite(
    tmp_path, origin_source, overwrite, expected,
):
    source = (
        "function handler(req, res) {\n"
        f"  let origin = {origin_source};\n"
        f"{overwrite}"
        '  res.setHeader("Access-Control-Allow-Origin", origin);\n'
        '  res.setHeader("Access-Control-Allow-Credentials", "true");\n'
        "}\n"
    )
    repo = _js_repo(tmp_path, ".js", source, "module.exports = {};\n")

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/cors", "framework": "express"}],
    )

    assert skipped == []
    assert any(item["rule_id"] == "javascript-graph-cors-origin-reflection" for item in findings) is expected


@pytest.mark.parametrize(
    "origin_expression,expected",
    [
        ("req.headers.origin", True),
        ("req.query.origin", False),
    ],
)
def test_javascript_cors_origin_alias_flows_through_resolved_helper(tmp_path, origin_expression, expected):
    repo = _js_repo(
        tmp_path, ".js",
        "const setCors = require('./db');\n"
        "function handler(req, res) {\n"
        f"  const origin = {origin_expression};\n"
        "  setCors(res, origin);\n"
        "}\n",
        "function setCors(res, origin) {\n"
        '  res.setHeader("Access-Control-Allow-Origin", origin);\n'
        '  res.setHeader("Access-Control-Allow-Credentials", "true");\n'
        "}\nmodule.exports = setCors;\n",
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/cors", "framework": "express"}],
    )

    assert skipped == []
    assert any(item["rule_id"] == "javascript-graph-cors-origin-reflection" for item in findings) is expected


@pytest.mark.parametrize(
    "returned_expression,expected",
    [
        ("req.headers.origin", True),
        ("req.query.origin", False),
    ],
)
def test_javascript_cors_origin_provenance_flows_through_resolved_helper_return(
    tmp_path, returned_expression, expected,
):
    repo = _js_repo(
        tmp_path, ".js",
        "const getOrigin = require('./db');\n"
        "function handler(req, res) {\n"
        "  const origin = getOrigin(req);\n"
        '  res.setHeader("Access-Control-Allow-Origin", origin);\n'
        '  res.setHeader("Access-Control-Allow-Credentials", "true");\n'
        "}\n",
        "function getOrigin(req) { return " + returned_expression + "; }\nmodule.exports = getOrigin;\n",
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/cors", "framework": "express"}],
    )

    assert skipped == []
    assert any(item["rule_id"] == "javascript-graph-cors-origin-reflection" for item in findings) is expected




def test_javascript_graph_taint_follows_request_input_to_cross_file_dynamic_sql(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { runQuery } = require("./db");\nfunction handler(req) { runQuery(req.query.id); }\n',
        'function runQuery(value) { db.execute("SELECT * FROM items WHERE id=" + value); }\nmodule.exports = { runQuery };\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/items"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "javascript-graph-cross-file-sql-injection"
    assert finding["flow_source"] == {"file": "app.js", "line": 2}
    assert finding["path"] == "db.js" and finding["line"] == 1


@pytest.mark.parametrize(
    ("framework", "request_name"),
    [("express", "req"), ("fastify", "request"), ("koa", "ctx"), ("hono", "c")],
)
def test_javascript_graph_taint_seeds_framework_request_object_before_helper_call(tmp_path, framework, request_name):
    repo = _js_repo(
        tmp_path, ".js",
        'const { runQuery } = require("./db");\n'
        f'function handler({request_name}, res, next) {{ runQuery({request_name}); }}\n',
        'function runQuery(request) { db.execute("SELECT * FROM items WHERE id=" + request.query.id); }\n'
        'module.exports = { runQuery };\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/items", "framework": framework}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "javascript-graph-cross-file-sql-injection"
    assert finding["flow_source"]["file"] == "app.js"
    assert finding["path"] == "db.js"


def test_javascript_graph_taint_does_not_seed_express_response_parameter(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { runQuery } = require("./db");\n'
        'function handler(req, res, next) { runQuery(res); }\n',
        'function runQuery(response) { db.execute("SELECT * FROM items WHERE id=" + response.query.id); }\n'
        'module.exports = { runQuery };\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/items", "framework": "express"}],
    )

    assert findings == []
    assert skipped == []






@pytest.mark.parametrize(
    ("parameter", "request_value", "expected"),
    [
        ("{ query: searchQuery }", "searchQuery", True),
        ("{ body }", "body", True),
        ("{ locals: value }", "value", False),
    ],
)
def test_javascript_graph_taint_seeds_only_destructured_request_properties(
    tmp_path, parameter, request_value, expected,
):
    repo = _js_repo(
        tmp_path, ".js",
        'const { runQuery } = require("./db");\n'
        f'function handler({parameter}, res) {{ runQuery({request_value}); }}\n',
        'function runQuery(input) { db.execute("SELECT * FROM items WHERE id=" + input); }\n'
        'module.exports = { runQuery };\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/items", "framework": "express"}],
    )

    assert skipped == []
    assert bool(findings) is expected
    if expected:
        assert findings[0]["rule_id"] == "javascript-graph-cross-file-sql-injection"
        assert findings[0]["flow_source"]["file"] == "app.js"
        assert findings[0]["path"] == "db.js"


@pytest.mark.parametrize(
    ("extension", "framework", "handler_source", "database_source"),
    [
        (
            ".ts",
            "fastify",
            'import { runQuery } from "./db";\n'
            'function handler({ query: requestQuery }: FastifyRequest) { runQuery(requestQuery.id); }\n',
            'export function runQuery(input: unknown) { db.execute("SELECT * FROM items WHERE id=" + input); }\n',
        ),
        (
            ".js",
            "koa",
            'const { runQuery } = require("./db");\n'
            'function handler({ request: { body: payload } }) { runQuery(payload); }\n',
            'function runQuery(input) { db.execute("SELECT * FROM items WHERE id=" + input); }\n'
            'module.exports = { runQuery };\n',
        ),
        (
            ".js",
            "hono",
            'const { runQuery } = require("./db");\n'
            'function handler({ req }) { runQuery(req); }\n',
            'function runQuery(request) { db.execute("SELECT * FROM items WHERE id=" + request.query("id")); }\n'
            'module.exports = { runQuery };\n',
        ),
    ],
)
def test_framework_graph_taint_seeds_typed_and_nested_destructured_request_values(
    tmp_path, extension, framework, handler_source, database_source,
):
    repo = _js_repo(tmp_path, extension, handler_source, database_source)
    language = "typescript" if extension == ".ts" else "javascript"

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, [language]),
        [{"file": f"app{extension}", "handler": "handler", "path": "/items", "framework": framework}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "javascript-graph-cross-file-sql-injection"
    assert finding["flow_source"]["file"] == f"app{extension}"
    assert finding["path"] == f"db{extension}"


def test_typescript_graph_taint_seeds_fastify_request_object_before_helper_call(tmp_path):
    repo = _js_repo(
        tmp_path, ".ts",
        'import { runQuery } from "./db";\n'
        'function handler(request: FastifyRequest, reply: FastifyReply) { runQuery(request); }\n',
        'export function runQuery(request: FastifyRequest) { db.execute("SELECT * FROM items WHERE id=" + request.query.id); }\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["typescript"]),
        [{"file": "app.ts", "handler": "handler", "path": "/items", "framework": "fastify"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "javascript-graph-cross-file-sql-injection"
    assert finding["flow_source"]["file"] == "app.ts"
    assert finding["path"] == "db.ts"


def test_javascript_graph_taint_follows_helper_return_to_route_local_sql_sink(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { readValue } = require("./db");\n'
        'function handler(req) { const id = readValue(req); db.query("SELECT * FROM items WHERE id=" + id); }\n',
        'function readValue(req) { return req.query.id; }\nmodule.exports = { readValue };\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/items"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "javascript-graph-cross-file-sql-injection"]
    assert finding["flow_source"]["file"] == "db.js"
    assert finding["flow_hops"] == [{"file": "app.js", "line": 2, "callee": "readValue"}]
    assert finding["path"] == "app.js"


def test_javascript_graph_taint_recognizes_prisma_unsafe_raw_query_and_keeps_bound_values_quiet(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { runQuery, runBound } = require("./db");\n'
        'function handler(req) { runQuery(req.query.id); runBound(req.query.id); }\n',
        'function runQuery(value) { prisma.$queryRawUnsafe("SELECT * FROM items WHERE id = " + value); }\n'
        'function runBound(value) { prisma.$queryRawUnsafe("SELECT * FROM items WHERE id = ?", value); }\n'
        'module.exports = { runQuery, runBound };\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/items"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "javascript-graph-cross-file-sql-injection"
    assert finding["path"] == "db.js" and finding["line"] == 1


def test_typescript_graph_taint_seeds_hono_request_methods_into_cross_file_sql(tmp_path):
    repo = _js_repo(
        tmp_path, ".ts",
        'import { runQuery, runBound } from "./db";\n'
        'function handler(c: HonoContext) { runQuery(c.req.query("id")); runBound(c.req.query("id")); }\n',
        'export function runQuery(value: string) { db.query("SELECT * FROM items WHERE id = " + value); }\n'
        'export function runBound(value: string) { db.query("SELECT * FROM items WHERE id = ?", [value]); }\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["typescript"]),
        [{"file": "app.ts", "handler": "handler", "path": "/items", "framework": "hono"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "javascript-graph-cross-file-sql-injection"
    assert finding["path"] == "db.ts" and finding["line"] == 1


def test_javascript_graph_taint_follows_request_input_to_cross_file_html_response(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { sendName } = require("./db");\nfunction handler(req, res) { sendName(res, req.query.name); }\n',
        'function sendName(res, name) { res.send("<p>" + name + "</p>"); }\nmodule.exports = { sendName };\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/hello"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "javascript-graph-cross-file-reflected-xss"
    assert finding["cwe"] == ["CWE-79"]
    assert finding["flow_source"] == {"file": "app.js", "line": 2}
    assert finding["path"] == "db.js" and finding["line"] == 1


def test_javascript_graph_taint_uses_unique_html_sanitizer_return_summary(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { sendName } = require("./db");\nconst { clean } = require("./sanitize");\nfunction handler(req, res) { sendName(res, clean(req.query.name)); }\n',
        'function sendName(res, name) { res.send("<p>" + name + "</p>"); }\nmodule.exports = { sendName };\n',
    )
    (repo / "sanitize.js").write_text(
        'const DOMPurify = require("dompurify");\nfunction clean(value) { return DOMPurify.sanitize(value); }\nmodule.exports = { clean };\n',
        encoding="utf-8",
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/hello"}],
    )

    assert skipped == []
    assert findings == []


@pytest.mark.parametrize("helper_body, call_args", [
    ("return value;", "req.query.name"),
    ("if (allowed) return DOMPurify.sanitize(value); return value;", "req.query.name, true"),
])
def test_javascript_graph_taint_does_not_trust_unproven_helper_return(tmp_path, helper_body, call_args):
    repo = _js_repo(
        tmp_path, ".js",
        f'const {{ sendName }} = require("./db");\nconst {{ clean }} = require("./sanitize");\nfunction handler(req, res) {{ sendName(res, clean({call_args})); }}\n',
        'function sendName(res, name) { res.send("<p>" + name + "</p>"); }\nmodule.exports = { sendName };\n',
    )
    (repo / "sanitize.js").write_text(
        f'const DOMPurify = require("dompurify");\nfunction clean(value, allowed) {{ {helper_body} }}\nmodule.exports = {{ clean }};\n',
        encoding="utf-8",
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/hello"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "javascript-graph-cross-file-reflected-xss"
    assert finding["path"] == "db.js"


@pytest.mark.parametrize("route_value,sink", [
    ('DOMPurify.sanitize(req.query.name)', 'res.send("<p>" + name + "</p>")'),
    ('req.query.name', 'res.json(name)'),
])
def test_javascript_graph_taint_keeps_sanitized_html_and_json_responses_quiet(tmp_path, route_value, sink):
    repo = _js_repo(
        tmp_path, ".js",
        f'const {{ sendName }} = require("./db");\nfunction handler(req, res) {{ sendName(res, {route_value}); }}\n',
        f'function sendName(res, name) {{ {sink}; }}\nmodule.exports = {{ sendName }};\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/hello"}],
    )

    assert skipped == []
    assert findings == []


@pytest.mark.parametrize("source_expression", ["window.location.search", "window.name"])
@pytest.mark.parametrize("sink", [
    'document.write("<p>" + value + "</p>")',
    'element.innerHTML = "<p>" + value + "</p>"',
    'element.outerHTML = "<p>" + value + "</p>"',
    'element.dangerouslySetInnerHTML = {__html: "<p>" + value + "</p>"}',
    'element.insertAdjacentHTML("beforeend", "<p>" + value + "</p>")',
])
def test_javascript_graph_follows_browser_input_to_cross_file_dom_sinks(tmp_path, sink, source_expression):
    repo = _js_repo(
        tmp_path, ".js",
        f'const {{ render }} = require("./db");\nfunction onLoad() {{ render({source_expression}); }}\n',
        f'function render(value) {{ const element = document.getElementById("out"); {sink}; }}\nmodule.exports = {{ render }};\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(repo, build_call_graph(repo, ["javascript"]), [])

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "javascript-graph-cross-file-reflected-xss"
    assert finding["cwe"] == ["CWE-79"]
    assert finding["flow_source"] == {"file": "app.js", "line": 2}
    assert finding["path"] == "db.js" and finding["line"] == 1


@pytest.mark.parametrize("source_expression", ["window.location.search", "window.name"])
def test_javascript_graph_keeps_sanitized_cross_file_dom_sink_quiet(tmp_path, source_expression):
    repo = _js_repo(
        tmp_path, ".js",
        f'const {{ render }} = require("./db");\nfunction onLoad() {{ render(DOMPurify.sanitize({source_expression})); }}\n',
        'function render(value) { const element = document.getElementById("out"); element.innerHTML = value; }\nmodule.exports = { render };\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(repo, build_call_graph(repo, ["javascript"]), [])

    assert skipped == []
    assert findings == []


def test_typescript_graph_follows_request_input_to_cross_file_react_jsx_html_sink(tmp_path):
    repo = _js_repo(
        tmp_path, ".tsx",
        'import { render } from "./db";\nfunction handler(req) { render(req.query.name); }\n',
        'export function render(value) { return <div dangerouslySetInnerHTML={{ __html: value }} />; }\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo,
        build_call_graph(repo, ["javascript"]),
        [{"file": "app.tsx", "handler": "handler", "path": "/hello"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "javascript-graph-cross-file-reflected-xss"
    assert finding["cwe"] == ["CWE-79"]
    assert finding["path"] == "db.tsx"


def test_typescript_graph_keeps_sanitized_react_jsx_html_sink_quiet(tmp_path):
    repo = _js_repo(
        tmp_path, ".tsx",
        'import { render } from "./db";\nimport DOMPurify from "dompurify";\n'
        'function handler(req) { render(DOMPurify.sanitize(req.query.name)); }\n',
        'export function render(value) { return <div dangerouslySetInnerHTML={{ __html: value }} />; }\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo,
        build_call_graph(repo, ["javascript"]),
        [{"file": "app.tsx", "handler": "handler", "path": "/hello"}],
    )

    assert skipped == []
    assert findings == []


@pytest.mark.parametrize("sink", [
    "return <div dangerouslySetInnerHTML={{ other: value }} />;",
    "return <div dangerouslySetInnerHTML={{ wrapper: { __html: value } }} />;",
])
def test_typescript_graph_ignores_non_top_level_react_html_properties(tmp_path, sink):
    repo = _js_repo(
        tmp_path, ".tsx",
        'import { render } from "./db";\nfunction handler(req) { render(req.query.name); }\n',
        f"export function render(value) {{ {sink} }}\n",
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.tsx", "handler": "handler", "path": "/hello"}],
    )

    assert skipped == []
    assert findings == []


def test_javascript_html_sanitizer_does_not_hide_a_separate_sql_flow(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { runQuery } = require("./db");\nfunction handler(req) { runQuery(DOMPurify.sanitize(req.query.name)); }\n',
        'function runQuery(value) { db.execute("SELECT * FROM users WHERE name = \'" + value + "\'"); }\nmodule.exports = { runQuery };\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/search"}],
    )

    assert skipped == []
    assert [finding["rule_id"] for finding in findings] == ["javascript-graph-cross-file-sql-injection"]


def test_javascript_graph_taint_tracks_object_field_alias_to_cross_file_sql(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { runQuery } = require("./db");\nfunction handler(req) { runQuery(req.query.id); }\n',
        'function runQuery(value) { state.query = value; db.execute("SELECT * FROM items WHERE id=" + state.query); }\n'
        'module.exports = { runQuery };\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/items"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "javascript-graph-cross-file-sql-injection"
    assert finding["path"] == "db.js" and finding["line"] == 1


def test_javascript_graph_taint_drops_numeric_sanitizer_before_object_field_alias(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { runQuery } = require("./db");\nfunction handler(req) { runQuery(req.query.id); }\n',
        'function runQuery(value) { state.query = parseInt(value, 10); db.execute("SELECT * FROM items WHERE id=" + state.query); }\n'
        'module.exports = { runQuery };\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/items"}],
    )

    assert findings == []
    assert skipped == []


def test_javascript_graph_taint_follows_request_input_to_cross_file_fetch_url(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { fetchUrl } = require("./db");\nfunction handler(req) { fetchUrl(req.query.url); }\n',
        'async function fetchUrl(url) { return fetch(url); }\nmodule.exports = { fetchUrl };\n',
    )
    functions, _ = _js_functions(repo)
    assert _js_ssrf_sink(functions[("db.js", "fetchUrl")][0], functions[("db.js", "fetchUrl")][0].calls[0], {"url"})

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/proxy"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "javascript-graph-cross-file-ssrf"
    assert finding["cwe"] == ["CWE-918"]
    assert finding["path"] == "db.js" and finding["line"] == 1


@pytest.mark.parametrize("client", ["undici.request", "undici.fetch"])
def test_javascript_graph_taint_follows_request_input_to_cross_file_undici_url(tmp_path, client):
    repo = _js_repo(
        tmp_path, ".js",
        'const { fetchUrl } = require("./db");\nfunction handler(req) { fetchUrl(req.query.url); }\n',
        f'async function fetchUrl(url) {{ return {client}(url); }}\nmodule.exports = {{ fetchUrl }};\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/proxy"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "javascript-graph-cross-file-ssrf"]
    assert finding["cwe"] == ["CWE-918"]
    assert finding["path"] == "db.js"


def test_javascript_graph_taint_follows_route_input_to_cross_file_shell_command(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { runCommand } = require("./db");\nfunction handler(req) { runCommand(req.query.name); }\n',
        'const child_process = require("child_process");\nfunction runCommand(value) { child_process.exec("tool " + value); }\nmodule.exports = { runCommand };\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/run"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "javascript-graph-cross-file-command-injection"
    assert finding["cwe"] == ["CWE-78"]
    assert finding["path"] == "db.js" and finding["line"] == 2


def test_javascript_graph_taint_follows_request_input_to_cross_file_file_read(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { runQuery } = require("./db");\nfunction handler(req) { runQuery(req.query.name); }\n',
        'const fs = require("fs");\nfunction runQuery(file) { return fs.readFileSync(file); }\nmodule.exports = { runQuery };\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/files/:name"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "javascript-graph-cross-file-path-traversal"
    assert finding["cwe"] == ["CWE-22"]
    assert finding["path"] == "db.js" and finding["line"] == 2


def test_javascript_graph_taint_keeps_basename_control_remains_tainted(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { runQuery } = require("./db");\nfunction handler(req) { runQuery(req.query.name); }\n',
        'const fs = require("fs");\nconst path = require("path");\n'
        'function runQuery(file) { const safe = path.basename(file); return fs.readFileSync(safe); }\n'
        'module.exports = { runQuery };\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/files/:name"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


@pytest.mark.parametrize(
    ("path_import", "basename_call"),
    [
        ('import path from "node:path";\n', "path.basename"),
        ('import { basename as base } from "node:path";\n', "base"),
        ('const { basename: base } = require("node:path");\n', "base"),
    ],
)
def test_javascript_graph_taint_keeps_esm_path_sanitizer_controls_quiet(tmp_path, path_import, basename_call):
    repo = _js_repo(
        tmp_path, ".js",
        'const { runQuery } = require("./db");\nfunction handler(req) { runQuery(req.query.name); }\n',
        'const fs = require("fs");\n' + path_import
        + f'function runQuery(file) {{ const safe = {basename_call}(file); return fs.readFileSync(safe); }}\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/files/:name"}],
    )

    assert findings == []
    assert skipped == []


@pytest.mark.parametrize("expression", ["path.basename(file)", "base(file)"])
def test_javascript_basename_is_not_a_path_sanitizer(expression):
    source = f"const safe = {expression};".encode()
    tree = Parser(LANGUAGE_BY_EXTENSION[".js"][1]).parse(source)
    call, = [node for node in _walk_test_nodes(tree.root_node) if node.type == "call_expression"]
    assert not _js_is_path_sanitizer(call, source)


def test_javascript_graph_does_not_trust_project_basename_as_path_sanitizer(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { runQuery } = require("./db");\nfunction handler(req) { runQuery(req.query.name); }\n',
        'const fs = require("fs");\nconst path = require("./path");\n'
        'function runQuery(file) { const safe = path.basename(file); return fs.readFileSync(safe); }\n'
        'module.exports = { runQuery };\n',
    )
    (repo / "path.js").write_text(
        "exports.basename = value => value;\n", encoding="utf-8",
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/files/:name"}],
    )

    assert skipped == []
    assert [finding["rule_id"] for finding in findings] == [
        "javascript-graph-cross-file-path-traversal",
    ]


def test_javascript_graph_taint_keeps_cross_file_basename_return_remains_tainted(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { normalize, read } = require("./db");\nfunction handler(req) { read(normalize(req.query.name)); }\n',
        'const fs = require("fs");\nconst path = require("path");\n'
        'function normalize(name) { return path.basename(name); }\n'
        'function read(name) { return fs.readFileSync(name); }\n'
        'module.exports = { normalize, read };\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/files/:name"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def test_javascript_graph_taint_keeps_exec_file_arguments_quiet(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { runCommand } = require("./db");\nfunction handler(req) { runCommand(req.query.name); }\n',
        'const child_process = require("child_process");\nfunction runCommand(value) { child_process.execFile("tool", [value]); }\nmodule.exports = { runCommand };\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/run"}],
    )

    assert findings == []
    assert skipped == []


def test_native_graph_command_flow_is_mapped_to_cli_dataflow_category(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("name"))\n',
        'import os\ndef run_query(value):\n    os.system("tool " + value)\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(evidence, modules, _route(), repo, build_call_graph(repo))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "python-graph-cross-file-command-injection"
    assert finding["route_taint_candidate"] is True
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-command-injection"
    assert evidence["dataflow_paths"][0]["sink"] == {"file": "db.py", "line": 3}


def test_typescript_graph_taint_keeps_fixed_fetch_url_quiet(tmp_path):
    repo = _js_repo(
        tmp_path, ".ts",
        'import { fetchUrl } from "./db";\nexport function handler(req: RequestLike) { fetchUrl(req.query.url); }\n',
        'export async function fetchUrl(_url: string) { return fetch("https://api.example.test/status"); }\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["typescript"]),
        [{"file": "app.ts", "handler": "handler", "path": "/proxy"}],
    )

    assert findings == []
    assert skipped == []


def test_typescript_graph_taint_follows_request_input_to_cross_file_file_read(tmp_path):
    repo = _js_repo(
        tmp_path, ".ts",
        'import { runQuery } from "./db";\nexport function handler(req: RequestLike) { runQuery(req.query.name); }\n',
        'import * as fs from "fs";\nexport function runQuery(file: string) { return fs.readFileSync(file); }\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["typescript"]),
        [{"file": "app.ts", "handler": "handler", "path": "/files/:name"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "javascript-graph-cross-file-path-traversal"
    assert finding["cwe"] == ["CWE-22"]


def test_javascript_native_path_flow_is_mapped_into_cli_dataflow(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { runQuery } = require("./db");\nfunction handler(req) { runQuery(req.query.name); }\n',
        'const fs = require("fs");\nfunction runQuery(file) { return fs.readFileSync(file); }\nmodule.exports = { runQuery };\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, [{"file": "app.js", "handler": "handler", "path": "/files/:name"}],
        repo, build_call_graph(repo, ["javascript"]),
    )

    assert evidence["findings"][0]["rule_id"] == "javascript-graph-cross-file-path-traversal"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-path-traversal"


def test_javascript_route_local_path_flow_and_basename_candidate(tmp_path):
    repo = _js_repo(
        tmp_path, ".js", "const fs = require('fs');\n"
        "function handler(req) { fs.readFileSync(req.query.name); }\n", "",
    )
    endpoints = [{"file": "app.js", "handler": "handler", "path": "/files/:name"}]
    findings, skipped = find_javascript_graph_sql_candidates(repo, build_call_graph(repo, ["javascript"]), endpoints)

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "javascript-graph-route-path-traversal"
    assert finding["cwe"] == ["CWE-22"]
    _assert_route_local_path_dataflow(repo, "javascript", endpoints[0], "javascript-graph-route-path-traversal")

    safe_root = tmp_path / "safe"
    safe_root.mkdir()
    safe_repo = _js_repo(
        safe_root, ".js", "const fs = require('fs'); const path = require('path');\n"
        "function handler(req) { fs.readFileSync(path.basename(req.query.name)); }\n", "",
    )
    safe_findings, safe_skipped = find_javascript_graph_sql_candidates(
        safe_repo, build_call_graph(safe_repo, ["javascript"]), endpoints,
    )
    assert _assert_path_traversal_candidate(safe_findings)
    assert safe_skipped == []


@pytest.mark.parametrize(
    ("before_relative", "before_guard", "guard", "after_guard", "expected"),
    [
        ("", "", 'if (relative.startsWith("..") || path.isAbsolute(relative)) return;', "", False),
        ("", "", 'if (relative.startsWith("..") || path.isAbsolute(relative)) return;', 'candidate = req.query.name;', True),
        ('root = "/srv";', "", 'if (relative.startsWith("..") || path.isAbsolute(relative)) return;', "", True),
        ("", "relative = 'safe';", 'if (relative.startsWith("..") || path.isAbsolute(relative)) return;', "", True),
        ("", "", 'if (relative.startsWith("..")) return;', "", True),
        ("", "", 'if (relative.startsWith("..") || path.isAbsolute(relative)) res.sendStatus(400);', "", True),
        ("", "", 'if (other.startsWith("..") || path.isAbsolute(relative)) return;', "", True),
    ],
)
def test_javascript_route_path_relative_guard_requires_exact_terminal_check(
    tmp_path, before_relative, before_guard, guard, after_guard, expected,
):
    repo = _js_repo(
        tmp_path, ".js",
        'const fs = require("node:fs");\nconst path = require("node:path");\n'
        'function handler(req, res) {\n  let root = "/srv/files";\n'
        '  let candidate = path.resolve(root, req.query.name);\n'
        f'  {before_relative}\n  let relative = path.relative(root, candidate);\n  '
        f'{before_guard}\n  {guard}\n  {after_guard}\n  fs.readFileSync(candidate);\n}}\n',
        "",
    )
    endpoints = [{"file": "app.js", "handler": "handler", "path": "/files/:name", "framework": "express"}]

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]), endpoints,
    )

    path_findings = [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert bool(path_findings) is expected
    assert skipped == []


def test_javascript_cross_file_path_relative_guard_requires_node_path_import(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'import { loadFile } from "./files.js";\n'
        'function handler(req) { loadFile(req.query.name); }\n',
        'import * as fs from "node:fs";\nimport * as path from "node:path";\n'
        'export function loadFile(name) {\n  const root = "/srv/files";\n'
        '  const candidate = path.resolve(root, name);\n'
        '  const relative = path.relative(root, candidate);\n'
        '  if (path.isAbsolute(relative) || relative.startsWith("..")) throw new Error("outside");\n'
        '  return fs.readFileSync(candidate);\n}\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/files/:name", "framework": "express"}],
    )

    assert not [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert skipped == []


@pytest.mark.parametrize(
    ("overwrite", "expected_path_flow"),
    [("", False), ("candidate = req.query.name;", True)],
)
def test_javascript_path_containment_proof_maps_only_unprotected_flow_to_cli(
    tmp_path, overwrite, expected_path_flow,
):
    repo = _js_repo(
        tmp_path, ".js",
        'const fs = require("node:fs");\nconst path = require("node:path");\n'
        'function handler(req) {\n  const root = "/srv/files";\n'
        '  let candidate = path.resolve(root, req.query.name);\n'
        '  const relative = path.relative(root, candidate);\n'
        '  if (relative.startsWith("..") || path.isAbsolute(relative)) return;\n'
        f'  {overwrite}\n  return fs.readFileSync(candidate);\n}}\n',
        "",
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "app.js", "handler": "handler", "path": "/files/:name", "framework": "express"}],
        repo, build_call_graph(repo, ["javascript"]),
    )

    path_findings = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-22"]]
    path_flows = [item for item in evidence["dataflow_paths"] if item["category"] == "request-input-to-path-traversal"]
    assert bool(path_findings) is expected_path_flow
    assert bool(path_flows) is expected_path_flow
    assert evidence["tools_skipped"] == []


@pytest.mark.parametrize(
    ("extension", "import_statement", "call_expression"),
    [
        (".js", 'import { readFileSync as load } from "node:fs";\n', "load(req.query.name);"),
        (".js", 'const { readFileSync: load } = require("fs");\n', "load(req.query.name);"),
        (".js", 'import * as io from "node:fs";\n', "io.readFileSync(req.query.name);"),
        (".js", 'const io = require("fs");\n', "io.readFileSync(req.query.name);"),
        (".ts", 'import * as io from "node:fs/promises";\n', "io.readFile(req.query.name);"),
    ],
)
def test_javascript_route_local_path_flow_resolves_imported_fs_aliases(
    tmp_path, extension, import_statement, call_expression,
):
    repo = _js_repo(
        tmp_path,
        extension,
        import_statement + f"function handler(req) {{ {call_expression} }}\n",
        "",
    )
    endpoints = [{"file": f"app{extension}", "handler": "handler", "path": "/files/:name"}]

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript" if extension == ".js" else "typescript"]), endpoints,
    )

    path_findings = [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert len(path_findings) == 1
    assert path_findings[0]["rule_id"] == "javascript-graph-route-path-traversal"
    assert skipped == []


def test_javascript_graph_does_not_treat_shadowed_imported_fs_alias_as_sink(tmp_path):
    repo = _js_repo(
        tmp_path,
        ".js",
        'import { readFileSync as load } from "fs";\n'
        "function handler(req) { { const load = value => value; load(req.query.name); } }\n",
        "",
    )
    endpoints = [{"file": "app.js", "handler": "handler", "path": "/files/:name"}]

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]), endpoints,
    )

    assert not [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert skipped == []


def test_javascript_graph_does_not_treat_project_import_as_filesystem_sink(tmp_path):
    repo = _js_repo(
        tmp_path,
        ".js",
        'import { readFileSync as load } from "./project-storage";\n'
        "function handler(req) { load(req.query.name); }\n",
        "",
    )
    endpoints = [{"file": "app.js", "handler": "handler", "path": "/files/:name"}]

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]), endpoints,
    )

    assert not [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert skipped == []


@pytest.mark.parametrize(
    "operation",
    [
        "fs.rmSync(req.query.name, { recursive: true });",
        'fs.renameSync("/srv/old", req.query.name);',
        "fs.mkdir(req.query.name);",
        'fs.copyFileSync(req.query.source, "/srv/backup");',
        'fs.copyFileSync("/srv/source", req.query.destination);',
        'fs.copyFile("/srv/source", req.query.destination, () => {});',
        'fs.cpSync(req.query.source, "/srv/backup", { recursive: true });',
        'fs.promises.cp("/srv/source", req.query.destination, { recursive: true });',
        'fs.promises.copyFile(req.query.source, "/srv/backup");',
    ],
)
def test_javascript_route_local_path_flow_covers_mutations_and_multi_path_copy(tmp_path, operation):
    repo = _js_repo(
        tmp_path, ".js", "const fs = require('fs');\n"
        f"function handler(req) {{ {operation} }}\n", "",
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/files/:name"}],
    )

    path_findings = [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert len(path_findings) == 1
    assert path_findings[0]["rule_id"] == "javascript-graph-route-path-traversal"
    assert skipped == []


def test_javascript_route_local_path_flow_keeps_renamed_basename_control_remains_tainted(tmp_path):
    repo = _js_repo(
        tmp_path, ".js", "const fs = require('fs'); const path = require('path');\n"
        'function handler(req) { fs.renameSync("/srv/old", path.basename(req.query.name)); }\n', "",
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/files/:name"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def test_javascript_route_local_copy_keeps_basename_destination_remains_tainted(tmp_path):
    repo = _js_repo(
        tmp_path, ".js", "const fs = require('fs'); const path = require('path');\n"
        'function handler(req) { fs.copyFileSync("/srv/source", path.basename(req.query.name)); }\n', "",
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/files/:name"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def test_typescript_graph_taint_keeps_parameterized_sql_quiet(tmp_path):
    repo = _js_repo(
        tmp_path, ".ts",
        'import { runQuery } from "./db";\nexport function handler(req: RequestLike) { runQuery(req.query.id); }\n',
        'export function runQuery(value: string) { db.execute("SELECT * FROM items WHERE id = ?", [value]); }\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["typescript"]),
        [{"file": "app.ts", "handler": "handler", "path": "/items"}],
    )

    assert findings == []
    assert skipped == []


def test_javascript_graph_taint_is_integrated_into_route_annotation(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { runQuery } = require("./db");\nfunction handler(req) { runQuery(req.query.id); }\n',
        'function runQuery(value) { db.execute("SELECT * FROM items WHERE id=" + value); }\nmodule.exports = { runQuery };\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, [{"file": "app.js", "handler": "handler", "path": "/items"}],
        repo, build_call_graph(repo, ["javascript"]),
    )

    finding, = evidence["findings"]
    assert finding["tool"] == "aletheore_graph"
    assert finding["path"] == "db.js"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-sql"


@pytest.mark.parametrize("client", ["fetch", "undici.request", "undici.fetch"])
def test_javascript_graph_ssrf_is_integrated_into_dataflow_paths(tmp_path, client):
    repo = _js_repo(
        tmp_path, ".js",
        'const { fetchUrl } = require("./db");\nfunction handler(req) { fetchUrl(req.query.url); }\n',
        f'async function fetchUrl(url) {{ return {client}(url); }}\nmodule.exports = {{ fetchUrl }};\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, [{"file": "app.js", "handler": "handler", "path": "/proxy"}],
        repo, build_call_graph(repo, ["javascript"]),
    )

    finding, = evidence["findings"]
    assert finding["rule_id"] == "javascript-graph-cross-file-ssrf"
    path, = evidence["dataflow_paths"]
    assert path["category"] == "request-input-to-ssrf"


def test_javascript_graph_xss_is_integrated_into_cli_dataflow_paths(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { sendName } = require("./db");\nfunction handler(req, res) { sendName(res, req.query.name); }\n',
        'function sendName(res, name) { res.send("<p>" + name + "</p>"); }\nmodule.exports = { sendName };\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, [{"file": "app.js", "handler": "handler", "path": "/hello"}],
        repo, build_call_graph(repo, ["javascript"]),
    )

    finding, = evidence["findings"]
    assert finding["rule_id"] == "javascript-graph-cross-file-reflected-xss"
    assert finding["cwe"] == ["CWE-79"]
    path, = evidence["dataflow_paths"]
    assert path["category"] == "request-input-to-xss"


@pytest.mark.parametrize(
    "helper",
    [
        'function check(value) { return /(a+)+$/.test(value); }\nmodule.exports = { check };\n',
        'function check(value) { const pattern = new RegExp("^(a|aa)+$"); return pattern.test(value); }\nmodule.exports = { check };\n',
    ],
)
def test_javascript_graph_tracks_request_input_into_cross_file_redos(tmp_path, helper):
    repo = _js_repo(
        tmp_path, ".js",
        'const { check } = require("./db");\nfunction handler(req) { return check(req.query.value); }\n',
        helper,
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, [{"file": "app.js", "handler": "handler", "path": "/check"}],
        repo, build_call_graph(repo, ["javascript"]),
    )

    finding, = [item for item in evidence["findings"] if item["cwe"] == ["CWE-1333"]]
    assert finding["rule_id"] == "javascript-graph-cross-file-redos"
    assert finding["path"] == "db.js"
    path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "request-input-to-redos"


def test_javascript_graph_keeps_linear_regex_out_of_cross_file_redos(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { check } = require("./db");\nfunction handler(req) { return check(req.query.value); }\n',
        'function check(value) { return /^[a-z]+$/.test(value); }\nmodule.exports = { check };\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/check"}],
    )

    assert not any(finding["cwe"] == ["CWE-1333"] for finding in findings)
    assert skipped == []


@pytest.mark.parametrize("request_source", [
    'req.query.next', 'req.get("x-next")', 'req.header("x-next")',
    'request.get("x-next")', 'request.header("x-next")',
])
@pytest.mark.parametrize(
    "helper", [
        'function sendNext(url) { res.redirect(url); }\nmodule.exports = { sendNext };\n',
        'function sendNext(url) { window.location.href = url; }\nmodule.exports = { sendNext };\n',
    ],
)
def test_javascript_graph_follows_request_input_to_cross_file_open_redirect(tmp_path, helper, request_source):
    repo = _js_repo(
        tmp_path, ".js",
        f'const {{ sendNext }} = require("./db");\nfunction handler({"request" if request_source.startswith("request.") else "req"}) {{ sendNext({request_source}); }}\n',
        helper,
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, [{"file": "app.js", "handler": "handler", "path": "/next"}],
        repo, build_call_graph(repo, ["javascript"]),
    )

    finding, = evidence["findings"]
    assert finding["rule_id"] == "javascript-graph-cross-file-open-redirect"
    assert finding["cwe"] == ["CWE-601"]
    path, = evidence["dataflow_paths"]
    assert path["category"] == "request-input-to-open-redirect"


@pytest.mark.parametrize("sink", ["Handlebars.compile(source)", "ejs.render(source)", "pug.compile(source)"])
def test_javascript_graph_follows_request_input_into_cross_file_template_source(tmp_path, sink):
    repo = _js_repo(
        tmp_path, ".js",
        'const { renderUser } = require("./db");\nfunction handler(req) { renderUser(req.query.template); }\n',
        f'function renderUser(source) {{ return {sink}; }}\nmodule.exports = {{ renderUser }};\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, [{"file": "app.js", "handler": "handler", "path": "/render"}],
        repo, build_call_graph(repo, ["javascript"]),
    )

    finding, = [item for item in evidence["findings"] if item["cwe"] == ["CWE-1336"]]
    assert finding["rule_id"] == "javascript-graph-cross-file-template-injection"
    path, = [item for item in evidence["dataflow_paths"] if item["sink"]["file"] == "db.js"]
    assert path["category"] == "request-input-to-template-injection"


def test_javascript_graph_keeps_static_template_source_with_user_context_quiet(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { renderUser } = require("./db");\nfunction handler(req) { renderUser(req.query.name); }\n',
        'function renderUser(name) { return ejs.render("Hello <%= name %>", { name }); }\nmodule.exports = { renderUser };\n',
    )
    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]), [{"file": "app.js", "handler": "handler", "path": "/render"}],
    )

    assert skipped == []
    assert not any(finding["cwe"] == ["CWE-1336"] for finding in findings)


def test_javascript_graph_follows_structured_json_to_cross_file_nosql_query_and_cli_flow(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { runQuery } = require("./db");\nfunction handler(req) { runQuery(req.body); }\n',
        'function runQuery(query) { return collection.find(query); }\nmodule.exports = { runQuery };\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, [{"file": "app.js", "handler": "handler", "path": "/query"}],
        repo, build_call_graph(repo, ["javascript"]),
    )

    finding, = [item for item in evidence["findings"] if item["cwe"] == ["CWE-943"]]
    assert finding["rule_id"] == "javascript-graph-cross-file-nosql-injection"
    path, = [item for item in evidence["dataflow_paths"] if item["sink"]["file"] == "db.js"]
    assert path["category"] == "request-input-to-nosql-injection"


def test_javascript_graph_keeps_scalar_query_value_out_of_nosql_structure_taint(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { runQuery } = require("./db");\nfunction handler(req) { runQuery(req.body.name); }\n',
        'function runQuery(name) { return collection.find({ name }); }\nmodule.exports = { runQuery };\n',
    )
    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/query"}],
    )

    assert skipped == []
    assert not any(finding["cwe"] == ["CWE-943"] for finding in findings)


@pytest.mark.parametrize("query_call", [
    "collection.updateMany(query, {$set: {active: true}})",
    "collection.replaceOne(query, replacement)",
    "collection.deleteOne(query)",
    "collection.deleteMany(query)",
    "collection.findOneAndUpdate(query, {$set: {active: true}})",
    "collection.findOneAndDelete(query)",
    "collection.countDocuments(query)",
    'collection.distinct("name", query)',
    "collection.bulkWrite(query)",
])
def test_javascript_graph_tracks_structured_request_into_common_nosql_methods(tmp_path, query_call):
    repo = _js_repo(
        tmp_path, ".js",
        'const { runQuery } = require("./db");\nfunction handler(req) { runQuery(req.body); }\n',
        f"function runQuery(query) {{ return {query_call}; }}\nmodule.exports = {{ runQuery }};\n",
    )

    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    annotate_route_reachable_findings(
        evidence, modules, [{"file": "app.js", "handler": "handler", "path": "/query"}],
        repo, build_call_graph(repo, ["javascript"]),
    )

    candidates = [finding for finding in evidence["findings"] if finding["cwe"] == ["CWE-943"]]
    assert len(candidates) == 1
    assert candidates[0]["rule_id"] == "javascript-graph-cross-file-nosql-injection"
    assert evidence["tools_skipped"] == []


def test_javascript_graph_keeps_fixed_local_redirect_quiet(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { sendNext } = require("./db");\nfunction handler(req) { sendNext(req.query.next); }\n',
        'function sendNext(url) { res.redirect("/dashboard"); }\nmodule.exports = { sendNext };\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, [{"file": "app.js", "handler": "handler", "path": "/next"}],
        repo, build_call_graph(repo, ["javascript"]),
    )

    assert evidence["findings"] == []


def test_javascript_browser_graph_xss_is_integrated_without_server_routes(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { render } = require("./db");\nfunction onLoad() { render(window.location.search); }\n',
        'function render(value) { const element = document.getElementById("out"); element.innerHTML = value; }\nmodule.exports = { render };\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, [], repo, build_call_graph(repo, ["javascript"]),
    )

    finding, = evidence["findings"]
    assert finding["rule_id"] == "javascript-graph-cross-file-reflected-xss"
    path, = evidence["dataflow_paths"]
    assert path["category"] == "request-input-to-xss"


def test_javascript_browser_graph_handles_large_static_map_without_skips(tmp_path):
    source = Path(__file__).resolve().parents[1] / "aletheore" / "static" / "map.js"
    repo = _js_repo(tmp_path, ".js", source.read_text(encoding="utf-8"), "")
    modules, _graph, warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, [], repo, build_call_graph(repo, ["javascript"]),
    )

    assert warnings == []
    assert evidence["tools_skipped"] == []
    assert evidence["findings"] == []
    assert evidence["dataflow_paths"] == []


def test_python_graph_taint_seeds_framework_path_parameter_handler_argument(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(item_id):\n    run_query(item_id)\n',
        'def run_query(value):\n    cursor.execute("SELECT * FROM items WHERE id=" + value)\n',
    )

    findings, skipped = find_python_graph_sql_candidates(
        repo, build_call_graph(repo),
        [{"file": "app.py", "handler": "handler", "path": "/items/<int:item_id>"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["flow_source"] == {"file": "app.py", "line": 2}
    assert finding["path"] == "db.py"


def test_python_graph_follows_request_input_to_cross_file_unsafe_html_marker(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("name"))\n',
        'from markupsafe import Markup\ndef run_query(value):\n    return Markup("<p>" + value + "</p>")\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "python-graph-cross-file-reflected-xss"
    assert finding["cwe"] == ["CWE-79"]
    assert finding["flow_hops"] == [{"file": "app.py", "line": 3, "callee": "run_query"}]
    assert finding["path"] == "db.py"


@pytest.mark.parametrize("sink_call", ["document.xpath(expression)", "etree.XPath(expression)"])
def test_python_graph_follows_request_xpath_expression_across_resolved_helper(tmp_path, sink_call):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("path"))\n',
        f"def run_query(expression):\n    return {sink_call}\n",
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "python-graph-cross-file-xpath-injection"
    assert finding["cwe"] == ["CWE-643"]
    assert finding["flow_hops"] == [{"file": "app.py", "line": 3, "callee": "run_query"}]


def test_python_graph_keeps_xpath_variable_binding_quiet(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("item_id"))\n',
        'def run_query(value):\n    return document.xpath("//item[@id=$value]", value=value)\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert findings == []
    assert skipped == []


@pytest.mark.parametrize(
    "sink_call", [
        "flask.redirect(destination)",
        "HttpResponseRedirect(destination)",
        "RedirectResponse(destination)",
    ],
)
def test_python_graph_follows_request_input_to_cross_file_redirect(tmp_path, sink_call):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("next"))\n',
        f"def run_query(destination):\n    return {sink_call}\n",
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "python-graph-cross-file-open-redirect"
    assert finding["cwe"] == ["CWE-601"]
    assert finding["flow_hops"] == [{"file": "app.py", "line": 3, "callee": "run_query"}]


def test_python_graph_keeps_fixed_local_redirect_quiet(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("next"))\n',
        'def run_query(destination):\n    return redirect("/dashboard")\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert findings == []
    assert skipped == []


@pytest.mark.parametrize(
    ("language", "file_name", "handler", "positive", "fixed"),
    [
        (
            "python", "app.py", "handler",
            'def handler(request):\n    return redirect(request.args.get("next"))\n',
            'def handler(request):\n    return redirect("/dashboard")\n',
        ),
        (
            "javascript", "app.js", "handler",
            'function handler(req, res) { return res.redirect(req.query.next); }\n',
            'function handler(req, res) { return res.redirect("/dashboard"); }\n',
        ),
        (
            "go", "api.go", "Handler",
            'package app\nimport "net/http"\nfunc Handler(w http.ResponseWriter, r *http.Request) { http.Redirect(w, r, r.URL.Query().Get("next"), http.StatusFound) }\n',
            'package app\nimport "net/http"\nfunc Handler(w http.ResponseWriter, r *http.Request) { http.Redirect(w, r, "/dashboard", http.StatusFound) }\n',
        ),
        (
            "php", "Controller.php", "Controller::handler",
            '<?php\nclass Controller { public function handler() { header("Location: " . $_GET["next"]); } }\n',
            '<?php\nclass Controller { public function handler() { header("Location: /dashboard"); } }\n',
        ),
        (
            "java", "Controller.java", "Controller.handler",
            'class Controller { void handler(javax.servlet.http.HttpServletRequest request, javax.servlet.http.HttpServletResponse response) { response.sendRedirect(request.getParameter("next")); } }\n',
            'class Controller { void handler(javax.servlet.http.HttpServletRequest request, javax.servlet.http.HttpServletResponse response) { response.sendRedirect("/dashboard"); } }\n',
        ),
    ],
)
def test_native_graph_reports_route_local_open_redirects_and_keeps_fixed_destinations_quiet(
    tmp_path, language, file_name, handler, positive, fixed,
):
    expected_rule = f"{language}-graph-route-open-redirect"
    for source, should_find in ((positive, True), (fixed, False)):
        case = tmp_path / ("positive" if should_find else "fixed")
        case.mkdir()
        (case / file_name).write_text(source, encoding="utf-8")
        route = [{"file": file_name, "handler": handler, "path": "/next"}]
        if language == "go":
            (case / "go.mod").write_text("module example.test/app\n\ngo 1.22\n", encoding="utf-8")
            graph_languages = ["go"]
        else:
            graph_languages = [language]
        modules, _graph, _warnings = build_module_graph(case)
        evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

        annotate_route_reachable_findings(
            evidence, modules, route, case, build_call_graph(case, graph_languages),
        )

        redirect_findings = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-601"]]
        assert bool(redirect_findings) is should_find
        if should_find:
            finding, = redirect_findings
            assert finding["rule_id"] == expected_rule
            assert finding["confidence"] == "MEDIUM"
            assert finding["hint"] is False
            assert finding["route_taint_candidate"] is True
            path, = evidence["dataflow_paths"]
            assert path["category"] == "request-input-to-open-redirect"
            assert path["source"]["file"] == file_name
            assert path["sink"]["file"] == file_name


@pytest.mark.parametrize(
    ("language", "file_name", "handler", "source"),
    [
        (
            "python", "app.py", "handler",
            'def handler(request):\n    return send_next(request.args.get("next"))\n'
            'def send_next(destination):\n    return redirect(destination)\n',
        ),
        (
            "javascript", "app.js", "handler",
            'function handler(req, res) { return sendNext(res, req.query.next); }\n'
            'function sendNext(res, url) { return res.redirect(url); }\n',
        ),
        (
            "go", "api.go", "Handler",
            'package app\nimport "net/http"\n'
            'func Handler(w http.ResponseWriter, r *http.Request) { sendNext(w, r, r.URL.Query().Get("next")) }\n'
            'func sendNext(w http.ResponseWriter, r *http.Request, destination string) { http.Redirect(w, r, destination, http.StatusFound) }\n',
        ),
        (
            "php", "Controller.php", "Controller::handler",
            '<?php\nclass Controller {\n'
            '  public function handler() { self::go($_GET["next"]); }\n'
            '  public static function go($destination) { header("Location: " . $destination); }\n'
            '}\n',
        ),
    ],
)
def test_native_graph_follows_route_input_through_same_file_redirect_helper(
    tmp_path, language, file_name, handler, source,
):
    (tmp_path / file_name).write_text(source, encoding="utf-8")
    if language == "go":
        (tmp_path / "go.mod").write_text("module example.test/app\n\ngo 1.22\n", encoding="utf-8")
    endpoint = {"file": file_name, "handler": handler, "path": "/next"}
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, [endpoint], tmp_path, build_call_graph(tmp_path, [language]),
    )

    finding, = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-601"]]
    assert finding["rule_id"] == f"{language}-graph-route-open-redirect"
    assert finding["confidence"] == "MEDIUM"
    assert finding["hint"] is False
    assert finding["route_taint_candidate"] is True
    path, = evidence["dataflow_paths"]
    assert path["category"] == "request-input-to-open-redirect"
    assert path["source"]["file"] == file_name and path["sink"]["file"] == file_name


def test_python_graph_keeps_html_escaped_value_quiet_at_unsafe_html_marker(tmp_path):
    repo = _repo(
        tmp_path,
        'import html\ndef handler(request):\n    run_query(html.escape(request.args.get("name")))\n',
        'from markupsafe import Markup\ndef run_query(value):\n    return Markup("<p>" + value + "</p>")\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert findings == []
    assert skipped == []


def test_python_graph_taint_uses_unique_html_sanitizer_return_summary(tmp_path):
    repo = _repo(
        tmp_path,
        'from db import render\nfrom sanitizer import safe\ndef handler(request):\n    render(safe(request.args.get("name")))\n',
        'from markupsafe import Markup\ndef render(value):\n    return Markup("<p>" + value + "</p>")\n',
    )
    (repo / "sanitizer.py").write_text(
        'import html\ndef safe(value):\n    return html.escape(value)\n', encoding="utf-8",
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    assert findings == []


def test_python_graph_taint_keeps_mixed_html_sanitizer_return_tainted(tmp_path):
    repo = _repo(
        tmp_path,
        'from db import render\nfrom sanitizer import safe\ndef handler(request):\n    render(safe(request.args.get("name"), True))\n',
        'from markupsafe import Markup\ndef render(value):\n    return Markup("<p>" + value + "</p>")\n',
    )
    (repo / "sanitizer.py").write_text(
        'import html\ndef safe(value, trusted):\n'
        '    if trusted:\n        return html.escape(value)\n'
        '    return value\n',
        encoding="utf-8",
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "python-graph-cross-file-reflected-xss"


def test_python_graph_xss_is_integrated_into_cli_dataflow_paths(tmp_path):
    repo = _repo(
        tmp_path,
        'from db import run_query\ndef handler(request):\n    run_query(request.args.get("name"))\n',
        'from markupsafe import Markup\ndef run_query(value):\n    return Markup("<p>" + value + "</p>")\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, _route(), repo, build_call_graph(repo),
    )

    finding, = evidence["findings"]
    assert finding["rule_id"] == "python-graph-cross-file-reflected-xss"
    path, = evidence["dataflow_paths"]
    assert path["category"] == "request-input-to-xss"


def test_python_graph_xpath_is_integrated_into_cli_dataflow_paths(tmp_path):
    repo = _repo(
        tmp_path,
        'from db import run_xpath\ndef handler(request):\n    run_xpath(request.args.get("path"))\n',
        'def run_xpath(expression):\n    return document.xpath(expression)\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, _route(), repo, build_call_graph(repo),
    )

    finding, = evidence["findings"]
    assert finding["rule_id"] == "python-graph-cross-file-xpath-injection"
    assert finding["cwe"] == ["CWE-643"]
    path, = evidence["dataflow_paths"]
    assert path["category"] == "request-input-to-xpath-injection"


def test_python_graph_follows_request_input_to_cross_file_template_source_and_maps_cli_path(tmp_path):
    repo = _repo(
        tmp_path,
        'from db import render_user\ndef handler(request):\n    render_user(request.args.get("template"))\n',
        'from jinja2 import Template\ndef render_user(source):\n    return Template(source).render()\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, _route(), repo, build_call_graph(repo),
    )

    finding, = evidence["findings"]
    assert finding["rule_id"] == "python-graph-cross-file-template-injection"
    assert finding["cwe"] == ["CWE-1336"]
    path, = evidence["dataflow_paths"]
    assert path["category"] == "request-input-to-template-injection"


def test_python_graph_keeps_untrusted_template_context_data_quiet(tmp_path):
    repo = _repo(
        tmp_path,
        'from db import render_user\ndef handler(request):\n    render_user(request.args.get("name"))\n',
        'from jinja2 import Template\ndef render_user(name):\n    return Template("Hello {{ name }}").render(name=name)\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    assert not any(finding["cwe"] == ["CWE-1336"] for finding in findings)


def test_python_graph_open_redirect_is_integrated_into_cli_dataflow_paths(tmp_path):
    repo = _repo(
        tmp_path,
        'from db import run_redirect\ndef handler(request):\n    run_redirect(request.args.get("next"))\n',
        'def run_redirect(destination):\n    return flask.redirect(destination)\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, _route(), repo, build_call_graph(repo),
    )

    finding, = evidence["findings"]
    assert finding["rule_id"] == "python-graph-cross-file-open-redirect"
    assert finding["cwe"] == ["CWE-601"]
    path, = evidence["dataflow_paths"]
    assert path["category"] == "request-input-to-open-redirect"


def test_javascript_graph_taint_seeds_express_path_parameter_handler_argument(tmp_path):
    repo = _js_repo(
        tmp_path, ".js",
        'const { runQuery } = require("./db");\nfunction handler(itemId) { runQuery(itemId); }\n',
        'function runQuery(value) { db.execute("SELECT * FROM items WHERE id=" + value); }\nmodule.exports = { runQuery };\n',
    )

    findings, skipped = find_javascript_graph_sql_candidates(
        repo, build_call_graph(repo, ["javascript"]),
        [{"file": "app.js", "handler": "handler", "path": "/items/:itemId"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["flow_source"] == {"file": "app.js", "line": 2}
    assert finding["path"] == "db.js"


def test_java_graph_taint_follows_spring_path_parameter_to_cross_file_sql(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller {\n'
        '  void handler(String itemId) { Db.run(itemId); }\n'
        '}\n', encoding="utf-8"
    )
    (tmp_path / "Db.java").write_text(
        'class Db {\n'
        '  static java.sql.Statement stmt;\n'
        '  static void run(String value) { stmt.executeQuery("SELECT * FROM items WHERE id=" + value); }\n'
        '}\n', encoding="utf-8"
    )
    repo = tmp_path

    findings, skipped = find_java_graph_sql_candidates(
        repo, build_call_graph(repo, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items/{itemId}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "java-graph-cross-file-sql-injection"
    assert finding["flow_source"] == {"file": "Controller.java", "line": 2}
    assert finding["path"] == "Db.java" and finding["line"] == 3


def test_java_graph_taint_seeds_spring_request_part_parameter(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(@RequestPart("filter") String filter) { '
        'jdbc.query("SELECT * FROM items WHERE name = \'" + filter + "\'"); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items", "framework": "spring"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "java-graph-route-sql-injection"
    assert finding["flow_source"] == {"file": "Controller.java", "line": 1}


def test_kotlin_graph_taint_seeds_spring_model_attribute_parameter(tmp_path):
    (tmp_path / "Controller.kt").write_text(
        'class Controller { fun handler(@ModelAttribute("filter") filter: SearchForm) { '
        'database.execSQL("SELECT * FROM items WHERE name = \'" + filter.name + "\'") } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/items", "framework": "spring"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "kotlin-graph-route-sql-injection"
    assert finding["flow_source"] == {"file": "Controller.kt", "line": 1}


def test_kotlin_graph_tracks_spring_jdbc_template_raw_sql_operations(tmp_path):
    (tmp_path / "Controller.kt").write_text(
        "class Controller {\n"
        "  fun handler(request: javax.servlet.http.HttpServletRequest, "
        "jdbc: org.springframework.jdbc.core.JdbcTemplate, "
        "named: org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate, "
        "operations: org.springframework.jdbc.core.JdbcOperations, store: CustomStore) {\n"
        "    val value = request.getParameter(\"name\")\n"
        "    val sql = \"SELECT * FROM accounts WHERE name = '\" + value + \"'\"\n"
        "    jdbc.queryForObject(sql, String::class.java)\n"
        "    jdbc.queryForList(sql)\n"
        "    jdbc.queryForMap(sql)\n"
        "    jdbc.queryForRowSet(sql)\n"
        "    jdbc.queryForLong(sql)\n"
        "    jdbc.queryForInt(sql)\n"
        "    jdbc.update(sql)\n"
        "    jdbc.batchUpdate(sql)\n"
        "    named.queryForObject(sql, mapOf(\"name\" to value), String::class.java)\n"
        "    operations.update(sql)\n"
        "    jdbc.queryForObject(\"SELECT * FROM accounts WHERE name = ?\", value, String::class.java)\n"
        "    named.queryForObject(\"SELECT * FROM accounts WHERE name = :name\", mapOf(\"name\" to value), String::class.java)\n"
        "    store.update(sql)\n"
        "    store.queryForObject(sql)\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/accounts", "framework": "spring"}],
    )

    assert skipped == []
    sql_findings = [item for item in findings if item["rule_id"] == "kotlin-graph-route-sql-injection"]
    assert len(sql_findings) == 10
    assert all(item["cwe"] == ["CWE-89"] for item in sql_findings)


def test_kotlin_graph_tracks_route_sql_variable_into_execsql(tmp_path):
    (tmp_path / "Controller.kt").write_text(
        "class Controller {\n"
        "  fun handler(itemId: String) {\n"
        "    val sql = \"SELECT * FROM accounts WHERE id = \" + itemId\n"
        "    database.execSQL(sql)\n"
        "    database.execSQL(\"SELECT * FROM accounts WHERE id = ?\", arrayOf(itemId))\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/accounts/{itemId}"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "kotlin-graph-route-sql-injection"]
    assert finding["cwe"] == ["CWE-89"]
    assert finding["line"] == 4


def test_kotlin_graph_tracks_spring_jdbc_template_sql_across_helper(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        "class Controller {\n"
        "  fun handler(request: javax.servlet.http.HttpServletRequest, "
        "jdbc: org.springframework.jdbc.core.JdbcTemplate) {\n"
        "    val sql = \"SELECT * FROM accounts WHERE name = '\" + request.getParameter(\"name\") + \"'\"\n"
        "    Db.run(jdbc, sql)\n"
        "  }\n"
        "}\n",
        "object Db {\n"
        "  fun run(jdbc: org.springframework.jdbc.core.JdbcTemplate, sql: String) {\n"
        "    jdbc.queryForObject(sql, String::class.java)\n"
        "  }\n"
        "}\n",
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/accounts", "framework": "spring"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "kotlin-graph-cross-file-sql-injection"]
    assert finding["cwe"] == ["CWE-89"]
    assert finding["path"] == "Db.kt"
    assert finding["flow_source"] == {"file": "Controller.kt", "line": 3}
    assert finding["flow_hops"] == [{"file": "Controller.kt", "line": 4, "callee": "Db.run"}]


def test_java_graph_follows_request_filter_into_cross_file_mongo_document_query(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(javax.servlet.http.HttpServletRequest request) { '
        'Db.query(request.getParameter("filter")); } }\n', encoding="utf-8"
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static Collection<Document> collection; '
        'static void query(String filter) { collection.find(Document.parse(filter)); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/search"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["cwe"] == ["CWE-943"]]
    assert finding["rule_id"] == "java-graph-cross-file-nosql-injection"
    assert finding["flow_source"]["file"] == "Controller.java"
    assert finding["path"] == "Db.java"

    modules, _module_graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/search"}],
        tmp_path, build_call_graph(tmp_path, ["java"]),
    )
    path, = [item for item in evidence["dataflow_paths"] if item["sink"]["file"] == "Db.java"]
    assert path["category"] == "request-input-to-nosql-injection"


@pytest.mark.parametrize("operation", [
    "replaceOne", "findOneAndUpdate", "findOneAndReplace", "findOneAndDelete",
    "updateFirst", "updateMulti",
])
def test_java_graph_follows_request_filter_into_cross_file_mongo_mutation(tmp_path, operation):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(javax.servlet.http.HttpServletRequest request) { '
        'Db.mutate(request.getParameter("filter")); } }\n', encoding="utf-8"
    )
    (tmp_path / "Db.java").write_text(
        "class Db { static Collection<Document> collection; "
        f"static void mutate(String filter) {{ collection.{operation}(Document.parse(filter)); }} }}\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/search"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["cwe"] == ["CWE-943"]]
    assert finding["rule_id"] == "java-graph-cross-file-nosql-injection"
    assert finding["flow_source"]["file"] == "Controller.java"
    assert finding["path"] == "Db.java"


@pytest.mark.parametrize("operation", [
    "replaceOne", "findOneAndUpdate", "findOneAndReplace", "findOneAndDelete",
    "updateFirst", "updateMulti",
])
def test_java_graph_keeps_scalar_mongo_mutation_filters_quiet(tmp_path, operation):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(javax.servlet.http.HttpServletRequest request) { '
        'Db.mutate(request.getParameter("id")); } }\n', encoding="utf-8"
    )
    (tmp_path / "Db.java").write_text(
        "import static com.mongodb.client.model.Filters.eq; "
        f"class Db {{ static Collection<Document> collection; "
        f"static void mutate(String id) {{ collection.{operation}(eq(\"id\", id), new Document()); }} }}\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/search"}],
    )

    assert skipped == []
    assert not any(item["cwe"] == ["CWE-943"] for item in findings)


@pytest.mark.parametrize("operation", ["replaceOne", "findOneAndUpdate", "findOneAndReplace"])
def test_java_graph_follows_request_document_into_cross_file_mongo_update(tmp_path, operation):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(javax.servlet.http.HttpServletRequest request) { '
        'Db.mutate(request.getParameter("update")); } }\n', encoding="utf-8"
    )
    (tmp_path / "Db.java").write_text(
        "class Db { static Collection<Document> collection; "
        f"static void mutate(String update) {{ collection.{operation}(Filters.eq(\"id\", \"fixed\"), "
        "Document.parse(update)); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/search"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["cwe"] == ["CWE-943"]]
    assert finding["rule_id"] == "java-graph-cross-file-nosql-injection"
    assert finding["flow_source"]["file"] == "Controller.java"


def test_java_graph_keeps_scalar_mongo_filter_builder_quiet(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(javax.servlet.http.HttpServletRequest request) { '
        'Db.query(request.getParameter("name")); } }\n', encoding="utf-8"
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static Collection<Document> collection; '
        'static void query(String name) { collection.find(Filters.eq("name", name)); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/search"}],
    )

    assert skipped == []
    assert not any(item["cwe"] == ["CWE-943"] for item in findings)


def test_java_graph_taint_seeds_servlet_request_object_before_cross_file_helper(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(javax.servlet.http.HttpServletRequest request) { Db.run(request); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static java.sql.Statement stmt; '
        'static void run(javax.servlet.http.HttpServletRequest req) { '
        'stmt.executeQuery("SELECT * FROM items WHERE id=" + req.getParameter("id")); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items", "framework": "spring_boot"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "java-graph-cross-file-sql-injection"
    assert finding["flow_source"]["file"] == "Controller.java"
    assert finding["path"] == "Db.java"


def test_java_graph_taint_does_not_seed_servlet_response_object(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(javax.servlet.http.HttpServletResponse response) { Db.run(response); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static java.sql.Statement stmt; '
        'static void run(javax.servlet.http.HttpServletResponse response) { '
        'stmt.executeQuery("SELECT * FROM items WHERE id=" + response.getHeader("X-Id")); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items", "framework": "spring_boot"}],
    )

    assert findings == []
    assert skipped == []


def test_java_graph_taint_follows_helper_return_to_route_local_sql_sink(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(javax.servlet.http.HttpServletRequest request) { '
        'String id = Input.read(request); stmt.executeQuery("SELECT * FROM items WHERE id=" + id); } '
        'static java.sql.Statement stmt; }\n', encoding="utf-8",
    )
    (tmp_path / "Input.java").write_text(
        'class Input { static String read(javax.servlet.http.HttpServletRequest request) { '
        'return request.getParameter("id"); } }\n', encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "java-graph-cross-file-sql-injection"]
    assert finding["flow_source"]["file"] == "Input.java"
    assert finding["flow_hops"] == [{"file": "Controller.java", "line": 1, "callee": "Input.read"}]
    assert finding["path"] == "Controller.java"


def test_java_graph_taint_follows_local_request_source_to_route_local_sql_sink(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt; '
        'void handler(javax.servlet.http.HttpServletRequest request) { '
        'String id = request.getParameter("id"); '
        'stmt.executeQuery("SELECT * FROM items WHERE id=" + id); } }\n', encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "java-graph-route-sql-injection"]
    assert finding["path"] == "Controller.java" and finding["line"] == 1


def test_java_graph_taint_tracks_parameter_map_and_array_to_route_local_sql_sink(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt; '
        'void handler(javax.servlet.http.HttpServletRequest request) { '
        'java.util.Map<String, String[]> values = request.getParameterMap(); '
        'String id = ""; String[] itemValues = values.get("id"); '
        'if (itemValues != null) id = itemValues[0]; '
        'String sql = "SELECT * FROM items WHERE id=" + id; stmt.execute(sql); } }\n', encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "java-graph-route-sql-injection"]
    assert finding["path"] == "Controller.java"


def test_java_graph_taint_tracks_request_header_enumeration_to_sql_sink(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt; '
        'void handler(javax.servlet.http.HttpServletRequest request) { '
        'java.util.Enumeration<String> values = request.getHeaders("X-Account"); '
        'String value = values.nextElement(); '
        'stmt.executeQuery("SELECT * FROM users WHERE name = " + value); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/users"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "java-graph-route-sql-injection"]
    assert finding["cwe"] == ["CWE-89"]


def test_java_graph_taint_detects_dynamic_sql_in_spring_jdbc_template_query(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(javax.servlet.http.HttpServletRequest request, '
        'org.springframework.jdbc.core.JdbcTemplate jdbc) { '
        'java.util.Enumeration<String> values = request.getHeaders("X-Account"); '
        'String value = values.nextElement(); '
        'String sql = "SELECT * FROM users WHERE name = \'" + value + "\'"; '
        'jdbc.queryForObject(sql, String.class); '
        'jdbc.queryForObject("SELECT * FROM users WHERE name = ?", new Object[] {value}, String.class); } }\n',
        encoding="utf-8",
    )
    endpoints = [{"file": "Controller.java", "handler": "Controller.handler", "path": "/users"}]

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]), endpoints,
    )

    assert skipped == []
    sql_findings = [item for item in findings if item["rule_id"] == "java-graph-route-sql-injection"]
    finding, = sql_findings
    assert finding["cwe"] == ["CWE-89"]


def test_java_graph_taint_detects_spring_query_for_row_set_and_ignores_bound_sql(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(javax.servlet.http.HttpServletRequest request, '
        'org.springframework.jdbc.core.JdbcTemplate jdbc) { '
        'String value = request.getParameter("name"); '
        'String sql = "SELECT * FROM users WHERE name = " + value;\n'
        'jdbc.queryForRowSet(sql);\n'
        'jdbc.queryForRowSet("SELECT * FROM users WHERE name = ?", value);\n'
        'jdbc.queryForLong(sql);\n'
        'jdbc.queryForLong("SELECT count(*) FROM users WHERE name = ?", value);\n'
        'jdbc.queryForInt(sql);\n'
        'jdbc.queryForInt("SELECT count(*) FROM users WHERE name = ?", value); } }\n',
        encoding="utf-8",
    )
    endpoints = [{"file": "Controller.java", "handler": "Controller.handler", "path": "/users"}]

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]), endpoints,
    )

    assert skipped == []
    sql_findings = [item for item in findings if item["rule_id"] == "java-graph-route-sql-injection"]
    assert len(sql_findings) == 3
    assert all(item["cwe"] == ["CWE-89"] for item in sql_findings)


def test_java_graph_taint_preserves_request_value_across_null_fallback(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt; '
        'void handler(javax.servlet.http.HttpServletRequest request) { '
        'String value = request.getParameter("id"); '
        'if (value == null) value = ""; '
        'String sql = "SELECT * FROM users WHERE id = \'" + value + "\'"; '
        'stmt.executeQuery(sql); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/users"}],
    )

    assert skipped == []
    assert any(item["cwe"] == ["CWE-89"] for item in findings)


def test_java_graph_taint_clears_value_overwritten_on_both_if_branches(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt; '
        'void handler(javax.servlet.http.HttpServletRequest request) { '
        'String value = request.getParameter("id"); '
        'if (value == null) value = "safe"; else value = "safe"; '
        'String sql = "SELECT * FROM users WHERE id = \'" + value + "\'"; '
        'stmt.executeQuery(sql); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/users"}],
    )

    assert skipped == []
    assert findings == []


def test_java_graph_taint_uses_flow_facts_to_filter_constant_dead_branch(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt;\n'
        'void handler(javax.servlet.http.HttpServletRequest request) {\n'
        'String param = request.getParameter("id");\n'
        'int num = 86; String value;\n'
        'if ((7 * 42) - num > 200) value = "safe"; else value = param;\n'
        'String sql = "SELECT * FROM users WHERE id = \'" + value + "\'";\n'
        'stmt.executeQuery(sql);\n'
        '} }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/users"}],
    )

    assert skipped == []
    assert findings == []


def test_java_graph_taint_keeps_live_taint_when_constant_if_selects_it(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt;\n'
        'void handler(javax.servlet.http.HttpServletRequest request) {\n'
        'String param = request.getParameter("id");\n'
        'int num = 196; String value;\n'
        'if ((500 / 42) + num > 200) value = param; else value = "safe";\n'
        'String sql = "SELECT * FROM users WHERE id = \'" + value + "\'";\n'
        'stmt.executeQuery(sql);\n'
        '} }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/users"}],
    )

    assert skipped == []
    assert any(item["cwe"] == ["CWE-89"] for item in findings)


def test_java_graph_taint_merges_tainted_and_clean_unknown_if_branches(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt;\n'
        'void handler(javax.servlet.http.HttpServletRequest request) {\n'
        'String[] values = request.getParameterValues("id");\n'
        'String value;\n'
        'if (values != null && values.length > 0) value = values[0]; else value = "";\n'
        'String sql = "SELECT * FROM users WHERE id = \'" + value + "\'";\n'
        'stmt.executeQuery(sql);\n'
        '} }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/users"}],
    )

    assert skipped == []
    assert any(item["cwe"] == ["CWE-89"] for item in findings)


def test_java_graph_taint_keeps_proven_tainted_map_value_from_safe_collection_filter(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt;\n'
        'void handler(javax.servlet.http.HttpServletRequest request) {\n'
        'String param = request.getParameter("id");\n'
        'if (param == null) param = "";\n'
        'java.util.HashMap<String, Object> values = new java.util.HashMap<>();\n'
        'values.put("safe", "constant"); values.put("tainted", param);\n'
        'String value = (String) values.get("tainted");\n'
        'String sql = "SELECT * FROM users WHERE id = \'" + value + "\'";\n'
        'stmt.addBatch(sql);\n'
        '} }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/users"}],
    )

    assert skipped == []
    assert any(item["cwe"] == ["CWE-89"] for item in findings)


@pytest.mark.parametrize("key,expected_xss", [("safe", False), ("tainted", True)])
def test_java_graph_taint_tracks_constant_map_value_at_xss_sink(tmp_path, key, expected_xss):
    (tmp_path / "Controller.java").write_text(
        'import java.util.HashMap;\n'
        'class Controller {\n'
        '  void handler(javax.servlet.http.HttpServletRequest request, javax.servlet.http.HttpServletResponse response) throws Exception {\n'
        '    String param = request.getParameter("id");\n'
        '    HashMap<String, Object> values = new HashMap<>();\n'
        '    values.put("safe", "constant");\n'
        '    values.put("tainted", param);\n'
        f'    String value = (String) values.get("{key}");\n'
        '    response.getWriter().print(value);\n'
        '  }\n'
        '}\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )

    assert skipped == []
    assert any(item["cwe"] == ["CWE-79"] for item in findings) is expected_xss


def test_java_collection_precision_model_only_accepts_standard_implementations():
    assert _java_standard_collection_kind("java.util.HashMap<String, String>", b"") == "map"
    assert _java_standard_collection_kind("ArrayList<String>", b"import java.util.ArrayList;\n") == "list"
    assert _java_standard_collection_kind("List<String>", b"import java.util.*;\n") == "list"
    assert _java_standard_collection_kind("CustomMap<String, String>", b"import java.util.Map;\n") is None
    assert _java_standard_collection_kind("HashMap<String, String>", b"import com.example.HashMap;\n") is None
    assert _java_standard_collection_kind("HashMap<String, String>", b"import com.example.HashMap;\nimport java.util.*;\n") is None


@pytest.mark.parametrize("collection_setup,lookup", [
    (
        'java.util.HashMap<String, Object> values = new java.util.HashMap<>(); '
        'values.put("tainted", request.getParameter("id"));',
        'String item = (String) values.get("safe");',
    ),
    (
        'java.util.ArrayList<String> values = new java.util.ArrayList<>(); '
        'values.add("safe"); values.add(request.getParameter("id")); values.add("moresafe"); values.remove(0);',
        'String item = values.get(1);',
    ),
])
def test_java_graph_taint_keeps_untainted_collection_lookup_quiet(tmp_path, collection_setup, lookup):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt; '
        'void handler(javax.servlet.http.HttpServletRequest request) { '
        f'{collection_setup} {lookup} '
        'stmt.execute("SELECT * FROM items WHERE id=" + item); } }\n', encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )

    assert skipped == []
    assert findings == []


def test_java_graph_taint_keeps_declaration_taint_beside_a_list_read(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt; '
        'void handler(javax.servlet.http.HttpServletRequest request) { '
        'java.util.ArrayList<String> values = new java.util.ArrayList<>(); values.add("safe"); '
        'String item = values.get(0) + request.getParameter("id"); '
        'stmt.execute("SELECT * FROM items WHERE id=" + item); } }\n', encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "java-graph-route-sql-injection"]
    assert finding["path"] == "Controller.java"


@pytest.mark.parametrize("collection_setup,lookup", [
    (
        'java.util.HashMap<String, String> values = new java.util.HashMap<>(); '
        'values.put("k", request.getParameter("id")); values = new java.util.HashMap<>();',
        'String item = values.get("k");',
    ),
    (
        'java.util.ArrayList<String> values = new java.util.ArrayList<>(); '
        'values.add(request.getParameter("id")); values = new java.util.ArrayList<>(); values.add("safe");',
        'String item = values.get(0);',
    ),
])
def test_java_graph_taint_forgets_collection_contents_after_reassignment(tmp_path, collection_setup, lookup):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt; '
        'void handler(javax.servlet.http.HttpServletRequest request) { '
        f'{collection_setup} {lookup} '
        'stmt.execute("SELECT * FROM items WHERE id=" + item); } }\n', encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )

    assert skipped == []
    assert findings == []


@pytest.mark.parametrize("collection_setup,lookup", [
    (
        'java.util.HashMap<String, String> values = new java.util.HashMap<>(); '
        'values.put("k", request.getParameter("id")); values.clear();',
        'String item = values.get("k");',
    ),
    (
        'java.util.ArrayList<String> values = new java.util.ArrayList<>(); '
        'values.add(request.getParameter("id")); values.clear(); values.add("safe");',
        'String item = values.get(0);',
    ),
])
def test_java_graph_taint_forgets_collection_contents_after_clear(tmp_path, collection_setup, lookup):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt; '
        'void handler(javax.servlet.http.HttpServletRequest request) { '
        f'{collection_setup} {lookup} '
        'stmt.execute("SELECT * FROM items WHERE id=" + item); } }\n', encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )

    assert skipped == []
    assert findings == []


@pytest.mark.parametrize("collection_setup,lookup", [
    (
        'java.util.HashMap<String, String> source = new java.util.HashMap<>(); '
        'source.put("k", request.getParameter("id")); '
        'java.util.HashMap<String, String> values = new java.util.HashMap<>(); values.putAll(source);',
        'String item = values.get("k");',
    ),
    (
        'java.util.ArrayList<String> source = new java.util.ArrayList<>(); source.add(request.getParameter("id")); '
        'java.util.ArrayList<String> values = new java.util.ArrayList<>(); values.addAll(source);',
        'String item = values.get(0);',
    ),
])
def test_java_graph_taint_keeps_collection_filled_from_tainted_collection(tmp_path, collection_setup, lookup):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt; '
        'void handler(javax.servlet.http.HttpServletRequest request) { '
        f'{collection_setup} {lookup} '
        'stmt.execute("SELECT * FROM items WHERE id=" + item); } }\n', encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )

    assert skipped == []
    assert [item["rule_id"] for item in findings] == ["java-graph-route-sql-injection"]


@pytest.mark.parametrize("read_call,index,tainted", [
    ("values.toString();", 0, False),
    ("values.stream();", 0, False),
    ("values.toString();", 1, True),
    ("values.stream();", 1, True),
])
def test_java_graph_taint_keeps_list_contents_across_read_only_calls(tmp_path, read_call, index, tainted):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt; '
        'void handler(javax.servlet.http.HttpServletRequest request) { '
        'java.util.ArrayList<String> values = new java.util.ArrayList<>(); '
        f'values.add("safe"); values.add(request.getParameter("id")); {read_call} '
        f'String item = values.get({index}); '
        'stmt.execute("SELECT * FROM items WHERE id=" + item); } }\n', encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )

    assert skipped == []
    assert [item["rule_id"] for item in findings] == (["java-graph-route-sql-injection"] if tainted else [])


@pytest.mark.parametrize("callback_call,tainted", [
    ("values.forEach(item -> values.add(input));", True),
    ("values.stream().forEach(item -> values.add(input));", True),
    ("values.forEach(item -> System.out.println(item));", False),
])
def test_java_graph_taint_treats_collection_used_in_a_callback_as_changed(tmp_path, callback_call, tainted):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt; '
        'void handler(javax.servlet.http.HttpServletRequest request) { '
        'String input = request.getParameter("id"); '
        'java.util.ArrayList<String> values = new java.util.ArrayList<>(); values.add("safe"); '
        f'{callback_call} String item = values.get(0); '
        'stmt.execute("SELECT * FROM items WHERE id=" + item); } }\n', encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )

    assert skipped == []
    assert [item["rule_id"] for item in findings] == (["java-graph-route-sql-injection"] if tainted else [])


@pytest.mark.parametrize("collection_setup,callback_call,lookup,tainted", [
    (
        'java.util.ArrayList<String> values = new java.util.ArrayList<>(); '
        'values.add("safe"); values.add(request.getParameter("id"));',
        'values.forEach(x -> values.contains(x));',
        'String item = values.get(0);',
        False,
    ),
    (
        'java.util.ArrayList<String> values = new java.util.ArrayList<>(); '
        'values.add("safe"); values.add(request.getParameter("id"));',
        'values.stream().anyMatch(x -> values.size() > 1);',
        'String item = values.get(1);',
        True,
    ),
    (
        'java.util.HashMap<String, String> values = new java.util.HashMap<>(); '
        'values.put("a", "safe"); values.put("b", request.getParameter("id"));',
        'values.forEach((k, v) -> values.get(k));',
        'String item = values.get("a");',
        False,
    ),
    (
        'java.util.ArrayList<String> source = new java.util.ArrayList<>(); source.add(request.getParameter("id")); '
        'java.util.ArrayList<String> values = new java.util.ArrayList<>(); values.add("safe");',
        'source.forEach(values::add);',
        'String item = values.get(1);',
        True,
    ),
    (
        'java.util.ArrayList<String> source = new java.util.ArrayList<>(); source.add("clean"); '
        'java.util.ArrayList<String> values = new java.util.ArrayList<>(); values.add("safe");',
        'source.forEach(values::add);',
        'String item = values.get(1);',
        False,
    ),
])
def test_java_graph_taint_keeps_collection_read_inside_a_callback(
    tmp_path, collection_setup, callback_call, lookup, tainted,
):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt; '
        'void handler(javax.servlet.http.HttpServletRequest request) { '
        f'{collection_setup} {callback_call} {lookup} '
        'stmt.execute("SELECT * FROM items WHERE id=" + item); } }\n', encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )

    assert skipped == []
    assert [item["rule_id"] for item in findings] == (["java-graph-route-sql-injection"] if tainted else [])


@pytest.mark.parametrize("callback_call,tainted", [
    ('values.forEach(x -> { System.out.println(input); values.add("clean"); });', False),
    ("values.forEach(x -> { System.out.println(x); values.add(input); });", True),
    ("values.forEach(x -> { String copy = input; values.add(copy); });", True),
    ("java.util.Optional.of(input).ifPresent(v -> values.add(v));", True),
])
def test_java_graph_taint_follows_only_taint_that_a_callback_adds(tmp_path, callback_call, tainted):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt; '
        'void handler(javax.servlet.http.HttpServletRequest request) { '
        'String input = request.getParameter("id"); '
        'java.util.ArrayList<String> values = new java.util.ArrayList<>(); values.add("safe"); '
        f'{callback_call} String item = values.get(1); '
        'stmt.execute("SELECT * FROM items WHERE id=" + item); } }\n', encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )

    assert skipped == []
    assert [item["rule_id"] for item in findings] == (["java-graph-route-sql-injection"] if tainted else [])


def test_java_graph_taint_keeps_collection_copied_from_tainted_source(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt; '
        'void handler(javax.servlet.http.HttpServletRequest request) { '
        'java.util.ArrayList<String> source = new java.util.ArrayList<>(); source.add(request.getParameter("id")); '
        'java.util.ArrayList<String> values = new java.util.ArrayList<>(); values = new java.util.ArrayList<>(source); '
        'String item = values.get(0); '
        'stmt.execute("SELECT * FROM items WHERE id=" + item); } }\n', encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )

    assert skipped == []
    assert [item["rule_id"] for item in findings] == ["java-graph-route-sql-injection"]


@pytest.mark.parametrize("collection_setup,lookup", [
    (
        'java.util.HashMap<String, Object> values = new java.util.HashMap<>(); '
        'values.put("id", request.getParameter("id"));',
        'String item = (String) values.get("id");',
    ),
    (
        'java.util.ArrayList<String> values = new java.util.ArrayList<>(); '
        'values.add("safe"); values.add(request.getParameter("id"));',
        'String item = values.get(1);',
    ),
])
def test_java_graph_taint_follows_tainted_collection_lookup(tmp_path, collection_setup, lookup):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt; '
        'void handler(javax.servlet.http.HttpServletRequest request) { '
        f'{collection_setup} {lookup} '
        'stmt.execute("SELECT * FROM items WHERE id=" + item); } }\n', encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "java-graph-route-sql-injection"]
    assert finding["path"] == "Controller.java"


def test_java_graph_taint_keeps_composite_collection_lookup_and_request_flow(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt; '
        'void handler(javax.servlet.http.HttpServletRequest request) { '
        'java.util.ArrayList<String> values = new java.util.ArrayList<>(); values.add("safe"); '
        'String item = values.get(0) + request.getParameter("extra"); '
        'stmt.execute("SELECT * FROM items WHERE id=" + item); } }\n', encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "java-graph-route-sql-injection"]
    assert finding["path"] == "Controller.java"


@pytest.mark.parametrize("reset", [
    'values = new java.util.HashMap<>();',
    'values.clear();',
])
def test_java_graph_taint_resets_map_state_after_replacement_or_clear(tmp_path, reset):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt; '
        'void handler(javax.servlet.http.HttpServletRequest request) { '
        'java.util.HashMap<String, Object> values = new java.util.HashMap<>(); '
        'values.put("id", request.getParameter("id")); '
        f'{reset} String item = (String) values.get("id"); '
        'stmt.execute("SELECT * FROM items WHERE id=" + item); } }\n', encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )

    assert skipped == []
    assert findings == []


def test_java_graph_taint_does_not_assume_add_all_preserves_list_indexes(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt; '
        'void handler(javax.servlet.http.HttpServletRequest request) { '
        'java.util.ArrayList<String> values = new java.util.ArrayList<>(); values.add("safe"); '
        'java.util.ArrayList<String> extra = new java.util.ArrayList<>(); '
        'extra.add(request.getParameter("id")); values.addAll(extra); '
        'String item = values.get(1); stmt.execute("SELECT * FROM items WHERE id=" + item); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "java-graph-route-sql-injection"]
    assert finding["path"] == "Controller.java"


def test_java_graph_taint_keeps_local_request_parameterized_sql_quiet(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Connection connection; '
        'void handler(javax.servlet.http.HttpServletRequest request) throws Exception { '
        'String id = request.getParameter("id"); '
        'connection.prepareStatement("SELECT * FROM items WHERE id = ?"); } }\n', encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )

    assert skipped == []
    assert findings == []


def test_java_graph_taint_prunes_sql_flow_proven_dead_by_constant_branch(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { static java.sql.Statement stmt; '
        'void handler(javax.servlet.http.HttpServletRequest request) { '
        'String input = request.getParameter("id"); String query; '
        'if (false) query = input; else query = "fixed"; stmt.execute(query); } }\n', encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )

    assert skipped == []
    assert findings == []


def test_java_graph_taint_prunes_xss_flow_proven_dead_by_constant_branch(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(javax.servlet.http.HttpServletRequest request, '
        'javax.servlet.http.HttpServletResponse response) throws Exception {\n'
        'String input = request.getParameter("id");\n'
        'String output = true ? "fixed" : input;\n'
        'response.getWriter().println(output);\n} }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items", "framework": "servlet"}],
    )

    assert skipped == []
    assert findings == []


def test_java_graph_taint_keeps_live_xss_flow_after_constant_branch_proof(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(javax.servlet.http.HttpServletRequest request, '
        'javax.servlet.http.HttpServletResponse response) throws Exception {\n'
        'String input = request.getParameter("id");\n'
        'String output = false ? "fixed" : input;\n'
        'response.getWriter().println(output);\n} }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items", "framework": "servlet"}],
    )

    assert skipped == []
    assert [finding["rule_id"] for finding in findings] == ["java-graph-route-reflected-xss"]


def test_java_graph_taint_traces_nested_helper_return_to_route_local_sql_sink(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(javax.servlet.http.HttpServletRequest request) { '
        'String id = InputFacade.read(request); stmt.executeQuery("SELECT * FROM items WHERE id=" + id); } '
        'static java.sql.Statement stmt; }\n', encoding="utf-8",
    )
    (tmp_path / "InputFacade.java").write_text(
        'class InputFacade { static String read(javax.servlet.http.HttpServletRequest request) { '
        'return Input.read(request); } }\n', encoding="utf-8",
    )
    (tmp_path / "Input.java").write_text(
        'class Input { static String read(javax.servlet.http.HttpServletRequest request) { '
        'return request.getParameter("id"); } }\n', encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "java-graph-cross-file-sql-injection"]
    assert finding["flow_source"] == {"file": "InputFacade.java", "line": 1}
    assert finding["flow_hops"] == [{"file": "Controller.java", "line": 1, "callee": "InputFacade.read"}]


def test_java_graph_taint_keeps_helper_return_to_parameterized_route_local_sql_quiet(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(javax.servlet.http.HttpServletRequest request) throws Exception { '
        'String id = Input.read(request); connection.prepareStatement("SELECT * FROM items WHERE id = ?"); } '
        'static java.sql.Connection connection; }\n', encoding="utf-8",
    )
    (tmp_path / "Input.java").write_text(
        'class Input { static String read(javax.servlet.http.HttpServletRequest request) { '
        'return request.getParameter("id"); } }\n', encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items"}],
    )

    assert skipped == []
    assert findings == []


def test_java_graph_taint_follows_route_input_into_jdbc_prepare_call(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(String itemId) { Db.run(itemId); } }\n', encoding="utf-8"
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static java.sql.Connection connection; '
        'static void run(String value) throws Exception { '
        'connection.prepareCall("{call find_items(\'" + value + "\')}"); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items/{itemId}"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "java-graph-cross-file-sql-injection"]
    assert finding["flow_source"] == {"file": "Controller.java", "line": 1}
    assert finding["path"] == "Db.java"
    assert finding["line"] == 1


def test_java_graph_taint_tracks_object_field_alias_to_sql(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(String itemId) { Db.run(itemId); } }\n', encoding="utf-8"
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static java.sql.Statement stmt; static void run(String value) { '
        'state.query = value; stmt.executeQuery("SELECT * FROM items WHERE id=" + state.query); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items/{itemId}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "java-graph-cross-file-sql-injection"
    assert finding["path"] == "Db.java"


def test_java_graph_follows_route_input_to_cross_file_open_redirect(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(String destination) { Redirector.go(destination); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Redirector.java").write_text(
        'class Redirector { static javax.servlet.http.HttpServletResponse response; '
        'static void go(String value) { response.sendRedirect(value); } }\n',
        encoding="utf-8",
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.java", "handler": "Controller.handler", "path": "/next/{destination}"}]

    annotate_route_reachable_findings(
        evidence, modules, endpoints, tmp_path, build_call_graph(tmp_path, ["java"]),
    )

    finding, = evidence["findings"]
    assert finding["rule_id"] == "java-graph-cross-file-open-redirect"
    assert finding["cwe"] == ["CWE-601"]
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-open-redirect"


def test_java_graph_follows_route_input_to_cross_file_template_source_and_cli_flow(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(String source) { Renderer.render(source); } }\n', encoding="utf-8"
    )
    (tmp_path / "Renderer.java").write_text(
        'class Renderer { static void render(String source) throws Exception { '
        'new Template("user", new StringReader(source), configuration); } }\n', encoding="utf-8"
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.java", "handler": "Controller.handler", "path": "/render/{source}"}]

    annotate_route_reachable_findings(
        evidence, modules, endpoints, tmp_path, build_call_graph(tmp_path, ["java"]),
    )

    finding, = [item for item in evidence["findings"] if item["cwe"] == ["CWE-1336"]]
    assert finding["rule_id"] == "java-graph-cross-file-template-injection"
    path, = [item for item in evidence["dataflow_paths"] if item["sink"]["file"] == "Renderer.java"]
    assert path["category"] == "request-input-to-template-injection"


def test_java_graph_follows_route_input_to_cross_file_jndi_lookup_and_cli_flow(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(String name) { Registry.resolve(name); } }\n', encoding="utf-8"
    )
    (tmp_path / "Registry.java").write_text(
        'class Registry { static Object context; static Object resolve(String name) throws Exception { '
        'return context.lookup(name); } }\n', encoding="utf-8"
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.java", "handler": "Controller.handler", "path": "/lookup/{name}"}]

    annotate_route_reachable_findings(
        evidence, modules, endpoints, tmp_path, build_call_graph(tmp_path, ["java"]),
    )

    finding, = [item for item in evidence["findings"] if item["cwe"] == ["CWE-90"]]
    assert finding["rule_id"] == "java-graph-cross-file-jndi-injection"
    path, = [item for item in evidence["dataflow_paths"] if item["sink"]["file"] == "Registry.java"]
    assert path["category"] == "request-input-to-jndi-injection"


def test_java_graph_tracks_request_xml_to_entity_enabled_document_builder_and_cli_flow(tmp_path):
    (tmp_path / "Controller.java").write_text(
        "class Controller { void handler(HttpServletRequest request) throws Exception { "
        'XmlParser.parseXml(request.getParameter("xml")); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "XmlParser.java").write_text(
        "class XmlParser { static Object parseXml(String xml) throws Exception { "
        "DocumentBuilderFactory factory = DocumentBuilderFactory.newInstance(); "
        'factory.setFeature("http://xml.org/sax/features/external-general-entities", true); '
        "DocumentBuilder builder = factory.newDocumentBuilder(); "
        "return builder.parse(new InputSource(new StringReader(xml))); } }\n",
        encoding="utf-8",
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.java", "handler": "Controller.handler", "path": "/xml"}]

    annotate_route_reachable_findings(
        evidence, modules, endpoints, tmp_path, build_call_graph(tmp_path, ["java"]),
    )

    finding, = [item for item in evidence["findings"] if item["cwe"] == ["CWE-611"]]
    assert finding["rule_id"] == "java-graph-cross-file-xxe"
    assert "XML parser" in finding["rule_name"]
    assert "external entity processing" in finding["message"]
    assert finding["path"] == "XmlParser.java"
    path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "external-input-to-xxe"


def test_java_graph_keeps_disabled_external_entities_quiet(tmp_path):
    (tmp_path / "Controller.java").write_text(
        "class Controller { void handler(HttpServletRequest request) throws Exception { "
        'String xml = request.getParameter("xml"); '
        "DocumentBuilderFactory factory = DocumentBuilderFactory.newInstance(); "
        'factory.setFeature("http://xml.org/sax/features/external-general-entities", true); '
        'factory.setFeature("http://xml.org/sax/features/external-general-entities", false); '
        "DocumentBuilder builder = factory.newDocumentBuilder(); "
        "builder.parse(new InputSource(new StringReader(xml))); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path,
        build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/xml"}],
    )

    assert skipped == []
    assert not any(finding["cwe"] == ["CWE-611"] for finding in findings)


def test_java_graph_does_not_treat_project_xml_facade_as_a_jaxp_parser(tmp_path):
    (tmp_path / "Controller.java").write_text(
        "class Controller { void handler(HttpServletRequest request) { "
        'FakeFactory factory = new FakeFactory(); '
        'factory.setFeature("external-general-entities", true); '
        'FakeBuilder builder = factory.newDocumentBuilder(); '
        'builder.parse(request.getParameter("xml")); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "FakeFactory.java").write_text(
        "class FakeFactory { void setFeature(String name, boolean enabled) {} "
        "FakeBuilder newDocumentBuilder() { return new FakeBuilder(); } }\n",
        encoding="utf-8",
    )
    (tmp_path / "FakeBuilder.java").write_text(
        "class FakeBuilder { Object parse(String value) { return value; } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path,
        build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/xml"}],
    )

    assert skipped == []
    assert not any(finding["cwe"] == ["CWE-611"] for finding in findings)


def test_java_graph_follows_route_input_to_cross_file_ldap_filter(tmp_path):
    (tmp_path / "Handler.java").write_text(
        "class Handler { SearchService service; void handle(HttpServletRequest request) { "
        'service.search(request.getParameter("uid")); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "SearchService.java").write_text(
        "class SearchService { DirContext context; void search(String filter) { "
        'context.search("dc=example", filter, new SearchControls()); } }\n',
        encoding="utf-8",
    )
    endpoint = [{"file": "Handler.java", "handler": "Handler.handle", "path": "/users"}]

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]), endpoint
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "java-graph-cross-file-ldap-injection"]
    assert finding["cwe"] == ["CWE-90"]
    assert finding["path"] == "SearchService.java"


def test_java_graph_keeps_parameterized_ldap_filter_quiet(tmp_path):
    (tmp_path / "Handler.java").write_text(
        "class Handler { SearchService service; void handle(HttpServletRequest request) { "
        'service.search(request.getParameter("uid")); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "SearchService.java").write_text(
        "class SearchService { DirContext context; void search(String uid) { "
        'context.search("dc=example", "(uid={0})", new Object[] { uid }, new SearchControls()); } }\n',
        encoding="utf-8",
    )
    endpoint = [{"file": "Handler.java", "handler": "Handler.handle", "path": "/users"}]

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]), endpoint
    )

    assert findings == []
    assert skipped == []


def test_java_graph_keeps_ldap_filter_encoder_assignment_quiet(tmp_path):
    (tmp_path / "Handler.java").write_text(
        "class Handler { SearchService service; void handle(HttpServletRequest request) { "
        'service.search(request.getParameter("uid")); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "SearchService.java").write_text(
        "class SearchService { DirContext context; void search(String uid) { "
        "String safe = LdapEncoder.filterEncode(uid); "
        'context.search("dc=example", "(uid=" + safe + ")", new SearchControls()); } }\n',
        encoding="utf-8",
    )
    endpoint = [{"file": "Handler.java", "handler": "Handler.handle", "path": "/users"}]

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]), endpoint
    )

    assert findings == []
    assert skipped == []


def test_java_graph_keeps_server_owned_jndi_name_quiet(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(String ignored) { Registry.resolve(); } }\n', encoding="utf-8"
    )
    (tmp_path / "Registry.java").write_text(
        'class Registry { static Object context; static Object resolve() throws Exception { '
        'return context.lookup("java:comp/env/service"); } }\n', encoding="utf-8"
    )
    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/lookup/{ignored}"}],
    )

    assert skipped == []
    assert not any(finding["cwe"] == ["CWE-90"] for finding in findings)


def test_java_graph_keeps_static_template_source_with_user_context_quiet(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(String name) { Renderer.render(name); } }\n', encoding="utf-8"
    )
    (tmp_path / "Renderer.java").write_text(
        'class Renderer { static void render(String name) throws Exception { '
        'new Template("user", new StringReader("Hello"), configuration); } }\n', encoding="utf-8"
    )
    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/render/{name}"}],
    )

    assert skipped == []
    assert not any(finding["cwe"] == ["CWE-1336"] for finding in findings)


def test_java_graph_keeps_fixed_local_redirect_quiet(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(String destination) { Redirector.go(destination); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Redirector.java").write_text(
        'class Redirector { static javax.servlet.http.HttpServletResponse response; '
        'static void go(String value) { response.sendRedirect("/dashboard"); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/next/{destination}"}],
    )

    assert findings == []
    assert skipped == []


def test_java_graph_taint_follows_route_parameter_to_cross_file_ssrf(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { String handler(String url) { return Fetcher.load(url); } }\n', encoding="utf-8"
    )
    (tmp_path / "Fetcher.java").write_text(
        'class Fetcher { static RestTemplate client; static Object load(String url) { return client.getForObject(url, String.class); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "java-graph-cross-file-ssrf"
    assert finding["cwe"] == ["CWE-918"]
    assert finding["path"] == "Fetcher.java" and finding["line"] == 1


def test_java_graph_taint_follows_route_url_through_jdk_httpclient_request(tmp_path):
    (tmp_path / "Proxy.java").write_text(
        "class Proxy { String handler(String url) throws Exception { "
        "java.net.http.HttpRequest request = java.net.http.HttpRequest.newBuilder("
        "java.net.URI.create(url)).build(); "
        "java.net.http.HttpClient client = java.net.http.HttpClient.newHttpClient(); "
        "return client.send(request, java.net.http.HttpResponse.BodyHandlers.ofString()).body(); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Proxy.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["cwe"] == ["CWE-918"]]
    assert finding["rule_id"] == "java-graph-route-ssrf"
    assert finding["path"] == "Proxy.java"


@pytest.mark.parametrize("builder_decl", ["var", "java.net.http.HttpRequest.Builder"])
def test_java_graph_taint_tracks_staged_http_request_builder_url(tmp_path, builder_decl):
    (tmp_path / "Proxy.java").write_text(
        "class Proxy {\n"
        "  String handler(String url) throws Exception {\n"
        f"    {builder_decl} builder = java.net.http.HttpRequest.newBuilder();\n"
        "    builder.uri(java.net.URI.create(url));\n"
        "    var request = builder.build();\n"
        "    var client = java.net.http.HttpClient.newHttpClient();\n"
        "    return client.send(request, java.net.http.HttpResponse.BodyHandlers.ofString()).body();\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Proxy.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["cwe"] == ["CWE-918"]]
    assert finding["rule_id"] == "java-graph-route-ssrf"
    assert finding["line"] == 7


def test_java_graph_taint_tracks_fluent_http_request_builder_url(tmp_path):
    (tmp_path / "Proxy.java").write_text(
        "class Proxy { String handler(String url) throws Exception { "
        "var request = java.net.http.HttpRequest.newBuilder()"
        ".uri(java.net.URI.create(url)).build(); "
        "var client = java.net.http.HttpClient.newHttpClient(); "
        "return client.send(request, java.net.http.HttpResponse.BodyHandlers.ofString()).body(); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Proxy.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["cwe"] == ["CWE-918"]]
    assert finding["rule_id"] == "java-graph-route-ssrf"
    assert finding["line"] == 1


def test_java_graph_keeps_fixed_fluent_http_request_builder_url_quiet(tmp_path):
    (tmp_path / "Proxy.java").write_text(
        "class Proxy { String handler(String url) throws Exception { "
        "var request = java.net.http.HttpRequest.newBuilder()"
        ".uri(java.net.URI.create(\"https://api.example.test/status\")).build(); "
        "var client = java.net.http.HttpClient.newHttpClient(); "
        "return client.send(request, java.net.http.HttpResponse.BodyHandlers.ofString()).body(); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Proxy.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    assert not any(item["cwe"] == ["CWE-918"] for item in findings)


def test_java_graph_keeps_fixed_staged_http_request_builder_url_quiet(tmp_path):
    (tmp_path / "Proxy.java").write_text(
        "class Proxy { String handler(String url) throws Exception { "
        "var builder = java.net.http.HttpRequest.newBuilder(); "
        "builder.uri(java.net.URI.create(\"https://api.example.test/status\")); "
        "var request = builder.build(); "
        "var client = java.net.http.HttpClient.newHttpClient(); "
        "return client.send(request, java.net.http.HttpResponse.BodyHandlers.ofString()).body(); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Proxy.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    assert not any(item["cwe"] == ["CWE-918"] for item in findings)


def test_java_graph_clears_staged_http_request_builder_after_factory_reset(tmp_path):
    (tmp_path / "Proxy.java").write_text(
        "class Proxy { String handler(String url) throws Exception { "
        "var builder = java.net.http.HttpRequest.newBuilder(); "
        "builder.uri(java.net.URI.create(url)); "
        "builder = java.net.http.HttpRequest.newBuilder(); "
        "builder.uri(java.net.URI.create(\"https://api.example.test/status\")); "
        "var request = builder.build(); "
        "var client = java.net.http.HttpClient.newHttpClient(); "
        "return client.send(request, java.net.http.HttpResponse.BodyHandlers.ofString()).body(); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Proxy.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    assert not any(item["cwe"] == ["CWE-918"] for item in findings)


def test_java_graph_clears_staged_http_request_builder_after_fixed_uri_overwrite(tmp_path):
    (tmp_path / "Proxy.java").write_text(
        "class Proxy { String handler(String url) throws Exception { "
        "var builder = java.net.http.HttpRequest.newBuilder(); "
        "builder.uri(java.net.URI.create(url)); "
        "builder.uri(java.net.URI.create(\"https://api.example.test/status\")); "
        "var request = builder.build(); "
        "var client = java.net.http.HttpClient.newHttpClient(); "
        "return client.send(request, java.net.http.HttpResponse.BodyHandlers.ofString()).body(); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Proxy.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    assert not any(item["cwe"] == ["CWE-918"] for item in findings)


@pytest.mark.parametrize("factory", [
    "java.net.http.HttpClient.newHttpClient()",
    "java.net.http.HttpClient.newBuilder().build()",
])
def test_java_graph_taint_infers_var_httpclient_from_standard_factory(tmp_path, factory):
    (tmp_path / "Proxy.java").write_text(
        "class Proxy { String handler(String url) throws Exception { "
        "java.net.http.HttpRequest request = java.net.http.HttpRequest.newBuilder("
        "java.net.URI.create(url)).build(); "
        f"var client = {factory}; "
        "return client.send(request, java.net.http.HttpResponse.BodyHandlers.ofString()).body(); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Proxy.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["cwe"] == ["CWE-918"]]
    assert finding["rule_id"] == "java-graph-route-ssrf"


def test_java_graph_taint_follows_route_url_into_apache_httpclient_execute(tmp_path):
    (tmp_path / "Proxy.java").write_text(
        "class Proxy { String handler(String url) throws Exception { "
        "org.apache.http.client.methods.HttpGet request = new org.apache.http.client.methods.HttpGet(url); "
        "org.apache.http.impl.client.CloseableHttpClient client = "
        "org.apache.http.impl.client.HttpClients.createDefault(); "
        "return client.execute(request).getEntity().toString(); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Proxy.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["cwe"] == ["CWE-918"]]
    assert finding["rule_id"] == "java-graph-route-ssrf"


@pytest.mark.parametrize("factory", ["createDefault", "createSystem", "createMinimal"])
@pytest.mark.parametrize(
    "import_path",
    [
        "org.apache.http.impl.client.HttpClients",
        "org.apache.hc.client5.http.impl.classic.HttpClients",
    ],
)
def test_java_graph_taint_infers_var_apache_httpclient_from_imported_factory(tmp_path, import_path, factory):
    request_type = (
        "org.apache.hc.client5.http.classic.methods.HttpGet"
        if "client5" in import_path
        else "org.apache.http.client.methods.HttpGet"
    )
    (tmp_path / "Proxy.java").write_text(
        f"import {import_path}; "
        "class Proxy { String handler(String url) throws Exception { "
        f"{request_type} request = new {request_type}(url); "
        f"var client = HttpClients.{factory}(); "
        "return client.execute(request).getEntity().toString(); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Proxy.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["cwe"] == ["CWE-918"]]
    assert finding["rule_id"] == "java-graph-route-ssrf"


def test_java_graph_keeps_safe_and_unrelated_execute_calls_quiet(tmp_path):
    (tmp_path / "Proxy.java").write_text(
        "class Proxy { Object handler(String url) throws Exception { "
        "org.apache.http.client.methods.HttpGet safe = new org.apache.http.client.methods.HttpGet("
        "\"https://api.example.test/status\"); "
        "org.apache.http.impl.client.CloseableHttpClient client = "
        "org.apache.http.impl.client.HttpClients.createDefault(); client.execute(safe); "
        "FakeClient fake = new FakeClient(); return fake.execute(url); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Proxy.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    assert not any(item["cwe"] == ["CWE-918"] for item in findings)


def test_java_graph_keeps_var_fake_httpclients_factory_quiet(tmp_path):
    (tmp_path / "Proxy.java").write_text(
        "class Proxy { String handler(String url) throws Exception { "
        "org.apache.http.client.methods.HttpGet request = new org.apache.http.client.methods.HttpGet(url); "
        "var client = FakeHttpClients.createDefault(); "
        "return client.execute(request).getEntity().toString(); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Proxy.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    assert not any(item["cwe"] == ["CWE-918"] for item in findings)


def test_java_graph_follows_unique_interface_httpclient_implementation(tmp_path):
    (tmp_path / "Outbound.java").write_text(
        "interface Outbound { void fetch(org.apache.http.client.methods.HttpGet request); }\n",
        encoding="utf-8",
    )
    (tmp_path / "Impl.java").write_text(
        "class Impl implements Outbound { "
        "org.apache.http.impl.client.CloseableHttpClient client = "
        "org.apache.http.impl.client.HttpClients.createDefault(); "
        "public void fetch(org.apache.http.client.methods.HttpGet request) throws Exception { client.execute(request); } }\n",
        encoding="utf-8",
    )
    (tmp_path / "Handler.java").write_text(
        "class Handler { final Outbound outbound = new Impl(); void handle(String url) throws Exception { "
        "org.apache.http.client.methods.HttpGet request = new org.apache.http.client.methods.HttpGet(url); "
        "outbound.fetch(request); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Handler.java", "handler": "Handler.handle", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["cwe"] == ["CWE-918"]]
    assert finding["rule_id"] == "java-graph-cross-file-ssrf"


def test_java_interface_ssrf_flow_maps_to_cli_dataflow_category(tmp_path):
    (tmp_path / "Outbound.java").write_text(
        "interface Outbound { void fetch(org.apache.http.client.methods.HttpGet request); }\n",
        encoding="utf-8",
    )
    (tmp_path / "Impl.java").write_text(
        "class Impl implements Outbound { "
        "org.apache.http.impl.client.CloseableHttpClient client = "
        "org.apache.http.impl.client.HttpClients.createDefault(); "
        "public void fetch(org.apache.http.client.methods.HttpGet request) throws Exception { client.execute(request); } }\n",
        encoding="utf-8",
    )
    (tmp_path / "Handler.java").write_text(
        "class Handler { final Outbound outbound = new Impl(); void handle(String url) throws Exception { "
        "org.apache.http.client.methods.HttpGet request = new org.apache.http.client.methods.HttpGet(url); "
        "outbound.fetch(request); } }\n",
        encoding="utf-8",
    )
    modules, _module_graph, _warnings = build_module_graph(tmp_path)
    endpoints = [{"file": "Handler.java", "handler": "Handler.handle", "method": "GET", "path": "/proxy/{url}", "unresolved": False}]
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, endpoints, tmp_path, build_call_graph(tmp_path, ["java"]),
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "java-graph-cross-file-ssrf"]
    assert finding["category"] == "security"
    path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "request-input-to-ssrf"
    assert path["sink"] == {"file": "Impl.java", "line": 1}


def test_java_graph_keeps_ambiguous_interface_httpclient_implementations_unresolved(tmp_path):
    (tmp_path / "Proxy.java").write_text(
        "interface Outbound { void fetch(org.apache.http.client.methods.HttpGet request); } "
        "class Impl implements Outbound { "
        "org.apache.http.impl.client.CloseableHttpClient client = "
        "org.apache.http.impl.client.HttpClients.createDefault(); "
        "public void fetch(org.apache.http.client.methods.HttpGet request) throws Exception { client.execute(request); } } "
        "class FakeImpl implements Outbound { public void fetch(org.apache.http.client.methods.HttpGet request) {} } "
        "class Handler { Outbound outbound; void handle(String url) throws Exception { "
        "org.apache.http.client.methods.HttpGet request = new org.apache.http.client.methods.HttpGet(url); "
        "outbound.fetch(request); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Handler.handle", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    assert not any(item["cwe"] == ["CWE-918"] for item in findings)


def test_java_graph_does_not_reuse_interface_field_binding_after_local_shadow(tmp_path):
    (tmp_path / "Proxy.java").write_text(
        "interface Outbound { void fetch(org.apache.http.client.methods.HttpGet request); } "
        "class Impl implements Outbound { "
        "org.apache.http.impl.client.CloseableHttpClient client = "
        "org.apache.http.impl.client.HttpClients.createDefault(); "
        "public void fetch(org.apache.http.client.methods.HttpGet request) throws Exception { client.execute(request); } } "
        "class Handler { final Outbound outbound = new Impl(); "
        "void handle(String url) throws Exception { Outbound outbound = lookup(); "
        "org.apache.http.client.methods.HttpGet request = new org.apache.http.client.methods.HttpGet(url); "
        "outbound.fetch(request); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Handler.handle", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    assert not any(item["cwe"] == ["CWE-918"] for item in findings)


@pytest.mark.parametrize("dispatch", ["execute", "enqueue"])
def test_java_graph_taint_follows_route_url_through_okhttp_new_call(tmp_path, dispatch):
    dispatch_call = (
        "client.newCall(request).execute(); return \"done\";"
        if dispatch == "execute"
        else "client.newCall(request).enqueue(callback); return \"queued\";"
    )
    callback_parameter = "" if dispatch == "execute" else ", okhttp3.Callback callback"
    (tmp_path / "Proxy.java").write_text(
        "class Proxy { String handler(String url"
        f"{callback_parameter}) throws Exception {{ "
        "okhttp3.Request request = new okhttp3.Request.Builder().url(url).build(); "
        "okhttp3.OkHttpClient client = new okhttp3.OkHttpClient(); "
        f"{dispatch_call} }} }}\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Proxy.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["cwe"] == ["CWE-918"]]
    assert finding["rule_id"] == "java-graph-route-ssrf"


def test_java_graph_keeps_fake_okhttp_new_call_quiet(tmp_path):
    (tmp_path / "Proxy.java").write_text(
        "class Proxy { Object handler(String url) { FakeClient client = new FakeClient(); "
        "FakeRequest request = new FakeRequest(url); return client.newCall(request).execute(); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Proxy.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    assert not any(item["cwe"] == ["CWE-918"] for item in findings)


@pytest.mark.parametrize("method", ["openConnection", "openStream"])
def test_java_graph_taint_follows_route_url_into_java_net_url_open_calls(tmp_path, method):
    (tmp_path / "Proxy.java").write_text(
        "class Proxy { Object handler(String url) throws Exception { "
        "java.net.URL target = new java.net.URL(url); "
        f"return target.{method}(); }}}}\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Proxy.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["cwe"] == ["CWE-918"]]
    assert finding["rule_id"] == "java-graph-route-ssrf"


def test_java_graph_keeps_fixed_url_and_fake_open_connection_quiet(tmp_path):
    (tmp_path / "Proxy.java").write_text(
        "class Proxy { Object handler(String url) throws Exception { "
        "java.net.URL target = new java.net.URL(\"https://api.example.test/status\"); "
        "target.openConnection(); FakeClient fake = new FakeClient(); "
        "fake.openConnection(url); return fake.toURL().openConnection(); }}\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Proxy.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    assert not any(item["cwe"] == ["CWE-918"] for item in findings)


def test_java_graph_taint_follows_route_url_through_uri_to_url_conversion(tmp_path):
    (tmp_path / "Proxy.java").write_text(
        "class Proxy { Object handler(String url) throws Exception { "
        "return java.net.URI.create(url).toURL().openConnection(); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Proxy.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["cwe"] == ["CWE-918"]]
    assert finding["rule_id"] == "java-graph-route-ssrf"


def test_java_graph_taint_follows_route_url_through_injected_jdk_httpclient_field(tmp_path):
    (tmp_path / "Proxy.java").write_text(
        "class Proxy { private final java.net.http.HttpClient client = "
        "java.net.http.HttpClient.newHttpClient(); "
        "String handler(String url) throws Exception { "
        "java.net.http.HttpRequest request = java.net.http.HttpRequest.newBuilder("
        "java.net.URI.create(url)).build(); "
        "return client.send(request, java.net.http.HttpResponse.BodyHandlers.ofString()).body(); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Proxy.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["cwe"] == ["CWE-918"]]
    assert finding["rule_id"] == "java-graph-route-ssrf"
    assert finding["path"] == "Proxy.java"


def test_java_graph_taint_follows_route_url_through_inherited_jdk_httpclient_field(tmp_path):
    (tmp_path / "Proxy.java").write_text(
        "class BaseProxy { protected final java.net.http.HttpClient client = "
        "java.net.http.HttpClient.newHttpClient(); } "
        "class Proxy extends BaseProxy { String handler(String url) throws Exception { "
        "java.net.http.HttpRequest request = java.net.http.HttpRequest.newBuilder("
        "java.net.URI.create(url)).build(); "
        "return client.send(request, java.net.http.HttpResponse.BodyHandlers.ofString()).body(); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Proxy.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["cwe"] == ["CWE-918"]]
    assert finding["rule_id"] == "java-graph-route-ssrf"


def test_java_graph_taint_follows_route_url_through_cross_file_inherited_httpclient_field(tmp_path):
    (tmp_path / "BaseProxy.java").write_text(
        "class BaseProxy { protected final java.net.http.HttpClient client = "
        "java.net.http.HttpClient.newHttpClient(); }\n",
        encoding="utf-8",
    )
    (tmp_path / "Proxy.java").write_text(
        "class Proxy extends BaseProxy { String handler(String url) throws Exception { "
        "java.net.http.HttpRequest request = java.net.http.HttpRequest.newBuilder("
        "java.net.URI.create(url)).build(); "
        "return client.send(request, java.net.http.HttpResponse.BodyHandlers.ofString()).body(); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Proxy.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["cwe"] == ["CWE-918"]]
    assert finding["rule_id"] == "java-graph-route-ssrf"


def test_java_graph_taint_recognizes_repo_subclass_of_jdk_httpclient(tmp_path):
    (tmp_path / "Proxy.java").write_text(
        "abstract class WrappedClient extends java.net.http.HttpClient {} "
        "class Proxy { private final WrappedClient client = null; "
        "String handler(String url) throws Exception { "
        "java.net.http.HttpRequest request = java.net.http.HttpRequest.newBuilder("
        "java.net.URI.create(url)).build(); "
        "return client.send(request, java.net.http.HttpResponse.BodyHandlers.ofString()).body(); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Proxy.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["cwe"] == ["CWE-918"]]
    assert finding["rule_id"] == "java-graph-route-ssrf"


def test_java_graph_keeps_fixed_jdk_httpclient_url_and_other_send_methods_quiet(tmp_path):
    (tmp_path / "Proxy.java").write_text(
        "class Proxy { String safe(String value) throws Exception { "
        "java.net.http.HttpRequest request = java.net.http.HttpRequest.newBuilder("
        "java.net.URI.create(\"https://api.example.test/status\")).build(); "
        "java.net.http.HttpClient client = java.net.http.HttpClient.newHttpClient(); "
        "client.send(request, java.net.http.HttpResponse.BodyHandlers.ofString()); "
        "FakeClient fake = new FakeClient(); return fake.send(value); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]), [],
    )

    assert skipped == []
    assert not any(item["cwe"] == ["CWE-918"] for item in findings)


def test_java_graph_does_not_use_shadowed_httpclient_field_for_fake_local_send(tmp_path):
    (tmp_path / "Proxy.java").write_text(
        "class Proxy { private final java.net.http.HttpClient client = "
        "java.net.http.HttpClient.newHttpClient(); "
        "Object handler(String url) { FakeClient client = new FakeClient(); "
        "return client.send(url); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Proxy.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    assert not any(item["cwe"] == ["CWE-918"] for item in findings)


def test_java_graph_stops_local_httpclient_shadow_at_its_block_boundary(tmp_path):
    (tmp_path / "Proxy.java").write_text(
        "class Proxy { private final java.net.http.HttpClient client = "
        "java.net.http.HttpClient.newHttpClient(); "
        "String handler(String url) throws Exception { "
        "java.net.http.HttpRequest request = java.net.http.HttpRequest.newBuilder("
        "java.net.URI.create(url)).build(); "
        "{ FakeClient client = new FakeClient(); client.send(url); } "
        "return client.send(request, java.net.http.HttpResponse.BodyHandlers.ofString()).body(); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Proxy.java", "handler": "Proxy.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["cwe"] == ["CWE-918"]]
    assert finding["rule_id"] == "java-graph-route-ssrf"


def test_java_graph_taint_follows_route_parameter_to_cross_file_file_read(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { String handler(String fileName) { return Storage.read(fileName); } }\n', encoding="utf-8"
    )
    (tmp_path / "Storage.java").write_text(
        'class Storage { static String read(String name) throws Exception { return java.nio.file.Files.readString(java.nio.file.Path.of(name)); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/files/{fileName}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "java-graph-cross-file-path-traversal"
    assert finding["cwe"] == ["CWE-22"]


def test_java_graph_path_flow_checks_destination_of_files_move(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(String fileName) throws Exception { '
        'java.nio.file.Files.move(java.nio.file.Path.of("/srv/old"), '
        'java.nio.file.Path.of(fileName)); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/files/{fileName}"}],
    )

    path_findings = [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert len(path_findings) == 1
    assert path_findings[0]["rule_id"] == "java-graph-route-path-traversal"
    assert skipped == []


def test_java_graph_path_flow_keeps_moved_basename_destination_remains_tainted(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(String fileName) throws Exception { '
        'java.nio.file.Files.move(java.nio.file.Path.of("/srv/old"), '
        'java.nio.file.Path.of(fileName).getFileName()); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/files/{fileName}"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


@pytest.mark.parametrize(
    "copy_call",
    [
        'java.nio.file.Files.copy(java.nio.file.Path.of("/srv/source"), '
        'java.nio.file.Path.of(fileName));',
        'java.nio.file.Files.copy(java.nio.file.Path.of(fileName), '
        'java.nio.file.Path.of("/srv/destination"));',
    ],
)
def test_java_graph_path_flow_checks_path_arguments_to_files_copy(tmp_path, copy_call):
    (tmp_path / "Controller.java").write_text(
        f'class Controller {{ void handler(String fileName) throws Exception {{ {copy_call} }} }}\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/files/{fileName}"}],
    )

    path_findings = [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert len(path_findings) == 1
    assert path_findings[0]["rule_id"] == "java-graph-route-path-traversal"
    assert skipped == []


def test_java_graph_path_flow_keeps_copied_basename_destination_remains_tainted(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(String fileName) throws Exception { '
        'java.nio.file.Files.copy(java.nio.file.Path.of("/srv/source"), '
        'java.nio.file.Path.of(fileName).getFileName()); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/files/{fileName}"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def test_java_graph_path_flow_does_not_treat_files_copy_input_stream_as_path(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(javax.servlet.http.HttpServletRequest request) throws Exception { '
        'java.nio.file.Files.copy(request.getInputStream(), java.nio.file.Path.of("/srv/destination")); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/files"}],
    )

    assert not [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert skipped == []


def test_java_graph_taint_tracks_file_stream_and_file_object_sinks(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(String fileName) throws Exception { Storage.open(fileName); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Storage.java").write_text(
        'class Storage { static void open(String name) throws Exception {\n'
        'new java.io.FileInputStream(name);\n'
        'new java.io.FileOutputStream(name);\n'
        'java.io.File file = new java.io.File(name);\n'
        'file.exists();\n'
        'new java.io.FileInputStream("safe.txt");\n'
        '} }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/files/{fileName}"}],
    )

    assert skipped == []
    path_findings = [item for item in findings if item["cwe"] == ["CWE-22"]]
    assert len(path_findings) == 3
    assert all(item["path"] == "Storage.java" for item in path_findings)


def test_java_graph_taint_tracks_request_parameter_through_file_object_metadata_check(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(javax.servlet.http.HttpServletRequest request) {\n'
        'String param = request.getParameter("path");\n'
        'if (param == null) param = "";\n'
        'java.io.File file = new java.io.File(param);\n'
        'if (file.exists()) { System.out.println("present"); }\n'
        '} }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/files"}],
    )

    assert skipped == []
    path_findings = [item for item in findings if item["cwe"] == ["CWE-22"]]
    assert len(path_findings) == 1


def test_java_graph_path_flow_keeps_only_constant_live_switch_assignments(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(javax.servlet.http.HttpServletRequest request) throws Exception {\n'
        'String param = request.getParameter("path");\n'
        'String live;\n'
        'switch ("ABC".charAt(2)) { case \'A\': live = "safe"; break; case \'C\': live = param; break; default: live = "safe"; }\n'
        'new java.io.FileInputStream(live);\n'
        'String dead;\n'
        'switch ("ABC".charAt(2)) { case \'A\': dead = param; break; case \'C\': dead = "safe"; break; default: dead = "safe"; }\n'
        'new java.io.FileInputStream(dead);\n'
        '} }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/files"}],
    )

    assert skipped == []
    path_findings = [item for item in findings if item["cwe"] == ["CWE-22"]]
    assert len(path_findings) == 1


def test_java_graph_taint_keeps_path_filename_control_remains_tainted(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { String handler(String fileName) { return Storage.read(fileName); } }\n', encoding="utf-8"
    )
    (tmp_path / "Storage.java").write_text(
        'class Storage { static String read(String name) throws Exception { '
        'java.nio.file.Path safe = java.nio.file.Path.of(name).getFileName(); '
        'return java.nio.file.Files.readString(safe); } }\n', encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/files/{fileName}"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def test_java_graph_does_not_trust_custom_get_file_name_as_path_sanitizer(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { String handler(String fileName) throws Exception { '
        'FakePath path = new FakePath(); String safe = path.getFileName(fileName); '
        'return java.nio.file.Files.readString(java.nio.file.Path.of(safe)); } }\n'
        'class FakePath { String getFileName(String value) { return value; } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/files/{fileName}"}],
    )

    assert skipped == []
    assert [finding["cwe"] for finding in findings] == [["CWE-22"]]


def test_java_graph_taint_keeps_cross_file_path_helper_return_remains_tainted(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { String handler(String fileName) { return Storage.read(Storage.safe(fileName)); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Storage.java").write_text(
        'class Storage { static java.nio.file.Path safe(String name) { return java.nio.file.Path.of(name).getFileName(); } '
        'static String read(java.nio.file.Path name) throws Exception { return java.nio.file.Files.readString(name); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/files/{fileName}"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def test_java_native_path_flow_is_mapped_into_cli_dataflow(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { String handler(String fileName) { return Storage.read(fileName); } }\n', encoding="utf-8"
    )
    (tmp_path / "Storage.java").write_text(
        'class Storage { static String read(String name) throws Exception { return java.nio.file.Files.readString(java.nio.file.Path.of(name)); } }\n',
        encoding="utf-8",
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/files/{fileName}"}],
        tmp_path, build_call_graph(tmp_path, ["java"]),
    )

    assert evidence["findings"][0]["rule_id"] == "java-graph-cross-file-path-traversal"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-path-traversal"
    assert evidence["dataflow_paths"][0]["guard"] == evidence["findings"][0]["guard"]
    hops = evidence["dataflow_paths"][0]["hops"]
    assert hops and hops[0]["bindings_complete"] is True
    assert [(b["argument"], b["parameter"], b["status"]) for b in hops[0]["bindings"]] == [("fileName", "name", "exact")]


def test_java_graph_taint_keeps_fixed_outbound_url_quiet(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { String handler(String url) { return Fetcher.load(url); } }\n', encoding="utf-8"
    )
    (tmp_path / "Fetcher.java").write_text(
        'class Fetcher { static RestTemplate client; static Object load(String _url) { return client.getForObject("https://api.example.test/status", String.class); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/proxy/{url}"}],
    )

    assert findings == []
    assert skipped == []


def test_java_graph_taint_keeps_parameterized_sql_quiet(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(String itemId) { Db.run(itemId); } }\n', encoding="utf-8"
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static java.sql.Statement stmt; static void run(String value) { stmt.executeQuery("SELECT * FROM items WHERE id = ?"); } }\n', encoding="utf-8"
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items/{itemId}"}],
    )

    assert findings == []
    assert skipped == []


def test_java_graph_taint_follows_route_parameter_to_cross_file_shell_command(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(String command) { Db.run(command); } }\n', encoding="utf-8"
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static void run(String value) { new ProcessBuilder("sh", "-c", value).start(); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/run/{command}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "java-graph-cross-file-command-injection"
    assert finding["cwe"] == ["CWE-78"]
    assert finding["path"] == "Db.java" and finding["line"] == 1


def test_java_graph_tracks_route_input_into_cross_file_redos_and_cli_flow(tmp_path):
    (tmp_path / "Controller.java").write_text(
        "class Controller { boolean handler(String value) { return Checker.check(value); } }\n",
        encoding="utf-8",
    )
    (tmp_path / "Checker.java").write_text(
        'class Checker { static boolean check(String value) { return java.util.regex.Pattern.matches("(a+)+$", value); } }\n',
        encoding="utf-8",
    )
    route = [{"file": "Controller.java", "handler": "Controller.handler", "path": "/check/{value}"}]
    modules, _module_graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(evidence, modules, route, tmp_path, build_call_graph(tmp_path, ["java"]))

    finding, = [item for item in evidence["findings"] if item["cwe"] == ["CWE-1333"]]
    assert finding["rule_id"] == "java-graph-cross-file-redos"
    assert finding["path"] == "Checker.java"
    path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "request-input-to-redos"


def test_java_graph_keeps_linear_regex_out_of_cross_file_redos(tmp_path):
    (tmp_path / "Controller.java").write_text(
        "class Controller { boolean handler(String value) { return Checker.check(value); } }\n",
        encoding="utf-8",
    )
    (tmp_path / "Checker.java").write_text(
        'class Checker { static boolean check(String value) { return java.util.regex.Pattern.matches("^[a-z]+$", value); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/check/{value}"}],
    )

    assert not any(finding["cwe"] == ["CWE-1333"] for finding in findings)
    assert skipped == []


def test_java_graph_tracks_precompiled_regex_variable_in_cross_file_redos(tmp_path):
    (tmp_path / "Controller.java").write_text(
        "class Controller { boolean handler(String value) { return Checker.check(value); } }\n",
        encoding="utf-8",
    )
    (tmp_path / "Checker.java").write_text(
        'class Checker { static boolean check(String value) { java.util.regex.Pattern pattern = java.util.regex.Pattern.compile("((a|b)+)+$"); return pattern.matcher(value).matches(); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/check/{value}"}],
    )

    finding, = [item for item in findings if item["cwe"] == ["CWE-1333"]]
    assert finding["rule_id"] == "java-graph-cross-file-redos"
    assert skipped == []


def test_java_graph_taint_keeps_direct_process_arguments_quiet(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(String command) { Db.run(command); } }\n', encoding="utf-8"
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static void run(String value) { new ProcessBuilder("tool", value).start(); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/run/{command}"}],
    )

    assert findings == []
    assert skipped == []


def test_java_graph_taint_follows_route_parameter_to_runtime_shell_string(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(String command) { Db.run(command); } }\n', encoding="utf-8"
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static void run(String value) throws Exception { Runtime.getRuntime().exec("sh -c " + value); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/run/{command}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "java-graph-cross-file-command-injection"
    assert finding["cwe"] == ["CWE-78"]
    assert finding["path"] == "Db.java" and finding["line"] == 1


def test_java_graph_taint_resolves_runtime_alias_for_shell_exec(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(HttpServletRequest request) { Db.run(request.getParameter("cmd")); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static void run(String value) throws Exception { Runtime r = Runtime.getRuntime(); '
        'r.exec("sh -c " + value); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/run"}],
    )

    finding, = [item for item in findings if item["rule_id"] == "java-graph-cross-file-command-injection"]
    assert finding["path"] == "Db.java"
    assert skipped == []


def test_java_graph_taint_does_not_mistake_project_runtime_type_for_jdk(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(HttpServletRequest request) { Db.run(request.getParameter("cmd")); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Runtime.java").write_text(
        'class Runtime { void exec(String value) {} }\n', encoding="utf-8"
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static void run(String value) { Runtime r = new Runtime(); r.exec("sh -c " + value); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/run"}],
    )

    assert not any(item["rule_id"] == "java-graph-cross-file-command-injection" for item in findings)
    assert skipped == []


def test_java_graph_taint_follows_tainted_shell_through_process_builder_alias(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(HttpServletRequest request) { Db.run(request.getParameter("cmd")); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static void run(String value) { ProcessBuilder builder = '
        'new ProcessBuilder("sh", "-c", value); builder.start(); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/run"}],
    )

    finding, = [item for item in findings if item["rule_id"] == "java-graph-cross-file-command-injection"]
    assert finding["path"] == "Db.java"
    assert skipped == []


@pytest.mark.parametrize("command", [
    'builder.command("sh", "-c", value);',
    'builder.command(java.util.List.of("sh", "-c", value));',
    'builder.command(java.util.Arrays.asList("sh", "-c", value));',
])
def test_java_graph_taint_follows_explicit_process_builder_command_setters(tmp_path, command):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(HttpServletRequest request) { Db.run(request.getParameter("cmd")); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static void run(String value) { ProcessBuilder builder = new ProcessBuilder(); '
        + command + ' builder.start(); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/run"}],
    )

    finding, = [item for item in findings if item["rule_id"] == "java-graph-cross-file-command-injection"]
    assert finding["path"] == "Db.java"
    assert skipped == []


def test_java_graph_taint_follows_local_list_builder_into_shell_command(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(HttpServletRequest request) { Db.run(request.getHeader("cmd")); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static void run(String value) { List<String> args = new ArrayList<>(); '
        'if (System.getProperty("os.name").contains("Windows")) { args.add("cmd.exe"); args.add("/c"); } '
        'else { args.add("sh"); args.add("-c"); } args.add("echo " + value); '
        'ProcessBuilder builder = new ProcessBuilder(); builder.command(args); builder.start(); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/run"}],
    )

    finding, = [item for item in findings if item["cwe"] == ["CWE-78"]]
    assert finding["rule_id"] == "java-graph-cross-file-command-injection"
    assert finding["path"] == "Db.java"
    assert skipped == []


def test_java_graph_taint_follows_local_list_into_process_builder_constructor(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(HttpServletRequest request) { Db.run(request.getHeader("cmd")); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static void run(String value) { List<String> args = new ArrayList<>(); '
        'args.add("sh"); args.add("-c"); args.add("echo " + value); '
        'ProcessBuilder builder = new ProcessBuilder(args); builder.start(); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/run"}],
    )

    finding, = [item for item in findings if item["cwe"] == ["CWE-78"]]
    assert finding["rule_id"] == "java-graph-cross-file-command-injection"
    assert skipped == []


def test_java_graph_taint_keeps_local_list_non_shell_command_quiet(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(HttpServletRequest request) { Db.run(request.getHeader("cmd")); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static void run(String value) { List<String> args = new ArrayList<>(); '
        'args.add("safe-tool"); args.add("--input"); args.add(value); '
        'ProcessBuilder builder = new ProcessBuilder(); builder.command(args); builder.start(); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/run"}],
    )

    assert not any(item["cwe"] == ["CWE-78"] for item in findings)
    assert skipped == []


def test_java_graph_taint_does_not_join_shell_and_input_from_exclusive_branches(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(HttpServletRequest request) { Db.run(request.getHeader("cmd")); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static void run(String value) { List<String> args = new ArrayList<>(); '
        'if (value == null) { args.add("sh"); args.add("-c"); } '
        'else { args.add("echo " + value); } ProcessBuilder builder = new ProcessBuilder(); '
        'builder.command(args); builder.start(); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/run"}],
    )

    assert not any(item["cwe"] == ["CWE-78"] for item in findings)
    assert skipped == []








@pytest.mark.parametrize(
    ("condition", "expected_finding"),
    [
        ("(7 * 18) + 106 > 200", False),
        ("(7 * 42) - 106 > 200", True),
    ],
)
def test_java_graph_taint_uses_constant_branch_proof_for_shell_list_values(
    tmp_path, condition, expected_finding,
):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(HttpServletRequest request) { Db.run(request.getHeader("cmd")); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static void run(String value) {\n'
        'String command = ' + f'{condition} ? "fixed" : value;\n'
        'List<String> args = new ArrayList<>();\n'
        'args.add("sh"); args.add("-c"); args.add("echo " + command);\n'
        'ProcessBuilder builder = new ProcessBuilder(args); builder.start();\n'
        '} }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/run"}],
    )

    assert any(item["cwe"] == ["CWE-78"] for item in findings) is expected_finding
    assert skipped == []










def test_java_graph_taint_follows_runtime_exec_shell_array_with_branch_aliases(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(HttpServletRequest request) { Db.run(request.getHeader("cmd")); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static void run(String value) throws Exception {\n'
        'String executable = ""; String shellFlag = "";\n'
        'if (System.getProperty("os.name").contains("Windows")) { executable = "cmd.exe"; shellFlag = "/c"; }\n'
        'else { executable = "sh"; shellFlag = "-c"; }\n'
        'String[] command = {executable, shellFlag, "echo " + value};\n'
        'Runtime.getRuntime().exec(command);\n'
        '} }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/run"}],
    )

    finding, = [item for item in findings if item["cwe"] == ["CWE-78"]]
    assert finding["rule_id"] == "java-graph-cross-file-command-injection"
    assert skipped == []


def test_java_graph_taint_keeps_runtime_exec_non_shell_array_quiet(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(HttpServletRequest request) { Db.run(request.getHeader("cmd")); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static void run(String value) throws Exception {\n'
        'String[] command = {"safe-tool", "--input", value};\n'
        'Runtime.getRuntime().exec(command);\n'
        '} }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/run"}],
    )

    assert not any(item["cwe"] == ["CWE-78"] for item in findings)
    assert skipped == []


def test_java_graph_taint_follows_process_builder_array_with_branch_aliases(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(HttpServletRequest request) { Db.run(request.getHeader("cmd")); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static void run(String value) {\n'
        'String executable = ""; String shellFlag = "";\n'
        'if (System.getProperty("os.name").contains("Windows")) { executable = "cmd.exe"; shellFlag = "/c"; }\n'
        'else { executable = "sh"; shellFlag = "-c"; }\n'
        'String[] command = {executable, shellFlag, "echo " + value};\n'
        'ProcessBuilder builder = new ProcessBuilder(command); builder.start();\n'
        '} }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/run"}],
    )

    finding, = [item for item in findings if item["cwe"] == ["CWE-78"]]
    assert finding["rule_id"] == "java-graph-cross-file-command-injection"
    assert skipped == []






























@pytest.mark.parametrize(
    ("script_name", "script", "expected_finding"),
    [
        ("runner.sh", "#!/bin/sh\neval \"$FOO\"\n", True),
        ("runner.sh", "#!/bin/sh\necho \"$FOO\"\n", False),
        ("runner.bat", "@echo off\n%FOO%\n", True),
        ("runner.bat", "@echo off\necho %FOO%\n", False),
    ],
)
def test_java_graph_taint_follows_env_input_into_interpreting_local_script(
    tmp_path, script_name, script, expected_finding,
):
    resources = tmp_path / "src" / "main" / "resources"
    resources.mkdir(parents=True)
    (resources / script_name).write_text(script, encoding="utf-8")
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(HttpServletRequest request) { Db.run(request.getHeader("cmd")); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static void run(String value) throws Exception {\n'
        'String script = ScriptLocator.script();\n'
        'String[] command = {script}; String[] environment = {value};\n'
        'Runtime.getRuntime().exec(command, environment);\n'
        '} }\n',
        encoding="utf-8",
    )
    (tmp_path / "ScriptLocator.java").write_text(
        'class ScriptLocator { static String script() {\n'
        f'String path = null; path = getFileFromClasspath("{script_name}").getAbsolutePath();\n'
        'return path;\n'
        '} static java.io.File getFileFromClasspath(String name) { return new java.io.File(name); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/run"}],
    )

    assert any(item["cwe"] == ["CWE-78"] for item in findings) is expected_finding
    assert skipped == []
def test_java_graph_taint_keeps_safe_or_overwritten_process_builder_quiet(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(HttpServletRequest request) { Db.run(request.getParameter("cmd")); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static void safe(String value) { ProcessBuilder builder = '
        'new ProcessBuilder("tool", value); builder.start(); } '
        'static void overwritten(String value) { ProcessBuilder builder = '
        'new ProcessBuilder("sh", "-c", value); builder = new ProcessBuilder("tool", value); '
        'builder.start(); } static void mutated(String value) { ProcessBuilder builder = '
        'new ProcessBuilder("sh", "-c", value); builder.command("tool", value); builder.start(); } '
        'static void run(String value) { safe(value); overwritten(value); mutated(value); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/run"}],
    )

    assert not any(item["rule_id"] == "java-graph-cross-file-command-injection" for item in findings)
    assert skipped == []


def test_java_graph_taint_does_not_promote_branch_dependent_process_builder_command(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(HttpServletRequest request) { Db.run(request.getParameter("cmd")); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static void run(String value) { ProcessBuilder builder = new ProcessBuilder(); '
        'if (value != null) builder.command("sh", "-c", value); builder.start(); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/run"}],
    )

    assert not any(item["rule_id"] == "java-graph-cross-file-command-injection" for item in findings)
    assert skipped == []


def test_java_graph_taint_does_not_assume_process_builder_survives_helper_mutation(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(HttpServletRequest request) { Db.run(request.getParameter("cmd")); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static void configure(ProcessBuilder builder, String value) { '
        'builder.command("tool", value); } static void run(String value) { ProcessBuilder builder = '
        'new ProcessBuilder("sh", "-c", value); configure(builder, value); builder.start(); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/run"}],
    )

    assert not any(item["rule_id"] == "java-graph-cross-file-command-injection" for item in findings)
    assert skipped == []


def test_java_graph_taint_does_not_treat_project_process_builder_as_jdk(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(HttpServletRequest request) { Db.run(request.getParameter("cmd")); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "ProcessBuilder.java").write_text(
        'class ProcessBuilder { ProcessBuilder(String... args) {} void start() {} }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static void run(String value) { ProcessBuilder builder = '
        'new ProcessBuilder("sh", "-c", value); builder.start(); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/run"}],
    )

    assert not any(item["rule_id"] == "java-graph-cross-file-command-injection" for item in findings)
    assert skipped == []


def test_java_native_graph_command_flow_is_mapped_to_cli_dataflow(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(String command) { Db.run(command); } }\n', encoding="utf-8"
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static void run(String value) { new ProcessBuilder("sh", "-c", value).start(); } }\n',
        encoding="utf-8",
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.java", "handler": "Controller.handler", "path": "/run/{command}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, tmp_path, build_call_graph(tmp_path, ["java"]))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "java-graph-cross-file-command-injection"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-command-injection"


@pytest.mark.parametrize("sink,expected_cwe", [
    ('logger.info(value)', "CWE-117"),
    ('response.setHeader("X-User", value)', "CWE-113"),
])
def test_java_native_cross_file_header_log_flow_is_mapped_to_cli_dataflow(tmp_path, sink, expected_cwe):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(String value) { Db.emit(value); } }\n', encoding="utf-8"
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static Logger logger; static Response response; static void emit(String value) { '
        + sink + '; } }\n', encoding="utf-8"
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.java", "handler": "Controller.handler", "path": "/emit/{value}", "framework": "spring"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, tmp_path, build_call_graph(tmp_path, ["java"]))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "java-graph-cross-file-header-log-injection"
    assert finding["cwe"] == [expected_cwe]
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-header-log-injection"


@pytest.mark.parametrize("sink", [
    'logger.info(value.replace("\\r", "").replace("\\n", ""))',
    'response.setHeader("X-User", value.replaceAll("[\\\\r\\\\n]", ""))',
    'logger.log(Level.INFO, "fixed message")',
])
def test_java_native_header_log_flow_keeps_sanitized_or_untainted_calls_quiet(tmp_path, sink):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(String value) { Db.emit(value); } }\n', encoding="utf-8"
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static Logger logger; static Response response; static void emit(String value) { '
        + sink + '; } }\n', encoding="utf-8"
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.java", "handler": "Controller.handler", "path": "/emit/{value}", "framework": "spring"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, tmp_path, build_call_graph(tmp_path, ["java"]))

    assert evidence["findings"] == []


def test_java_graph_taint_is_integrated_into_route_dataflow(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(String itemId) { Db.run(itemId); } }\n', encoding="utf-8"
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static java.sql.Statement stmt; static void run(String value) { stmt.executeQuery("SELECT * FROM items WHERE id=" + value); } }\n', encoding="utf-8"
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.java", "handler": "Controller.handler", "path": "/items/{itemId}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, tmp_path, build_call_graph(tmp_path, ["java"]))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "java-graph-cross-file-sql-injection"
    assert evidence["dataflow_paths"][0]["sink"] == {"file": "Db.java", "line": 1}


@pytest.mark.parametrize("sink,parameters", [
    ('writer.write("<p>" + value + "</p>")', 'String value, java.io.PrintWriter writer'),
    ('response.getWriter().write("<p>" + value + "</p>")', 'String value, javax.servlet.http.HttpServletResponse response'),
    ('writer.printf("<p>%s</p>", value)', 'String value, java.io.PrintWriter writer'),
])
def test_java_graph_taint_follows_request_input_to_cross_file_html_writer(tmp_path, sink, parameters):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(javax.servlet.http.HttpServletRequest request, javax.servlet.http.HttpServletResponse response) { View.write(request.getParameter("name"), response); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "View.java").write_text(
        f'class View {{ static void write({parameters}) {{ {sink}; }} }}\n', encoding="utf-8"
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/hello"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "java-graph-cross-file-reflected-xss"
    assert finding["cwe"] == ["CWE-79"]
    assert finding["path"] == "View.java"


def test_java_graph_taint_keeps_html_encoded_cross_file_writer_quiet(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(javax.servlet.http.HttpServletRequest request, javax.servlet.http.HttpServletResponse response) { View.write(org.owasp.encoder.Encode.forHtml(request.getParameter("name")), response); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "View.java").write_text(
        'class View { static void write(String value, javax.servlet.http.HttpServletResponse response) throws Exception { response.getWriter().write("<p>" + value + "</p>"); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/hello"}],
    )

    assert skipped == []
    assert findings == []


def test_java_graph_taint_uses_unique_helper_html_return_summary(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(javax.servlet.http.HttpServletRequest request, javax.servlet.http.HttpServletResponse response) { String value = Encoder.safe(request.getParameter("name")); View.write(value, response); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Encoder.java").write_text(
        'class Encoder { static String safe(String value) { return org.owasp.encoder.Encode.forHtml(value); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "View.java").write_text(
        'class View { static void write(String value, javax.servlet.http.HttpServletResponse response) throws Exception { response.getWriter().write("<p>" + value + "</p>"); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/hello"}],
    )

    assert skipped == []
    assert findings == []


@pytest.mark.parametrize("helper_body, call_args", [
    ("return value;", 'request.getParameter("name"), true'),
    (
        'if (trusted) return org.owasp.encoder.Encode.forHtml(value); return value;',
        'request.getParameter("name"), true',
    ),
])
def test_java_graph_taint_does_not_trust_unproven_helper_return(tmp_path, helper_body, call_args):
    (tmp_path / "Controller.java").write_text(
        f'class Controller {{ void handler(javax.servlet.http.HttpServletRequest request, javax.servlet.http.HttpServletResponse response) {{ String value = Encoder.raw({call_args}); View.write(value, response); }} }}\n',
        encoding="utf-8",
    )
    (tmp_path / "Encoder.java").write_text(
        f'class Encoder {{ static String raw(String value, boolean trusted) {{ {helper_body} }} }}\n',
        encoding="utf-8",
    )
    (tmp_path / "View.java").write_text(
        'class View { static void write(String value, javax.servlet.http.HttpServletResponse response) throws Exception { response.getWriter().write("<p>" + value + "</p>"); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/hello"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "java-graph-cross-file-reflected-xss"
    assert finding["path"] == "View.java"


def test_python_graph_follows_request_input_to_cross_file_ldap_search_and_cli_flow(tmp_path):
    repo = _repo(
        tmp_path,
        'from db import find_user\ndef handler(request):\n    find_user(request.args.get("name"))\n',
        'def find_user(value):\n    return ldap_conn.search_s("dc=example", SCOPE_SUBTREE, "(uid=" + value + ")")\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(evidence, modules, _route(), repo, build_call_graph(repo))
    finding, = [item for item in evidence["findings"] if item["cwe"] == ["CWE-90"]]
    assert finding["rule_id"] == "python-graph-cross-file-ldap-injection"
    path, = [item for item in evidence["dataflow_paths"] if item["sink"]["file"] == "db.py"]
    assert path["category"] == "request-input-to-ldap-injection"


def test_python_graph_keeps_escaped_ldap_assertion_value_quiet(tmp_path):
    repo = _repo(
        tmp_path,
        'from db import find_user\ndef handler(request):\n    find_user(request.args.get("name"))\n',
        'from ldap.filter import escape_filter_chars\n'
        'def find_user(value):\n'
        '    escaped = escape_filter_chars(value)\n'
        '    return ldap_conn.search_s("dc=example", SCOPE_SUBTREE, "(uid=" + escaped + ")")\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    assert not any(finding["cwe"] == ["CWE-90"] for finding in findings)


@pytest.mark.parametrize(
    ("parser_options", "expect_xxe"),
    [
        ("resolve_entities=True, load_dtd=True", True),
        ("resolve_entities=False, load_dtd=True", True),
        ("resolve_entities=False, load_dtd=False, no_network=True", False),
    ],
)
def test_python_graph_tracks_request_xml_into_entity_enabled_lxml_parser(tmp_path, parser_options, expect_xxe):
    repo = _repo(
        tmp_path,
        'from db import parse_xml\ndef handler(request):\n    return parse_xml(request.data)\n',
        'from lxml import etree\n'
        f'def parse_xml(xml):\n    parser = etree.XMLParser({parser_options})\n'
        '    return etree.fromstring(xml, parser)\n',
    )

    findings, skipped = find_python_graph_sql_candidates(
        repo, build_call_graph(repo), [{"file": "app.py", "handler": "handler", "path": "/xml"}],
    )

    xxe_findings = [finding for finding in findings if finding["cwe"] == ["CWE-611"]]
    assert bool(xxe_findings) is expect_xxe
    if expect_xxe:
        assert xxe_findings[0]["rule_id"] == "python-graph-cross-file-xxe"
        assert xxe_findings[0]["path"] == "db.py"
        modules, _module_graph, _warnings = build_module_graph(repo)
        evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
        annotate_route_reachable_findings(
            evidence, modules, [{"file": "app.py", "handler": "handler", "path": "/xml"}],
            repo, build_call_graph(repo),
        )
        xxe_path, = [path for path in evidence["dataflow_paths"] if path["rule_id"] == "python-graph-cross-file-xxe"]
        assert xxe_path["category"] == "external-input-to-xxe"
    assert skipped == []


@pytest.mark.parametrize(
    "helper",
    [
        'import re\ndef check(value):\n    return re.search(r"(a+)+$", value)\n',
        'import re\ndef check(value):\n    pattern = re.compile(r"^(a|aa)+$")\n    return pattern.search(value)\n',
    ],
)
def test_python_graph_tracks_request_input_into_cross_file_redos(tmp_path, helper):
    repo = _repo(
        tmp_path,
        'from db import check\ndef handler(request):\n    return check(request.args.get("value"))\n',
        helper,
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    redos_findings = [finding for finding in findings if finding["cwe"] == ["CWE-1333"]]
    assert len(redos_findings) == 1
    assert redos_findings[0]["rule_id"] == "python-graph-cross-file-redos"
    assert redos_findings[0]["path"] == "db.py"
    assert skipped == []


def test_python_graph_keeps_linear_regex_out_of_cross_file_redos(tmp_path):
    repo = _repo(
        tmp_path,
        'from db import check\ndef handler(request):\n    return check(request.args.get("value"))\n',
        'import re\ndef check(value):\n    return re.search(r"^[a-z]+$", value)\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert not any(finding["cwe"] == ["CWE-1333"] for finding in findings)
    assert skipped == []


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        ("(a+)+$", True),
        ("(a|aa)+$", True),
        ("(a{2,})+$", True),
        ("(a{1,5})+$", False),
        ("(a{2})+$", False),
        ("(a+){1,5}$", False),
        ("(a|aa){1,5}$", False),
        ("(a+){1,}$", True),
        ("([+])+$", False),
        ("([a|aa])+$", False),
        ("^[a-z]+$", False),
    ],
)
def test_redos_pattern_classifier_distinguishes_unbounded_from_bounded_quantifiers(pattern, expected):
    assert graph_taint._redos_pattern_is_dangerous(pattern) is expected


def test_python_graph_keeps_bounded_regex_repetition_out_of_cross_file_redos(tmp_path):
    repo = _repo(
        tmp_path,
        'from db import check\ndef handler(request):\n    return check(request.args.get("value"))\n',
        'import re\ndef check(value):\n    return re.search(r"(a{1,5})+$", value)\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert not any(finding["cwe"] == ["CWE-1333"] for finding in findings)
    assert skipped == []


@pytest.mark.parametrize(
    ("body", "expect_redos"),
    [
        ('return regex.search(r"(a+)+$", value, timeout=0.1)', False),
        ('pattern = regex.compile(r"(a+)+$")\n    return pattern.search(value, timeout=0.1)', False),
        ('return regex.search(r"(a+)+$", value, timeout=2)', True),
    ],
)
def test_python_graph_models_only_short_literal_regex_module_timeouts(tmp_path, body, expect_redos):
    repo = _repo(
        tmp_path,
        'from db import check\ndef handler(request):\n    return check(request.args.get("value"))\n',
        f'import regex\ndef check(value):\n    {body}\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert any(finding["cwe"] == ["CWE-1333"] for finding in findings) is expect_redos
    assert skipped == []


def test_python_graph_maps_redos_flow_into_cli_dataflow(tmp_path):
    repo = _repo(
        tmp_path,
        'from db import check\ndef handler(request):\n    return check(request.args.get("value"))\n',
        'import re\ndef check(value):\n    return re.search(r"(a+)+$", value)\n',
    )
    modules, _module_graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(evidence, modules, _route(), repo, build_call_graph(repo))

    path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == "python-graph-cross-file-redos"]
    assert path["category"] == "request-input-to-redos"


def test_python_graph_follows_structured_json_to_cross_file_nosql_query_and_cli_flow(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.get_json())\n',
        'def run_query(query):\n    return collection.find(query)\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(evidence, modules, _route(), repo, build_call_graph(repo))

    finding, = [item for item in evidence["findings"] if item["cwe"] == ["CWE-943"]]
    assert finding["rule_id"] == "python-graph-cross-file-nosql-injection"
    path, = [item for item in evidence["dataflow_paths"] if item["sink"]["file"] == "db.py"]
    assert path["category"] == "request-input-to-nosql-injection"


def test_python_graph_keeps_scalar_request_value_out_of_nosql_structure_taint(tmp_path):
    repo = _repo(
        tmp_path,
        'def handler(request):\n    run_query(request.args.get("name"))\n',
        'def run_query(name):\n    return collection.find({"name": name})\n',
    )

    findings, skipped = find_python_graph_sql_candidates(repo, build_call_graph(repo), _route())

    assert skipped == []
    assert not any(finding["cwe"] == ["CWE-943"] for finding in findings)


def test_java_html_encoding_does_not_hide_separate_cross_file_sql_taint(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(javax.servlet.http.HttpServletRequest request) { Db.run(org.owasp.encoder.Encode.forHtml(request.getParameter("name"))); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.java").write_text(
        'class Db { static void run(String value) { stmt.executeQuery("SELECT * FROM users WHERE name = \'" + value + "\'"); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/search"}],
    )

    assert skipped == []
    assert [finding["rule_id"] for finding in findings] == ["java-graph-cross-file-sql-injection"]


def test_java_graph_xss_is_integrated_into_cli_dataflow(tmp_path):
    (tmp_path / "Controller.java").write_text(
        'class Controller { void handler(javax.servlet.http.HttpServletRequest request, javax.servlet.http.HttpServletResponse response) { View.write(request.getParameter("name"), response); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "View.java").write_text(
        'class View { static void write(String value, javax.servlet.http.HttpServletResponse response) throws Exception { response.getWriter().write("<p>" + value + "</p>"); } }\n',
        encoding="utf-8",
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/hello"}],
        tmp_path, build_call_graph(tmp_path, ["java"]),
    )

    finding, = evidence["findings"]
    assert finding["rule_id"] == "java-graph-cross-file-reflected-xss"
    path, = evidence["dataflow_paths"]
    assert path["category"] == "request-input-to-xss"


def test_csharp_graph_taint_follows_route_parameter_to_cross_file_sql(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public void Handler([FromRoute] string itemId) { Db.Run(itemId); } }\n', encoding="utf-8"
    )
    (tmp_path / "Db.cs").write_text(
        'class Db { public static void Run(string value) { context.Database.ExecuteSqlRaw("SELECT * FROM Items WHERE Id = " + value); } }\n', encoding="utf-8"
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/items/{itemId}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "csharp-graph-cross-file-sql-injection"
    assert finding["path"] == "Db.cs"


def test_csharp_graph_tracks_route_input_to_cross_file_directorysearcher_filter_and_cli(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public void Handler([FromQuery] string filter) { Db.Search(filter); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.cs").write_text(
        'using System.DirectoryServices; using System.DirectoryServices.Protocols; class Db { public static void Search(string filter) {\n var searcher = new DirectorySearcher(filter);\n var request = new SearchRequest("dc=example", filter, SearchScope.Subtree);\n } }\n',
        encoding="utf-8",
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/search"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, tmp_path, build_call_graph(tmp_path, ["csharp"]))

    findings = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-90"]]
    assert len(findings) == 2
    assert all(item["rule_id"] == "csharp-graph-cross-file-ldap-injection" for item in findings)
    assert all(item["category"] == "security" for item in findings)
    assert all(item["path"] == "Db.cs" for item in findings)
    assert all(item["rule_id"] in {path["rule_id"] for path in evidence["dataflow_paths"]} for item in findings)
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-ldap-injection"


def test_csharp_graph_tracks_tainted_directorysearcher_filter_property(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public void Handler([FromQuery] string filter) { Db.Search(filter); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.cs").write_text(
        'using System.DirectoryServices; class Db { public static void Search(string filter) { DirectorySearcher searcher = new DirectorySearcher(); searcher.Filter = filter; } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/search"}],
    )

    finding, = [item for item in findings if item.get("cwe") == ["CWE-90"]]
    assert finding["rule_id"] == "csharp-graph-cross-file-ldap-injection"
    assert skipped == []


def test_csharp_graph_tracks_route_input_to_cross_file_typed_xpath_and_cli(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public void Handler([FromQuery] string expression) { Db.Find(expression); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.cs").write_text(
        'using System.Xml.XPath; class Db { public static void Find(string expression) { XPathNavigator nav = GetNavigator(); nav.Select(expression); } }\n',
        encoding="utf-8",
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/find"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, tmp_path, build_call_graph(tmp_path, ["csharp"]))

    finding, = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-643"]]
    assert finding["rule_id"] == "csharp-graph-cross-file-xpath-injection"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-xpath-injection"


def test_csharp_graph_does_not_treat_generic_select_as_xpath(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public void Handler([FromQuery] string expression) { Db.Find(expression); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.cs").write_text(
        'class Db { public static void Find(string expression) { SearchCache cache = GetCache(); cache.Select(expression); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/find"}],
    )

    assert not any(item.get("rule_id", "").endswith("xpath-injection") for item in findings)
    assert skipped == []


def test_csharp_graph_tracks_cross_file_input_to_static_xpath_expression_compile(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public void Handler([FromQuery] string expression) { Db.Compile(expression); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.cs").write_text(
        'using System.Xml.XPath; class Db { public static void Compile(string expression) { XPathExpression.Compile(expression); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/find"}],
    )

    finding, = [item for item in findings if item.get("cwe") == ["CWE-643"]]
    assert finding["rule_id"] == "csharp-graph-cross-file-xpath-injection"
    assert skipped == []


def test_csharp_graph_resolves_typed_xpath_member_receiver(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public void Handler([FromQuery] string expression) { Db.Find(expression); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.cs").write_text(
        'using System.Xml; class Db { public static void Find(string expression) { XmlDocument document = GetDocument(); document.DocumentElement.SelectSingleNode(expression); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/find"}],
    )

    finding, = [item for item in findings if item.get("cwe") == ["CWE-643"]]
    assert finding["rule_id"] == "csharp-graph-cross-file-xpath-injection"
    assert skipped == []


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ('"SELECT * FROM Items WHERE Name = " + name', True),
        ('"SELECT * FROM Items WHERE Name = {0}"', False),
    ],
)
def test_csharp_graph_taint_checks_route_local_sql_with_parameter_control(tmp_path, query, expected):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public void Handler([FromQuery] string name) { '
        f'context.Database.ExecuteSqlRaw({query}'
        + (", name" if not expected else "")
        + "); } }\n",
        encoding="utf-8",
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/items"}],
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
    )

    sql = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-89"]]
    assert bool(sql) is expected
    if expected:
        finding, = sql
        assert finding["rule_id"] == "csharp-graph-route-sql-injection"
        assert finding["path"] == "Controller.cs"


@pytest.mark.parametrize(
    ("language", "filename", "handler", "source", "expected"),
    [
        (
            "javascript", "app.js", "handler",
            'function handler(req, db) { db.query("SELECT * FROM items WHERE name = " + req.query.name); }\n',
            True,
        ),
        (
            "php", "Controller.php", "handler",
            '<?php function handler() { DB::select("SELECT * FROM items WHERE name = " . $_GET["name"]); }\n',
            True,
        ),
        (
            "go", "api.go", "Handler",
            'package app\nimport "net/http"\n'
            'func Handler(w http.ResponseWriter, r *http.Request) { db.Query("SELECT * FROM items WHERE name = " + r.URL.Query().Get("name")) }\n',
            True,
        ),
        (
            "kotlin", "Controller.kt", "Controller.handler",
            'class Controller { fun handler(name: String) { '
            'jdbc.query("SELECT * FROM items WHERE name = " + name) } }\n',
            True,
        ),
        (
            "rust", "src/lib.rs", "handler",
            'pub fn handler(name: String) { conn.query(&format!("SELECT * FROM items WHERE name = {}", name)); }\n',
            True,
        ),
        (
            "swift", "Controller.swift", "Controller.handler",
            'struct Controller { func handler(name: String) { '
            'database.execute(sql: "SELECT * FROM items WHERE name = " + name) } }\n',
            True,
        ),
        (
            "javascript", "app.js", "handler",
            'function handler(req, db) { db.query("SELECT * FROM items WHERE name = ?", [req.query.name]); }\n',
            False,
        ),
        (
            "php", "Controller.php", "handler",
            '<?php function handler() { DB::select("SELECT * FROM items WHERE name = ?", [$_GET["name"]]); }\n',
            False,
        ),
        (
            "go", "api.go", "Handler",
            'package app\nimport "net/http"\n'
            'func Handler(w http.ResponseWriter, r *http.Request) { db.Query("SELECT * FROM items WHERE name = ?", r.URL.Query().Get("name")) }\n',
            False,
        ),
        (
            "kotlin", "Controller.kt", "Controller.handler",
            'class Controller { fun handler(name: String) { '
            'jdbc.query("SELECT * FROM items WHERE name = ?", name) } }\n',
            False,
        ),
        (
            "rust", "src/lib.rs", "handler",
            'pub fn handler(name: String) { conn.query("SELECT * FROM items WHERE name = $1").bind(name); }\n',
            False,
        ),
        (
            "swift", "Controller.swift", "Controller.handler",
            'struct Controller { func handler(name: String) { '
            'database.execute(sql: "SELECT * FROM items WHERE name = ?", parameters: [name]) } }\n',
            False,
        ),
    ],
)
def test_native_graph_taint_checks_route_local_sql_across_languages(
    tmp_path, language, filename, handler, source, expected,
):
    source_path = tmp_path / filename
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.write_text(source, encoding="utf-8")
    if language == "go":
        (tmp_path / "go.mod").write_text("module example.test/app\n\ngo 1.22\n", encoding="utf-8")
    elif language == "rust":
        (tmp_path / "Cargo.toml").write_text(
            '[package]\nname = "sample"\nversion = "0.1.0"\nedition = "2021"\n',
            encoding="utf-8",
        )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, [{"file": filename, "handler": handler, "path": "/items/{name}"}],
        tmp_path, build_call_graph(tmp_path, [language]),
    )

    sql = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-89"]]
    assert bool(sql) is expected
    if expected:
        finding, = sql
        assert finding["rule_id"] == f"{language}-graph-route-sql-injection"
        path, = [item for item in evidence["dataflow_paths"] if item["category"] == "request-input-to-sql"]
        assert path["sink"]["file"] == filename


@pytest.mark.parametrize(("target", "expected"), [("next", True), ('"/home"', False)])
def test_kotlin_graph_detects_route_input_to_open_redirect_and_keeps_fixed_path_quiet(
    tmp_path, target, expected,
):
    (tmp_path / "Controller.kt").write_text(
        'class Controller { fun handler(next: String) { response.sendRedirect(' + target + ') } }\n',
        encoding="utf-8",
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/continue/{next}"}],
        tmp_path, build_call_graph(tmp_path, ["kotlin"]),
    )

    redirects = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-601"]]
    assert bool(redirects) is expected
    if expected:
        finding, = redirects
        assert finding["rule_id"] == "kotlin-graph-route-open-redirect"
        path, = [item for item in evidence["dataflow_paths"] if item["category"] == "request-input-to-open-redirect"]
        assert path["sink"]["file"] == "Controller.kt"


@pytest.mark.parametrize(("target", "expected"), [("&next", True), ('"/home"', False)])
def test_rust_graph_detects_route_input_to_redirect_and_keeps_fixed_path_quiet(
    tmp_path, target, expected,
):
    repo = _rust_repo(
        tmp_path,
        f'pub fn handler(next: String) {{ let _redirect = axum::response::Redirect::to({target}); }}\n',
        "",
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "src/lib.rs", "handler": "handler", "path": "/continue/{next}"}],
        repo, build_call_graph(repo, ["rust"]),
    )

    redirects = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-601"]]
    assert bool(redirects) is expected
    if expected:
        finding, = redirects
        assert finding["rule_id"] == "rust-graph-route-open-redirect"
        path, = [item for item in evidence["dataflow_paths"] if item["category"] == "request-input-to-open-redirect"]
        assert path["sink"]["file"] == "src/lib.rs"


@pytest.mark.parametrize(
    ("collection_declaration", "collection_receiver", "filter_expression", "sink_call", "expected"),
    [
        (
            "IMongoCollection<BsonDocument> items;", "items",
            'BsonDocument.Parse(request.Query["filter"])', "Find(filter)", True,
        ),
        (
            "IMongoCollection<BsonDocument> items;", "items",
            'Builders<BsonDocument>.Filter.Eq("name", request.Query["name"])', "Find(filter)", False,
        ),
        (
            "IMongoCollection<BsonDocument> items;", "items",
            'BsonDocument.Parse(request.Query["filter"]); filter = new BsonDocument("name", request.Query["name"])',
            "Find(filter)", False,
        ),
        (
            "FakeCollection fake;", "fake",
            'BsonDocument.Parse(request.Query["filter"])', "Find(filter)", False,
        ),
        (
            "IMongoCollection<BsonDocument> items;", "items",
            'BsonDocument.Parse(request.Query["filter"])',
            'UpdateOne(filter, Builders<BsonDocument>.Update.Set("name", "fixed"))', True,
        ),
        (
            "IMongoCollection<BsonDocument> items;", "items",
            'BsonDocument.Parse(request.Query["filter"])',
            'DeleteMany(filter)', True,
        ),
        (
            "IMongoCollection<BsonDocument> items;", "items",
            'BsonDocument.Parse(request.Query["filter"])',
            'FindOneAndUpdate(filter, Builders<BsonDocument>.Update.Set("name", "fixed"))', True,
        ),
        (
            "IMongoCollection<BsonDocument> items;", "items",
            'BsonDocument.Parse(request.Query["filter"])',
            'Distinct("name", filter)', True,
        ),
        (
            "IMongoCollection<BsonDocument> items;", "items",
            'BsonDocument.Parse(request.Query["filter"])',
            'Find(session, filter)', True,
        ),
        (
            "IMongoCollection<BsonDocument> items;", "items",
            'BsonDocument.Parse(request.Query["filter"])',
            'Distinct(session, "name", filter)', True,
        ),
        (
            "IMongoCollection<BsonDocument> items;", "items",
            'Builders<BsonDocument>.Filter.Eq("name", request.Query["name"])',
            'ReplaceOne(filter, BsonDocument.Parse(request.Query["replacement"]))', False,
        ),
    ],
)
def test_csharp_graph_tracks_raw_bson_filter_into_mongodb_collection_query(
    tmp_path, collection_declaration, collection_receiver, filter_expression, sink_call, expected,
):
    (tmp_path / "Controller.cs").write_text(
        "using Microsoft.AspNetCore.Http;\n"
        "using MongoDB.Bson;\n"
        "using MongoDB.Driver;\n"
        "class Controller {\n"
        f"  {collection_declaration}\n"
        "  public object Handler(HttpRequest request, IClientSessionHandle session) {\n"
        f"    var filter = {filter_expression};\n"
        f"    return {collection_receiver}.{sink_call};\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    route = [{
        "file": "Controller.cs", "handler": "Controller.Handler", "path": "/items",
        "framework": "aspnet",
    }]

    annotate_route_reachable_findings(
        result, [], route, tmp_path, build_call_graph(tmp_path, ["csharp"]),
    )

    candidates = [item for item in result["findings"] if item["rule_id"] == "csharp-graph-nosql-injection"]
    assert bool(candidates) is expected
    if expected:
        finding, = candidates
        assert finding["cwe"] == ["CWE-943"]
        assert finding["confidence"] == "LOW" and finding["hint"] is True
        assert result["dataflow_paths"][0]["category"] == "request-input-to-nosql-injection"
        assert result["dataflow_paths"][0]["sink"] == {"file": "Controller.cs", "line": 8}


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (
            'var pipeline = new[] { BsonDocument.Parse(request.Query["stage"]) }; '
            "return items.Aggregate(pipeline).ToList();",
            True,
        ),
        (
            'return items.Aggregate().Match(BsonDocument.Parse(request.Query["filter"])).ToList();',
            True,
        ),
        (
            'var pipeline = items.Aggregate(); '
            'return pipeline.Match(BsonDocument.Parse(request.Query["filter"])).ToList();',
            True,
        ),
        (
            'IAggregateFluent<BsonDocument> pipeline = items.Aggregate(); '
            'return pipeline.AppendStage(BsonDocument.Parse(request.Query["stage"])).ToList();',
            True,
        ),
        (
            'SearchCache cache = GetCache(); '
            'return cache.Match(BsonDocument.Parse(request.Query["filter"]));',
            False,
        ),
        (
            'return items.Aggregate().Match( '
            'Builders<BsonDocument>.Filter.Eq("name", request.Query["name"])).ToList();',
            False,
        ),
    ],
)
def test_csharp_graph_tracks_raw_bson_into_typed_mongodb_aggregation(tmp_path, body, expected):
    (tmp_path / "Controller.cs").write_text(
        "using Microsoft.AspNetCore.Http;\n"
        "using MongoDB.Bson;\n"
        "using MongoDB.Driver;\n"
        "class Controller {\n"
        "  IMongoCollection<BsonDocument> items;\n"
        "  public object Handler(HttpRequest request) {\n"
        f"    {body}\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    route = [{
        "file": "Controller.cs", "handler": "Controller.Handler", "path": "/items",
        "framework": "aspnet",
    }]

    annotate_route_reachable_findings(
        result, [], route, tmp_path, build_call_graph(tmp_path, ["csharp"]),
    )

    candidates = [item for item in result["findings"] if item["rule_id"] == "csharp-graph-nosql-injection"]
    assert bool(candidates) is expected
    if expected:
        assert all(item["cwe"] == ["CWE-943"] for item in candidates)
        assert all(item["confidence"] == "LOW" and item["hint"] is True for item in candidates)
        assert result["dataflow_paths"][0]["category"] == "request-input-to-nosql-injection"


@pytest.mark.parametrize(
    ("helper_return", "expected"),
    [
        ("BsonDocument.Parse(input)", True),
        ('new BsonDocument("name", input)', False),
    ],
)
def test_csharp_graph_tracks_raw_bson_query_through_helper_return(tmp_path, helper_return, expected):
    (tmp_path / "Controller.cs").write_text(
        "using Microsoft.AspNetCore.Http;\n"
        "using MongoDB.Bson;\n"
        "using MongoDB.Driver;\n"
        "class Controller {\n"
        "  IMongoCollection<BsonDocument> items;\n"
        "  public object Handler(HttpRequest request) {\n"
        "    var filter = Filters.Build(request.Query[\"filter\"]);\n"
        "    return items.Find(filter).FirstOrDefault();\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "Filters.cs").write_text(
        "using MongoDB.Bson;\n"
        "class Filters {\n"
        "  public static BsonDocument Build(string input) {\n"
        f"    return {helper_return};\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    route = [{
        "file": "Controller.cs", "handler": "Controller.Handler", "path": "/items",
        "framework": "aspnet",
    }]

    annotate_route_reachable_findings(
        result, [], route, tmp_path, build_call_graph(tmp_path, ["csharp"]),
    )

    candidates = [item for item in result["findings"] if item["rule_id"] == "csharp-graph-nosql-injection"]
    assert bool(candidates) is expected
    if expected:
        finding, = candidates
        assert finding["path"] == "Controller.cs" and finding["line"] == 8
        assert finding["cwe"] == ["CWE-943"]
        assert result["dataflow_paths"][0]["category"] == "request-input-to-nosql-injection"


def test_csharp_graph_keeps_raw_bson_flow_when_safe_overwrite_is_conditional(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        "using Microsoft.AspNetCore.Http;\n"
        "using MongoDB.Bson;\n"
        "using MongoDB.Driver;\n"
        "class Controller {\n"
        "  IMongoCollection<BsonDocument> items;\n"
        "  public object Handler(HttpRequest request) {\n"
        '    var filter = BsonDocument.Parse(request.Query["filter"]);\n'
        '    if (request.Query.ContainsKey("safe")) {\n'
        '      filter = new BsonDocument("name", request.Query["name"]);\n'
        "    }\n"
        "    return items.Find(filter).FirstOrDefault();\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    route = [{
        "file": "Controller.cs", "handler": "Controller.Handler", "path": "/items",
        "framework": "aspnet",
    }]

    annotate_route_reachable_findings(
        result, [], route, tmp_path, build_call_graph(tmp_path, ["csharp"]),
    )

    finding, = [
        item for item in result["findings"]
        if item["rule_id"] == "csharp-graph-nosql-injection"
    ]
    assert finding["line"] == 11
    assert result["dataflow_paths"][0]["category"] == "request-input-to-nosql-injection"


@pytest.mark.parametrize(
    ("sink", "expected"),
    [
        ('logger.LogInformation("value {Value}", value)', "log"),
        ('logger.Log(value, "constant message")', None),
        ('response.Headers.Append("X-Name", value)', "header"),
        ('logger.LogInformation("value {Value}", value.Replace("\\r", "").Replace("\\n", ""))', None),
    ],
)
def test_csharp_graph_taint_follows_request_input_to_cross_file_header_or_logger(tmp_path, sink, expected):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public void Handler([FromQuery] string value) { Db.Write(value); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.cs").write_text(
        'class Db { static ILogger logger; static HttpResponse response; '
        f'public static void Write(string value) {{ {sink}; }} }}\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/items", "framework": "aspnet"}],
    )

    assert skipped == []
    candidates = [item for item in findings if item["rule_id"] == "csharp-graph-cross-file-header-log-injection"]
    if expected is None:
        assert candidates == []
    else:
        finding, = candidates
        assert finding["cwe"] == (["CWE-117"] if expected == "log" else ["CWE-113"])
        assert finding["flow_source"]["file"] == "Controller.cs"
        assert finding["flow_hops"]


        if expected == "log":
            modules, _module_graph, _warnings = build_module_graph(tmp_path)
            evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
            annotate_route_reachable_findings(
                evidence, modules,
                [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/items", "framework": "aspnet"}],
                tmp_path, build_call_graph(tmp_path, ["csharp"]),
            )
            path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
            assert path["category"] == "request-input-to-header-log-injection"


@pytest.mark.parametrize(
    ("origin_value", "credentials", "include_credentials", "expected"),
    [
        ('Request.Headers["Origin"]', '"true"', True, True),
        ('Request.Headers["origin"]', "true", True, True),
        ('"https://trusted.example"', '"true"', True, False),
        ('Request.Query["origin"]', '"true"', True, False),
        ('Request.Headers["Origin"]', '"false"', True, False),
        ('Request.Headers["Origin"]', '"true"', False, False),
    ],
)
def test_csharp_native_graph_detects_only_credentialed_cors_origin_reflection(
    tmp_path, origin_value, credentials, include_credentials, expected,
):
    controller = (
        "class Controller {\n"
        "  public void Handler(HttpRequest Request, HttpResponse Response) {\n"
        f'    Response.Headers.Append("Access-Control-Allow-Origin", {origin_value});\n'
        + (f'    Response.Headers.Append("Access-Control-Allow-Credentials", {credentials});\n' if include_credentials else "")
        + "  }\n}"
    )
    (tmp_path / "Controller.cs").write_text(controller, encoding="utf-8")

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/cors", "framework": "aspnet"}],
    )

    assert skipped == []
    cors = [item for item in findings if item["rule_id"] == "csharp-graph-cors-origin-reflection"]
    assert bool(cors) is expected
    if expected:
        assert cors[0]["cwe"] == ["CWE-942"]
        assert cors[0]["flow_hops"] == []


@pytest.mark.parametrize(
    ("initial", "branch"),
    [
        ('Request.Headers["Origin"]', '        origin = "https://trusted.example";\n'),
        ('"https://trusted.example"', '        origin = Request.Headers["Origin"];\n'),
    ],
)
def test_csharp_cors_reflection_preserves_origin_alias_across_conditional_writes(tmp_path, initial, branch):
    (tmp_path / "Controller.cs").write_text(
        "class Controller {\n"
        "  public void Handler(HttpRequest Request, HttpResponse Response) {\n"
        f"    string origin = {initial};\n"
        "    if (condition) {\n"
        + branch
        + "    }\n"
        + '    Response.Headers.Append("Access-Control-Allow-Origin", origin);\n'
        + '    Response.Headers.Append("Access-Control-Allow-Credentials", "true");\n'
        + "  }\n}",
        encoding="utf-8",
    )
    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/cors", "framework": "aspnet"}],
    )
    assert skipped == []
    assert any(item["rule_id"] == "csharp-graph-cors-origin-reflection" for item in findings)


def test_csharp_cors_reflection_is_mapped_to_cli_dataflow(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        "class Controller {\n"
        "  public void Handler(HttpRequest Request, HttpResponse Response) {\n"
        '    Response.Headers.Append("Access-Control-Allow-Origin", Request.Headers["Origin"]);\n'
        '    Response.Headers.Append("Access-Control-Allow-Credentials", "true");\n'
        "  }\n}",
        encoding="utf-8",
    )
    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/cors", "framework": "aspnet"}]

    annotate_route_reachable_findings(
        result, build_module_graph(tmp_path)[0], endpoints, tmp_path,
        build_call_graph(tmp_path, ["csharp"]),
    )

    finding, = [item for item in result["findings"] if item["rule_id"] == "csharp-graph-cors-origin-reflection"]
    path, = [item for item in result["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "request-input-to-cors-origin-reflection"
    assert path["source"]["file"] == "Controller.cs"
    assert path["sink"]["file"] == "Controller.cs"


def test_csharp_cors_candidate_requires_credentials_on_same_response(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        "class Controller {\n"
        "  public void Handler(HttpRequest Request, HttpResponse Response, HttpResponse Other) {\n"
        '    Response.Headers.Append("Access-Control-Allow-Origin", Request.Headers["Origin"]);\n'
        '    Other.Headers.Append("Access-Control-Allow-Credentials", "true");\n'
        "  }\n}",
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/cors", "framework": "aspnet"}],
    )

    assert skipped == []
    assert not any(item["rule_id"] == "csharp-graph-cors-origin-reflection" for item in findings)


@pytest.mark.parametrize(
    "origin_expression,expected",
    [
        ('request.Headers["Origin"]', True),
        ('request.Query["origin"]', False),
    ],
)
def test_csharp_cors_origin_provenance_flows_through_resolved_helper_return(
    tmp_path, origin_expression, expected,
):
    (tmp_path / "Controller.cs").write_text(
        "class Controller {\n"
        "  public void Handler(HttpRequest Request, HttpResponse Response) {\n"
        "    var origin = Origin.Get(Request);\n"
        '    Response.Headers.Append("Access-Control-Allow-Origin", origin);\n'
        '    Response.Headers.Append("Access-Control-Allow-Credentials", "true");\n'
        "  }\n}\n"
        "class Origin { public static string Get(HttpRequest request) { return "
        + origin_expression + "; } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/cors", "framework": "aspnet"}],
    )

    assert skipped == []
    assert any(item["rule_id"] == "csharp-graph-cors-origin-reflection" for item in findings) is expected



def test_csharp_graph_taint_uses_qualified_route_handler_when_method_names_collide(tmp_path):
    (tmp_path / "Controllers.cs").write_text(
        'class ValuesController { public void Get(HttpRequest request) { Db.Run(request.Query["id"].ToString()); } }\n'
        'class Helper { public void Get(HttpRequest request) { Db.Run(request.Query["other"].ToString()); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.cs").write_text(
        'class Db { public static void Run(string value) { '
        'context.Database.ExecuteSqlRaw("SELECT * FROM Items WHERE Id = " + value); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controllers.cs", "handler": "Get", "qualified_handler": "ValuesController.Get",
          "path": "/items", "framework": "aspnet_attribute"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["flow_source"]["file"] == "Controllers.cs"
    assert finding["path"] == "Db.cs"


def test_csharp_graph_taint_seeds_aspnet_request_object_before_helper(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public void Handler(HttpRequest request) { Db.Run(request); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.cs").write_text(
        'class Db { public static void Run(HttpRequest req) { '
        'context.Database.ExecuteSqlRaw("SELECT * FROM Items WHERE Id = " + req.Query["id"].ToString()); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/items", "framework": "aspnet_attribute"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "csharp-graph-cross-file-sql-injection"
    assert finding["flow_source"]["file"] == "Controller.cs"
    assert finding["path"] == "Db.cs"


def test_csharp_graph_taint_does_not_seed_aspnet_response_object(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public void Handler(HttpResponse response) { Db.Run(response); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.cs").write_text(
        'class Db { public static void Run(HttpResponse response) { '
        'context.Database.ExecuteSqlRaw("SELECT * FROM Items WHERE Id = " + response.Headers["X-Id"]); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/items", "framework": "aspnet_attribute"}],
    )

    assert findings == []
    assert skipped == []


def test_csharp_graph_taint_parses_primary_constructor_project_syntax(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller(string prefix) { public void Handler([FromRoute] string itemId) { Db.Run(itemId); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.cs").write_text(
        'class Db { public static void Run(string value) { '
        'context.Database.ExecuteSqlRaw("SELECT * FROM Items WHERE Id = " + value); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path,
        build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/items/{itemId}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "csharp-graph-cross-file-sql-injection"
    assert finding["path"] == "Db.cs"


def test_csharp_graph_taint_uses_named_argument_binding_for_sql(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public void Handler([FromRoute] string itemId) { '
        'Db.Run(value: itemId, table: "Items"); } }\n', encoding="utf-8"
    )
    (tmp_path / "Db.cs").write_text(
        'class Db { public static void Run(string table, string value) { '
        'context.Database.ExecuteSqlRaw("SELECT * FROM Items WHERE Id = " + value); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/items/{itemId}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "csharp-graph-cross-file-sql-injection"
    assert finding["path"] == "Db.cs"


def test_csharp_graph_taint_keeps_named_argument_sql_control_quiet(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public void Handler([FromRoute] string itemId) { '
        'Db.Run(value: "fixed", table: itemId); } }\n', encoding="utf-8"
    )
    (tmp_path / "Db.cs").write_text(
        'class Db { public static void Run(string table, string value) { '
        'context.Database.ExecuteSqlRaw("SELECT * FROM Items WHERE Id = " + value); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/items/{itemId}"}],
    )

    assert skipped == []
    assert findings == []


def test_csharp_graph_taint_tracks_sqlcommand_commandtext_to_execute_with_safe_controls(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        "class Controller { public void Handler([FromRoute] string itemId) { "
        "Db.Run(itemId); Db.Constructed(itemId); Db.Direct(itemId); Db.Alias(itemId); "
        "Db.Safe(itemId); Db.Reassigned(itemId); Db.Custom(itemId); DbField.Run(itemId); } }\n",
        encoding="utf-8",
    )
    (tmp_path / "Db.cs").write_text(
        """class Db {
    public static void Run(string value) {
        System.Data.SqlClient.SqlCommand command = new System.Data.SqlClient.SqlCommand();
        command.CommandText = "SELECT * FROM Items WHERE Id = " + value;
        command.ExecuteReader();
    }
    public static void Safe(string value) {
        System.Data.SqlClient.SqlCommand command = new System.Data.SqlClient.SqlCommand("SELECT * FROM Items WHERE Id = @id");
        command.Parameters.AddWithValue("@id", value);
        command.ExecuteReader();
    }
    public static void Constructed(string value) {
        var command = new System.Data.SqlClient.SqlCommand("SELECT * FROM Items WHERE Id = " + value);
        command.ExecuteReader();
    }
    public static void Direct(string value) {
        new System.Data.SqlClient.SqlCommand("SELECT * FROM Items WHERE Id = " + value).ExecuteReader();
    }
    public static void Alias(string value) {
        System.Data.SqlClient.SqlCommand command = new System.Data.SqlClient.SqlCommand();
        var alias = command;
        alias.CommandText = "SELECT * FROM Items WHERE Id = " + value;
        alias.ExecuteReader();
    }
    public static void Reassigned(string value) {
        var command = new System.Data.SqlClient.SqlCommand();
        command.CommandText = "SELECT * FROM Items WHERE Id = " + value;
        command = new System.Data.SqlClient.SqlCommand("SELECT * FROM Items WHERE Id = @id");
        command.ExecuteReader();
    }
    public static void Custom(string value) {
        FakeCommand command = new FakeCommand();
        command.CommandText = "SELECT * FROM Items WHERE Id = " + value;
        command.ExecuteReader();
    }
}
class FakeCommand { public string CommandText; public void ExecuteReader() {} }
class DbField {
    static System.Data.SqlClient.SqlCommand shared;
    public static void Run(string value) {
        shared.CommandText = "SELECT * FROM Items WHERE Id = " + value;
        shared.ExecuteReader();
    }
}
""",
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/items/{itemId}"}],
    )

    assert skipped == []
    assert len(findings) == 5
    db_lines = (tmp_path / "Db.cs").read_text(encoding="utf-8").splitlines()
    assert any("shared.ExecuteReader" in db_lines[finding["line"] - 1] for finding in findings)
    assert all(finding["rule_id"] == "csharp-graph-cross-file-sql-injection" for finding in findings)
    assert all(finding["path"] == "Db.cs" for finding in findings)


def test_csharp_sqlcommand_async_alias_reassignment_shadowing_and_this_fields(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public void Handler([FromRoute] string value) { Db.Run(value); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.cs").write_text(
        """using System.Threading.Tasks;
class Db {
    static System.Data.SqlClient.SqlCommand shared;
    public static async Task Run(string value) {
        await Async(value);
        AliasKeepsTainted(value);
        AliasKeepsSafe(value);
        AssignedConstructor(value);
        Shadowed(value);
        ShadowedParameter(value, "safe");
        FieldWrite(value);
        FieldOverwritten(value);
    }
    static async Task Async(string value) {
        var command = new System.Data.SqlClient.SqlCommand("SELECT * FROM T WHERE Id = " + value);
        await command.ExecuteReaderAsync();
        await command.ExecuteScalarAsync();
        await command.ExecuteNonQueryAsync();
        await command.ExecuteXmlReaderAsync();
    }
    static void AliasKeepsTainted(string value) {
        var command = new System.Data.SqlClient.SqlCommand("SELECT * FROM T WHERE Id = " + value);
        var alias = command;
        command = new System.Data.SqlClient.SqlCommand("SELECT 1");
        alias.ExecuteReader();
    }
    static void AliasKeepsSafe(string value) {
        var command = new System.Data.SqlClient.SqlCommand("SELECT 1");
        var alias = command;
        command = new System.Data.SqlClient.SqlCommand("SELECT * FROM T WHERE Id = " + value);
        alias.ExecuteReader();
    }
    static void AssignedConstructor(string value) {
        System.Data.SqlClient.SqlCommand command;
        command = new System.Data.SqlClient.SqlCommand("SELECT * FROM T WHERE Id = " + value);
        command.ExecuteReader();
    }
    static void Shadowed(string value) {
        string shared = "safe";
        shared.CommandText = "SELECT * FROM T WHERE Id = " + value;
        shared.ExecuteReader();
    }
    static void ShadowedParameter(string value, string shared) {
        shared.CommandText = "SELECT * FROM T WHERE Id = " + value;
        shared.ExecuteReader();
    }
    static void FieldWrite(string value) {
        this.shared.CommandText = "SELECT * FROM T WHERE Id = " + value;
        shared.ExecuteReader();
    }
    static void FieldOverwritten(string value) {
        shared.CommandText = "SELECT * FROM T WHERE Id = " + value;
        this.shared = new System.Data.SqlClient.SqlCommand("SELECT 1");
        shared.ExecuteReader();
    }
}
""",
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path,
        build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/items/{value}"}],
    )

    assert skipped == []
    db_lines = (tmp_path / "Db.cs").read_text(encoding="utf-8").splitlines()
    actual = sorted((finding["line"], db_lines[finding["line"] - 1].strip()) for finding in findings)
    assert actual == [
        (16, "await command.ExecuteReaderAsync();"),
        (17, "await command.ExecuteScalarAsync();"),
        (18, "await command.ExecuteNonQueryAsync();"),
        (19, "await command.ExecuteXmlReaderAsync();"),
        (25, "alias.ExecuteReader();"),
        (36, "command.ExecuteReader();"),
        (49, "shared.ExecuteReader();"),
    ], actual


def test_csharp_graph_taint_tracks_object_field_alias_to_sql(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public void Handler([FromRoute] string itemId) { Db.Run(itemId); } }\n', encoding="utf-8"
    )
    (tmp_path / "Db.cs").write_text(
        'class Db { public static void Run(string value) { state.Query = value; '
        'context.Database.ExecuteSqlRaw("SELECT * FROM Items WHERE Id = " + state.Query); } }\n', encoding="utf-8"
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/items/{itemId}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "csharp-graph-cross-file-sql-injection"
    assert finding["path"] == "Db.cs"


@pytest.mark.parametrize("helper,route_call", [
    ('static object Render(string value) { return Html.Raw("<p>" + value + "</p>"); }', 'View.Render(request.Query["name"].ToString())'),
    ('static HtmlString Render(string value) { return new HtmlString("<p>" + value + "</p>"); }', 'View.Render(request.Query["name"].ToString())'),
    ('static void Render(string value, System.Web.HttpResponse response) { response.Write("<p>" + value + "</p>"); }', 'View.Render(request.Query["name"].ToString(), response)'),
])
def test_csharp_graph_taint_follows_request_input_to_cross_file_html_output(tmp_path, helper, route_call):
    (tmp_path / "Controller.cs").write_text(
        f'class Controller {{ public object Handler(HttpRequest request, System.Web.HttpResponse response) {{ return {route_call}; }} }}\n',
        encoding="utf-8",
    )
    (tmp_path / "View.cs").write_text(f'class View {{ {helper} }}\n', encoding="utf-8")

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/hello"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "csharp-graph-cross-file-reflected-xss"
    assert finding["cwe"] == ["CWE-79"]
    assert finding["path"] == "View.cs"


def test_csharp_graph_taint_keeps_html_encoded_raw_output_quiet(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public object Handler(HttpRequest request) { return View.Render(System.Net.WebUtility.HtmlEncode(request.Query["name"].ToString())); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "View.cs").write_text(
        'class View { static object Render(string value) { return Html.Raw("<p>" + value + "</p>"); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/hello"}],
    )

    assert skipped == []
    assert findings == []


def test_csharp_graph_taint_keeps_html_encoded_htmlstring_constructor_quiet(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public object Handler(HttpRequest request) { return View.Render(System.Net.WebUtility.HtmlEncode(request.Query["name"].ToString())); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "View.cs").write_text(
        'class View { static HtmlString Render(string value) { return new HtmlString("<p>" + value + "</p>"); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/hello"}],
    )

    assert skipped == []
    assert findings == []


def test_csharp_graph_taint_uses_unique_html_sanitizer_return_summary(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public object Handler(HttpRequest request) { return View.Render(Encoder.Safe(request.Query["name"].ToString())); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Encoder.cs").write_text(
        'class Encoder { public static string Safe(string value) { return System.Net.WebUtility.HtmlEncode(value); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "View.cs").write_text(
        'class View { public static object Render(string value) { return Html.Raw("<p>" + value + "</p>"); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/hello"}],
    )

    assert skipped == []
    assert findings == []


def test_csharp_graph_taint_keeps_mixed_html_sanitizer_return_tainted(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public object Handler(HttpRequest request) { return View.Render(Encoder.Safe(request.Query["name"].ToString(), true)); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Encoder.cs").write_text(
        'class Encoder { public static string Safe(string value, bool trusted) { '
        'if (trusted) return System.Net.WebUtility.HtmlEncode(value); return value; } }\n',
        encoding="utf-8",
    )
    (tmp_path / "View.cs").write_text(
        'class View { public static object Render(string value) { return Html.Raw("<p>" + value + "</p>"); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/hello"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "csharp-graph-cross-file-reflected-xss"
    assert finding["path"] == "View.cs"


def test_csharp_html_encoding_does_not_hide_separate_cross_file_sql_taint(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public void Handler(HttpRequest request) { Db.Run(System.Net.WebUtility.HtmlEncode(request.Query["name"].ToString())); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Db.cs").write_text(
        'class Db { static void Run(string value) { context.Database.ExecuteSqlRaw("SELECT * FROM users WHERE name = \'" + value + "\'"); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/search"}],
    )

    assert skipped == []
    assert [finding["rule_id"] for finding in findings] == ["csharp-graph-cross-file-sql-injection"]


def test_csharp_graph_xss_is_integrated_into_cli_dataflow(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public object Handler(HttpRequest request) { return View.Render(request.Query["name"].ToString()); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "View.cs").write_text(
        'class View { static object Render(string value) { return Html.Raw("<p>" + value + "</p>"); } }\n',
        encoding="utf-8",
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/hello"}],
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
    )

    finding, = evidence["findings"]
    assert finding["rule_id"] == "csharp-graph-cross-file-reflected-xss"
    path, = evidence["dataflow_paths"]
    assert path["category"] == "request-input-to-xss"


def test_csharp_graph_taint_follows_route_parameter_to_cross_file_ssrf(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public Task Handler([FromRoute] string url) { return Fetcher.Load(url); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Fetcher.cs").write_text(
        'class Fetcher { static HttpClient client; public static Task<string> Load(string url) { return client.GetStringAsync(url); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "csharp-graph-cross-file-ssrf"
    assert finding["cwe"] == ["CWE-918"]
    assert finding["path"] == "Fetcher.cs"


def test_csharp_graph_taint_follows_route_parameter_to_cross_file_open_redirect(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { Redirects redirects; public IActionResult Handler([FromQuery] string next) { '
        'return redirects.Send(next); } }\n', encoding="utf-8"
    )
    (tmp_path / "Redirects.cs").write_text(
        'class Redirects : ControllerBase { public IActionResult Send(string target) { return Redirect(target); } }\n',
        encoding="utf-8",
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/continue"}],
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
    )

    finding, = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-601"]]
    assert finding["rule_id"] == "csharp-graph-cross-file-open-redirect"
    assert finding["path"] == "Redirects.cs"
    path, = [item for item in evidence["dataflow_paths"] if item["category"] == "request-input-to-open-redirect"]
    assert path["source"]["file"] == "Controller.cs"
    assert path["sink"]["file"] == "Redirects.cs"


def test_csharp_graph_taint_keeps_local_redirect_safe_control_quiet(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller : ControllerBase { public IActionResult Handler([FromQuery] string next) { '
        'return LocalRedirect(next); } }\n', encoding="utf-8"
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/continue"}],
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
    )

    assert not any(item.get("cwe") == ["CWE-601"] for item in evidence["findings"]), [
        (item.get("rule_id"), item.get("guard")) for item in evidence["findings"]
    ]


def test_csharp_graph_taint_proves_is_local_url_guard_before_redirect(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller : ControllerBase { Redirects redirects; '
        'public IActionResult Handler([FromQuery] string next) { '
        'if (!Url.IsLocalUrl(next)) return BadRequest(); return redirects.Send(next); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Redirects.cs").write_text(
        'class Redirects : ControllerBase { public IActionResult Send(string target) { return Redirect(target); } }\n',
        encoding="utf-8",
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/continue"}],
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
    )

    assert not any(item.get("cwe") == ["CWE-601"] for item in evidence["findings"]), [
        (item.get("rule_id"), item.get("guard")) for item in evidence["findings"]
    ]


def test_csharp_local_url_proof_does_not_escape_its_true_branch(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller : ControllerBase {\n'
        ' public IActionResult Handler([FromQuery] string next) {\n'
        '  if (Url.IsLocalUrl(next)) { return Redirect(next); }\n'
        '  return Redirect(next);\n'
        ' }\n}\n', encoding="utf-8"
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/continue"}],
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
    )

    finding, = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-601"]]
    assert finding["line"] == 4


@pytest.mark.parametrize(
    ("guard", "root_overwrite", "candidate_overwrite", "reject_action", "expected"),
    [
        ("candidate.StartsWith(root + System.IO.Path.DirectorySeparatorChar, System.StringComparison.Ordinal)", "", "", "return;", False),
        ("candidate.StartsWith(root + System.IO.Path.DirectorySeparatorChar, System.StringComparison.Ordinal)", "", "candidate = name;", "return;", True),
        ("candidate.StartsWith(root + System.IO.Path.DirectorySeparatorChar, System.StringComparison.Ordinal)", "root = name;", "", "return;", True),
        ("candidate.StartsWith(root, System.StringComparison.Ordinal)", "", "", "return;", True),
        ("candidate.StartsWith(root + System.IO.Path.DirectorySeparatorChar, System.StringComparison.OrdinalIgnoreCase)", "", "", "return;", True),
        ("candidate.StartsWith(root + System.IO.Path.DirectorySeparatorChar, System.StringComparison.Ordinal)", "", "", "System.Console.WriteLine(\"reject\");", True),
    ],
)
def test_csharp_graph_path_containment_proof_requires_exact_stable_guard(
    tmp_path, guard, root_overwrite, candidate_overwrite, reject_action, expected,
):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public void Handler([FromRoute] string name) { '
        'var root = System.IO.Path.GetFullPath("/srv/files"); '
        f'{root_overwrite} '
        'var candidate = System.IO.Path.GetFullPath(System.IO.Path.Combine(root, name)); '
        f'if (!{guard}) {reject_action} {candidate_overwrite} '
        'System.IO.File.ReadAllText(candidate); } }',
        encoding="utf-8",
    )
    endpoints = [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/files/{name}"}]
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, endpoints, tmp_path, build_call_graph(tmp_path, ["csharp"]),
    )

    path_findings = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-22"]]
    path_flows = [item for item in evidence["dataflow_paths"] if item.get("category") == "request-input-to-path-traversal"]
    assert bool(path_findings) is expected
    assert bool(path_flows) is expected
    assert evidence["tools_skipped"] == []


def test_csharp_graph_taint_follows_route_parameter_to_cross_file_file_read(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public string Handler([FromRoute] string fileName) { return Storage.Read(fileName); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Storage.cs").write_text(
        'class Storage { public static string Read(string name) { return System.IO.File.ReadAllText(name); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/files/{fileName}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "csharp-graph-cross-file-path-traversal"
    assert finding["cwe"] == ["CWE-22"]


@pytest.mark.parametrize(
    "operation",
    [
        'System.IO.File.Move("/srv/old", fileName);',
        'System.IO.File.Copy("/srv/source", fileName);',
        'System.IO.File.Copy(fileName, "/srv/destination");',
        'System.IO.Directory.Move("/srv/old", fileName);',
    ],
)
def test_csharp_graph_path_flow_checks_file_and_directory_destinations(tmp_path, operation):
    (tmp_path / "Controller.cs").write_text(
        f'class Controller {{ public void Handler([FromRoute] string fileName) {{ {operation} }} }}\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/files/{fileName}"}],
    )

    path_findings = [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert len(path_findings) == 1
    assert path_findings[0]["rule_id"] == "csharp-graph-route-path-traversal"
    assert skipped == []


def test_csharp_graph_path_flow_keeps_file_move_basename_destination_remains_tainted(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'using System.IO; class Controller { public void Handler([FromRoute] string fileName) { '
        'File.Move("/srv/old", Path.GetFileName(fileName)); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/files/{fileName}"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def test_csharp_graph_taint_detects_route_local_file_read(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public string Handler([FromRoute] string fileName) { return System.IO.File.ReadAllText(fileName); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/files/{fileName}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "csharp-graph-route-path-traversal"
    assert finding["cwe"] == ["CWE-22"]
    assert finding["flow_hops"] == []


def test_csharp_graph_taint_keeps_route_local_get_filename_candidate(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'using System.IO; class Controller { public string Handler([FromRoute] string fileName) { '
        'var safe = Path.GetFileName(fileName); return File.ReadAllText(safe); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/files/{fileName}"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def test_csharp_route_local_path_flow_is_mapped_into_cli_dataflow(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public string Handler([FromRoute] string fileName) { return System.IO.File.ReadAllText(fileName); } }\n',
        encoding="utf-8",
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/files/{fileName}"}]

    annotate_route_reachable_findings(
        evidence, modules, endpoints, tmp_path, build_call_graph(tmp_path, ["csharp"]),
    )

    finding, = evidence["findings"]
    assert finding["rule_id"] == "csharp-graph-route-path-traversal"
    path, = evidence["dataflow_paths"]
    assert path["category"] == "request-input-to-path-traversal"
    assert path["source"]["file"] == "Controller.cs"
    assert path["sink"]["file"] == "Controller.cs"


def test_csharp_graph_taint_keeps_get_filename_cross_file_candidate(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public string Handler([FromRoute] string fileName) { return Storage.Read(fileName); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Storage.cs").write_text(
        'class Storage { public static string Read(string name) { var safe = System.IO.Path.GetFileName(name); return System.IO.File.ReadAllText(safe); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/files/{fileName}"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def test_csharp_graph_does_not_trust_custom_get_filename_as_path_sanitizer(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public string Handler([FromRoute] string fileName) { return Storage.Read(fileName); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Storage.cs").write_text(
        'class FakePath { public static string GetFileName(string value) { return value; } }\n'
        'class Storage { public static string Read(string name) { string safe = FakePath.GetFileName(name); '
        'return System.IO.File.ReadAllText(safe); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/files/{fileName}"}],
    )

    assert skipped == []
    assert [finding["cwe"] for finding in findings] == [["CWE-22"]]


def test_csharp_graph_taint_keeps_cross_file_path_helper_return_candidate(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public string Handler([FromRoute] string fileName) { return Storage.Read(Storage.Safe(fileName)); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Storage.cs").write_text(
        'class Storage { public static string Safe(string name) { return System.IO.Path.GetFileName(name); } '
        'public static string Read(string name) { return System.IO.File.ReadAllText(name); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/files/{fileName}"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def test_csharp_graph_taint_keeps_fixed_outbound_url_quiet(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public Task Handler([FromRoute] string url) { return Fetcher.Load(url); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Fetcher.cs").write_text(
        'class Fetcher { static HttpClient client; public static Task<string> Load(string _url) { return client.GetStringAsync("https://api.example.test/status"); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/proxy/{url}"}],
    )

    assert findings == []
    assert skipped == []


def test_csharp_graph_taint_keeps_raw_sql_parameters_quiet(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public void Handler([FromRoute] string itemId) { Db.Run(itemId); } }\n', encoding="utf-8"
    )
    (tmp_path / "Db.cs").write_text(
        'class Db { public static void Run(string value) { context.Database.ExecuteSqlRaw("SELECT * FROM Items WHERE Id = {0}", value); } }\n', encoding="utf-8"
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/items/{itemId}"}],
    )

    assert findings == []
    assert skipped == []


def test_csharp_graph_taint_follows_route_parameter_to_cross_file_shell_command(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public void Handler([FromRoute] string command) { Runner.Run(command); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Runner.cs").write_text(
        'class Runner { public static void Run(string value) { Process.Start("cmd.exe", "/c " + value); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/run/{command}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "csharp-graph-cross-file-command-injection"
    assert finding["cwe"] == ["CWE-78"]
    assert finding["path"] == "Runner.cs" and finding["line"] == 1


def test_csharp_graph_taint_keeps_direct_process_arguments_quiet(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public void Handler([FromRoute] string command) { Runner.Run(command); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Runner.cs").write_text(
        'class Runner { public static void Run(string value) { Process.Start("tool.exe", value); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/run/{command}"}],
    )

    assert findings == []
    assert skipped == []


def test_csharp_native_graph_command_flow_is_mapped_to_cli_dataflow(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public void Handler([FromRoute] string command) { Runner.Run(command); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Runner.cs").write_text(
        'class Runner { public static void Run(string value) { Process.Start("cmd.exe", "/c " + value); } }\n',
        encoding="utf-8",
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/run/{command}"}]

    annotate_route_reachable_findings(
        evidence, modules, endpoints, tmp_path, build_call_graph(tmp_path, ["csharp"])
    )

    finding, = evidence["findings"]
    assert finding["rule_id"] == "csharp-graph-cross-file-command-injection"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-command-injection"


def test_csharp_graph_taint_is_integrated_into_route_dataflow(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public void Handler([FromRoute] string itemId) { Db.Run(itemId); } }\n', encoding="utf-8"
    )
    (tmp_path / "Db.cs").write_text(
        'class Db { public static void Run(string value) { context.Database.ExecuteSqlRaw("SELECT * FROM Items WHERE Id = " + value); } }\n', encoding="utf-8"
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/items/{itemId}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, tmp_path, build_call_graph(tmp_path, ["csharp"]))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "csharp-graph-cross-file-sql-injection"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-sql"


def test_csharp_graph_traces_route_xml_to_entity_enabled_xml_reader_and_cli_flow(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        "class Controller { public object Handler([FromQuery] string xml) { return XmlParser.Parse(xml); } }\n",
        encoding="utf-8",
    )
    (tmp_path / "XmlParser.cs").write_text(
        "class XmlParser { public static object Parse(string xml) { "
        "var settings = new System.Xml.XmlReaderSettings { "
        "DtdProcessing = System.Xml.DtdProcessing.Parse, "
        "XmlResolver = new System.Xml.XmlUrlResolver() }; "
        "return System.Xml.XmlReader.Create(xml, settings); } }\n",
        encoding="utf-8",
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/xml", "framework": "aspnet"}]

    annotate_route_reachable_findings(
        evidence, modules, endpoints, tmp_path, build_call_graph(tmp_path, ["csharp"]),
    )

    finding, = [item for item in evidence["findings"] if item["cwe"] == ["CWE-611"]]
    assert finding["rule_id"] == "csharp-graph-cross-file-xxe"
    assert "XML reader" in finding["rule_name"]
    assert finding["path"] == "XmlParser.cs"
    path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "external-input-to-xxe"


def test_csharp_graph_keeps_prohibited_dtd_or_null_resolver_safe(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        "class Controller { public object Handler([FromQuery] string xml) { "
        "var settings = new System.Xml.XmlReaderSettings { "
        "DtdProcessing = System.Xml.DtdProcessing.Parse, "
        "XmlResolver = new System.Xml.XmlUrlResolver() }; "
        "settings.XmlResolver = null; "
        "return System.Xml.XmlReader.Create(xml, settings); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path,
        build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/xml", "framework": "aspnet"}],
    )

    assert skipped == []
    assert not any(finding["cwe"] == ["CWE-611"] for finding in findings)


def test_csharp_graph_does_not_reuse_xxe_settings_after_reassignment(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        "class Controller { public object Handler([FromQuery] string xml) { "
        "var settings = new System.Xml.XmlReaderSettings { "
        "DtdProcessing = System.Xml.DtdProcessing.Parse, "
        "XmlResolver = new System.Xml.XmlUrlResolver() }; "
        "settings = new System.Xml.XmlReaderSettings(); "
        "return System.Xml.XmlReader.Create(xml, settings); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path,
        build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/xml", "framework": "aspnet"}],
    )

    assert skipped == []
    assert not any(finding["cwe"] == ["CWE-611"] for finding in findings)


def test_csharp_graph_does_not_trust_project_defined_xml_reader_facades(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        "class Controller { public object Handler([FromQuery] string xml) { return XmlParser.Parse(xml); } }\n",
        encoding="utf-8",
    )
    (tmp_path / "XmlParser.cs").write_text(
        "class XmlReaderSettings { public object DtdProcessing; public object XmlResolver; } "
        "class XmlReader { public static object Create(string xml, XmlReaderSettings settings) { return xml; } } "
        "class XmlParser { public static object Parse(string xml) { "
        "var settings = new XmlReaderSettings { DtdProcessing = DtdProcessing.Parse, "
        "XmlResolver = new XmlUrlResolver() }; return XmlReader.Create(xml, settings); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_csharp_graph_sql_candidates(
        tmp_path,
        build_call_graph(tmp_path, ["csharp"]),
        [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/xml", "framework": "aspnet"}],
    )

    assert skipped == []
    assert not any(finding["cwe"] == ["CWE-611"] for finding in findings)


def test_csharp_native_path_flow_is_mapped_into_cli_dataflow(tmp_path):
    (tmp_path / "Controller.cs").write_text(
        'class Controller { public string Handler([FromRoute] string fileName) { return Storage.Read(fileName); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "Storage.cs").write_text(
        'class Storage { public static string Read(string name) { return System.IO.File.ReadAllText(name); } }\n',
        encoding="utf-8",
    )
    modules, _graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.cs", "handler": "Controller.Handler", "path": "/files/{fileName}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, tmp_path, build_call_graph(tmp_path, ["csharp"]))

    assert evidence["findings"][0]["rule_id"] == "csharp-graph-cross-file-path-traversal"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-path-traversal"


def _go_repo(tmp_path: Path, handler: str, helper: str) -> Path:
    (tmp_path / "go.mod").write_text("module example.test/app\n\ngo 1.22\n", encoding="utf-8")
    (tmp_path / "api.go").write_text("package app\n" + handler, encoding="utf-8")
    (tmp_path / "db").mkdir()
    (tmp_path / "db" / "db.go").write_text("package db\n" + helper, encoding="utf-8")
    return tmp_path


def test_go_graph_taint_keeps_clean_functions_when_sibling_has_parse_errors(tmp_path):
    (tmp_path / "partial.go").write_text(
        "package sample\n"
        "func Clean() { query := \"select 1\"; _ = query }\n"
        "func BrokenSyntax() { value := new(0; _ = value }\n",
        encoding="utf-8",
    )

    functions, skipped = _go_functions(tmp_path)

    assert any(function.name == "Clean" for items in functions.values() for function in items)
    assert not any(function.name == "BrokenSyntax" for items in functions.values() for function in items)
    assert skipped == [{
        "path": "partial.go",
        "line": 3,
        "reason": "Go function did not parse cleanly for graph-taint analysis",
    }]


def test_go_graph_taint_parses_go_126_new_expression(tmp_path):
    (tmp_path / "modern.go").write_text(
        "package sample\n"
        "func NewPointerSyntax() { value := new(0); _ = value }\n",
        encoding="utf-8",
    )

    functions, skipped = _go_functions(tmp_path)

    assert any(function.name == "NewPointerSyntax" for items in functions.values() for function in items)
    assert skipped == []


@pytest.mark.parametrize(
    ("sink", "expected", "sanitize"),
    [
        ('log.Printf("user=%s", value)', "log", False),
        ('logger.Warn("user", value)', "log", False),
        ('w.Header().Set("X-Name", value)', "header", False),
        ('log.Print(strings.ReplaceAll(strings.ReplaceAll(value, "\\r", ""), "\\n", ""))', None, True),
    ],
)
def test_go_graph_taint_follows_request_input_to_cross_file_header_or_logger(tmp_path, sink, expected, sanitize):
    repo = _go_repo(
        tmp_path,
        'import ("net/http"; "example.test/app/db")\n'
        'func Handler(w http.ResponseWriter, r *http.Request) { db.Write(w, r.URL.Query().Get("name")) }\n',
        'import ("log"; "net/http"; "strings")\n'
        f'func Write(w http.ResponseWriter, value string) {{ {sink}; }}\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/items"}],
    )

    assert skipped == []
    candidates = [item for item in findings if item["rule_id"] == "go-graph-cross-file-header-log-injection"]
    if expected is None:
        assert candidates == []
    else:
        finding, = candidates
        assert finding["cwe"] == (["CWE-117"] if expected == "log" else ["CWE-113"])
        assert finding["flow_source"]["file"] == "api.go"
        assert finding["flow_hops"]
        if expected == "log":
            modules, _module_graph, _warnings = build_module_graph(repo)
            evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
            annotate_route_reachable_findings(
                evidence, modules,
                [{"file": "api.go", "handler": "Handler", "path": "/items"}],
                repo, build_call_graph(repo, ["go"]),
            )
            path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
            assert path["category"] == "request-input-to-header-log-injection"


@pytest.mark.parametrize(
    ("origin_value", "credentials", "include_credentials", "expected"),
    [
        ('r.Header.Get("Origin")', '"true"', True, True),
        ('r.Header["Origin"]', '"true"', True, True),
        ('"https://trusted.example"', '"true"', True, False),
        ('r.URL.Query().Get("origin")', '"true"', True, False),
        ('r.Header.Get("Origin")', '"false"', True, False),
        ('r.Header.Get("Origin")', '"true"', False, False),
    ],
)
def test_go_native_graph_detects_only_credentialed_cors_origin_reflection(
    tmp_path, origin_value, credentials, include_credentials, expected,
):
    handler = (
        'import "net/http"\n'
        'func Handler(w http.ResponseWriter, r *http.Request) {\n'
        f'    w.Header().Set("Access-Control-Allow-Origin", {origin_value})\n'
        + (f'    w.Header().Set("Access-Control-Allow-Credentials", {credentials})\n' if include_credentials else "")
        + '}\n'
    )
    repo = _go_repo(tmp_path, handler, "func Unused() {}\n")

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/cors"}],
    )

    assert skipped == []
    cors = [item for item in findings if item["rule_id"] == "go-graph-cors-origin-reflection"]
    assert bool(cors) is expected
    if expected:
        assert cors[0]["cwe"] == ["CWE-942"]
        assert cors[0]["flow_source"] == {"file": "api.go", "line": 4}
        assert cors[0]["flow_hops"] == []


@pytest.mark.parametrize(
    ("initial", "branch", "expected"),
    [
        ('r.Header.Get("Origin")', '        origin = "https://trusted.example"\n', True),
        ('"https://trusted.example"', '        origin = r.Header.Get("Origin")\n', True),
    ],
)
def test_go_cors_reflection_preserves_origin_alias_across_conditional_writes(
    tmp_path, initial, branch, expected,
):
    source = (
        'import "net/http"\n'
        'func Handler(w http.ResponseWriter, r *http.Request) {\n'
        f'    origin := {initial}\n'
        '    if condition {\n'
        + branch
        + '    }\n'
        + '    w.Header().Set("Access-Control-Allow-Origin", origin)\n'
        + '    w.Header().Set("Access-Control-Allow-Credentials", "true")\n'
        + '}\n'
    )
    repo = _go_repo(tmp_path, source, "func Unused() {}\n")

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/cors"}],
    )

    assert skipped == []
    assert any(item["rule_id"] == "go-graph-cors-origin-reflection" for item in findings) is expected


def test_go_cors_candidate_requires_credentials_on_same_response_writer(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "net/http"\n'
        'func Handler(w http.ResponseWriter, r *http.Request, other http.ResponseWriter) {\n'
        '    w.Header().Set("Access-Control-Allow-Origin", r.Header.Get("Origin"))\n'
        '    other.Header().Set("Access-Control-Allow-Credentials", "true")\n'
        '}\n',
        "func Unused() {}\n",
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/cors"}],
    )

    assert skipped == []
    assert not any(item["rule_id"] == "go-graph-cors-origin-reflection" for item in findings)


@pytest.mark.parametrize(
    "origin_expression,expected",
    [
        ('r.Header.Get("Origin")', True),
        ('r.URL.Query().Get("origin")', False),
    ],
)
def test_go_cors_origin_provenance_flows_through_resolved_helper_return(
    tmp_path, origin_expression, expected,
):
    repo = _go_repo(
        tmp_path,
        'import ("net/http"; "example.test/app/db")\n'
        'func Handler(w http.ResponseWriter, r *http.Request) {\n'
        '    origin := db.GetOrigin(r)\n'
        '    w.Header().Set("Access-Control-Allow-Origin", origin)\n'
        '    w.Header().Set("Access-Control-Allow-Credentials", "true")\n'
        '}\n',
        'import "net/http"\n'
        'func GetOrigin(r *http.Request) string { return ' + origin_expression + ' }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/cors", "framework": "net_http"}],
    )

    assert skipped == []
    assert any(item["rule_id"] == "go-graph-cors-origin-reflection" for item in findings) is expected


def test_go_cors_reflection_is_mapped_to_cli_dataflow(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "net/http"\n'
        'func Handler(w http.ResponseWriter, r *http.Request) {\n'
        '    w.Header().Set("Access-Control-Allow-Origin", r.Header.Get("Origin"))\n'
        '    w.Header().Set("Access-Control-Allow-Credentials", "true")\n'
        '}\n',
        "func Unused() {}\n",
    )
    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        result, [], [{"file": "api.go", "handler": "Handler", "path": "/cors"}],
        repo, build_call_graph(repo, ["go"]),
    )

    finding, = [item for item in result["findings"] if item["rule_id"] == "go-graph-cors-origin-reflection"]
    path, = [item for item in result["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "request-input-to-cors-origin-reflection"
    assert path["source"] == {"file": "api.go", "line": 4}
    assert path["sink"] == {"file": "api.go", "line": 4}


@pytest.mark.parametrize(
    ("origin_value", "credentials", "include_credentials", "expected"),
    [
        ('request.getHeader("Origin")', '"true"', True, True),
        ('request.getHeader("origin")', "true", True, True),
        ('"https://trusted.example"', '"true"', True, False),
        ('request.getParameter("origin")', '"true"', True, False),
        ('request.getHeader("Origin")', '"false"', True, False),
        ('request.getHeader("Origin")', '"true"', False, False),
    ],
)
def test_java_native_graph_detects_only_credentialed_cors_origin_reflection(
    tmp_path, origin_value, credentials, include_credentials, expected,
):
    controller = (
        "class Controller {\n"
        "  void handler(HttpServletRequest request, HttpServletResponse response) {\n"
        f'    response.setHeader("Access-Control-Allow-Origin", {origin_value});\n'
        + (f'    response.setHeader("Access-Control-Allow-Credentials", {credentials});\n' if include_credentials else "")
        + "  }\n}"
    )
    (tmp_path / "Controller.java").write_text(controller, encoding="utf-8")

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/cors", "framework": "spring"}],
    )

    assert skipped == []
    cors = [item for item in findings if item["rule_id"] == "java-graph-route-cors-origin-reflection"]
    assert bool(cors) is expected
    if expected:
        assert cors[0]["cwe"] == ["CWE-942"]
        assert cors[0]["flow_hops"] == []


@pytest.mark.parametrize(
    ("initial", "branch"),
    [
        ('request.getHeader("Origin")', '        origin = "https://trusted.example";\n'),
        ('"https://trusted.example"', '        origin = request.getHeader("Origin");\n'),
    ],
)
def test_java_cors_reflection_preserves_origin_alias_across_conditional_writes(tmp_path, initial, branch):
    (tmp_path / "Controller.java").write_text(
        "class Controller {\n"
        "  void handler(HttpServletRequest request, HttpServletResponse response) {\n"
        f"    String origin = {initial};\n"
        "    if (condition) {\n"
        + branch
        + "    }\n"
        + '    response.setHeader("Access-Control-Allow-Origin", origin);\n'
        + '    response.setHeader("Access-Control-Allow-Credentials", "true");\n'
        + "  }\n}",
        encoding="utf-8",
    )
    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/cors", "framework": "spring"}],
    )
    assert skipped == []
    assert any(item["rule_id"] == "java-graph-route-cors-origin-reflection" for item in findings)


def test_java_cors_candidate_requires_credentials_on_same_response(tmp_path):
    (tmp_path / "Controller.java").write_text(
        "class Controller {\n"
        "  void handler(HttpServletRequest request, HttpServletResponse response, HttpServletResponse other) {\n"
        '    response.setHeader("Access-Control-Allow-Origin", request.getHeader("Origin"));\n'
        '    other.setHeader("Access-Control-Allow-Credentials", "true");\n'
        "  }\n}",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/cors", "framework": "spring"}],
    )

    assert skipped == []
    assert not any(item["rule_id"] == "java-graph-route-cors-origin-reflection" for item in findings)


@pytest.mark.parametrize(
    "origin_expression,expected",
    [
        ('request.getHeader("Origin")', True),
        ('request.getParameter("origin")', False),
    ],
)
def test_java_cors_origin_provenance_flows_through_resolved_helper_return(
    tmp_path, origin_expression, expected,
):
    (tmp_path / "Controller.java").write_text(
        "class Controller {\n"
        "  void handler(HttpServletRequest request, HttpServletResponse response) {\n"
        "    String origin = Origin.get(request);\n"
        '    response.setHeader("Access-Control-Allow-Origin", origin);\n'
        '    response.setHeader("Access-Control-Allow-Credentials", "true");\n'
        "  }\n}",
        encoding="utf-8",
    )
    (tmp_path / "Origin.java").write_text(
        "class Origin {\n"
        "  static String get(HttpServletRequest request) { return " + origin_expression + "; }\n"
        "}\n",
        encoding="utf-8",
    )

    findings, skipped = find_java_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/cors", "framework": "spring"}],
    )

    assert skipped == []
    assert any(item["rule_id"] == "java-graph-route-cors-origin-reflection" for item in findings) is expected


def test_java_cors_reflection_is_mapped_to_cli_dataflow(tmp_path):
    (tmp_path / "Controller.java").write_text(
        "class Controller {\n"
        "  void handler(HttpServletRequest request, HttpServletResponse response) {\n"
        '    response.setHeader("Access-Control-Allow-Origin", request.getHeader("Origin"));\n'
        '    response.setHeader("Access-Control-Allow-Credentials", "true");\n'
        "  }\n}",
        encoding="utf-8",
    )
    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.java", "handler": "Controller.handler", "path": "/cors", "framework": "spring"}]

    annotate_route_reachable_findings(
        result, build_module_graph(tmp_path)[0], endpoints, tmp_path,
        build_call_graph(tmp_path, ["java"]),
    )

    finding, = [item for item in result["findings"] if item["rule_id"] == "java-graph-route-cors-origin-reflection"]
    path, = [item for item in result["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "request-input-to-cors-origin-reflection"
    assert path["source"]["file"] == "Controller.java"
    assert path["sink"]["file"] == "Controller.java"




def test_go_graph_taint_does_not_treat_slog_context_as_logged_content(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import ("example.test/app/db"; "github.com/labstack/echo/v4")\n'
        'func Handler(ctx echo.Context) { db.Write(ctx) }\n',
        'import ("github.com/labstack/echo/v4"; "log/slog")\n'
        'func Write(ctx echo.Context) { slog.Log(ctx, slog.LevelInfo, "constant message") }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/items", "framework": "echo"}],
    )

    assert skipped == []
    assert not any(item["rule_id"] == "go-graph-cross-file-header-log-injection" for item in findings)




def test_go_graph_taint_follows_route_parameter_to_cross_file_sql(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(itemID string) { db.Run(itemID) }\n',
        'func Run(value string) { conn.Query("SELECT * FROM items WHERE id=" + value) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/items/{itemID}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "go-graph-cross-file-sql-injection"
    assert finding["path"] == "db/db.go"


def test_go_graph_taint_deduplicates_same_sink_reached_from_two_routes(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\n'
        'func First(itemID string) { db.Run(itemID) }\n'
        'func Second(itemID string) { db.Run(itemID) }\n',
        'func Run(value string) { conn.Query("SELECT * FROM items WHERE id=" + value) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [
            {"file": "api.go", "handler": "First", "path": "/items/{itemID}"},
            {"file": "api.go", "handler": "Second", "path": "/v2/items/{itemID}"},
        ],
    )

    assert skipped == []
    matching, = [item for item in findings if item["rule_id"] == "go-graph-cross-file-sql-injection"]
    assert matching["path"] == "db/db.go"
    assert len(matching["alternate_flow_sources"]) == 1


def test_go_graph_taint_resolves_unique_qualified_route_handler_across_files(tmp_path):
    repo = tmp_path
    (repo / "go.mod").write_text("module example.test/app\n\ngo 1.22\n", encoding="utf-8")
    (repo / "router.go").write_text("package app\n", encoding="utf-8")
    (repo / "controller.go").write_text(
        'package app\nimport "example.test/app/db"\n'
        'func Handler(itemID string) { db.Run(itemID) }\n',
        encoding="utf-8",
    )
    (repo / "db").mkdir()
    (repo / "db" / "db.go").write_text(
        'package db\nfunc Run(value string) { conn.Query("SELECT * FROM items WHERE id=" + value) }\n',
        encoding="utf-8",
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "ctrl.Handler", "path": "/items/{itemID}", "framework": "fiber"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "go-graph-cross-file-sql-injection"
    assert finding["path"] == "db/db.go"


@pytest.mark.parametrize(
    ("ldap_import", "filter_expression", "expected"),
    [
        ('"github.com/go-ldap/ldap/v3"', '"(&(uid=" + value + "))"', True),
        ('"github.com/go-ldap/ldap/v3"', '"(&(uid=" + ldap.EscapeFilter(value) + "))"', False),
        ('ldaplib "github.com/go-ldap/ldap/v3"', '"(&(uid=" + ldaplib.EscapeFilter(value) + "))"', False),
        ('"github.com/go-ldap/ldap/v3"', '"(&(uid=" + other.EscapeFilter(value) + "))"', True),
    ],
)
def test_go_graph_taint_tracks_cross_file_ldap_filters_and_escape_filter(
    tmp_path, ldap_import, filter_expression, expected,
):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(value string) { db.Search(value) }\n',
        f'import {ldap_import}\n'
        f'func Search(value string) {{ filter := {filter_expression}; '
        'ldap.NewSearchRequest("dc=example,dc=test", 2, 0, 0, 0, false, filter, nil, nil) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/users/{value}"}],
    )

    assert skipped == []
    ldap_findings = [item for item in findings if item["cwe"] == ["CWE-90"]]
    assert bool(ldap_findings) is expected


def test_go_graph_taint_keeps_cross_file_ldap_filter_wrapper_quiet(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(value string) { db.Search(value) }\n',
        'import "github.com/go-ldap/ldap/v3"\n'
        'func escapeFilter(value string) string { return ldap.EscapeFilter(value) }\n'
        'func Search(value string) { filter := "(&(uid=" + escapeFilter(value) + "))"; '
        'ldap.NewSearchRequest("dc=example,dc=test", 2, 0, 0, 0, false, filter, nil, nil) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/users/{value}"}],
    )

    assert skipped == []
    assert not [item for item in findings if item["cwe"] == ["CWE-90"]]


def test_go_graph_taint_does_not_trust_shadowed_ldap_filter_wrapper(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(value string) { db.Search(value) }\n',
        'import "github.com/go-ldap/ldap/v3"\n'
        'func escapeFilter(value string) string { return ldap.EscapeFilter(value) }\n'
        'func Search(value string) { escapeFilter := func(input string) string { return input }; '
        'filter := "(&(uid=" + escapeFilter(value) + "))"; '
        'ldap.NewSearchRequest("dc=example,dc=test", 2, 0, 0, 0, false, filter, nil, nil) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/users/{value}"}],
    )

    assert skipped == []
    assert [item for item in findings if item["cwe"] == ["CWE-90"]]


def test_go_graph_taint_does_not_treat_filter_wrapper_as_dn_sanitizer(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(value string) { db.Search(value) }\n',
        'import "github.com/go-ldap/ldap/v3"\n'
        'func escapeFilter(value string) string { return ldap.EscapeFilter(value) }\n'
        'func Search(value string) { ldap.NewDelRequest("uid=" + escapeFilter(value) + ",dc=example,dc=test", nil) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/users/{value}"}],
    )

    assert skipped == []
    assert [item for item in findings if item["cwe"] == ["CWE-90"]]


@pytest.mark.parametrize(
    "ldap_call",
    [
        'ldap.NewAddRequest(value, nil)',
        'ldap.NewModifyRequest(value, nil)',
        'ldap.NewDelRequest(value, nil)',
        'ldap.NewModifyDNRequest(value, "uid=next", true, nil)',
        'ldap.NewCompareRequest(value, "uid", "admin")',
        'ldap.NewSearchRequest(value, 2, 0, 0, 0, false, "(&(uid=admin))", nil, nil)',
        'ldap.NewAddRequest(ldap.EscapeFilter(value), nil)',
    ],
)
def test_go_graph_taint_detects_ldap_distinguished_name_injection(tmp_path, ldap_call):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(value string) { db.Search(value) }\n',
        'import "github.com/go-ldap/ldap/v3"\n'
        f'func Search(value string) {{ {ldap_call} }}\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/users/{value}"}],
    )

    assert skipped == []
    ldap_findings = [item for item in findings if item["cwe"] == ["CWE-90"]]
    assert ldap_findings


def test_go_graph_ldap_candidate_is_added_by_route_reachability_integration(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(value string) { db.Search(value) }\n',
        'import "github.com/go-ldap/ldap/v3"\n'
        'func Search(value string) { filter := "(&(uid=" + value + "))"; '
        'ldap.NewSearchRequest("dc=example,dc=test", 2, 0, 0, 0, false, filter, nil, nil) }\n',
    )
    evidence = {"findings": [], "dataflow_paths": []}

    annotate_route_reachable_findings(
        evidence, [], [{"file": "api.go", "handler": "Handler", "path": "/users/{value}"}],
        repo, build_call_graph(repo, ["go"]),
    )

    finding, = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-90"]]
    assert finding["rule_id"] == "go-graph-cross-file-ldap-injection"
    path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "request-input-to-ldap-injection"
    assert path["source"] == {"file": "api.go", "line": 3}
    assert path["sink"] == {"file": "db/db.go", "line": 3}


def test_go_graph_nosql_flow_is_mapped_to_cli_dataflow(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import ("encoding/json"; "net/http"; "example.test/app/db")\n'
        'func Handler(w http.ResponseWriter, r *http.Request) { '
        'var filter map[string]interface{}; json.NewDecoder(r.Body).Decode(&filter); db.Run(filter) }\n',
        'import "go.mongodb.org/mongo-driver/mongo"\n'
        'func Run(filter map[string]interface{}) { collection.Find(ctx, filter) }\n',
    )
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, [], [{"file": "api.go", "handler": "Handler", "path": "/search", "framework": "net_http"}],
        repo, build_call_graph(repo, ["go"]),
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "go-graph-cross-file-nosql-injection"]
    path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "request-input-to-nosql-injection"


@pytest.mark.parametrize(
    ("filter_expression", "expected"),
    [
        ('"(&(uid=" + value + "))"', True),
        ('"(&(uid=" + ldap.EscapeFilter(value) + "))"', False),
    ],
)
def test_go_graph_taint_tracks_fiber_handler_closure_header_to_ldap(
    tmp_path, filter_expression, expected,
):
    repo = _go_repo(
        tmp_path,
        'import ("github.com/gofiber/fiber/v2"; "example.test/app/db")\n'
        'func Register(app *fiber.App) { app.Get("/users", Middleware()) }\n'
        'func Middleware() fiber.Handler { return func(ctx fiber.Ctx) error { '
        'value := ctx.Get("Authorization"); db.Search(value); return nil } }\n',
        'import "github.com/go-ldap/ldap/v3"\n'
        f'func Search(value string) {{ filter := {filter_expression}; '
        'ldap.NewSearchRequest("dc=example,dc=test", 2, 0, 0, 0, false, filter, nil, nil) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "unknown", "path": "/users", "line": 3, "framework": "fiber"}],
    )

    assert skipped == []
    ldap_findings = [item for item in findings if item["cwe"] == ["CWE-90"]]
    assert bool(ldap_findings) is expected
    if expected:
        finding, = ldap_findings
        assert finding["flow_source"] == {"file": "api.go", "line": 4}


def test_go_graph_taint_tracks_parsed_fiber_authorization_field_to_ldap(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import ("strings"; "github.com/gofiber/fiber/v2"; "example.test/app/db")\n'
        'type AuthData struct { Access string }\n'
        'func parseAuthorization(raw string) AuthData { return AuthData{Access: strings.TrimSpace(raw)} }\n'
        'func Middleware() fiber.Handler { return func(ctx fiber.Ctx) error { '
        'authData := parseAuthorization(ctx.Get("Authorization")); '
        'db.GetUserAccount(authData.Access); return nil } }\n'
        'func Register(app *fiber.App) { app.Get("/objects", Middleware()) }\n',
        'import ("fmt"; "github.com/go-ldap/ldap/v3")\n'
        'func GetUserAccount(access string) { filter := fmt.Sprintf("(&(access=%s))", access); '
        'ldap.NewSearchRequest("dc=example,dc=test", 2, 0, 0, 0, false, filter, nil, nil) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "unknown", "path": "/objects", "line": 6, "framework": "fiber"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["cwe"] == ["CWE-90"]]
    assert finding["rule_id"] == "go-graph-cross-file-ldap-injection"
    assert finding["path"] == "db/db.go"
    assert finding["flow_source"] == {"file": "api.go", "line": 5}
    assert finding["flow_hops"] == [
        {"file": "api.go", "line": 5, "callee": "GetUserAccount"}
    ]


@pytest.mark.parametrize(
    ("filter_expression", "expected"),
    [
        ('"(&(access=" + access + "))"', True),
        ('"(&(access=" + ldap.EscapeFilter(access) + "))"', False),
    ],
)
@pytest.mark.parametrize("body_expression", [
    "ctx.Request().BodyStream()",
    "bytes.NewReader(ctx.BodyRaw())",
])
def test_go_graph_taint_tracks_fiber_multipart_credential_to_ldap(
    tmp_path, filter_expression, expected, body_expression,
):
    bytes_import = '"bytes"; ' if body_expression.startswith("bytes.") else ""
    repo = _go_repo(
        tmp_path,
        f'import ({bytes_import}"github.com/gofiber/fiber/v2"; "example.test/app/db"; "example.test/app/multipart")\n'
        'type Credentials struct { Access string }\n'
        'func parseCredentials(value string) Credentials { return Credentials{Access: value} }\n'
        'func AuthorizePostObject() fiber.Handler {\n'
        'return func(ctx fiber.Ctx) error {\n'
        f'bodyRdr := {body_expression}\n'
        'parser := multipart.NewParser(bodyRdr)\n'
        'result := parser.Parse()\n'
        'credentialStr := result.Fields["x-amz-credential"]\n'
        'creds := parseCredentials(credentialStr)\n'
        'db.GetUserAccount(creds.Access)\n'
        'return nil\n'
        '}\n'
        '}\n'
        'func Register(app *fiber.App) { app.Post("/objects", AuthorizePostObject()) }\n',
        'import "github.com/go-ldap/ldap/v3"\n'
        f'func GetUserAccount(access string) {{ filter := {filter_expression}; '
        'ldap.NewSearchRequest("dc=example,dc=test", 2, 0, 0, 0, false, filter, nil, nil) }\n',
    )
    (tmp_path / "multipart").mkdir()
    (tmp_path / "multipart" / "multipart.go").write_text(
        'package multipart\n'
        'import "io"\n'
        'type Parser struct { body io.Reader }\n'
        'type Result struct { Fields map[string]string }\n'
        'func NewParser(body io.Reader) *Parser { return &Parser{body: body} }\n'
        'func (p *Parser) readFieldValue() string { raw, _ := io.ReadAll(p.body); return string(raw) }\n'
        'func (p *Parser) Parse() Result { fields := make(map[string]string); '
        'value := p.readFieldValue(); fields["x-amz-credential"] = value; return Result{Fields: fields} }\n',
        encoding="utf-8",
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "unknown", "path": "/objects", "line": 16, "framework": "fiber"}],
    )

    assert skipped == []
    ldap_findings = [item for item in findings if item["cwe"] == ["CWE-90"]]
    assert bool(ldap_findings) is expected
    if expected:
        finding, = ldap_findings
        assert finding["rule_id"] == "go-graph-cross-file-ldap-injection"
        assert finding["path"] == "db/db.go"
        assert finding["flow_source"] == {"file": "api.go", "line": 7}


def test_go_graph_taint_tracks_fiber_raw_xml_body_to_ldap_dn(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import ("encoding/xml"; "github.com/gofiber/fiber/v2"; "example.test/app/db")\n'
        'type Account struct { Access string }\n'
        'func Handler(ctx fiber.Ctx) error { var account Account; '
        'if err := xml.Unmarshal(ctx.BodyRaw(), &account); err != nil { return err }; '
        'db.Search(account.Access); return nil }\n',
        'import "github.com/go-ldap/ldap/v3"\n'
        'func Search(value string) { ldap.NewDelRequest("uid=" + value + ",dc=example,dc=test", nil) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/users"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["cwe"] == ["CWE-90"]]
    assert finding["path"] == "db/db.go"


@pytest.mark.parametrize(
    "interface_assertion",
    ["var _ Searcher = LdapDirectory{}", ""],
)
def test_go_graph_taint_expands_interface_dispatch_only_for_asserted_implementation(
    tmp_path, interface_assertion,
):
    repo = tmp_path
    (repo / "go.mod").write_text("module example.test/app\n\ngo 1.22\n", encoding="utf-8")
    (repo / "api.go").write_text(
        'package app\n'
        'type Searcher interface { Search(string) }\n'
        'func Handler(value string, service Searcher) { service.Search(value) }\n',
        encoding="utf-8",
    )
    (repo / "ldap.go").write_text(
        'package app\nimport "github.com/go-ldap/ldap/v3"\n'
        f'{interface_assertion}\n'
        'type LdapDirectory struct{}\n'
        'func (d LdapDirectory) Search(value string) { filter := "(&(uid=" + value + "))"; '
        'ldap.NewSearchRequest("dc=example,dc=test", 2, 0, 0, 0, false, filter, nil, nil) }\n',
        encoding="utf-8",
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/users/{value}", "framework": "fiber"}],
    )

    assert skipped == []
    ldap_findings = [item for item in findings if item["cwe"] == ["CWE-90"]]
    if interface_assertion:
        finding, = ldap_findings
        assert finding["path"] == "ldap.go"
    else:
        assert ldap_findings == []


def test_go_graph_taint_tracks_standard_http_body_read_into_cross_file_sql(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import ("io"; "net/http"; "example.test/app/db")\n'
        'func Handler(w http.ResponseWriter, r *http.Request) { body, _ := io.ReadAll(r.Body); db.Run(string(body)) }\n',
        'func Run(value string) { conn.Query("SELECT * FROM items WHERE id=" + value) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/query", "framework": "net_http"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "go-graph-cross-file-sql-injection"]
    assert finding["flow_source"] == {"file": "api.go", "line": 3}
    assert finding["path"] == "db/db.go"

    (tmp_path / "safe").mkdir()
    safe_repo = _go_repo(
        tmp_path / "safe",
        'import ("io"; "net/http"; "example.test/app/db")\n'
        'func Handler(w http.ResponseWriter, r *http.Request) { body, _ := io.ReadAll(r.Body); db.Run(string(body)) }\n',
        'func Run(value string) { conn.Query("SELECT * FROM items WHERE id=?", value) }\n',
    )
    safe_findings, safe_skipped = find_go_graph_sql_candidates(
        safe_repo, build_call_graph(safe_repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/query", "framework": "net_http"}],
    )
    assert not [item for item in safe_findings if item["cwe"] == ["CWE-89"]]
    assert safe_skipped == []


@pytest.mark.parametrize("decode_statement", [
    'json.NewDecoder(r.Body).Decode(&filter)',
    'body, _ := io.ReadAll(r.Body); json.Unmarshal(body, &filter)',
])
def test_go_graph_taint_tracks_json_decoder_output_from_http_body(tmp_path, decode_statement):
    imports = 'import ("encoding/json"; "net/http"; "example.test/app/db")\n'
    if "io.ReadAll" in decode_statement:
        imports = 'import ("encoding/json"; "io"; "net/http"; "example.test/app/db")\n'
    repo = _go_repo(
        tmp_path, imports + 'func Handler(w http.ResponseWriter, r *http.Request) { '
        f'var filter map[string]interface{{}}; {decode_statement}; db.Run(filter["id"].(string)) }}\n',
        'func Run(value string) { conn.Query("SELECT * FROM items WHERE id=" + value) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/query", "framework": "net_http"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "go-graph-cross-file-sql-injection"]
    assert finding["path"] == "db/db.go"

    (tmp_path / "safe").mkdir()
    safe_repo = _go_repo(
        tmp_path / "safe", imports + 'func Handler(w http.ResponseWriter, r *http.Request) { '
        f'var filter map[string]interface{{}}; {decode_statement}; db.Run(filter["id"].(string)) }}\n',
        'func Run(value string) { conn.Query("SELECT * FROM items WHERE id=?", value) }\n',
    )
    safe_findings, safe_skipped = find_go_graph_sql_candidates(
        safe_repo, build_call_graph(safe_repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/query", "framework": "net_http"}],
    )
    assert not [item for item in safe_findings if item["cwe"] == ["CWE-89"]]
    assert safe_skipped == []


@pytest.mark.parametrize("operation", [
    "collection.Find(ctx, filter)",
    "collection.FindOne(ctx, filter)",
    "collection.CountDocuments(ctx, filter)",
    "collection.DeleteOne(ctx, filter)",
    "collection.DeleteMany(ctx, filter)",
    "collection.FindOneAndDelete(ctx, filter)",
    'collection.UpdateOne(ctx, filter, bson.M{"$set": bson.M{"active": true}})',
    'collection.UpdateMany(ctx, filter, bson.M{"$set": bson.M{"active": true}})',
    'collection.ReplaceOne(ctx, filter, bson.M{"active": true})',
    'collection.FindOneAndUpdate(ctx, filter, bson.M{"$set": bson.M{"active": true}})',
    'collection.FindOneAndReplace(ctx, filter, bson.M{"active": true})',
    'collection.Distinct(ctx, "name", filter)',
])
def test_go_graph_tracks_request_decoded_mongo_filter_but_keeps_scalar_filter_builder_quiet(tmp_path, operation):
    imports = 'import ("encoding/json"; "net/http"; "example.test/app/db")\n'
    vulnerable = _go_repo(
        tmp_path, imports + 'func Handler(w http.ResponseWriter, r *http.Request) { '
        'var filter map[string]interface{}; json.NewDecoder(r.Body).Decode(&filter); db.Run(filter) }\n',
        'import ("go.mongodb.org/mongo-driver/mongo"; "go.mongodb.org/mongo-driver/bson")\n'
        f'func Run(filter map[string]interface{{}}) {{ {operation} }}\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        vulnerable, build_call_graph(vulnerable, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/search", "framework": "net_http"}],
    )

    finding, = [item for item in findings if item["cwe"] == ["CWE-943"]]
    assert finding["rule_id"] == "go-graph-cross-file-nosql-injection"
    assert finding["path"] == "db/db.go"
    assert skipped == []

    (tmp_path / "safe").mkdir()
    safe = _go_repo(
        tmp_path / "safe", imports + 'func Handler(w http.ResponseWriter, r *http.Request) { '
        'db.Run(r.URL.Query().Get("id")) }\n',
        'import ("go.mongodb.org/mongo-driver/mongo"; "go.mongodb.org/mongo-driver/bson")\n'
        f'func Run(id string) {{ filter := bson.M{{"id": id}}; {operation} }}\n',
    )
    safe_findings, safe_skipped = find_go_graph_sql_candidates(
        safe, build_call_graph(safe, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/search", "framework": "net_http"}],
    )
    assert not [item for item in safe_findings if item["cwe"] == ["CWE-943"]]
    assert safe_skipped == []


def test_go_graph_tracks_request_decoded_mongo_aggregation_pipeline(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import ("encoding/json"; "net/http"; "example.test/app/db")\n'
        'func Handler(w http.ResponseWriter, r *http.Request) { '
        'var pipeline []bson.M; json.NewDecoder(r.Body).Decode(&pipeline); db.Run(pipeline) }\n',
        'import "go.mongodb.org/mongo-driver/mongo"\n'
        'func Run(pipeline []bson.M) { collection.Aggregate(ctx, pipeline) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/aggregate", "framework": "net_http"}],
    )

    finding, = [item for item in findings if item["cwe"] == ["CWE-943"]]
    assert finding["rule_id"] == "go-graph-cross-file-nosql-injection"
    assert finding["path"] == "db/db.go"
    assert skipped == []






@pytest.mark.parametrize(
    ("framework", "context_type", "request_read"),
    [
        ("gin", "gin.Context", 'ctx.Query("id")'),
        ("echo", "echo.Context", 'ctx.QueryParam("id")'),
        ("fiber", "fiber.Ctx", 'ctx.Query("id")'),
    ],
)
def test_go_graph_taint_seeds_framework_context_passed_to_cross_file_helper(
    tmp_path, framework, context_type, request_read,
):
    repo = _go_repo(
        tmp_path,
        f'import ("example.test/framework/{framework}"; "example.test/app/db")\n'
        f'func Handler(c *{context_type}) {{ db.Run(c) }}\n',
        f'import "example.test/framework/{framework}"\n'
        f'func Run(ctx *{context_type}) {{ conn.Query("SELECT * FROM items WHERE id=" + {request_read}) }}\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/items", "framework": framework}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "go-graph-cross-file-sql-injection"
    assert finding["flow_source"]["file"] == "api.go"
    assert finding["path"] == "db/db.go"


def test_go_graph_taint_seeds_net_http_request_passed_to_cross_file_helper(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import ("net/http"; "example.test/app/db")\n'
        'func Handler(w http.ResponseWriter, r *http.Request) { db.Run(r) }\n'
        'func main() { http.HandleFunc("/items", Handler) }\n',
        'import "net/http"\n'
        'func Run(request *http.Request) { conn.Query("SELECT * FROM items WHERE id=" + request.URL.Query().Get("id")) }\n',
    )

    endpoints = map_api_endpoints(repo)["endpoints"]
    assert any(
        item["file"] == "api.go" and item["handler"] == "Handler" and item["framework"] == "go_net_http"
        for item in endpoints
    )
    findings, skipped = find_go_graph_sql_candidates(repo, build_call_graph(repo, ["go"]), endpoints)

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "go-graph-cross-file-sql-injection"
    assert finding["flow_source"]["file"] == "api.go"
    assert finding["path"] == "db/db.go"


def test_go_graph_taint_does_not_seed_net_http_response_writer(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import ("net/http"; "example.test/app/db")\n'
        'func Handler(w http.ResponseWriter) { db.Run(w) }\n',
        'import "net/http"\n'
        'func Run(w http.ResponseWriter) { conn.Query("SELECT * FROM items WHERE id=" + w.Header().Get("X-Id")) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/items", "framework": "go_net_http"}],
    )

    assert findings == []
    assert skipped == []


def test_go_graph_taint_tracks_object_field_alias_to_sql(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(itemID string) { db.Run(itemID) }\n',
        'func Run(value string) { state.Query = value; conn.Query("SELECT * FROM items WHERE id=" + state.Query) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/items/{itemID}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "go-graph-cross-file-sql-injection"
    assert finding["path"] == "db/db.go"


def test_go_graph_taint_follows_request_input_to_cross_file_raw_html_type(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import ("net/http"; "example.test/app/db")\nfunc Handler(w http.ResponseWriter, r *http.Request) { db.Render(r.URL.Query().Get("name")) }\n',
        'import "html/template"\nfunc Render(name string) template.HTML { return template.HTML("<b>" + name + "</b>") }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/hello"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "go-graph-cross-file-reflected-xss"
    assert finding["cwe"] == ["CWE-79"]
    assert finding["path"] == "db/db.go"


@pytest.mark.parametrize("value", [
    'template.HTMLEscapeString(r.URL.Query().Get("name"))',
    'html.EscapeString(r.URL.Query().Get("name"))',
])
def test_go_graph_taint_keeps_escaped_cross_file_raw_html_quiet(tmp_path, value):
    repo = _go_repo(
        tmp_path,
        'import ("net/http"; "example.test/app/db"; "html/template"; "html")\nfunc Handler(w http.ResponseWriter, r *http.Request) { db.Render(' + value + ') }\n',
        'import "html/template"\nfunc Render(name string) template.HTML { return template.HTML("<b>" + name + "</b>") }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/hello"}],
    )

    assert skipped == []
    assert findings == []


def test_go_graph_taint_uses_unique_html_sanitizer_return_summary(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import ("net/http"; "example.test/app/db")\nfunc Handler(w http.ResponseWriter, r *http.Request) { db.Render(db.Safe(r.URL.Query().Get("name"))) }\n',
        'import ("html/template"; "html")\nfunc Safe(value string) string { return html.EscapeString(value) }\nfunc Render(name string) template.HTML { return template.HTML("<b>" + name + "</b>") }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/hello"}],
    )

    assert skipped == []
    assert findings == []


def test_go_graph_taint_keeps_mixed_html_sanitizer_return_tainted(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import ("net/http"; "example.test/app/db")\nfunc Handler(w http.ResponseWriter, r *http.Request) { db.Render(db.Safe(r.URL.Query().Get("name"), true)) }\n',
        'import ("html/template"; "html")\nfunc Safe(value string, trusted bool) string { if trusted { return html.EscapeString(value) }; return value }\nfunc Render(name string) template.HTML { return template.HTML("<b>" + name + "</b>") }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/hello"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "go-graph-cross-file-reflected-xss"
    assert finding["path"] == "db/db.go"


def test_go_html_escaping_does_not_hide_separate_cross_file_sql_taint(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import ("net/http"; "example.test/app/db"; "html/template")\nfunc Handler(w http.ResponseWriter, r *http.Request) { db.Run(template.HTMLEscapeString(r.URL.Query().Get("name"))) }\n',
        'func Run(value string) { conn.Query(`SELECT * FROM users WHERE name = "` + value + `"`) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/search"}],
    )

    assert skipped == []
    assert [finding["rule_id"] for finding in findings] == ["go-graph-cross-file-sql-injection"]


def test_go_graph_taint_follows_route_parameter_to_cross_file_ssrf(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(target string) { db.Fetch(target) }\n',
        'import "net/http"\nfunc Fetch(url string) { http.Get(url) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/proxy/{target}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "go-graph-cross-file-ssrf"
    assert finding["cwe"] == ["CWE-918"]
    assert finding["path"] == "db/db.go" and finding["line"] == 3


def test_go_graph_taint_keeps_fixed_outbound_url_quiet(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(target string) { db.Fetch(target) }\n',
        'import "net/http"\nfunc Fetch(_url string) { http.Get("https://api.example.test/status") }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/proxy/{target}"}],
    )

    assert findings == []
    assert skipped == []


def test_go_graph_taint_keeps_parameterized_query_quiet(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(itemID string) { db.Run(itemID) }\n',
        'func Run(value string) { conn.Query("SELECT * FROM items WHERE id = ?", value) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/items/{itemID}"}],
    )

    assert findings == []
    assert skipped == []


def test_go_graph_taint_follows_route_parameter_to_cross_file_shell_command(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(command string) { db.Run(command) }\n',
        'import "os/exec"\nfunc Run(value string) { exec.Command("sh", "-c", value).Run() }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/run/{command}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "go-graph-cross-file-command-injection"
    assert finding["cwe"] == ["CWE-78"]
    assert finding["path"] == "db/db.go" and finding["line"] == 3


def test_go_graph_taint_keeps_direct_exec_command_arguments_quiet(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(command string) { db.Run(command) }\n',
        'import "os/exec"\nfunc Run(value string) { exec.Command("tool", value).Run() }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/run/{command}"}],
    )

    assert findings == []
    assert skipped == []


def test_go_native_graph_command_flow_is_mapped_to_cli_dataflow(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(command string) { db.Run(command) }\n',
        'import "os/exec"\nfunc Run(value string) { exec.Command("sh", "-c", value).Run() }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "api.go", "handler": "Handler", "path": "/run/{command}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["go"]))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "go-graph-cross-file-command-injection"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-command-injection"


def test_go_graph_taint_follows_query_context_sql_argument(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(itemID string) { db.Run(itemID) }\n',
        'func Run(value string) { conn.QueryContext(context.Background(), "SELECT * FROM items WHERE id=" + value) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/items/{itemID}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["path"] == "db/db.go"


def test_go_graph_taint_follows_route_parameter_to_cross_file_file_read(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(fileName string) { db.Read(fileName) }\n',
        'import "os"\nfunc Read(name string) { os.ReadFile(name) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "go-graph-cross-file-path-traversal"
    assert finding["cwe"] == ["CWE-22"]


def test_go_graph_taint_detects_route_local_file_read(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "os"\nfunc Handler(fileName string) { os.ReadFile(fileName) }\n',
        "func Unused() {}\n",
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "go-graph-route-path-traversal"
    assert finding["cwe"] == ["CWE-22"]
    assert finding["flow_hops"] == []


@pytest.mark.parametrize(
    ("imports", "operation"),
    [
        ('import filesystem "os"', "filesystem.ReadFile(fileName)"),
        ('import "os"', 'os.WriteFile(fileName, []byte("x"), 0600)'),
        ('import legacy "io/ioutil"', 'legacy.WriteFile(fileName, []byte("x"), 0600)'),
        ('import files "os"', 'files.Rename("/srv/old", fileName)'),
        ('import filesystem "os"', 'filesystem.ReadDir(fileName)'),
        ('import filesystem "os"', 'filesystem.MkdirTemp(fileName, "upload-*")'),
        ('import filesystem "os"', 'filesystem.Symlink("/etc/passwd", fileName)'),
    ],
)
def test_go_graph_path_flow_resolves_import_aliases_and_write_apis(tmp_path, imports, operation):
    repo = _go_repo(
        tmp_path,
        f"{imports}\nfunc Handler(fileName string) {{ {operation} }}\n",
        "func Unused() {}\n",
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}],
    )

    path_findings = [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert len(path_findings) == 1
    assert path_findings[0]["rule_id"] == "go-graph-route-path-traversal"
    assert skipped == []


@pytest.mark.parametrize(
    "source",
    [
        'import os "example.test/project/os"\nfunc Handler(path string) { os.ReadFile(path) }\n',
        'import filesystem "os"\nfunc Handler(path string) { filesystem := fake{}; filesystem.ReadFile(path) }\n',
    ],
)
def test_go_graph_does_not_treat_shadowed_or_project_packages_as_os(tmp_path, source):
    repo = _go_repo(tmp_path, source, "func Unused() {}\n")

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{path}"}],
    )

    assert not [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert skipped == []


@pytest.mark.parametrize("operation", ["os.Rename(\"/srv/old\", fileName)", "os.Link(\"/srv/source\", fileName)"])
def test_go_graph_path_flow_checks_destination_of_multi_path_filesystem_calls(tmp_path, operation):
    repo = _go_repo(
        tmp_path,
        f'import "os"\nfunc Handler(fileName string) {{ {operation} }}\n',
        "func Unused() {}\n",
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}],
    )

    path_findings = [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert len(path_findings) == 1
    assert path_findings[0]["rule_id"] == "go-graph-route-path-traversal"
    assert skipped == []


def test_go_graph_path_flow_keeps_renamed_basename_destination_remains_tainted(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import ("os"; "path/filepath")\n'
        'func Handler(fileName string) { os.Rename("/srv/old", filepath.Base(fileName)) }\n',
        "func Unused() {}\n",
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def test_go_graph_taint_keeps_route_local_filepath_base_control_remains_tainted(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import ("os"; "path/filepath")\nfunc Handler(fileName string) { safe := filepath.Base(fileName); os.ReadFile(safe) }\n',
        "func Unused() {}\n",
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def test_go_graph_taint_keeps_filepath_base_control_remains_tainted(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(fileName string) { db.Read(fileName) }\n',
        'import ("os"; "path/filepath")\nfunc Read(name string) { safe := filepath.Base(name); os.ReadFile(safe) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def test_go_graph_does_not_trust_unimported_base_as_path_sanitizer(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(fileName string) { db.Read(fileName) }\n',
        'import "os"\nfunc Read(name string) { safe := filepath.Base(name); os.ReadFile(safe) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}],
    )

    assert skipped == []
    assert [finding["cwe"] for finding in findings] == [["CWE-22"]]


def test_go_graph_taint_keeps_cross_file_filepath_base_return_remains_tainted(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(fileName string) { db.Read(db.Safe(fileName)) }\n',
        'import ("os"; "path/filepath")\n'
        'func Safe(name string) string { return filepath.Base(name) }\n'
        'func Read(name string) { os.ReadFile(name) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def test_go_graph_path_flow_keeps_is_local_guard_tainted_because_it_does_not_resolve_symlinks(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(fileName string) { db.Read(fileName) }\n',
        'import ("os"; localpath "path/filepath")\n'
        'func Read(name string) { if !localpath.IsLocal(name) { return }; full := localpath.Join("/srv/files", name); os.ReadFile(full) }\n',
    )
    findings, skipped = find_go_graph_sql_candidates(repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}])
    assert skipped == []
    assert [item["rule_id"] for item in findings if item.get("cwe") == ["CWE-22"]] == [
        "go-graph-cross-file-path-traversal",
    ]


def test_go_graph_path_flow_keeps_non_terminating_is_local_check_tainted(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(fileName string) { db.Read(fileName) }\n',
        'import ("os"; "path/filepath")\n'
        'func Read(name string) { if !filepath.IsLocal(name) { _ = name }; full := filepath.Join("/srv/files", name); os.ReadFile(full) }\n',
    )
    findings, skipped = find_go_graph_sql_candidates(repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}])
    assert skipped == []
    assert [item["rule_id"] for item in findings if item.get("cwe") == ["CWE-22"]] == [
        "go-graph-cross-file-path-traversal",
    ]


def test_go_graph_path_flow_keeps_is_local_check_tainted_after_overwrite(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(fileName string) { db.Read(fileName) }\n',
        'import ("os"; "path/filepath")\n'
        'func Read(name string) { if !filepath.IsLocal(name) { return }; name = name + "../escape"; full := filepath.Join("/srv/files", name); os.ReadFile(full) }\n',
    )
    findings, skipped = find_go_graph_sql_candidates(repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}])
    assert skipped == []
    assert [item["rule_id"] for item in findings if item.get("cwe") == ["CWE-22"]] == [
        "go-graph-cross-file-path-traversal",
    ]


def test_go_graph_path_flow_does_not_trust_is_local_on_another_value(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(fileName string) { db.Read(fileName) }\n',
        'import ("os"; "path/filepath")\n'
        'func Read(name string) { other := "fixed"; if !filepath.IsLocal(other) { return }; full := filepath.Join("/srv/files", name); os.ReadFile(full) }\n',
    )
    findings, skipped = find_go_graph_sql_candidates(repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}])
    assert skipped == []
    assert [item["rule_id"] for item in findings if item.get("cwe") == ["CWE-22"]] == [
        "go-graph-cross-file-path-traversal",
    ]


def test_go_graph_path_flow_keeps_is_local_success_branch_tainted_when_symlink_can_escape(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(fileName string) { db.Read(fileName) }\n',
        'import ("os"; "path/filepath")\n'
        'func Read(name string) { if filepath.IsLocal(name) { full := filepath.Join("/srv/files", name); os.ReadFile(full) } }\n',
    )
    findings, skipped = find_go_graph_sql_candidates(repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}])
    assert skipped == []
    assert [item["rule_id"] for item in findings if item.get("cwe") == ["CWE-22"]] == [
        "go-graph-cross-file-path-traversal",
    ]


def test_go_graph_path_flow_keeps_is_local_success_guard_outside_branch_tainted(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(fileName string) { db.Read(fileName) }\n',
        'import ("os"; "path/filepath")\n'
        'func Read(name string) { if filepath.IsLocal(name) { _ = name }; full := filepath.Join("/srv/files", name); os.ReadFile(full) }\n',
    )
    findings, skipped = find_go_graph_sql_candidates(repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}])
    assert skipped == []
    assert [item["rule_id"] for item in findings if item.get("cwe") == ["CWE-22"]] == [
        "go-graph-cross-file-path-traversal",
    ]


def test_go_graph_path_flow_keeps_non_dominating_is_local_check_tainted(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(fileName string) { db.Read(fileName) }\n',
        'import ("os"; "path/filepath")\n'
        'func Read(name string) { full := filepath.Join("/srv/files", name); os.ReadFile(full); if !filepath.IsLocal(name) { return } }\n',
    )
    findings, skipped = find_go_graph_sql_candidates(repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}])
    assert skipped == []
    assert [item["rule_id"] for item in findings if item.get("cwe") == ["CWE-22"]] == [
        "go-graph-cross-file-path-traversal",
    ]


def test_go_graph_path_flow_does_not_trust_shadowed_filepath_package(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(fileName string) { db.Read(fileName) }\n',
        'import ("os"; "path/filepath")\n'
        'func Read(name string) { filepath := fake{}; if !filepath.IsLocal(name) { return }; full := filepath.Join("/srv/files", name); os.ReadFile(full) }\n',
    )
    findings, skipped = find_go_graph_sql_candidates(repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}])
    assert skipped == []
    assert [item["rule_id"] for item in findings if item.get("cwe") == ["CWE-22"]] == [
        "go-graph-cross-file-path-traversal",
    ]


def test_go_graph_path_flow_accepts_symlink_resolved_candidate_with_relative_local_guard(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(fileName string) { db.Read(fileName) }\n',
        'import ("os"; "path/filepath")\n'
        'func Read(name string) { '
        'root, err := filepath.EvalSymlinks("/srv/files"); if err != nil { return }; '
        'candidate, err := filepath.EvalSymlinks(filepath.Join(root, name)); if err != nil { return }; '
        'rel, err := filepath.Rel(root, candidate); if err != nil { return }; '
        'if !filepath.IsLocal(rel) { return }; os.ReadFile(candidate) }\n',
    )
    findings, skipped = find_go_graph_sql_candidates(repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}])

    assert skipped == []
    assert not [item for item in findings if item.get("cwe") == ["CWE-22"]]


def test_go_graph_path_flow_does_not_accept_relative_guard_without_symlink_resolution(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(fileName string) { db.Read(fileName) }\n',
        'import ("os"; "path/filepath")\n'
        'func Read(name string) { '
        'root := "/srv/files"; candidate := filepath.Join(root, name); '
        'rel, err := filepath.Rel(root, candidate); if err != nil { return }; '
        'if !filepath.IsLocal(rel) { return }; os.ReadFile(candidate) }\n',
    )
    findings, skipped = find_go_graph_sql_candidates(repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}])

    assert skipped == []
    assert [item["rule_id"] for item in findings if item.get("cwe") == ["CWE-22"]] == [
        "go-graph-cross-file-path-traversal",
    ]


@pytest.mark.parametrize(
    "root_mutation, candidate_mutation, candidate_error_guard, final_guard",
    [
        ('root = name; ', '', 'if err != nil { return }; ', 'if !filepath.IsLocal(rel) { return }; '),
        ('', 'candidate = name; ', 'if err != nil { return }; ', 'if !filepath.IsLocal(rel) { return }; '),
        ('', '', 'if err != nil { _ = err }; ', 'if !filepath.IsLocal(rel) { return }; '),
        ('', '', 'if err != nil { return }; ', 'if !filepath.IsLocal(name) { return }; '),
    ],
)
def test_go_graph_path_flow_keeps_symlink_proof_tainted_after_mutation_or_wrong_guard(
    tmp_path, root_mutation, candidate_mutation, candidate_error_guard, final_guard,
):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(fileName string) { db.Read(fileName) }\n',
        'import ("os"; "path/filepath")\n'
        'func Read(name string) { '
        'root, err := filepath.EvalSymlinks("/srv/files"); if err != nil { return }; '
        f'{root_mutation}'
        'candidate, err := filepath.EvalSymlinks(filepath.Join(root, name)); '
        f'{candidate_error_guard}{candidate_mutation}'
        'rel, err := filepath.Rel(root, candidate); if err != nil { return }; '
        f'{final_guard}os.ReadFile(candidate) }}\n',
    )
    findings, skipped = find_go_graph_sql_candidates(repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}])

    assert skipped == []
    assert [item["rule_id"] for item in findings if item.get("cwe") == ["CWE-22"]] == [
        "go-graph-cross-file-path-traversal",
    ]


@pytest.mark.parametrize(
    ("guard", "safe"),
    [
        ('if rel == ".." || strings.HasPrefix(rel, ".."+string(os.PathSeparator)) { return }; ', True),
        ('if strings.HasPrefix(rel, ".."+string(os.PathSeparator)) || rel == ".." { return }; ', True),
        ('if rel == ".." { return }; ', False),
        ('if rel == ".." || strings.HasPrefix(rel, "../") { return }; ', False),
    ],
)
def test_go_graph_path_flow_proves_filepath_rel_parent_prefix_rejection(tmp_path, guard, safe):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(fileName string) { db.Read(fileName) }\n',
        'import ("os"; "path/filepath"; "strings")\n'
        'func Read(name string) { '
        'root, err := filepath.EvalSymlinks("/srv/files"); if err != nil { return }; '
        'candidate, err := filepath.EvalSymlinks(filepath.Join(root, name)); if err != nil { return }; '
        'rel, err := filepath.Rel(root, candidate); if err != nil { return }; '
        f'{guard}os.ReadFile(candidate) }}\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo,
        build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}],
    )

    assert skipped == []
    path_findings = [item for item in findings if item.get("cwe") == ["CWE-22"]]
    if safe:
        assert path_findings == []
    else:
        assert [item["rule_id"] for item in path_findings] == [
            "go-graph-cross-file-path-traversal",
        ]


def test_go_graph_path_flow_resolves_rel_parent_prefix_stdlib_aliases(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(fileName string) { db.Read(fileName) }\n',
        'import ("os"; fp "path/filepath"; str "strings")\n'
        'func Read(name string) { '
        'root, err := fp.EvalSymlinks("/srv/files"); if err != nil { return }; '
        'candidate, err := fp.EvalSymlinks(fp.Join(root, name)); if err != nil { return }; '
        'rel, err := fp.Rel(root, candidate); if err != nil { return }; '
        'if rel == ".." || str.HasPrefix(rel, ".."+string(os.PathSeparator)) { return }; '
        'os.ReadFile(candidate) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo,
        build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}],
    )

    assert skipped == []
    assert not [item for item in findings if item.get("cwe") == ["CWE-22"]]


def test_go_graph_path_flow_does_not_trust_shadowed_strings_prefix_guard(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(fileName string) { db.Read(fileName) }\n',
        'import ("os"; "path/filepath"; "strings")\n'
        'type fakeStrings struct{}\nfunc (fakeStrings) HasPrefix(string, string) bool { return true }\n'
        'func Read(name string) { '
        'strings := fakeStrings{}; '
        'root, err := filepath.EvalSymlinks("/srv/files"); if err != nil { return }; '
        'candidate, err := filepath.EvalSymlinks(filepath.Join(root, name)); if err != nil { return }; '
        'rel, err := filepath.Rel(root, candidate); if err != nil { return }; '
        'if rel == ".." || strings.HasPrefix(rel, ".."+string(os.PathSeparator)) { return }; '
        'os.ReadFile(candidate) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo,
        build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}],
    )

    assert skipped == []
    assert [item["rule_id"] for item in findings if item.get("cwe") == ["CWE-22"]] == [
        "go-graph-cross-file-path-traversal",
    ]


def test_go_native_path_flow_is_mapped_into_cli_dataflow(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(fileName string) { db.Read(fileName) }\n',
        'import "os"\nfunc Read(name string) { os.ReadFile(name) }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}],
        repo, build_call_graph(repo, ["go"]),
    )

    assert evidence["findings"][0]["rule_id"] == "go-graph-cross-file-path-traversal"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-path-traversal"


def test_go_route_local_path_flow_is_mapped_into_cli_dataflow(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "os"\nfunc Handler(fileName string) { os.ReadFile(fileName) }\n',
        "func Unused() {}\n",
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, [{"file": "api.go", "handler": "Handler", "path": "/files/{fileName}"}],
        repo, build_call_graph(repo, ["go"]),
    )

    finding, = evidence["findings"]
    assert finding["rule_id"] == "go-graph-route-path-traversal"
    path, = evidence["dataflow_paths"]
    assert path["category"] == "request-input-to-path-traversal"
    assert path["source"]["file"] == "api.go"
    assert path["sink"]["file"] == "api.go"


def test_go_graph_taint_is_integrated_into_route_dataflow(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import "example.test/app/db"\nfunc Handler(itemID string) { db.Run(itemID) }\n',
        'func Run(value string) { conn.Query("SELECT * FROM items WHERE id=" + value) }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "api.go", "handler": "Handler", "path": "/items/{itemID}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["go"]))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "go-graph-cross-file-sql-injection"
    assert evidence["dataflow_paths"][0]["sink"] == {"file": "db/db.go", "line": 2}


def test_go_graph_xss_is_integrated_into_cli_dataflow(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import ("net/http"; "example.test/app/db")\nfunc Handler(w http.ResponseWriter, r *http.Request) { db.Render(r.URL.Query().Get("name")) }\n',
        'import "html/template"\nfunc Render(name string) template.HTML { return template.HTML("<b>" + name + "</b>") }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, [{"file": "api.go", "handler": "Handler", "path": "/hello"}],
        repo, build_call_graph(repo, ["go"]),
    )

    finding, = evidence["findings"]
    assert finding["rule_id"] == "go-graph-cross-file-reflected-xss"
    path, = evidence["dataflow_paths"]
    assert path["category"] == "request-input-to-xss"


def test_go_graph_follows_request_input_to_cross_file_open_redirect(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import ("net/http"; "example.test/app/db")\n'
        'func Handler(w http.ResponseWriter, r *http.Request) { db.Redirect(w, r.URL.Query().Get("next")) }\n',
        'import "net/http"\n'
        'func Redirect(w http.ResponseWriter, destination string) { http.Redirect(w, nil, destination, http.StatusFound) }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "api.go", "handler": "Handler", "path": "/next"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["go"]))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "go-graph-cross-file-open-redirect"
    assert finding["cwe"] == ["CWE-601"]
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-open-redirect"


def test_go_graph_keeps_fixed_local_redirect_quiet(tmp_path):
    repo = _go_repo(
        tmp_path,
        'import ("net/http"; "example.test/app/db")\n'
        'func Handler(w http.ResponseWriter, r *http.Request) { db.Redirect(w, r.URL.Query().Get("next")) }\n',
        'import "net/http"\n'
        'func Redirect(w http.ResponseWriter, destination string) { http.Redirect(w, nil, "/dashboard", http.StatusFound) }\n',
    )

    findings, skipped = find_go_graph_sql_candidates(
        repo, build_call_graph(repo, ["go"]),
        [{"file": "api.go", "handler": "Handler", "path": "/next"}],
    )

    assert findings == []
    assert skipped == []


def _php_repo(tmp_path: Path, handler: str, helper: str) -> Path:
    (tmp_path / "Controller.php").write_text("<?php\n" + handler, encoding="utf-8")
    (tmp_path / "Db.php").write_text("<?php\n" + helper, encoding="utf-8")
    return tmp_path


def test_php_graph_taint_keeps_clean_methods_when_sibling_contains_nul(tmp_path):
    (tmp_path / "test.php").write_bytes(
        b"<?php\nfunction clean() {}\nfunction broken() { $x = '\x00'; }\n"
    )

    functions, skipped = _php_functions(tmp_path)

    assert any(function.name == "clean" for items in functions.values() for function in items)
    assert not any(function.name == "broken" for items in functions.values() for function in items)
    assert skipped == [{
        "path": "test.php",
        "line": 3,
        "reason": "PHP function did not parse cleanly for graph-taint analysis",
    }]


@pytest.mark.parametrize(
    ("origin_value", "credentials", "include_credentials", "expected"),
    [
        ('$_SERVER["HTTP_ORIGIN"]', '"Access-Control-Allow-Credentials: true"', True, True),
        ("$_SERVER['HTTP_ORIGIN']", '"Access-Control-Allow-Credentials: true"', True, True),
        ('"https://trusted.example"', '"Access-Control-Allow-Credentials: true"', True, False),
        ('$_GET["origin"]', '"Access-Control-Allow-Credentials: true"', True, False),
        ('$_SERVER["HTTP_ORIGIN"]', '"Access-Control-Allow-Credentials: false"', True, False),
        ('$_SERVER["HTTP_ORIGIN"]', '"Access-Control-Allow-Credentials: true"', False, False),
    ],
)
def test_php_native_graph_detects_only_credentialed_cors_origin_reflection(
    tmp_path, origin_value, credentials, include_credentials, expected,
):
    handler = (
        "function handler() {\n"
        f'    header("Access-Control-Allow-Origin: " . {origin_value});\n'
        + (f"    header({credentials});\n" if include_credentials else "")
        + "}\n"
    )
    repo = _php_repo(tmp_path, handler, "function unused() {}\n")

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "handler", "path": "/cors", "framework": "laravel"}],
    )

    assert skipped == []
    cors = [item for item in findings if item["rule_id"] == "php-graph-cors-origin-reflection"]
    assert bool(cors) is expected
    if expected:
        assert cors[0]["cwe"] == ["CWE-942"]
        assert cors[0]["flow_hops"] == []


@pytest.mark.parametrize(
    ("initial", "branch"),
    [
        ('$_SERVER["HTTP_ORIGIN"]', '        $origin = "https://trusted.example";\n'),
        ('"https://trusted.example"', '        $origin = $_SERVER["HTTP_ORIGIN"];\n'),
    ],
)
def test_php_cors_reflection_preserves_origin_alias_across_conditional_writes(tmp_path, initial, branch):
    repo = _php_repo(
        tmp_path,
        "function handler() {\n"
        f"    $origin = {initial};\n"
        "    if ($condition) {\n"
        + branch
        + "    }\n"
        + '    header("Access-Control-Allow-Origin: " . $origin);\n'
        + '    header("Access-Control-Allow-Credentials: true");\n'
        + "}\n",
        "function unused() {}\n",
    )
    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "handler", "path": "/cors", "framework": "laravel"}],
    )
    assert skipped == []
    assert any(item["rule_id"] == "php-graph-cors-origin-reflection" for item in findings)


@pytest.mark.parametrize(
    "origin_expression,expected",
    [
        ('$_SERVER["HTTP_ORIGIN"]', True),
        ('$_GET["origin"]', False),
    ],
)
def test_php_cors_origin_provenance_flows_through_resolved_helper_return(
    tmp_path, origin_expression, expected,
):
    repo = _php_repo(
        tmp_path,
        "class Controller { public function handler() {\n"
        '  $origin = Origin::get();\n'
        '  header("Access-Control-Allow-Origin: " . $origin);\n'
        '  header("Access-Control-Allow-Credentials: true");\n'
        "} }\n",
        "class Origin { public static function get() { return " + origin_expression + "; } }\n",
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/cors"}],
    )

    assert skipped == []
    assert any(item["rule_id"] == "php-graph-cors-origin-reflection" for item in findings) is expected


def test_php_cors_reflection_is_mapped_to_cli_dataflow(tmp_path):
    repo = _php_repo(
        tmp_path,
        "function handler() {\n"
        '    header("Access-Control-Allow-Origin: " . $_SERVER["HTTP_ORIGIN"]);\n'
        '    header("Access-Control-Allow-Credentials: true");\n'
        "}\n",
        "function unused() {}\n",
    )
    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.php", "handler": "handler", "path": "/cors", "framework": "laravel"}]

    annotate_route_reachable_findings(
        result, build_module_graph(repo)[0], endpoints, repo, build_call_graph(repo, ["php"]),
    )

    finding, = [item for item in result["findings"] if item["rule_id"] == "php-graph-cors-origin-reflection"]
    path, = [item for item in result["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "request-input-to-cors-origin-reflection"
    assert path["source"]["file"] == "Controller.php"
    assert path["sink"]["file"] == "Controller.php"


def test_php_graph_taint_follows_route_parameter_to_cross_file_sql(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($itemId) { Db::run($itemId); } }\n',
        'class Db { public static function run($value) { $pdo->query("SELECT * FROM items WHERE id=" . $value); } }\n',
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/items/{itemId}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "php-graph-cross-file-sql-injection"
    assert finding["path"] == "Db.php"


def test_php_graph_tracks_structured_request_json_to_typed_mongodb_query(tmp_path):
    repo = _php_repo(
        tmp_path,
        "use MongoDB\\Collection;\n"
        "class Controller {\n"
        "  private Collection $users;\n"
        "  public function handler() {\n"
        "    $filter = json_decode($_POST['filter'], true);\n"
        "    return $this->users->find($filter);\n"
        "  }\n"
        "}\n",
        "",
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/users"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "php-graph-cross-file-nosql-injection"]
    assert finding["cwe"] == ["CWE-943"]
    assert finding["path"] == "Controller.php" and finding["line"] == 7
    assert finding["flow_source"] == {"file": "Controller.php", "line": 6}


@pytest.mark.parametrize(
    "filter_expression",
    ["request()->all()", "json_decode(request()->getContent(), true)"],
)
def test_php_graph_tracks_laravel_request_helper_to_typed_mongodb_query(tmp_path, filter_expression):
    repo = _php_repo(
        tmp_path,
        "use MongoDB\\Collection;\n"
        "class Controller {\n"
        "  private Collection $users;\n"
        "  public function handler() {\n"
        f"    $filter = {filter_expression};\n"
        "    return $this->users->find($filter);\n"
        "  }\n"
        "}\n",
        "",
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/users", "framework": "laravel"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "php-graph-cross-file-nosql-injection"]
    assert finding["cwe"] == ["CWE-943"]
    assert finding["flow_source"] == {"file": "Controller.php", "line": 6}


def test_php_graph_tracks_structured_json_across_files_into_mongodb_and_cli(tmp_path):
    repo = _php_repo(
        tmp_path,
        "use MongoDB\\Collection;\n"
        "class Controller {\n"
        "  private Collection $users;\n"
        "  public function handler() {\n"
        "    $filter = json_decode($_POST['filter'], true);\n"
        "    return Db::run($this->users, $filter);\n"
        "  }\n"
        "}\n",
        "",
    )
    (repo / "Db.php").write_text(
        "<?php\n"
        "use MongoDB\\Collection;\n"
        "class Db {\n"
        "  public static function run(Collection $users, $document) {\n"
        "    return $users->find($document);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.php", "handler": "Controller.handler", "path": "/users"}]

    annotate_route_reachable_findings(
        evidence, modules, endpoints, repo, build_call_graph(repo, ["php"]),
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "php-graph-cross-file-nosql-injection"]
    assert finding["path"] == "Db.php" and finding["line"] == 5
    path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "request-input-to-nosql-injection"
    assert path["source"]["file"] == "Controller.php"
    assert path["sink"]["file"] == "Db.php"


@pytest.mark.parametrize(
    ("collection_declaration", "query", "expected"),
    [
        ("private Collection $users;", "$this->users->find($filter)", False),
        ("private FakeCollection $users;", "$this->users->find($filter)", False),
        ("private Collection $users;", "$this->users->find($_GET['filter'])", False),
    ],
)
def test_php_graph_keeps_scalar_or_non_mongodb_queries_out_of_nosql_flow(tmp_path, collection_declaration, query, expected):
    repo = _php_repo(
        tmp_path,
        "use MongoDB\\Collection;\n"
        "class Controller {\n"
        f"  {collection_declaration}\n"
        "  public function handler() {\n"
        "    $filter = $_GET['filter'];\n"
        f"    return {query};\n"
        "  }\n"
        "}\n",
        "",
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/users"}],
    )

    assert skipped == []
    assert bool([item for item in findings if item["cwe"] == ["CWE-943"]]) is expected


@pytest.mark.parametrize(
    ("options", "expected"),
    [("LIBXML_NOENT", True), ("LIBXML_DTDLOAD", True), ("LIBXML_NONET", False), ("0", False)],
)
def test_php_graph_traces_route_xml_to_entity_enabled_simplexml_parser(tmp_path, options, expected):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler() { XmlParser::parse($_POST["xml"]); } }\n',
        "class XmlParser { public static function parse($xml) { "
        f"return simplexml_load_string($xml, null, {options}); "
        "} }\n",
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/xml", "framework": "laravel"}],
    )

    xxe_findings = [item for item in findings if item["cwe"] == ["CWE-611"]]
    assert bool(xxe_findings) is expected
    assert skipped == []
    if expected:
        assert xxe_findings[0]["rule_id"] == "php-graph-cross-file-xxe"
        evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
        annotate_route_reachable_findings(
            evidence, build_module_graph(repo)[0],
            [{"file": "Controller.php", "handler": "Controller::handler", "path": "/xml", "framework": "laravel"}],
            repo, build_call_graph(repo, ["php"]),
        )
        path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == xxe_findings[0]["rule_id"]]
        assert path["category"] == "external-input-to-xxe"


def test_php_graph_does_not_treat_namespaced_domdocument_facade_as_builtin(tmp_path):
    (tmp_path / "Controller.php").write_text(
        "<?php namespace App; class Controller { public function handler() { "
        'XmlParser::parse($_POST["xml"]); } }\n',
        encoding="utf-8",
    )
    (tmp_path / "XmlParser.php").write_text(
        "<?php namespace App; class DOMDocument { public function loadXML($xml, $options) {} } "
        "class XmlParser { public static function parse($xml) { $doc = new DOMDocument(); "
        "return $doc->loadXML($xml, LIBXML_NOENT); } }\n",
        encoding="utf-8",
    )

    findings, skipped = find_php_graph_sql_candidates(
        tmp_path, build_call_graph(tmp_path, ["php"]),
        [{"file": "Controller.php", "handler": "App\\Controller::handler", "path": "/xml", "framework": "laravel"}],
    )

    assert skipped == []
    assert not any(item["cwe"] == ["CWE-611"] for item in findings)


def test_php_graph_traces_route_xml_to_entity_enabled_domdocument(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler() { XmlParser::parse($_POST["xml"]); } }\n',
        "class XmlParser { public static function parse($xml) { $doc = new \\DOMDocument(); "
        "return $doc->loadXML($xml, LIBXML_NOENT | LIBXML_NONET); } }\n",
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/xml", "framework": "laravel"}],
    )

    xxe, = [item for item in findings if item["cwe"] == ["CWE-611"]]
    assert xxe["rule_id"] == "php-graph-cross-file-xxe"
    assert xxe["path"] == "Db.php"
    assert skipped == []
def test_php_graph_taint_tracks_mysqli_sql_argument_and_multi_query_sink(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($itemId) { Db::run($itemId); } }\n',
        'class Db { public static function run($value) {\n'
        'mysqli_query($conn, "SELECT * FROM items WHERE id=" . $value);\n'
        'mysqli_multi_query($conn, "SELECT * FROM items WHERE id=" . $value);\n'
        'mysqli_real_query($conn, "SELECT * FROM items WHERE id=" . $value);\n'
        'pg_query($conn, "SELECT * FROM items WHERE id=" . $value);\n'
        'pg_query("SELECT * FROM items WHERE id=" . $value);\n'
        'mysqli_query($conn, "SELECT * FROM items");\n'
        '} }\n',
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/items/{itemId}"}],
    )

    assert skipped == []
    sql_findings = [item for item in findings if item["rule_id"] == "php-graph-cross-file-sql-injection"]
    assert len(sql_findings) == 5
    assert all(item["path"] == "Db.php" for item in sql_findings)


@pytest.mark.parametrize(
    ("framework", "request_type", "request_read"),
    [
        ("laravel", r"\Illuminate\Http\Request", '$req->input("id")'),
        ("symfony", r"\Symfony\Component\HttpFoundation\Request", "$req->query->get('id')"),
    ],
)
def test_php_graph_taint_seeds_framework_request_object_before_cross_file_helper(
    tmp_path, framework, request_type, request_read,
):
    repo = _php_repo(
        tmp_path,
        f'class Controller {{ public function handler({request_type} $request) {{ Db::run($request); }} }}\n',
        f'class Db {{ public static function run({request_type} $req) {{ '
        f'$pdo->query("SELECT * FROM items WHERE id=" . {request_read}); }}\n',
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/items", "framework": framework}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "php-graph-cross-file-sql-injection"
    assert finding["flow_source"]["file"] == "Controller.php"
    assert finding["path"] == "Db.php"


def test_php_graph_taint_does_not_seed_laravel_response_object(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler(\\Illuminate\\Http\\Response $response) { Db::run($response); } }\n',
        'class Db { public static function run(\\Illuminate\\Http\\Response $response) { '
        '$pdo->query("SELECT * FROM items WHERE id=" . $response->getContent()); } }\n',
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/items", "framework": "laravel"}],
    )

    assert findings == []
    assert skipped == []


def test_php_graph_taint_tracks_object_field_alias_to_sql(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($itemId) { Db::run($itemId); } }\n',
        'class Db { public static function run($value) { $this->query = $value; '
        '$pdo->query("SELECT * FROM items WHERE id=" . $this->query); } }\n',
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/items/{itemId}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "php-graph-cross-file-sql-injection"
    assert finding["path"] == "Db.php"


def test_php_graph_taint_follows_route_parameter_to_cross_file_file_delete(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($fileName) { Storage::remove($fileName); } }\n',
        'class Storage { public static function remove($name) { unlink($name); } }\n',
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/files/{fileName}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "php-graph-cross-file-path-traversal"
    assert finding["cwe"] == ["CWE-22"]


def test_php_graph_taint_keeps_basename_delete_control_remains_tainted(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($fileName) { Storage::remove($fileName); } }\n',
        'class Storage { public static function remove($name) { $safe = basename($name); unlink($safe); } }\n',
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/files/{fileName}"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def test_php_graph_does_not_trust_namespaced_basename_function(tmp_path):
    source = (
        b"<?php namespace App; function basename($value) { return $value; } "
        b"function handler($fileName) { $safe = basename($fileName); unlink($safe); }"
    )
    tree = Parser(PHP_LANGUAGE).parse(source)
    call = next(
        node for node in graph_taint._walk(tree.root_node)
        if node.type == "function_call_expression"
        and graph_taint._text(source, node.child_by_field_name("function")) == "basename"
    )

    assert not _php_is_path_sanitizer(call, source)


def test_php_graph_taint_keeps_cross_file_basename_return_remains_tainted(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($fileName) { Storage::remove(Storage::safe($fileName)); } }\n',
        'class Storage { public static function safe($name) { return basename($name); } '
        'public static function remove($name) { unlink($name); } }\n',
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/files/{fileName}"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def test_php_graph_taint_follows_route_parameter_to_cross_file_ssrf(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($url) { Fetcher::load($url); } }\n',
        'class Fetcher { public static function load($url) { return file_get_contents($url); } }\n',
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "php-graph-cross-file-ssrf"
    assert finding["cwe"] == ["CWE-918"]
    assert finding["path"] == "Db.php" and finding["line"] == 2


def test_php_graph_taint_keeps_fixed_remote_url_quiet(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($url) { Fetcher::load($url); } }\n',
        'class Fetcher { public static function load($_url) { return file_get_contents("https://api.example.test/status"); } }\n',
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/proxy/{url}"}],
    )

    assert findings == []
    assert skipped == []


def test_php_graph_taint_keeps_prepared_query_quiet(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($itemId) { Db::run($itemId); } }\n',
        'class Db { public static function run($value) { $pdo->prepare("SELECT * FROM items WHERE id = ?"); } }\n',
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/items/{itemId}"}],
    )

    assert findings == []
    assert skipped == []


def test_php_graph_taint_follows_route_parameter_to_cross_file_shell_command(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($command) { Runner::run($command); } }\n',
        'class Runner { public static function run($value) { system("tool " . $value); } }\n',
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/run/{command}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "php-graph-cross-file-command-injection"
    assert finding["cwe"] == ["CWE-78"]
    assert finding["path"] == "Db.php" and finding["line"] == 2


def test_php_graph_taint_keeps_separate_command_arguments_quiet(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($command) { Runner::run($command); } }\n',
        'class Runner { public static function run($value) { system("tool", $value); } }\n',
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/run/{command}"}],
    )

    assert findings == []
    assert skipped == []


def test_php_graph_taint_keeps_escaped_shell_argument_quiet(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($command) { Runner::run($command); } }\n',
        'class Runner { public static function run($value) { system("tool " . escapeshellarg($value)); } }\n',
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/run/{command}"}],
    )

    assert findings == []
    assert skipped == []


def test_php_graph_taint_follows_route_parameter_to_cross_file_raw_html_output(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($name) { Renderer::show($name); } }\n',
        'class Renderer { public static function show($value) { echo "<p>" . $value . "</p>"; } }\n',
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/hello/{name}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "php-graph-cross-file-reflected-xss"
    assert finding["cwe"] == ["CWE-79"]
    assert finding["path"] == "Db.php" and finding["line"] == 2


def test_php_graph_taint_keeps_html_escaped_output_quiet(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($name) { Renderer::show($name); } }\n',
        'class Renderer { public static function show($value) { echo "<p>" . htmlspecialchars($value, ENT_QUOTES, "UTF-8") . "</p>"; } }\n',
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/hello/{name}"}],
    )

    assert findings == []
    assert skipped == []


def test_php_graph_taint_uses_unique_html_sanitizer_return_summary(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($name) { Renderer::show(Encoder::safe($name)); } }\n',
        'class Renderer { public static function show($value) { echo "<p>" . $value . "</p>"; } }\n',
    )
    (repo / "Encoder.php").write_text(
        '<?php class Encoder { public static function safe($value) { return htmlspecialchars($value, ENT_QUOTES, "UTF-8"); } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/hello/{name}"}],
    )

    assert skipped == []
    assert findings == []


def test_php_graph_taint_keeps_mixed_html_sanitizer_return_tainted(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($name) { Renderer::show(Encoder::safe($name, true)); } }\n',
        'class Renderer { public static function show($value) { echo "<p>" . $value . "</p>"; } }\n',
    )
    (repo / "Encoder.php").write_text(
        '<?php class Encoder { public static function safe($value, $trusted) { '
        'if ($trusted) return htmlspecialchars($value, ENT_QUOTES, "UTF-8"); return $value; } }\n',
        encoding="utf-8",
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/hello/{name}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "php-graph-cross-file-reflected-xss"
    assert finding["path"] == "Db.php"


def test_php_native_graph_command_flow_is_mapped_to_cli_dataflow(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($command) { Runner::run($command); } }\n',
        'class Runner { public static function run($value) { system("tool " . $value); } }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.php", "handler": "Controller::handler", "path": "/run/{command}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["php"]))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "php-graph-cross-file-command-injection"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-command-injection"


def test_php_native_path_flow_is_mapped_into_cli_dataflow(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($fileName) { Storage::remove($fileName); } }\n',
        'class Storage { public static function remove($name) { unlink($name); } }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.php", "handler": "Controller::handler", "path": "/files/{fileName}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["php"]))

    assert evidence["findings"][0]["rule_id"] == "php-graph-cross-file-path-traversal"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-path-traversal"


def test_php_route_local_path_flow_and_basename_candidate(tmp_path):
    repo = _php_repo(
        tmp_path, "class Controller { public function handler($fileName) { unlink($fileName); } }\n", "",
    )
    endpoints = [{"file": "Controller.php", "handler": "Controller::handler", "path": "/files/{fileName}"}]
    findings, skipped = find_php_graph_sql_candidates(repo, build_call_graph(repo, ["php"]), endpoints)

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "php-graph-route-path-traversal"
    assert finding["cwe"] == ["CWE-22"]
    _assert_route_local_path_dataflow(repo, "php", endpoints[0], "php-graph-route-path-traversal")

    safe_root = tmp_path / "safe"
    safe_root.mkdir()
    safe_repo = _php_repo(
        safe_root, "class Controller { public function handler($fileName) { unlink(basename($fileName)); } }\n", "",
    )
    safe_findings, safe_skipped = find_php_graph_sql_candidates(
        safe_repo, build_call_graph(safe_repo, ["php"]), endpoints,
    )
    assert _assert_path_traversal_candidate(safe_findings)
    assert safe_skipped == []


@pytest.mark.parametrize(
    ("operator", "root_check", "prefix_check", "terminal", "root_overwrite", "overwrite", "expected"),
    [
        ("||", "$root === false || $candidate === false", "!\\str_starts_with($candidate, $root . DIRECTORY_SEPARATOR)", "return;", "", "", False),
        ("||", "$root === false || $candidate === false", "!\\str_starts_with($candidate, $root . DIRECTORY_SEPARATOR)", "return;", "", "$candidate = $fileName;", True),
        ("||", "$root === false || $candidate === false", "!\\str_starts_with($candidate, $root . DIRECTORY_SEPARATOR)", "return;", "$root = $fileName;", "", True),
        ("||", "$root === false || $candidate === false", "!\\str_starts_with($candidate, $root)", "return;", "", "", True),
        ("||", "$root === false || $candidate === false", "!\\str_starts_with($candidate, $root . DIRECTORY_SEPARATOR)", "header('Location: /error');", "", "", True),
        ("||", "$candidate === false", "!\\str_starts_with($candidate, $root . DIRECTORY_SEPARATOR)", "return;", "", "", True),
        ("&&", "$root === false || $candidate === false", "!\\str_starts_with($candidate, $root . DIRECTORY_SEPARATOR)", "return;", "", "", True),
    ],
)
def test_php_graph_path_realpath_guard_requires_exact_terminal_containment(
    tmp_path, operator, root_check, prefix_check, terminal, root_overwrite, overwrite, expected,
):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($fileName) { '
        '$root = \\realpath("/srv/files"); '
        f'{root_overwrite} '
        '$candidate = \\realpath($root . DIRECTORY_SEPARATOR . $fileName); '
        f'if ({root_check} {operator} {prefix_check}) {{ {terminal} }} '
        f'{overwrite} unlink($candidate); }} }}',
        "",
    )
    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/files/{fileName}"}],
    )

    path_findings = [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert bool(path_findings) is expected
    assert skipped == []


def test_php_cross_file_path_realpath_guard_requires_cli_safe_flow_mapping(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($fileName) { Storage::remove($fileName); } }',
        'class Storage { public static function remove($name) { '
        '$root = \\realpath("/srv/files"); '
        '$candidate = \\realpath($root . DIRECTORY_SEPARATOR . $name); '
        'if ($root === false || $candidate === false || '
        '!\\str_starts_with($candidate, $root . DIRECTORY_SEPARATOR)) { return; } '
        'unlink($candidate); } }',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/files/{fileName}"}],
        repo, build_call_graph(repo, ["php"]),
    )

    assert not [item for item in evidence["findings"] if item.get("cwe") == ["CWE-22"]]
    assert not [item for item in evidence["dataflow_paths"] if item.get("category") == "request-input-to-path-traversal"]
    assert evidence["tools_skipped"] == []


def test_php_graph_taint_is_integrated_into_route_dataflow(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($itemId) { Db::run($itemId); } }\n',
        'class Db { public static function run($value) { $pdo->query("SELECT * FROM items WHERE id=" . $value); } }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.php", "handler": "Controller::handler", "path": "/items/{itemId}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["php"]))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "php-graph-cross-file-sql-injection"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-sql"


def test_php_graph_xss_is_integrated_into_route_dataflow(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($name) { Renderer::show($name); } }\n',
        'class Renderer { public static function show($value) { echo "<p>" . $value . "</p>"; } }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.php", "handler": "Controller::handler", "path": "/hello/{name}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["php"]))

    assert evidence["findings"][0]["rule_id"] == "php-graph-cross-file-reflected-xss"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-xss"


@pytest.mark.parametrize("sink,expected_cwe", [
    ('error_log($value)', "CWE-117"),
    ('$logger->info($value)', "CWE-117"),
    ('header("X-User: " . $value)', "CWE-113"),
])
def test_php_native_header_log_flow_is_mapped_to_cli_dataflow(tmp_path, sink, expected_cwe):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($value) { Emitter::send($value); } }\n',
        'class Emitter { public static function send($value) { ' + sink + '; } }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.php", "handler": "Controller::handler", "path": "/emit/{value}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["php"]))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "php-graph-cross-file-header-log-injection"
    assert finding["cwe"] == [expected_cwe]
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-header-log-injection"


@pytest.mark.parametrize("sink", [
    'error_log(str_replace(["\\r", "\\n"], "", $value))',
    'header(str_replace(["\\r", "\\n"], "", "X-User: " . $value))',
    'header("Location: /fixed")',
    '$cache->info($value)',
])
def test_php_native_header_log_flow_keeps_sanitized_or_unrelated_calls_quiet(tmp_path, sink):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($value) { Emitter::send($value); } }\n',
        'class Emitter { public static function send($value) { ' + sink + '; } }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.php", "handler": "Controller::handler", "path": "/emit/{value}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["php"]))

    assert evidence["findings"] == []


def test_php_graph_follows_request_input_to_cross_file_open_redirect(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($next) { Redirector::go($next); } }\n',
        'class Redirector { public static function go($value) { header("Location: " . $value); } }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.php", "handler": "Controller::handler", "path": "/next/{next}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["php"]))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "php-graph-cross-file-open-redirect"
    assert finding["cwe"] == ["CWE-601"]
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-open-redirect"


def test_php_graph_keeps_fixed_local_redirect_quiet(tmp_path):
    repo = _php_repo(
        tmp_path,
        'class Controller { public function handler($next) { Redirector::go($next); } }\n',
        'class Redirector { public static function go($value) { header("Location: /dashboard"); } }\n',
    )

    findings, skipped = find_php_graph_sql_candidates(
        repo, build_call_graph(repo, ["php"]),
        [{"file": "Controller.php", "handler": "Controller::handler", "path": "/next/{next}"}],
    )

    assert findings == []
    assert skipped == []


def _ruby_repo(tmp_path: Path, handler: str, helper: str) -> Path:
    (tmp_path / "controller.rb").write_text(handler, encoding="utf-8")
    (tmp_path / "db.rb").write_text(helper, encoding="utf-8")
    return tmp_path


def test_ruby_native_graph_finds_request_input_written_to_event_stream(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    connections.each do |out|\n'
        '      out << "data: #{params[:msg]}\\n\\n"\n    end\n  end\nend\n',
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/chat"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "ruby-graph-event-stream-injection"]
    assert finding["cwe"] == ["CWE-93"]
    assert finding["path"] == "controller.rb"
    assert finding["line"] == 4
    assert finding["flow_source"] == {"file": "controller.rb", "line": 4}


def test_ruby_event_stream_injection_is_mapped_to_cli_dataflow(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    connections.each do |out|\n'
        '      out << "data: #{params[:msg]}\\n\\n"\n    end\n  end\nend\n',
        "",
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/chat"}],
        repo, build_call_graph(repo, ["ruby"]),
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "ruby-graph-event-stream-injection"]
    path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "request-input-to-event-stream-injection"


@pytest.mark.parametrize(
    ("origin_value", "credentials", "include_credentials", "expected"),
    [
        ('request.headers["Origin"]', '"true"', True, True),
        ("request.headers['origin']", "true", True, True),
        ('"https://trusted.example"', '"true"', True, False),
        ("params[:origin]", '"true"', True, False),
        ('request.headers["Origin"]', '"false"', True, False),
        ('request.headers["Origin"]', '"true"', False, False),
    ],
)
def test_ruby_native_graph_detects_only_credentialed_cors_origin_reflection(
    tmp_path, origin_value, credentials, include_credentials, expected,
):
    handler = (
        "class Controller\n  def handler(request)\n    headers = {}\n"
        f'    headers["Access-Control-Allow-Origin"] = {origin_value}\n'
        + (f'    headers["Access-Control-Allow-Credentials"] = {credentials}\n' if include_credentials else "")
        + "    headers\n  end\nend\n"
    )
    repo = _ruby_repo(tmp_path, handler, "")

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/cors", "framework": "rails"}],
    )

    assert skipped == []
    cors = [item for item in findings if item["rule_id"] == "ruby-graph-cors-origin-reflection"]
    assert bool(cors) is expected
    if expected:
        assert cors[0]["cwe"] == ["CWE-942"]
        assert cors[0]["flow_hops"] == []


@pytest.mark.parametrize(
    ("initial", "branch"),
    [
        ('request.headers["Origin"]', '      origin = "https://trusted.example"\n'),
        ('"https://trusted.example"', '      origin = request.headers["Origin"]\n'),
    ],
)
def test_ruby_cors_reflection_preserves_origin_alias_across_conditional_writes(tmp_path, initial, branch):
    repo = _ruby_repo(
        tmp_path,
        "class Controller\n  def handler(request)\n    headers = {}\n"
        f"    origin = {initial}\n"
        "    if condition\n"
        + branch
        + "    end\n"
        + '    headers["Access-Control-Allow-Origin"] = origin\n'
        + '    headers["Access-Control-Allow-Credentials"] = "true"\n'
        + "    headers\n  end\nend\n",
        "",
    )
    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/cors", "framework": "rails"}],
    )
    assert skipped == []
    assert any(item["rule_id"] == "ruby-graph-cors-origin-reflection" for item in findings)


@pytest.mark.parametrize(
    "origin_expression,expected",
    [
        ('request.headers["Origin"]', True),
        ("params[:origin]", False),
    ],
)
def test_ruby_cors_origin_provenance_flows_through_resolved_helper_return(
    tmp_path, origin_expression, expected,
):
    repo = _ruby_repo(
        tmp_path,
        "class Controller\n  def handler(request)\n    headers = {}\n"
        "    origin = Origin.get(request)\n"
        '    headers["Access-Control-Allow-Origin"] = origin\n'
        '    headers["Access-Control-Allow-Credentials"] = "true"\n'
        "    headers\n  end\nend\n",
        "module Origin\n  def self.get(request)\n    " + origin_expression + "\n  end\nend\n",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/cors", "framework": "rails"}],
    )

    assert skipped == []
    assert any(item["rule_id"] == "ruby-graph-cors-origin-reflection" for item in findings) is expected


def test_ruby_cors_candidate_requires_credentials_on_same_header_map(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        "class Controller\n  def handler(request)\n    headers = {}\n    other = {}\n"
        '    headers["Access-Control-Allow-Origin"] = request.headers["Origin"]\n'
        '    other["Access-Control-Allow-Credentials"] = "true"\n'
        "    headers\n  end\nend\n",
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/cors", "framework": "rails"}],
    )

    assert skipped == []
    assert not any(item["rule_id"] == "ruby-graph-cors-origin-reflection" for item in findings)


def test_ruby_cors_reflection_is_mapped_to_cli_dataflow(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        "class Controller\n  def handler(request)\n    headers = {}\n"
        '    headers["Access-Control-Allow-Origin"] = request.headers["Origin"]\n'
        '    headers["Access-Control-Allow-Credentials"] = "true"\n'
        "    headers\n  end\nend\n",
        "",
    )
    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "controller.rb", "handler": "Controller.handler", "path": "/cors", "framework": "rails"}]

    annotate_route_reachable_findings(
        result, build_module_graph(repo)[0], endpoints, repo, build_call_graph(repo, ["ruby"]),
    )

    finding, = [item for item in result["findings"] if item["rule_id"] == "ruby-graph-cors-origin-reflection"]
    path, = [item for item in result["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "request-input-to-cors-origin-reflection"
    assert path["source"]["file"] == "controller.rb"
    assert path["sink"]["file"] == "controller.rb"


def test_ruby_native_graph_does_not_treat_ordinary_collection_append_as_sse(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    values.each do |out|\n'
        '      out << params[:msg]\n    end\n  end\nend\n',
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/chat"}],
    )

    assert skipped == []
    assert not any(item["rule_id"] == "ruby-graph-event-stream-injection" for item in findings)


def test_ruby_native_graph_finds_header_and_logger_flows_but_respects_controls(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n'
        '    response.headers["X-Name"] = params[:name]\n'
        '    logger.error(params[:message])\n'
        '    logger.render(params[:view])\n'
        '    response.headers["X-Safe"] = params[:safe].gsub(/[\\r\\n]/, " ")\n'
        '    response.headers["X-Mixed"] = params[:safe].gsub(/[\\r\\n]/, " ") + params[:unsafe]\n'
        '  end\nend\n',
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/profile"}],
    )

    assert skipped == []
    candidates = [item for item in findings if item["rule_id"] == "ruby-graph-header-log-injection"]
    assert len(candidates) == 3
    assert {item["line"] for item in candidates} == {3, 4, 7}
    assert all(item["confidence"] == "LOW" and item["hint"] for item in candidates)


@pytest.mark.parametrize("sanitize,expected", [(False, True), (True, False)])
def test_ruby_native_graph_follows_request_data_to_cross_file_logger(tmp_path, sanitize, expected):
    value = 'value.delete("\\r\\n")' if sanitize else "value"
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    Helper.write(params[:message])\n  end\nend\n',
        f'class Helper\n  def self.write(value)\n    logger.error({value})\n  end\nend\n',
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/log"}],
    )

    assert skipped == []
    candidates = [item for item in findings if item["rule_id"] == "ruby-graph-header-log-injection"]
    assert bool(candidates) is expected
    if expected:
        assert candidates[0]["flow_hops"]
        assert candidates[0]["flow_source"]["file"] == "controller.rb"


def test_ruby_native_header_flow_gets_route_context_and_confidence_promotion(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n'
        '    response.headers["X-Name"] = params[:name]\n  end\nend\n',
        "",
    )
    modules, _graph, _warnings = build_module_graph(repo)
    call_graph = build_call_graph(repo, ["ruby"])
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/profile"}],
        repo, call_graph,
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "ruby-graph-header-log-injection"]
    assert finding["route_handler_context"] is True
    assert finding["route_taint_candidate"] is True
    assert finding["confidence"] == "MEDIUM"
    assert finding["hint"] is False
    path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "request-input-to-header-log-injection"


def test_ruby_graph_taint_follows_route_parameter_to_cross_file_html_safe(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(name)\n    Renderer.show(name)\n  end\nend\n',
        'class Renderer\n  def self.show(value)\n    value.html_safe\n  end\nend\n',
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/hello/{name}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "ruby-graph-cross-file-reflected-xss"
    assert finding["cwe"] == ["CWE-79"]


def test_ruby_graph_keeps_static_erb_source_with_user_context_quiet(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(name)\n    Renderer.render(name)\n  end\nend\n',
        'class Renderer\n  def self.render(name)\n    ERB.new("Hello").result(binding)\n  end\nend\n',
    )
    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/render/{name}"}],
    )

    assert skipped == []
    assert not any(finding["cwe"] == ["CWE-1336"] for finding in findings)


def test_ruby_graph_follows_request_input_to_cross_file_open_redirect(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(next_url)\n    Renderer.go(next_url)\n  end\nend\n',
        'class Renderer\n  def self.go(value)\n    redirect_to(value)\n  end\nend\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "controller.rb", "handler": "Controller.handler", "path": "/next/{next_url}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["ruby"]))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "ruby-graph-cross-file-open-redirect"
    assert finding["cwe"] == ["CWE-601"]
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-open-redirect"


def test_ruby_graph_follows_route_input_to_cross_file_erb_source_and_cli_flow(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(source)\n    Renderer.render(source)\n  end\nend\n',
        'class Renderer\n  def self.render(source)\n    ERB.new(source)\n  end\nend\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "controller.rb", "handler": "Controller.handler", "path": "/render/{source}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["ruby"]))

    finding, = [item for item in evidence["findings"] if item["cwe"] == ["CWE-1336"]]
    assert finding["rule_id"] == "ruby-graph-cross-file-template-injection"
    path, = [item for item in evidence["dataflow_paths"] if item["sink"]["file"] == "db.rb"]
    assert path["category"] == "request-input-to-template-injection"


def test_ruby_graph_keeps_fixed_local_redirect_quiet(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(next_url)\n    Renderer.go(next_url)\n  end\nend\n',
        'class Renderer\n  def self.go(value)\n    redirect_to("/dashboard")\n  end\nend\n',
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/next/{next_url}"}],
    )

    assert findings == []
    assert skipped == []


def test_ruby_graph_taint_keeps_html_escaped_value_quiet_at_html_safe(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(name)\n    Renderer.show(name)\n  end\nend\n',
        'class Renderer\n  def self.show(value)\n    CGI.escapeHTML(value).html_safe\n  end\nend\n',
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/hello/{name}"}],
    )

    assert findings == []
    assert skipped == []


def test_ruby_graph_taint_uses_unique_html_sanitizer_return_summary(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(name)\n    Renderer.show(Encoder.safe(name))\n  end\nend\n',
        'class Encoder\n  def self.safe(value)\n    CGI.escapeHTML(value)\n  end\nend\n'
        'class Renderer\n  def self.show(value)\n    value.html_safe\n  end\nend\n',
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/hello/{name}"}],
    )

    assert skipped == []
    assert findings == []


def test_ruby_graph_taint_keeps_mixed_html_sanitizer_return_tainted(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(name)\n    Renderer.show(Encoder.safe(name, true))\n  end\nend\n',
        'class Encoder\n  def self.safe(value, trusted)\n    return CGI.escapeHTML(value) if trusted\n    value\n  end\nend\n'
        'class Renderer\n  def self.show(value)\n    value.html_safe\n  end\nend\n',
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/hello/{name}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "ruby-graph-cross-file-reflected-xss"


def test_ruby_graph_tracks_structured_request_document_into_mongo_query(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        "class Controller\n  def handler\n    Store.search(params[:filter])\n  end\nend\n",
        "class Store\n  def self.search(document)\n    @users_collection.find(document)\n  end\nend\n",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/users"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "ruby-graph-nosql-injection"]
    assert finding["cwe"] == ["CWE-943"]
    assert finding["path"] == "db.rb"
    assert finding["flow_source"] == {"file": "controller.rb", "line": 3}
    assert finding["flow_hops"]


@pytest.mark.parametrize("lookup", ["User.find(params[:id])", "@users_collection.find(params[:id])"])
def test_ruby_graph_does_not_call_scalar_lookup_nosql_injection(tmp_path, lookup):
    repo = _ruby_repo(
        tmp_path,
        f"class Controller\n  def handler\n    {lookup}\n  end\nend\n",
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/users/{id}"}],
    )

    assert skipped == []
    assert not any(item["rule_id"] == "ruby-graph-nosql-injection" for item in findings)


def test_ruby_nosql_flow_is_mapped_to_cli_dataflow(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        "class Controller\n  def handler\n    Store.search(params[:filter])\n  end\nend\n",
        "class Store\n  def self.search(document)\n    @users_collection.find(document)\n  end\nend\n",
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/users"}],
        repo, build_call_graph(repo, ["ruby"]),
    )

    finding, = evidence["findings"]
    assert finding["rule_id"] == "ruby-graph-nosql-injection"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-nosql-injection"


def test_ruby_graph_xss_is_integrated_into_route_dataflow(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(name)\n    Renderer.show(name)\n  end\nend\n',
        'class Renderer\n  def self.show(value)\n    value.html_safe\n  end\nend\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "controller.rb", "handler": "Controller.handler", "path": "/hello/{name}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["ruby"]))

    assert evidence["findings"][0]["rule_id"] == "ruby-graph-cross-file-reflected-xss"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-xss"


def test_ruby_graph_taint_follows_route_parameter_to_cross_file_sql(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(item_id)\n    Db.run(item_id)\n  end\nend\n',
        'class Db\n  def self.run(value)\n    conn.execute("SELECT * FROM items WHERE id=" + value)\n  end\nend\n',
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/items/{item_id}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "ruby-graph-cross-file-sql-injection"
    assert finding["path"] == "db.rb"


def test_ruby_graph_taint_finds_route_local_dynamic_sql(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    conn.execute("SELECT * FROM items WHERE id=" + params[:id])\n  end\nend\n',
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/items/{id}"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "ruby-graph-route-sql-injection"]
    assert finding["cwe"] == ["CWE-89"]
    assert finding["flow_hops"] == []


def test_ruby_graph_route_local_sql_binding_control_stays_quiet(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    conn.exec_query("SELECT * FROM items WHERE id = ?", [params[:id]])\n  end\nend\n',
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/items/{id}"}],
    )

    assert skipped == []
    assert not any(item["rule_id"] == "ruby-graph-route-sql-injection" for item in findings)


def test_ruby_graph_taint_finds_route_local_shell_command(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    system("tool " + params[:command])\n  end\nend\n',
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/run/{command}"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "ruby-graph-route-command-injection"]
    assert finding["cwe"] == ["CWE-78"]
    assert finding["flow_hops"] == []


@pytest.mark.parametrize("expression", [
    'system("tool", params[:command])',
    'system("tool " + Shellwords.escape(params[:command]))',
])
def test_ruby_graph_route_local_safe_command_controls_stay_quiet(tmp_path, expression):
    repo = _ruby_repo(
        tmp_path,
        f"class Controller\n  def handler\n    {expression}\n  end\nend\n",
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/run/{command}"}],
    )

    assert skipped == []
    assert not any(item["rule_id"] == "ruby-graph-route-command-injection" for item in findings)


def test_ruby_graph_taint_finds_route_local_ssrf_url(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    URI.open(params[:url])\n  end\nend\n',
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/fetch"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "ruby-graph-route-ssrf"]
    assert finding["cwe"] == ["CWE-918"]
    assert finding["flow_hops"] == []


def test_ruby_graph_route_local_fixed_ssrf_url_stays_quiet(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    URI.open("https://static.example/health")\n  end\nend\n',
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/fetch"}],
    )

    assert skipped == []
    assert not any(item["rule_id"] == "ruby-graph-route-ssrf" for item in findings)


def test_ruby_graph_taint_finds_route_local_open_redirect(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    redirect_to(params[:next])\n  end\nend\n',
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/login"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "ruby-graph-route-open-redirect"]
    assert finding["cwe"] == ["CWE-601"]
    assert finding["flow_hops"] == []


def test_ruby_graph_route_local_fixed_redirect_stays_quiet(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    redirect_to("/dashboard")\n  end\nend\n',
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/login"}],
    )

    assert skipped == []
    assert not any(item["rule_id"] == "ruby-graph-route-open-redirect" for item in findings)


def test_ruby_graph_taint_finds_route_local_raw_html(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    raw(params[:name])\n  end\nend\n',
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/hello"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "ruby-graph-route-reflected-xss"]
    assert finding["cwe"] == ["CWE-79"]


def test_ruby_graph_route_local_html_escape_control_stays_quiet(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    raw(CGI.escapeHTML(params[:name]))\n  end\nend\n',
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/hello"}],
    )

    assert skipped == []
    assert not any(item["rule_id"] == "ruby-graph-route-reflected-xss" for item in findings)


def test_ruby_graph_taint_finds_route_local_path_traversal(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    File.read(params[:path])\n  end\nend\n',
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/files"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "ruby-graph-route-path-traversal"]
    assert finding["cwe"] == ["CWE-22"]


def test_ruby_graph_route_local_basename_stays_a_path_traversal_candidate(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    File.read(File.basename(params[:path]))\n  end\nend\n',
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/files"}],
    )

    assert skipped == []
    path_findings = [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert len(path_findings) == 1
    assert path_findings[0]["rule_id"] in {"ruby-graph-route-path-traversal", "ruby-graph-cross-file-path-traversal"}


@pytest.mark.parametrize(
    "operation",
    [
        'File.rename("/srv/old", params[:path])',
        'File.link("/srv/source", params[:path])',
        'File.symlink(params[:target], "/srv/link")',
        'FileUtils.mv("/srv/old", params[:path])',
        'FileUtils.cp(params[:source], "/srv/destination")',
        'FileUtils.cp_r(params[:source], "/srv/destination")',
        'FileUtils.mkdir_p(params[:path])',
    ],
)
def test_ruby_graph_route_path_flow_checks_file_rename_and_fileutils_paths(tmp_path, operation):
    repo = _ruby_repo(
        tmp_path, f'class Controller\n  def handler\n    {operation}\n  end\nend\n', "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/files"}],
    )

    path_findings = [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert len(path_findings) == 1
    assert path_findings[0]["rule_id"] == "ruby-graph-route-path-traversal"
    assert skipped == []


def test_ruby_graph_route_path_flow_keeps_fileutils_basename_destination_tainted(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    FileUtils.mv("/srv/old", File.basename(params[:path]))\n  end\nend\n',
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/files"}],
    )

    path_findings = [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert len(path_findings) == 1
    assert path_findings[0]["rule_id"] in {"ruby-graph-route-path-traversal", "ruby-graph-cross-file-path-traversal"}
    assert skipped == []


def test_ruby_graph_taint_finds_route_local_template_compilation(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    ERB.new(params[:template])\n  end\nend\n',
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/render"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "ruby-graph-route-template-injection"]
    assert finding["cwe"] == ["CWE-1336"]


def test_ruby_graph_route_local_static_template_stays_quiet(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    ERB.new("Hello, <%= name %>")\n  end\nend\n',
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/render"}],
    )

    assert skipped == []
    assert not any(item["rule_id"] == "ruby-graph-route-template-injection" for item in findings)


def test_ruby_graph_taint_finds_route_local_nokogiri_entity_substitution(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    Nokogiri::XML(params[:xml], nil, nil, Nokogiri::XML::ParseOptions::NOENT)\n  end\nend\n',
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/parse"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "ruby-graph-route-xxe"]
    assert finding["cwe"] == ["CWE-611"]


@pytest.mark.parametrize("expression", [
    'Nokogiri::XML(params[:xml])',
    'Nokogiri::XML(params[:xml], nil, nil, Nokogiri::XML::ParseOptions::NONET)',
])
def test_ruby_graph_route_local_safe_nokogiri_options_stay_quiet(tmp_path, expression):
    repo = _ruby_repo(
        tmp_path,
        f"class Controller\n  def handler\n    {expression}\n  end\nend\n",
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/parse"}],
    )

    assert skipped == []
    assert not any(item["rule_id"] == "ruby-graph-route-xxe" for item in findings)


def test_ruby_graph_taint_finds_route_local_ldap_filter_construction(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    Net::LDAP::Filter.construct("(uid=#{params[:uid]})")\n  end\nend\n',
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/users/search"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "ruby-graph-route-ldap-injection"]
    assert finding["cwe"] == ["CWE-90"]


def test_ruby_graph_route_local_net_ldap_escape_control_stays_quiet(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    Net::LDAP::Filter.construct("(uid=#{Net::LDAP::Filter.escape(params[:uid])})")\n  end\nend\n',
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/users/search"}],
    )

    assert skipped == []
    assert not any(item["rule_id"] == "ruby-graph-route-ldap-injection" for item in findings)


def test_ruby_graph_does_not_trust_unknown_ldap_escape_helper(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    Net::LDAP::Filter.construct("(uid=#{escape_filter(params[:uid])})")\n  end\nend\n',
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/users/search"}],
    )

    assert skipped == []
    assert any(item["rule_id"] == "ruby-graph-route-ldap-injection" for item in findings)


def test_ruby_graph_tracks_cross_file_ldap_filter_flow(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        "class Controller\n  def handler(uid)\n    Search.build(uid)\n  end\nend\n",
        'class Search\n  def self.build(value)\n    Net::LDAP::Filter.construct("(uid=#{value})")\n  end\nend\n',
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/users/{uid}"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "ruby-graph-cross-file-ldap-injection"]
    assert finding["cwe"] == ["CWE-90"]
    assert finding["path"] == "db.rb"
    assert finding["flow_hops"]


def test_ruby_graph_keeps_cross_file_net_ldap_escape_control_quiet(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        "class Controller\n  def handler(uid)\n    Search.build(uid)\n  end\nend\n",
        'class Search\n  def self.build(value)\n    Net::LDAP::Filter.construct("(uid=#{Net::LDAP::Filter.escape(value)})")\n  end\nend\n',
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/users/{uid}"}],
    )

    assert skipped == []
    assert not any(item["rule_id"] == "ruby-graph-cross-file-ldap-injection" for item in findings)


def test_ruby_graph_finds_route_local_xpath_injection(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    document.xpath("//user[@id=#{params[:id]}]")\n  end\nend\n',
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/users"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "ruby-graph-route-xpath-injection"]
    assert finding["cwe"] == ["CWE-643"]


def test_ruby_graph_keeps_xpath_variable_binding_control_quiet(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    document.xpath("//user[@id=$id]", nil, {"id" => params[:id]})\n  end\nend\n',
        "",
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/users"}],
    )

    assert skipped == []
    assert not any(item["rule_id"] == "ruby-graph-route-xpath-injection" for item in findings)


def test_ruby_graph_tracks_cross_file_xpath_injection(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    Search.find(document, params[:id])\n  end\nend\n',
        'class Search\n  def self.find(document, value)\n    document.xpath("//user[@id=#{value}]")\n  end\nend\n',
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/users"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "ruby-graph-cross-file-xpath-injection"]
    assert finding["cwe"] == ["CWE-643"]
    assert finding["path"] == "db.rb"
    assert finding["flow_hops"]


def test_ruby_graph_tracks_cross_file_nokogiri_entity_substitution(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    Parser.load(params[:xml])\n  end\nend\n',
        'class Parser\n  def self.load(xml)\n    Nokogiri::XML(xml, nil, nil, Nokogiri::XML::ParseOptions::NOENT)\n  end\nend\n',
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/parse"}],
    )

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "ruby-graph-cross-file-xxe"]
    assert finding["cwe"] == ["CWE-611"]
    assert finding["path"] == "db.rb"
    assert finding["flow_hops"]


@pytest.mark.parametrize("options", ["", ", nil, nil, Nokogiri::XML::ParseOptions::NONET"])
def test_ruby_graph_cross_file_nokogiri_safe_options_stay_quiet(tmp_path, options):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    Parser.load(params[:xml])\n  end\nend\n',
        f'class Parser\n  def self.load(xml)\n    Nokogiri::XML(xml{options})\n  end\nend\n',
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/parse"}],
    )

    assert skipped == []
    assert not any(item["rule_id"] == "ruby-graph-cross-file-xxe" for item in findings)


def test_ruby_cross_file_xxe_flow_is_mapped_to_cli_dataflow(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    Parser.load(params[:xml])\n  end\nend\n',
        'class Parser\n  def self.load(xml)\n    Nokogiri::XML(xml, nil, nil, Nokogiri::XML::ParseOptions::NOENT)\n  end\nend\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/parse"}],
        repo, build_call_graph(repo, ["ruby"]),
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "ruby-graph-cross-file-xxe"]
    assert finding["cwe"] == ["CWE-611"]
    assert evidence["dataflow_paths"][0]["category"] == "external-input-to-xxe"


def test_ruby_route_local_sql_flow_is_mapped_to_cli_dataflow(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    conn.execute("SELECT * FROM items WHERE id=" + params[:id])\n  end\nend\n',
        "",
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/items/{id}"}],
        repo, build_call_graph(repo, ["ruby"]),
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "ruby-graph-route-sql-injection"]
    assert finding["cwe"] == ["CWE-89"]
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-sql"


def test_ruby_route_local_command_flow_is_mapped_to_cli_dataflow(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    system("tool " + params[:command])\n  end\nend\n',
        "",
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/run/{command}"}],
        repo, build_call_graph(repo, ["ruby"]),
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "ruby-graph-route-command-injection"]
    assert finding["cwe"] == ["CWE-78"]
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-command-injection"


def test_ruby_route_local_ssrf_flow_is_mapped_to_cli_dataflow(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    URI.open(params[:url])\n  end\nend\n',
        "",
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/fetch"}],
        repo, build_call_graph(repo, ["ruby"]),
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "ruby-graph-route-ssrf"]
    assert finding["cwe"] == ["CWE-918"]
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-ssrf"


def test_ruby_route_local_open_redirect_is_mapped_to_cli_dataflow(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    redirect_to(params[:next])\n  end\nend\n',
        "",
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/login"}],
        repo, build_call_graph(repo, ["ruby"]),
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "ruby-graph-route-open-redirect"]
    assert finding["cwe"] == ["CWE-601"]
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-open-redirect"


def test_ruby_route_local_xss_is_mapped_to_cli_dataflow(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    raw(params[:name])\n  end\nend\n',
        "",
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/hello"}],
        repo, build_call_graph(repo, ["ruby"]),
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "ruby-graph-route-reflected-xss"]
    assert finding["cwe"] == ["CWE-79"]
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-xss"


def test_ruby_route_local_path_flow_is_mapped_to_cli_dataflow(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    File.read(params[:path])\n  end\nend\n',
        "",
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/files"}],
        repo, build_call_graph(repo, ["ruby"]),
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "ruby-graph-route-path-traversal"]
    assert finding["cwe"] == ["CWE-22"]
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-path-traversal"


def test_ruby_route_local_template_flow_is_mapped_to_cli_dataflow(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    ERB.new(params[:template])\n  end\nend\n',
        "",
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/render"}],
        repo, build_call_graph(repo, ["ruby"]),
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "ruby-graph-route-template-injection"]
    assert finding["cwe"] == ["CWE-1336"]
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-template-injection"


def test_ruby_route_local_xxe_is_mapped_to_cli_dataflow(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    Nokogiri::XML(params[:xml], nil, nil, Nokogiri::XML::ParseOptions::NOENT)\n  end\nend\n',
        "",
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/parse"}],
        repo, build_call_graph(repo, ["ruby"]),
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "ruby-graph-route-xxe"]
    assert finding["cwe"] == ["CWE-611"]
    assert evidence["dataflow_paths"][0]["category"] == "external-input-to-xxe"


def test_ruby_route_local_ldap_flow_is_mapped_to_cli_dataflow(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    Net::LDAP::Filter.construct("(uid=#{params[:uid]})")\n  end\nend\n',
        "",
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/users/search"}],
        repo, build_call_graph(repo, ["ruby"]),
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "ruby-graph-route-ldap-injection"]
    assert finding["cwe"] == ["CWE-90"]
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-ldap-injection"


def test_ruby_cross_file_ldap_flow_is_mapped_to_cli_dataflow(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        "class Controller\n  def handler(uid)\n    Search.build(uid)\n  end\nend\n",
        'class Search\n  def self.build(value)\n    Net::LDAP::Filter.construct("(uid=#{value})")\n  end\nend\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/users/{uid}"}],
        repo, build_call_graph(repo, ["ruby"]),
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "ruby-graph-cross-file-ldap-injection"]
    assert finding["cwe"] == ["CWE-90"]
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-ldap-injection"


def test_ruby_route_and_cross_file_xpath_flows_map_to_cli_dataflow(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler\n    Search.find(document, params[:id])\n  end\nend\n',
        'class Search\n  def self.find(document, value)\n    document.xpath("//user[@id=#{value}]")\n  end\nend\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/users"}],
        repo, build_call_graph(repo, ["ruby"]),
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "ruby-graph-cross-file-xpath-injection"]
    assert finding["cwe"] == ["CWE-643"]
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-xpath-injection"


def test_ruby_graph_taint_tracks_instance_field_alias_to_sql(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(item_id)\n    Db.run(item_id)\n  end\nend\n',
        'class Db\n  def self.run(value)\n    @query = value\n    conn.execute("SELECT * FROM items WHERE id=" + @query)\n  end\nend\n',
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/items/{item_id}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "ruby-graph-cross-file-sql-injection"
    assert finding["path"] == "db.rb"


def test_ruby_graph_taint_follows_route_parameter_to_cross_file_ssrf(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(url)\n    Fetcher.load(url)\n  end\nend\n',
        'class Fetcher\n  def self.load(url)\n    URI.open(url)\n  end\nend\n',
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "ruby-graph-cross-file-ssrf"
    assert finding["cwe"] == ["CWE-918"]
    assert finding["path"] == "db.rb" and finding["line"] == 3


def test_ruby_graph_taint_follows_route_parameter_to_cross_file_file_read(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(file_name)\n    Storage.read(file_name)\n  end\nend\n',
        'class Storage\n  def self.read(name)\n    File.read(name)\n  end\nend\n',
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/files/{file_name}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "ruby-graph-cross-file-path-traversal"
    assert finding["cwe"] == ["CWE-22"]


@pytest.mark.parametrize(
    ("separator", "root_overwrite", "candidate_overwrite", "expected"),
    [
        ("::File::SEPARATOR", "", "", False),
        ('""', "", "", True),
        ("::File::SEPARATOR", "root = name", "", True),
        ("::File::SEPARATOR", "", "candidate = name", True),
    ],
)
def test_ruby_graph_realpath_prefix_proof_requires_exact_stable_values(
    tmp_path, separator, root_overwrite, candidate_overwrite, expected,
):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(name)\n    root = ::File.realpath("/srv/files")\n'
        f'    {root_overwrite}\n'
        '    candidate = ::File.realpath(::File.join(root, name))\n'
        f'    if candidate.start_with?(root + {separator})\n      {candidate_overwrite}\n'
        '      ::File.read(candidate)\n    end\n  end\nend\n',
        "",
    )
    endpoints = [{"file": "controller.rb", "handler": "Controller.handler", "path": "/files/{name}"}]
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, endpoints, repo, build_call_graph(repo, ["ruby"]),
    )

    path_findings = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-22"]]
    path_flows = [item for item in evidence["dataflow_paths"] if item.get("category") == "request-input-to-path-traversal"]
    assert bool(path_findings) is expected
    assert bool(path_flows) is expected
    assert evidence["tools_skipped"] == []


def test_ruby_cross_file_realpath_prefix_proof_keeps_safe_cli_flow_quiet(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(file_name)\n    Storage.read(file_name)\n  end\nend\n',
        'class Storage\n  def self.read(name)\n'
        '    root = ::File.realpath("/srv/files")\n'
        '    candidate = ::File.realpath(::File.join(root, name))\n'
        '    if candidate.start_with?(root + ::File::SEPARATOR)\n'
        '      ::File.read(candidate)\n    end\n  end\nend\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/files/{file_name}"}],
        repo, build_call_graph(repo, ["ruby"]),
    )

    assert not [item for item in evidence["findings"] if item.get("cwe") == ["CWE-22"]]
    assert not [item for item in evidence["dataflow_paths"] if item.get("category") == "request-input-to-path-traversal"]
    assert evidence["tools_skipped"] == []


def test_ruby_graph_taint_does_not_treat_file_basename_as_safe_containment(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(file_name)\n    Storage.read(file_name)\n  end\nend\n',
        'class Storage\n  def self.read(name)\n    safe = File.basename(name)\n    File.read(safe)\n  end\nend\n',
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/files/{file_name}"}],
    )

    path_findings = [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert len(path_findings) == 1
    assert path_findings[0]["rule_id"] in {"ruby-graph-route-path-traversal", "ruby-graph-cross-file-path-traversal"}
    assert skipped == []


def test_ruby_graph_does_not_trust_custom_basename_as_path_sanitizer(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(file_name)\n    Storage.read(file_name)\n  end\nend\n',
        'class CustomPath\n  def self.basename(value)\n    value\n  end\nend\n'
        'class Storage\n  def self.read(name)\n    safe = CustomPath.basename(name)\n    File.read(safe)\n  end\nend\n',
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/files/{file_name}"}],
    )

    assert skipped == []
    assert [finding["cwe"] for finding in findings] == [["CWE-22"]]


def test_ruby_graph_taint_keeps_cross_file_basename_return_tainted(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(file_name)\n    Storage.read(Storage.safe(file_name))\n  end\nend\n',
        'class Storage\n  def self.safe(name)\n    File.basename(name)\n  end\n'
        '  def self.read(name)\n    File.read(name)\n  end\nend\n',
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/files/{file_name}"}],
    )

    path_findings = [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert len(path_findings) == 1
    assert path_findings[0]["rule_id"] in {"ruby-graph-route-path-traversal", "ruby-graph-cross-file-path-traversal"}
    assert skipped == []


def test_ruby_graph_taint_keeps_fixed_uri_open_quiet(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(url)\n    Fetcher.load(url)\n  end\nend\n',
        'class Fetcher\n  def self.load(_url)\n    URI.open("https://api.example.test/status")\n  end\nend\n',
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/proxy/{url}"}],
    )

    assert findings == []
    assert skipped == []


def test_ruby_graph_taint_keeps_parameterized_query_quiet(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(item_id)\n    Db.run(item_id)\n  end\nend\n',
        'class Db\n  def self.run(value)\n    conn.exec_query("SELECT * FROM items WHERE id = ?", "SQL", [value])\n  end\nend\n',
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/items/{item_id}"}],
    )

    assert findings == []
    assert skipped == []


def test_ruby_graph_taint_follows_route_parameter_to_cross_file_shell_command(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(command)\n    Runner.run(command)\n  end\nend\n',
        'class Runner\n  def self.run(value)\n    system("tool " + value)\n  end\nend\n',
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/run/{command}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "ruby-graph-cross-file-command-injection"
    assert finding["cwe"] == ["CWE-78"]
    assert finding["path"] == "db.rb"


def test_ruby_graph_taint_keeps_separate_command_arguments_quiet(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(command)\n    Runner.run(command)\n  end\nend\n',
        'class Runner\n  def self.run(value)\n    system("tool", value)\n  end\nend\n',
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/run/{command}"}],
    )

    assert findings == []
    assert skipped == []


def test_ruby_graph_taint_keeps_shellwords_escaped_command_quiet(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(command)\n    Runner.run(command)\n  end\nend\n',
        'class Runner\n  def self.run(value)\n    system("tool " + Shellwords.escape(value))\n  end\nend\n',
    )

    findings, skipped = find_ruby_graph_sql_candidates(
        repo, build_call_graph(repo, ["ruby"]),
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/run/{command}"}],
    )

    assert findings == []
    assert skipped == []


def test_ruby_native_graph_command_flow_is_mapped_to_cli_dataflow(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(command)\n    Runner.run(command)\n  end\nend\n',
        'class Runner\n  def self.run(value)\n    system("tool " + value)\n  end\nend\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "controller.rb", "handler": "Controller.handler", "path": "/run/{command}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["ruby"]))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "ruby-graph-cross-file-command-injection"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-command-injection"


def test_ruby_graph_taint_is_integrated_into_route_dataflow(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(item_id)\n    Db.run(item_id)\n  end\nend\n',
        'class Db\n  def self.run(value)\n    conn.execute("SELECT * FROM items WHERE id=" + value)\n  end\nend\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "controller.rb", "handler": "Controller.handler", "path": "/items/{item_id}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["ruby"]))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "ruby-graph-cross-file-sql-injection"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-sql"


def test_ruby_native_path_flow_is_mapped_into_cli_dataflow(tmp_path):
    repo = _ruby_repo(
        tmp_path,
        'class Controller\n  def handler(file_name)\n    Storage.read(file_name)\n  end\nend\n',
        'class Storage\n  def self.read(name)\n    File.read(name)\n  end\nend\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "controller.rb", "handler": "Controller.handler", "path": "/files/{file_name}"}],
        repo, build_call_graph(repo, ["ruby"]),
    )

    assert evidence["findings"][0]["rule_id"] == "ruby-graph-cross-file-path-traversal"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-path-traversal"


def _rust_repo(tmp_path: Path, handler: str, helper: str) -> Path:
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "sample"\nversion = "0.1.0"\nedition = "2021"\n', encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "lib.rs").write_text("pub mod db;\n" + handler, encoding="utf-8")
    (tmp_path / "src" / "db.rs").write_text(helper, encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize(
    ("origin_value", "allow_origin", "credentials", "credentials_receiver", "expected"),
    [
        ('req.headers().get("Origin").unwrap().to_str().unwrap()', '"Access-Control-Allow-Origin"', '"true"', "response", True),
        ('"https://trusted.example"', '"Access-Control-Allow-Origin"', '"true"', "response", False),
        ('req.headers().get("Origin").unwrap().to_str().unwrap()', '"Access-Control-Allow-Origin"', '"false"', "response", False),
        ('req.headers().get("Origin").unwrap().to_str().unwrap()', '"Access-Control-Allow-Origin"', None, "response", False),
        ('req.headers().get("Origin").unwrap().to_str().unwrap()', '"Access-Control-Allow-Origin"', '"true"', "other", False),
        ('req.headers().get("Origin").unwrap().to_str().unwrap()', '"X-Allowed-Origin"', '"true"', "response", False),
    ],
)
def test_rust_native_graph_detects_only_credentialed_cors_origin_reflection(
    tmp_path, origin_value, allow_origin, credentials, credentials_receiver, expected,
):
    handler = (
        "use axum::http::{HeaderName, HeaderValue};\n"
        "pub fn handler(req: Request) -> Response {\n"
        " let mut response = Response::new();\n"
        f" response.headers_mut().insert(HeaderName::from_static({allow_origin}), HeaderValue::from_str({origin_value}).unwrap());\n"
        + (f" {credentials_receiver}.headers_mut().insert(HeaderName::from_static(\"Access-Control-Allow-Credentials\"), HeaderValue::from_static({credentials}));\n" if credentials else "")
        + " response\n}\n"
    )
    repo = _rust_repo(tmp_path, handler, "")

    findings, skipped = find_rust_graph_sql_candidates(
        repo,
        build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/cors", "framework": "axum"}],
    )

    assert skipped == []
    cors = [item for item in findings if item["rule_id"] == "rust-graph-cors-origin-reflection"]
    assert bool(cors) is expected
    if expected:
        assert cors[0]["cwe"] == ["CWE-942"]
        assert cors[0]["flow_hops"] == []


@pytest.mark.parametrize(
    ("initial", "branch"),
    [
        ('req.headers().get("Origin").unwrap().to_str().unwrap().to_string()', '  origin = "https://trusted.example".to_string();\n'),
        ('"https://trusted.example".to_string()', '  origin = req.headers().get("Origin").unwrap().to_str().unwrap().to_string();\n'),
    ],
)
def test_rust_cors_reflection_preserves_origin_alias_across_conditional_writes(tmp_path, initial, branch):
    handler = (
        "use axum::http::{HeaderName, HeaderValue};\n"
        "pub fn handler(req: Request) -> Response {\n"
        " let mut response = Response::new();\n"
        f" let mut origin = {initial};\n"
        " if condition {\n"
        + branch
        + " }\n"
        + ' response.headers_mut().insert(HeaderName::from_static("Access-Control-Allow-Origin"), HeaderValue::from_str(&origin).unwrap());\n'
        + ' response.headers_mut().insert(HeaderName::from_static("Access-Control-Allow-Credentials"), HeaderValue::from_static("true"));\n'
        + " response\n}\n"
    )
    repo = _rust_repo(tmp_path, handler, "")
    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/cors", "framework": "axum"}],
    )
    assert skipped == []
    assert any(item["rule_id"] == "rust-graph-cors-origin-reflection" for item in findings)


@pytest.mark.parametrize(
    "returned_expression,expected",
    [
        ('req.headers().get("Origin").unwrap().to_str().unwrap().to_string()', True),
        ('"https://trusted.example".to_string()', False),
    ],
)
def test_rust_cors_origin_provenance_flows_through_resolved_helper_return(
    tmp_path, returned_expression, expected,
):
    handler = (
        "use axum::http::{HeaderName, HeaderValue};\n"
        "use crate::db;\n"
        "pub fn handler(req: Request) -> Response {\n"
        " let mut response = Response::new();\n"
        " let origin = db::get_origin(&req);\n"
        ' response.headers_mut().insert(HeaderName::from_static("Access-Control-Allow-Origin"), HeaderValue::from_str(&origin).unwrap());\n'
        ' response.headers_mut().insert(HeaderName::from_static("Access-Control-Allow-Credentials"), HeaderValue::from_static("true"));\n'
        " response\n}\n"
    )
    repo = _rust_repo(
        tmp_path, handler,
        "pub fn get_origin(req: &Request) -> String { " + returned_expression + " }\n",
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/cors", "framework": "axum"}],
    )

    assert skipped == []
    assert any(item["rule_id"] == "rust-graph-cors-origin-reflection" for item in findings) is expected


def test_rust_cors_reflection_is_mapped_to_cli_dataflow(tmp_path):
    handler = (
        "use axum::http::{HeaderName, HeaderValue};\n"
        "pub fn handler(req: Request) -> Response {\n"
        " let mut response = Response::new();\n"
        ' response.headers_mut().insert(HeaderName::from_static("Access-Control-Allow-Origin"), HeaderValue::from_str(req.headers().get("Origin").unwrap().to_str().unwrap()).unwrap());\n'
        ' response.headers_mut().insert(HeaderName::from_static("Access-Control-Allow-Credentials"), HeaderValue::from_static("true"));\n'
        " response\n}\n"
    )
    repo = _rust_repo(tmp_path, handler, "")
    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "src/lib.rs", "handler": "handler", "path": "/cors", "framework": "axum"}]

    annotate_route_reachable_findings(
        result, build_module_graph(repo)[0], endpoints, repo, build_call_graph(repo, ["rust"]),
    )

    finding, = [item for item in result["findings"] if item["rule_id"] == "rust-graph-cors-origin-reflection"]
    path, = [item for item in result["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "request-input-to-cors-origin-reflection"
    assert path["source"]["file"] == "src/lib.rs"
    assert path["sink"]["file"] == "src/lib.rs"


def test_rust_graph_taint_keeps_functions_when_macro_syntax_is_unparsed(tmp_path):
    (tmp_path / "lib.rs").write_text(
        "macro_rules! broken { () => { ~~~~~~~~~~~~ }; }\nfn clean() {}\n",
        encoding="utf-8",
    )

    functions, skipped = _rust_functions(tmp_path)

    clean, = [function for items in functions.values() for function in items if function.name == "clean"]
    assert clean.rust_exit_macro_scope_uncertain
    assert skipped == [{
        "path": "lib.rs",
        "line": 1,
        "reason": "Rust macro syntax could not be parsed for graph-taint analysis",
    }]


def test_rust_graph_taint_reports_top_level_syntax_errors_alongside_macro_errors(tmp_path):
    (tmp_path / "lib.rs").write_text(
        "macro_rules! broken { () => { ~~~~~~~~~~~~ }; }\n"
        "struct Broken { field: }\n"
        "fn clean() {}\n",
        encoding="utf-8",
    )

    functions, skipped = _rust_functions(tmp_path)

    clean, = [function for items in functions.values() for function in items if function.name == "clean"]
    assert clean.rust_exit_macro_scope_uncertain
    assert skipped == [
        {
            "path": "lib.rs",
            "line": 1,
            "reason": "Rust macro syntax could not be parsed for graph-taint analysis",
        },
        {
            "path": "lib.rs",
            "line": 2,
            "reason": "Rust syntax outside functions and macros could not be parsed for graph-taint analysis",
        },
    ]


def test_rust_graph_taint_follows_route_parameter_to_html_response_wrapper(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'pub fn handler(name: String) { db::render(name); }\n',
        'use axum::response::Html;\npub fn render(value: String) -> Html<String> { Html(format!("<p>{}</p>", value)) }\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/hello/{name}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "rust-graph-cross-file-reflected-xss"
    assert finding["cwe"] == ["CWE-79"]
    assert finding["path"] == "src/db.rs"


def test_rust_graph_taint_keeps_escaped_html_response_wrapper_quiet(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'pub fn handler(name: String) { db::render(name); }\n',
        'use axum::response::Html;\npub fn render(value: String) -> Html<String> { let safe = html_escape::encode_text(&value); Html(format!("<p>{}</p>", safe)) }\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/hello/{name}"}],
    )

    assert findings == []
    assert skipped == []


def test_rust_graph_taint_uses_unique_html_sanitizer_return_summary(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'pub fn handler(name: &str) { db::render(db::safe(name)); }\n',
        'use axum::response::Html;\npub fn safe(value: &str) -> String { html_escape::encode_text(value) }\n'
        'pub fn render(value: String) -> Html<String> { Html(format!("<p>{}</p>", value)) }\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/hello/{name}"}],
    )

    assert skipped == []
    assert findings == []


def test_rust_graph_taint_keeps_mixed_html_sanitizer_return_tainted(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'pub fn handler(name: &str) { db::render(db::safe(name, true)); }\n',
        'use axum::response::Html;\npub fn safe(value: &str, trusted: bool) -> String { '
        'if trusted { return html_escape::encode_text(value); } value.to_string() }\n'
        'pub fn render(value: String) -> Html<String> { Html(format!("<p>{}</p>", value)) }\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/hello/{name}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "rust-graph-cross-file-reflected-xss"
    assert finding["path"] == "src/db.rs"


def test_rust_graph_taint_follows_route_parameter_to_cross_file_sql(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'pub fn handler(item_id: String) { db::run(item_id); }\n',
        'pub fn run(value: String) { conn.query(&format!("SELECT * FROM items WHERE id = {}", value)); }\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/items/{item_id}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "rust-graph-cross-file-sql-injection"
    assert finding["path"] == "src/db.rs"


def test_rust_graph_tracks_axum_json_document_to_cross_file_mongodb_filter_and_cli(tmp_path):
    repo = _rust_repo(
        tmp_path,
        "use axum::extract::Json;\n"
        "use mongodb::bson::Document;\n"
        "use mongodb::Collection;\n"
        "pub async fn handler(Json(filter): Json<Document>, collection: Collection<Document>) {\n"
        "    db::find(filter, collection).await;\n"
        "}\n",
        "use mongodb::{bson::Document, Collection};\n"
        "pub async fn find(filter: Document, collection: Collection<Document>) {\n"
        "    collection.find(filter).await;\n"
        "}\n",
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "src/lib.rs", "handler": "handler", "path": "/users"}]

    annotate_route_reachable_findings(
        evidence, modules, endpoints, repo, build_call_graph(repo, ["rust"]),
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "rust-graph-cross-file-nosql-injection"]
    assert finding["cwe"] == ["CWE-943"]
    assert finding["path"] == "src/db.rs" and finding["line"] == 3
    path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "request-input-to-nosql-injection"
    assert path["source"]["file"] == "src/lib.rs"
    assert path["sink"]["file"] == "src/db.rs"


@pytest.mark.parametrize(
    ("filter_type", "collection_type", "expected"),
    [
        ("String", "Collection<Document>", False),
        ("Document", "FakeCollection<Document>", False),
    ],
)
def test_rust_graph_keeps_scalar_and_non_mongodb_find_calls_quiet(tmp_path, filter_type, collection_type, expected):
    repo = _rust_repo(
        tmp_path,
        "use axum::extract::Json;\n"
        "use mongodb::bson::Document;\n"
        "use mongodb::Collection;\n"
        f"pub async fn handler(Json(filter): Json<{filter_type}>, collection: {collection_type}) {{\n"
        "    collection.find(filter).await;\n"
        "}\n",
        "",
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/users"}],
    )

    assert skipped == []
    assert bool([item for item in findings if item["cwe"] == ["CWE-943"]]) is expected


def test_rust_graph_taint_tracks_object_field_alias_to_sql(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'pub fn handler(item_id: String) { db::run(item_id); }\n',
        'pub fn run(value: String) { state.query = value; let query = state.query; '
        'conn.query(&format!("SELECT * FROM items WHERE id = {}", query)); }\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/items/{item_id}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "rust-graph-cross-file-sql-injection"
    assert finding["path"] == "src/db.rs"


def test_rust_graph_taint_seeds_axum_extractor_parameter_to_cross_file_sql(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'use axum::extract::Query;\npub async fn handler(Query(query): Query<String>) { db::run(query); }\n',
        'pub fn run(value: String) { conn.query(&format!("SELECT * FROM items WHERE id = {}", value)); }\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/items"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "rust-graph-cross-file-sql-injection"
    assert finding["flow_source"]["file"] == "src/lib.rs"
    assert finding["path"] == "src/db.rs"


def test_rust_graph_taint_does_not_treat_custom_path_type_as_request_input(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'use axum::extract::State;\n'
        'pub struct Path<T>(pub T);\n'
        'pub fn handler(value: Path<String>) { db::run(value.0); }\n',
        'pub fn run(value: String) { conn.query(&format!("SELECT * FROM items WHERE id = {}", value)); }\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/items"}],
    )

    assert findings == []
    assert skipped == []


def test_rust_graph_taint_seeds_actix_path_extractor_parameter(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'use actix_web::web::Path;\n'
        'pub async fn handler(value: Path<String>) { db::run(value.into_inner()); }\n',
        'pub fn run(value: String) { conn.query(&format!("SELECT * FROM items WHERE id = {}", value)); }\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/items/{id}"}],
    )

    finding, = findings
    assert finding["rule_id"] == "rust-graph-cross-file-sql-injection"
    assert skipped == []


def test_rust_graph_taint_seeds_actix_request_object_before_cross_file_helper(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'use actix_web::HttpRequest;\npub async fn handler(request: HttpRequest) { db::run(request); }\n',
        'use actix_web::HttpRequest;\n'
        'pub fn run(req: HttpRequest) { conn.query(&format!("SELECT * FROM items WHERE id = {}", req.query_string())); }\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/items", "framework": "actix"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "rust-graph-cross-file-sql-injection"
    assert finding["flow_source"]["file"] == "src/lib.rs"
    assert finding["path"] == "src/db.rs"


def test_rust_graph_taint_does_not_seed_actix_response_object(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'use actix_web::HttpResponse;\npub async fn handler(response: HttpResponse) { db::run(response); }\n',
        'use actix_web::HttpResponse;\n'
        'pub fn run(response: HttpResponse) { conn.query(&format!("SELECT * FROM items WHERE id = {}", response.status())); }\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/items", "framework": "actix"}],
    )

    assert findings == []
    assert skipped == []


@pytest.mark.parametrize("handler,tainted", [
    (
        'use axum::{extract::Query, routing::get};\n'
        'pub fn handler(Query(value): Query<String>) { db::run(value); }\n',
        True,
    ),
    (
        'use axum::{\n    extract::{\n        Path, // id\n        State,\n    },\n    Router,\n};\n'
        'pub fn handler(Path(value): Path<String>) { db::run(value); }\n',
        True,
    ),
    ('use axum::extract::*;\npub fn handler(Query(value): Query<String>) { db::run(value); }\n', True),
    (
        'use actix_web::{web::Query, App};\n'
        'pub async fn handler(value: Query<String>) { db::run(value.into_inner()); }\n',
        True,
    ),
    (
        'use actix_web::{get, web, App};\n'
        'pub async fn handler(value: web::Path<String>) { db::run(value.into_inner()); }\n',
        True,
    ),
    (
        'use actix_web::{get, web, App};\npub struct Path<T>(pub T);\n'
        'pub async fn handler(value: Path<String>) { db::run(value.0); }\n',
        False,
    ),
    (
        'use axum::{extract::State, Router};\npub struct Path<T>(pub T);\n'
        'pub fn handler(value: Path<String>) { db::run(value.0); }\n',
        False,
    ),
    (
        'use axum::extract::Path as RoutePath;\npub struct Path<T>(pub T);\n'
        'pub fn handler(value: Path<String>) { db::run(value.0); }\n',
        False,
    ),
    (
        'use actix_web::web::Path as RoutePath;\npub struct Path<T>(pub T);\n'
        'pub async fn handler(value: Path<String>) { db::run(value.0); }\n',
        False,
    ),
    (
        'use axum::extract::Path as RoutePath;\n'
        'pub fn handler(RoutePath(value): RoutePath<String>) { db::run(value); }\n',
        True,
    ),
    (
        'use axum::extract::Query;\npub struct Path<T>(pub T);\n'
        'pub fn handler(value: Path<String>) { db::run(value.0); }\n',
        False,
    ),
    (
        '// use axum::extract::Query;\npub struct Query<T>(pub T);\n'
        'pub fn handler(value: Query<String>) { db::run(value.0); }\n',
        False,
    ),
])
def test_rust_graph_taint_reads_grouped_and_glob_extractor_imports(tmp_path, handler, tainted):
    repo = _rust_repo(
        tmp_path, handler,
        'pub fn run(value: String) { conn.query(&format!("SELECT * FROM items WHERE id = {}", value)); }\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/items/{id}"}],
    )

    assert [item["rule_id"] for item in findings] == (["rust-graph-cross-file-sql-injection"] if tainted else [])
    assert skipped == []


def test_rust_graph_taint_follows_route_parameter_to_cross_file_ssrf(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'pub fn handler(url: String) { db::fetch(url); }\n',
        'pub async fn fetch(url: String) { reqwest::get(url).await; }\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "rust-graph-cross-file-ssrf"
    assert finding["cwe"] == ["CWE-918"]
    assert finding["path"] == "src/db.rs" and finding["line"] == 1


def test_rust_graph_taint_follows_route_parameter_to_cross_file_file_read(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'pub fn handler(file_name: String) { db::read_file(file_name); }\n',
        'pub fn read_file(name: String) { std::fs::read_to_string(name); }\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/files/{file_name}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "rust-graph-cross-file-path-traversal"
    assert finding["cwe"] == ["CWE-22"]


def test_rust_graph_taint_keeps_file_name_control_remains_tainted(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'pub fn handler(file_name: String) { db::read_file(file_name); }\n',
        'pub fn read_file(name: String) { let safe = std::path::Path::new(&name).file_name(); std::fs::read_to_string(safe.unwrap()); }\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/files/{file_name}"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def test_rust_graph_does_not_trust_custom_file_name_as_path_sanitizer(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'pub fn handler(file_name: String) { db::read_file(file_name); }\n',
        'pub struct FakePath;\n'
        'impl FakePath { pub fn file_name(value: String) -> String { value } }\n'
        'pub fn read_file(name: String) { let safe = FakePath::file_name(name); std::fs::read_to_string(safe); }\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/files/{file_name}"}],
    )

    assert skipped == []
    assert [finding["cwe"] for finding in findings] == [["CWE-22"]]


def test_rust_graph_taint_keeps_fixed_outbound_url_quiet(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'pub fn handler(url: String) { db::fetch(url); }\n',
        'pub async fn fetch(_url: String) { reqwest::get("https://api.example.test/status").await; }\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/proxy/{url}"}],
    )

    assert findings == []
    assert skipped == []


def test_rust_graph_taint_keeps_bound_sql_query_quiet(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'pub fn handler(item_id: String) { db::run(item_id); }\n',
        'pub fn run(value: String) { conn.query("SELECT * FROM items WHERE id = ?").bind(value); }\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/items/{item_id}"}],
    )

    assert findings == []
    assert skipped == []


@pytest.mark.parametrize(
    ("shell", "flag", "args_api"),
    [
        ("sh", "-c", False),
        ("zsh", "-c", False),
        ("cmd", "/c", False),
        ("powershell", "-Command", False),
        ("pwsh", "-Command", True),
    ],
)
def test_rust_graph_taint_follows_route_parameter_to_cross_file_shell_command(
    tmp_path, shell, flag, args_api,
):
    invocation = (
        f'Command::new("{shell}").args(["{flag}", value]).status()'
        if args_api
        else f'Command::new("{shell}").arg("{flag}").arg(value).status()'
    )
    repo = _rust_repo(
        tmp_path,
        'pub fn handler(command: String) { db::run(command); }\n',
        f'use std::process::Command;\npub fn run(value: String) {{ {invocation}; }}\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/run/{command}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "rust-graph-cross-file-command-injection"
    assert finding["cwe"] == ["CWE-78"]
    assert finding["path"] == "src/db.rs" and finding["line"] == 2


def test_rust_graph_taint_keeps_direct_process_arguments_quiet(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'pub fn handler(command: String) { db::run(command); }\n',
        'use std::process::Command;\npub fn run(value: String) { Command::new("tool").arg(value).status(); }\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/run/{command}"}],
    )

    assert findings == []
    assert skipped == []


def test_rust_native_graph_command_flow_is_mapped_to_cli_dataflow(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'pub fn handler(command: String) { db::run(command); }\n',
        'use std::process::Command;\npub fn run(value: String) { Command::new("sh").arg("-c").arg(value).status(); }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "src/lib.rs", "handler": "handler", "path": "/run/{command}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["rust"]))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "rust-graph-cross-file-command-injection"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-command-injection"


def test_rust_graph_reports_route_local_shell_command_and_keeps_fixed_shell_quiet(tmp_path):
    for case_name, command, expected in (
        ("unsafe", 'Command::new("sh").arg("-c").arg(command).status();', True),
        ("fixed", 'Command::new("sh").arg("-c").arg("echo fixed").status();', False),
    ):
        repo = tmp_path / case_name
        repo.mkdir()
        (repo / "src").mkdir()
        (repo / "Cargo.toml").write_text('[package]\nname = "app"\nversion = "0.1.0"\n', encoding="utf-8")
        (repo / "src" / "lib.rs").write_text(
            'use std::process::Command;\npub fn handler(command: String) { ' + command + ' }\n',
            encoding="utf-8",
        )
        endpoint = {"file": "src/lib.rs", "handler": "handler", "path": "/run/{command}"}
        modules, _graph, _warnings = build_module_graph(repo)
        evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

        annotate_route_reachable_findings(
            evidence, modules, [endpoint], repo, build_call_graph(repo, ["rust"]),
        )

        matches = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-78"]]
        assert bool(matches) is expected
        if expected:
            assert matches[0]["rule_id"] == "rust-graph-route-command-injection"
            assert evidence["dataflow_paths"][0]["category"] == "request-input-to-command-injection"


def test_kotlin_graph_reports_route_local_shell_command_and_keeps_fixed_shell_quiet(tmp_path):
    for case_name, command, expected in (
        ("unsafe", 'ProcessBuilder("sh", "-c", command).start()', True),
        ("fixed", 'ProcessBuilder("sh", "-c", "echo fixed").start()', False),
    ):
        repo = tmp_path / case_name
        repo.mkdir()
        (repo / "Controller.kt").write_text(
            'class Controller { fun handler(command: String) { ' + command + ' } }\n',
            encoding="utf-8",
        )
        endpoint = {"file": "Controller.kt", "handler": "Controller.handler", "path": "/run/{command}"}
        modules, _graph, _warnings = build_module_graph(repo)
        evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

        annotate_route_reachable_findings(
            evidence, modules, [endpoint], repo, build_call_graph(repo, ["kotlin"]),
        )

        matches = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-78"]]
        assert bool(matches) is expected
        if expected:
            assert matches[0]["rule_id"] == "kotlin-graph-route-command-injection"
            assert evidence["dataflow_paths"][0]["category"] == "request-input-to-command-injection"


@pytest.mark.parametrize(
    ("language", "file_name", "handler", "unsafe", "fixed"),
    [
        (
            "python", "app.py", "handler",
            "import os\ndef handler(command):\n    os.system(command)\n",
            'import os\ndef handler(command):\n    os.system("echo fixed")\n',
        ),
        (
            "javascript", "app.js", "handler",
            'import child_process from "child_process";\nfunction handler(command) { child_process.exec(command); }\n',
            'import child_process from "child_process";\nfunction handler(command) { child_process.exec("echo fixed"); }\n',
        ),
        (
            "go", "api.go", "Handler",
            'package app\nimport "os/exec"\nfunc Handler(command string) { exec.Command("sh", "-c", command).Run() }\n',
            'package app\nimport "os/exec"\nfunc Handler(command string) { exec.Command("sh", "-c", "echo fixed").Run() }\n',
        ),
        (
            "java", "Controller.java", "Controller.handler",
            'class Controller { void handler(String command) { new ProcessBuilder("sh", "-c", command).start(); } }\n',
            'class Controller { void handler(String command) { new ProcessBuilder("sh", "-c", "echo fixed").start(); } }\n',
        ),
        (
            "php", "Controller.php", "handler",
            '<?php function handler($command) { shell_exec($command); }\n',
            '<?php function handler($command) { shell_exec("echo fixed"); }\n',
        ),
        (
            "csharp", "Controller.cs", "Controller.handler",
            'using System.Diagnostics; class Controller { public void handler(string command) { Process.Start("cmd.exe", "/c " + command); } }\n',
            'using System.Diagnostics; class Controller { public void handler(string command) { Process.Start("cmd.exe", "/c echo fixed"); } }\n',
        ),
        (
            "swift", "Controller.swift", "Controller.handler",
            'import Vapor\nstruct Controller { func handler(req: Request, command: String) { system(command) } }\n',
            'import Vapor\nstruct Controller { func handler(req: Request, command: String) { system("echo fixed") } }\n',
        ),
    ],
)
def test_native_graph_reports_route_local_shell_flows_and_keeps_fixed_commands_quiet(
    tmp_path, language, file_name, handler, unsafe, fixed,
):
    for case_name, source, expected in (("unsafe", unsafe, True), ("fixed", fixed, False)):
        repo = tmp_path / case_name
        repo.mkdir()
        (repo / file_name).write_text(source, encoding="utf-8")
        if language == "go":
            (repo / "go.mod").write_text("module example.test/app\n\ngo 1.22\n", encoding="utf-8")
        endpoint = {"file": file_name, "handler": handler, "path": "/run/{command}"}
        modules, _graph, _warnings = build_module_graph(repo)
        evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

        annotate_route_reachable_findings(
            evidence, modules, [endpoint], repo, build_call_graph(repo, [language]),
        )

        matches = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-78"]]
        assert bool(matches) is expected, (language, case_name, matches)
        if expected:
            assert matches[0]["rule_id"] == f"{language}-graph-route-command-injection"
            assert evidence["dataflow_paths"][0]["category"] == "request-input-to-command-injection"


def test_rust_graph_taint_resolves_impl_method_as_route_handler(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'pub struct Controller;\nimpl Controller { pub fn handler(item_id: String) { db::run(item_id); } }\n',
        'pub fn run(value: String) { conn.query(&format!("SELECT * FROM items WHERE id = {}", value)); }\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "Controller::handler", "path": "/items/{item_id}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["path"] == "src/db.rs"


def test_rust_graph_taint_keeps_cross_file_file_name_return_remains_tainted(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'pub fn handler(file_name: String) { db::read_file(db::safe_name(file_name)); }\n',
        'pub fn safe_name(name: String) -> String { std::path::Path::new(&name).file_name().unwrap_or_default().to_string_lossy().into_owned() }\n'
        'pub fn read_file(name: String) { std::fs::read_to_string(name); }\n',
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/files/{file_name}"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def test_rust_graph_taint_is_integrated_into_route_dataflow(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'pub fn handler(item_id: String) { db::run(item_id); }\n',
        'pub fn run(value: String) { conn.query(&format!("SELECT * FROM items WHERE id = {}", value)); }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "src/lib.rs", "handler": "handler", "path": "/items/{item_id}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["rust"]))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "rust-graph-cross-file-sql-injection"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-sql"


def test_rust_graph_xss_is_integrated_into_route_dataflow(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'pub fn handler(name: String) { db::render(name); }\n',
        'use axum::response::Html;\npub fn render(value: String) -> Html<String> { Html(format!("<p>{}</p>", value)) }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "src/lib.rs", "handler": "handler", "path": "/hello/{name}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["rust"]))

    assert evidence["findings"][0]["rule_id"] == "rust-graph-cross-file-reflected-xss"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-xss"


def test_rust_native_path_flow_is_mapped_into_cli_dataflow(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'pub fn handler(file_name: String) { db::read_file(file_name); }\n',
        'pub fn read_file(name: String) { std::fs::read_to_string(name); }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "src/lib.rs", "handler": "handler", "path": "/files/{file_name}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["rust"]))

    assert evidence["findings"][0]["rule_id"] == "rust-graph-cross-file-path-traversal"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-path-traversal"


def test_rust_route_local_path_flow_and_file_name_candidate(tmp_path):
    repo = _rust_repo(
        tmp_path, 'pub fn handler(file_name: String) { std::fs::read_to_string(file_name); }\n', "",
    )
    endpoints = [{"file": "src/lib.rs", "handler": "handler", "path": "/files/{file_name}"}]
    findings, skipped = find_rust_graph_sql_candidates(repo, build_call_graph(repo, ["rust"]), endpoints)

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "rust-graph-route-path-traversal"
    assert finding["cwe"] == ["CWE-22"]
    _assert_route_local_path_dataflow(repo, "rust", endpoints[0], "rust-graph-route-path-traversal")

    safe_root = tmp_path / "safe"
    safe_root.mkdir()
    safe_repo = _rust_repo(
        safe_root, 'pub fn handler(file_name: String) { let safe = std::path::Path::new(&file_name).file_name(); std::fs::read_to_string(safe.unwrap()); }\n', "",
    )
    safe_findings, safe_skipped = find_rust_graph_sql_candidates(
        safe_repo, build_call_graph(safe_repo, ["rust"]), endpoints,
    )
    assert _assert_path_traversal_candidate(safe_findings)
    assert safe_skipped == []


@pytest.mark.parametrize(
    "operation",
    [
        'std::fs::rename("/srv/old", file_name);',
        'std::fs::copy(file_name, "/srv/destination");',
        'std::fs::hard_link("/srv/source", file_name);',
    ],
)
def test_rust_graph_path_flow_checks_both_paths_in_filesystem_operations(tmp_path, operation):
    repo = _rust_repo(
        tmp_path, f'pub fn handler(file_name: String) {{ {operation} }}\n', "",
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/files/{file_name}"}],
    )

    path_findings = [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert len(path_findings) == 1
    assert path_findings[0]["rule_id"] == "rust-graph-route-path-traversal"
    assert skipped == []


def test_rust_graph_path_flow_keeps_renamed_file_name_destination_remains_tainted(tmp_path):
    repo = _rust_repo(
        tmp_path,
        'use std::path::Path;\n'
        'pub fn handler(file_name: String) { let safe = Path::new(&file_name).file_name(); '
        'std::fs::rename("/srv/old", safe.unwrap()); }\n',
        "",
    )

    findings, skipped = find_rust_graph_sql_candidates(
        repo, build_call_graph(repo, ["rust"]),
        [{"file": "src/lib.rs", "handler": "handler", "path": "/files/{file_name}"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def _kotlin_repo(tmp_path: Path, handler: str, helper: str) -> Path:
    (tmp_path / "Controller.kt").write_text(handler, encoding="utf-8")
    (tmp_path / "Db.kt").write_text(helper, encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize(
    ("external_entities", "dtd", "expected"),
    [("true", "true", True), ("false", "true", False), ("true", "false", False)],
)
def test_kotlin_graph_traces_route_xml_to_entity_enabled_stax_reader(
    tmp_path, external_entities, dtd, expected,
):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(xml: String) { XmlParser.parse(xml) } }\n',
        "import javax.xml.stream.XMLInputFactory\n"
        "object XmlParser { fun parse(xml: String) {\n"
        "  val factory = XMLInputFactory.newFactory()\n"
        f"  factory.setProperty(XMLInputFactory.IS_SUPPORTING_EXTERNAL_ENTITIES, {external_entities})\n"
        f"  factory.setProperty(XMLInputFactory.SUPPORT_DTD, {dtd})\n"
        "  factory.createXMLStreamReader(xml)\n"
        "} }\n",
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/xml/{xml}"}],
    )

    xxe = [item for item in findings if item["cwe"] == ["CWE-611"]]
    assert bool(xxe) is expected
    assert skipped == []
    if expected:
        assert xxe[0]["rule_id"] == "kotlin-graph-cross-file-xxe"
        evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
        endpoints = [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/xml/{xml}"}]
        annotate_route_reachable_findings(
            evidence, build_module_graph(repo)[0], endpoints, repo, build_call_graph(repo, ["kotlin"]),
        )
        path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == xxe[0]["rule_id"]]
        assert path["category"] == "external-input-to-xxe"


def test_kotlin_graph_taint_follows_route_parameter_to_cross_file_webview_html(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(value: String) { Db.render(value) } }\n',
        'object Db { fun render(value: String) { webView.loadData(value, "text/html", "UTF-8") } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/render/{value}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "kotlin-graph-cross-file-reflected-xss"
    assert finding["cwe"] == ["CWE-79"]
    assert finding["path"] == "Db.kt"


@pytest.mark.parametrize(
    ("origin_value", "credentials", "include_credentials", "expected"),
    [
        ('call.request.headers["Origin"]', '"true"', True, True),
        ('call.request.headers["Origin"]', "true", True, True),
        ('"https://trusted.example"', '"true"', True, False),
        ('call.request.queryParameters["origin"]', '"true"', True, False),
        ('call.request.headers["Origin"]', '"false"', True, False),
        ('call.request.headers["Origin"]', '"true"', False, False),
    ],
)
def test_kotlin_native_graph_detects_only_credentialed_cors_origin_reflection(
    tmp_path, origin_value, credentials, include_credentials, expected,
):
    handler = (
        "class Controller {\n"
        "  fun handler(call: ApplicationCall) {\n"
        f'    call.response.header("Access-Control-Allow-Origin", {origin_value})\n'
        + (f'    call.response.header("Access-Control-Allow-Credentials", {credentials})\n' if include_credentials else "")
        + "  }\n}"
    )
    repo = _kotlin_repo(tmp_path, handler, "object Db {}\n")

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/cors", "framework": "ktor"}],
    )

    assert skipped == []
    cors = [item for item in findings if item["rule_id"] == "kotlin-graph-cors-origin-reflection"]
    assert bool(cors) is expected
    if expected:
        assert cors[0]["cwe"] == ["CWE-942"]
        assert cors[0]["flow_hops"] == []


@pytest.mark.parametrize(
    ("initial", "branch"),
    [
        ('call.request.headers["Origin"]', '        origin = "https://trusted.example"\n'),
        ('"https://trusted.example"', '        origin = call.request.headers["Origin"]\n'),
    ],
)
def test_kotlin_cors_reflection_preserves_origin_alias_across_conditional_writes(tmp_path, initial, branch):
    repo = _kotlin_repo(
        tmp_path,
        "class Controller {\n"
        "  fun handler(call: ApplicationCall) {\n"
        f"    var origin = {initial}\n"
        "    if (condition) {\n"
        + branch
        + "    }\n"
        + '    call.response.header("Access-Control-Allow-Origin", origin)\n'
        + '    call.response.header("Access-Control-Allow-Credentials", "true")\n'
        + "  }\n}",
        "object Db {}\n",
    )
    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/cors", "framework": "ktor"}],
    )
    assert skipped == []
    assert any(item["rule_id"] == "kotlin-graph-cors-origin-reflection" for item in findings)


def test_kotlin_cors_candidate_requires_credentials_on_same_response(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        "class Controller {\n"
        "  fun handler(call: ApplicationCall, other: ApplicationCall) {\n"
        '    call.response.header("Access-Control-Allow-Origin", call.request.headers["Origin"])\n'
        '    other.response.header("Access-Control-Allow-Credentials", "true")\n'
        "  }\n}",
        "object Db {}\n",
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/cors", "framework": "ktor"}],
    )

    assert skipped == []
    assert not any(item["rule_id"] == "kotlin-graph-cors-origin-reflection" for item in findings)


@pytest.mark.parametrize(
    "origin_expression,expected",
    [
        ('call.request.headers["Origin"]', True),
        ('call.request.queryParameters["origin"]', False),
    ],
)
def test_kotlin_cors_origin_provenance_flows_through_resolved_helper_return(
    tmp_path, origin_expression, expected,
):
    repo = _kotlin_repo(
        tmp_path,
        "class Controller {\n"
        "  fun handler(call: ApplicationCall) {\n"
        "    val origin = Origin.get(call)\n"
        '    call.response.header("Access-Control-Allow-Origin", origin)\n'
        '    call.response.header("Access-Control-Allow-Credentials", "true")\n'
        "  }\n}",
        "object Origin {\n"
        "  fun get(call: ApplicationCall): String? { return " + origin_expression + " }\n"
        "}\n",
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/cors", "framework": "ktor"}],
    )

    assert skipped == []
    assert any(item["rule_id"] == "kotlin-graph-cors-origin-reflection" for item in findings) is expected


def test_kotlin_cors_reflection_is_mapped_to_cli_dataflow(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        "class Controller {\n"
        "  fun handler(call: ApplicationCall) {\n"
        '    call.response.header("Access-Control-Allow-Origin", call.request.headers["Origin"])\n'
        '    call.response.header("Access-Control-Allow-Credentials", "true")\n'
        "  }\n}",
        "object Db {}\n",
    )
    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/cors", "framework": "ktor"}]

    annotate_route_reachable_findings(
        result, build_module_graph(repo)[0], endpoints, repo, build_call_graph(repo, ["kotlin"]),
    )

    finding, = [item for item in result["findings"] if item["rule_id"] == "kotlin-graph-cors-origin-reflection"]
    path, = [item for item in result["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "request-input-to-cors-origin-reflection"
    assert path["source"]["file"] == "Controller.kt"
    assert path["sink"]["file"] == "Controller.kt"


def test_kotlin_graph_taint_keeps_jsoup_clean_webview_html_quiet(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(value: String) { Db.render(value) } }\n',
        'object Db { fun render(value: String) { val safe = Jsoup.clean(value, Safelist.basic()); webView.loadData(safe, "text/html", "UTF-8") } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/render/{value}"}],
    )

    assert findings == []
    assert skipped == []


def test_kotlin_graph_taint_uses_unique_html_sanitizer_return_summary(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(value: String) { Db.render(Db.safe(value)) } }\n',
        'object Db { fun safe(value: String): String = Jsoup.clean(value, Safelist.basic())\n'
        'fun render(value: String) { webView.loadData(value, "text/html", "UTF-8") } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/render/{value}"}],
    )

    assert skipped == []
    assert findings == []


def test_kotlin_graph_taint_keeps_mixed_html_sanitizer_return_tainted(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(value: String) { Db.render(Db.safe(value, true)) } }\n',
        'object Db { fun safe(value: String, trusted: Boolean): String { '
        'if (trusted) return Jsoup.clean(value, Safelist.basic()); return value }\n'
        'fun render(value: String) { webView.loadData(value, "text/html", "UTF-8") } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/render/{value}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "kotlin-graph-cross-file-reflected-xss"
    assert finding["path"] == "Db.kt"


def test_kotlin_graph_taint_follows_route_parameter_to_cross_file_sql(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(itemId: String) { Db.run(itemId) } }\n',
        'object Db { fun run(value: String) { database.execSQL("SELECT * FROM items WHERE id=" + value) } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/items/{itemId}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "kotlin-graph-cross-file-sql-injection"
    assert finding["path"] == "Db.kt"


def test_kotlin_graph_taint_seeds_spring_request_object_before_cross_file_helper(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(request: javax.servlet.http.HttpServletRequest) { Db.run(request) } }\n',
        'object Db { fun run(req: javax.servlet.http.HttpServletRequest) { '
        'database.execSQL("SELECT * FROM items WHERE id=" + req.getParameter("id")) } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/items", "framework": "spring_boot"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "kotlin-graph-cross-file-sql-injection"
    assert finding["flow_source"]["file"] == "Controller.kt"
    assert finding["path"] == "Db.kt"


def test_kotlin_graph_taint_does_not_seed_spring_response_object(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(response: javax.servlet.http.HttpServletResponse) { Db.run(response) } }\n',
        'object Db { fun run(response: javax.servlet.http.HttpServletResponse) { '
        'database.execSQL("SELECT * FROM items WHERE id=" + response.getHeader("X-Id")) } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/items", "framework": "spring_boot"}],
    )

    assert findings == []
    assert skipped == []


def test_kotlin_graph_taint_uses_named_argument_binding_for_sql(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(itemId: String) { Db.run(value = itemId, table = "Items") } }\n',
        'object Db { fun run(table: String, value: String) { database.execSQL("SELECT * FROM Items WHERE id=" + value) } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/items/{itemId}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "kotlin-graph-cross-file-sql-injection"


def test_kotlin_graph_taint_keeps_named_argument_sql_control_quiet(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(itemId: String) { Db.run(value = "fixed", table = itemId) } }\n',
        'object Db { fun run(table: String, value: String) { database.execSQL("SELECT * FROM Items WHERE id=" + value) } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/items/{itemId}"}],
    )

    assert skipped == []
    assert findings == []


def test_kotlin_graph_taint_tracks_object_field_alias_to_sql(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(itemId: String) { Db.run(itemId) } }\n',
        'object Db { fun run(value: String) { state.query = value; database.execSQL("SELECT * FROM items WHERE id=" + state.query) } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/items/{itemId}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "kotlin-graph-cross-file-sql-injection"
    assert finding["path"] == "Db.kt"


def test_kotlin_graph_taint_follows_route_parameter_to_cross_file_ssrf(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(url: String) { Db.fetch(url) } }\n',
        'object Db { suspend fun fetch(url: String) { client.get(url) } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "kotlin-graph-cross-file-ssrf"
    assert finding["cwe"] == ["CWE-918"]
    assert finding["path"] == "Db.kt"


def test_kotlin_graph_taint_follows_route_parameter_to_cross_file_file_read(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(fileName: String) { Db.read(fileName) } }\n',
        'object Db { fun read(name: String) { java.io.File(name).readText() } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/files/{fileName}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "kotlin-graph-cross-file-path-traversal"
    assert finding["cwe"] == ["CWE-22"]


def test_kotlin_graph_taint_keeps_file_name_control_remains_tainted(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(fileName: String) { Db.read(fileName) } }\n',
        'object Db { fun read(name: String) { val safe = java.io.File(name).name; java.io.File(safe).readText() } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/files/{fileName}"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def test_kotlin_graph_does_not_trust_custom_name_property_as_path_sanitizer(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(fileName: String) { Db.read(fileName) } }\n',
        'class FakePath(val name: String)\n'
        'object Db { fun read(name: String) { val fake = FakePath(name); val safe = fake.name; '
        'java.io.File(safe).readText() } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/files/{fileName}"}],
    )

    assert skipped == []
    assert [finding["cwe"] for finding in findings] == [["CWE-22"]]


def test_kotlin_graph_taint_keeps_cross_file_file_name_return_control_quiet(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(fileName: String) { Db.read(Db.safe(fileName)) } }\n',
        'object Db { fun safe(name: String): String { return java.io.File(name).name } '
        'fun read(name: String) { java.io.File(name).readText() } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/files/{fileName}"}],
    )

    assert findings == []
    assert skipped == []


def test_kotlin_file_name_is_not_a_path_sanitizer():
    assert not _kotlin_is_path_sanitizer(None, b"File(name).name")


def test_kotlin_graph_taint_keeps_fixed_outbound_url_quiet(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(url: String) { Db.fetch(url) } }\n',
        'object Db { suspend fun fetch(_url: String) { client.get("https://api.example.test/status") } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/proxy/{url}"}],
    )

    assert findings == []
    assert skipped == []


def test_kotlin_graph_taint_keeps_bound_raw_query_quiet(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(itemId: String) { Db.run(itemId) } }\n',
        'object Db { fun run(value: String) { database.rawQuery("SELECT * FROM items WHERE id = ?", arrayOf(value)) } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/items/{itemId}"}],
    )

    assert findings == []
    assert skipped == []


def test_kotlin_graph_taint_follows_route_parameter_to_cross_file_shell_command(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(command: String) { Runner.run(command) } }\n',
        'object Runner { fun run(value: String) { ProcessBuilder("sh", "-c", value).start() } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/run/{command}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "kotlin-graph-cross-file-command-injection"
    assert finding["cwe"] == ["CWE-78"]
    assert finding["path"] == "Db.kt"


def test_kotlin_graph_taint_keeps_direct_process_arguments_quiet(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(command: String) { Runner.run(command) } }\n',
        'object Runner { fun run(value: String) { ProcessBuilder("tool", value).start() } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/run/{command}"}],
    )

    assert findings == []
    assert skipped == []


def test_kotlin_native_graph_command_flow_is_mapped_to_cli_dataflow(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(command: String) { Runner.run(command) } }\n',
        'object Runner { fun run(value: String) { ProcessBuilder("sh", "-c", value).start() } }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/run/{command}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["kotlin"]))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "kotlin-graph-cross-file-command-injection"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-command-injection"


def test_kotlin_graph_taint_is_integrated_into_route_dataflow(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(itemId: String) { Db.run(itemId) } }\n',
        'object Db { fun run(value: String) { database.execSQL("SELECT * FROM items WHERE id=" + value) } }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/items/{itemId}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["kotlin"]))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "kotlin-graph-cross-file-sql-injection"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-sql"


def test_kotlin_graph_follows_route_input_to_cross_file_jndi_lookup_and_cli_flow(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(name: String) { Registry.resolve(name) } }\n',
        'object Registry { fun resolve(name: String) { val ctx: javax.naming.Context = TODO(); ctx.lookup(name) } }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/lookup/{name}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["kotlin"]))

    finding, = [item for item in evidence["findings"] if item["cwe"] == ["CWE-90"]]
    assert finding["rule_id"] == "kotlin-graph-cross-file-jndi-injection"
    assert finding["path"] == "Db.kt"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-jndi-injection"


def test_kotlin_graph_follows_route_input_to_static_jndi_do_lookup(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(name: String) { Registry.resolve(name) } }\n',
        'object Registry { fun resolve(name: String) { javax.naming.InitialContext.doLookup(name) } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/lookup/{name}"}],
    )

    finding, = [item for item in findings if item.get("cwe") == ["CWE-90"]]
    assert finding["rule_id"] == "kotlin-graph-cross-file-jndi-injection"
    assert finding["path"] == "Db.kt"
    assert skipped == []


def test_kotlin_graph_follows_route_input_to_cross_file_ldap_filter(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(name: String) { Registry.search(name) } }\n',
        'object Registry { fun search(name: String) { val ctx: javax.naming.directory.DirContext = TODO(); ctx.search("", "(&(cn=$name))", TODO()) } }\n',
    )

    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    modules, _graph, _warnings = build_module_graph(repo)
    endpoints = [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/lookup/{name}"}]
    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["kotlin"]))

    finding, = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-90"]]
    assert finding["rule_id"] == "kotlin-graph-cross-file-ldap-injection"
    assert "LDAP search filter" in finding["message"]
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-ldap-injection"


def test_kotlin_graph_keeps_sanitized_ldap_filter_alias_quiet(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(name: String) { Registry.search(name) } }\n',
        'object Registry { fun search(name: String) { val safe = LdapEncoder.filterEncode(name); val ctx: javax.naming.directory.DirContext = TODO(); ctx.search("", "(&(cn=$safe))", TODO()) } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/lookup/{name}"}],
    )

    assert not any(finding.get("rule_id") == "kotlin-graph-cross-file-ldap-injection" for finding in findings)
    assert skipped == []


def test_kotlin_graph_tracks_structured_request_body_to_cross_file_mongodb_filter(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { suspend fun handler(call: ApplicationCall) { val filter = call.receive<Map<String, Any>>(); Database.find(filter) } }\n',
        'object Database { fun find(query: Map<String, Any>) { val collection: com.mongodb.client.MongoCollection<Document> = TODO(); collection.find(query) } }\n',
    )

    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    modules, _graph, _warnings = build_module_graph(repo)
    endpoints = [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/search"}]
    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["kotlin"]))

    finding, = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-943"]]
    assert finding["rule_id"] == "kotlin-graph-cross-file-nosql-injection"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-nosql-injection"


def test_kotlin_graph_keeps_scalar_request_filter_construction_out_of_nosql_flow(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { suspend fun handler(call: ApplicationCall) { val id = call.request.queryParameters["id"]; Database.find(id) } }\n',
        'object Database { fun find(id: String) { val collection: com.mongodb.client.MongoCollection<Document> = TODO(); val query = Filters.eq("_id", id); collection.find(query) } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/search"}],
    )

    assert not any(finding.get("rule_id") == "kotlin-graph-cross-file-nosql-injection" for finding in findings)
    assert skipped == []


def test_kotlin_graph_tracks_annotated_structured_body_into_mongodb_update_document(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(@RequestBody update: Map<String, Any>) { Database.update(update) } }\n',
        'object Database { fun update(update: Map<String, Any>) { val collection: com.mongodb.client.MongoCollection<Document> = TODO(); collection.updateOne(Filters.eq("_id", "fixed"), update) } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/update"}],
    )

    finding, = [item for item in findings if item.get("cwe") == ["CWE-943"]]
    assert finding["rule_id"] == "kotlin-graph-cross-file-nosql-injection"
    assert skipped == []


def test_kotlin_graph_tracks_route_local_structured_body_to_mongodb_filter_and_cli(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { suspend fun handler(call: ApplicationCall) { val filter = call.receive<Map<String, Any>>(); val collection: com.mongodb.client.MongoCollection<Document> = TODO(); collection.find(filter) } }\n',
        "",
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/search"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["kotlin"]))

    finding, = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-943"]]
    assert finding["rule_id"] == "kotlin-graph-route-nosql-injection"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-nosql-injection"


def test_kotlin_graph_keeps_constant_jndi_lookup_quiet(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(name: String) { Registry.resolve(name) } }\n',
        'object Registry { fun resolve(_name: String) { context.lookup("java:comp/env/jdbc/main") } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/lookup/{name}"}],
    )

    assert findings == []
    assert skipped == []


def test_kotlin_graph_does_not_treat_generic_lookup_as_jndi(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(name: String) { Registry.resolve(name) } }\n',
        'object Registry { fun resolve(name: String) { val client: Cache = TODO(); client.lookup(name) } }\n',
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/lookup/{name}"}],
    )

    assert not any(finding.get("cwe") == ["CWE-90"] for finding in findings)
    assert skipped == []


def test_kotlin_graph_xss_is_integrated_into_route_dataflow(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(value: String) { Db.render(value) } }\n',
        'object Db { fun render(value: String) { webView.loadData(value, "text/html", "UTF-8") } }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/render/{value}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["kotlin"]))

    assert evidence["findings"][0]["rule_id"] == "kotlin-graph-cross-file-reflected-xss"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-xss"


@pytest.mark.parametrize("sink,expected_cwe", [
    ('logger.info(value)', "CWE-117"),
    ('call.response.headers.append("X-User", value)', "CWE-113"),
])
def test_kotlin_native_header_log_flow_is_mapped_to_cli_dataflow(tmp_path, sink, expected_cwe):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(value: String) { Db.emit(value) } }\n',
        'object Db { fun emit(value: String) { ' + sink + ' } }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/emit/{value}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["kotlin"]))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "kotlin-graph-cross-file-header-log-injection"
    assert finding["cwe"] == [expected_cwe]
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-header-log-injection"


@pytest.mark.parametrize("sink", [
    'logger.info(value.replace("\\r", "").replace("\\n", ""))',
    'call.response.headers.append("X-User", value.replace("\\r", "").replace("\\n", ""))',
    'cache.info(value)',
])
def test_kotlin_native_header_log_flow_keeps_sanitized_or_unrelated_calls_quiet(tmp_path, sink):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(value: String) { Db.emit(value) } }\n',
        'object Db { fun emit(value: String) { ' + sink + ' } }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/emit/{value}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["kotlin"]))

    assert evidence["findings"] == []


def test_kotlin_native_path_flow_is_mapped_into_cli_dataflow(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(fileName: String) { Db.read(fileName) } }\n',
        'object Db { fun read(name: String) { java.io.File(name).readText() } }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/files/{fileName}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["kotlin"]))

    assert evidence["findings"][0]["rule_id"] == "kotlin-graph-cross-file-path-traversal"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-path-traversal"


def test_kotlin_route_local_path_flow_and_file_name_candidate(tmp_path):
    repo = _kotlin_repo(
        tmp_path, 'class Controller { fun handler(fileName: String) { java.io.File(fileName).readText() } }\n', "",
    )
    endpoints = [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/files/{fileName}"}]
    findings, skipped = find_kotlin_graph_sql_candidates(repo, build_call_graph(repo, ["kotlin"]), endpoints)

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "kotlin-graph-route-path-traversal"
    assert finding["cwe"] == ["CWE-22"]
    _assert_route_local_path_dataflow(repo, "kotlin", endpoints[0], "kotlin-graph-route-path-traversal")

    safe_root = tmp_path / "safe"
    safe_root.mkdir()
    safe_repo = _kotlin_repo(
        safe_root, 'class Controller { fun handler(fileName: String) { val safe = java.io.File(fileName).name; java.io.File(safe).readText() } }\n', "",
    )
    safe_findings, safe_skipped = find_kotlin_graph_sql_candidates(
        safe_repo, build_call_graph(safe_repo, ["kotlin"]), endpoints,
    )
    assert _assert_path_traversal_candidate(safe_findings)
    assert safe_skipped == []


@pytest.mark.parametrize(
    "operation",
    [
        'java.nio.file.Files.move(java.nio.file.Path.of("/srv/old"), java.nio.file.Path.of(fileName));',
        'java.nio.file.Files.copy(java.nio.file.Path.of("/srv/source"), java.nio.file.Path.of(fileName));',
        'java.nio.file.Files.copy(java.nio.file.Path.of(fileName), java.nio.file.Path.of("/srv/destination"));',
    ],
)
def test_kotlin_graph_path_flow_checks_path_arguments_to_files_operations(tmp_path, operation):
    repo = _kotlin_repo(
        tmp_path, f'class Controller {{ fun handler(fileName: String) {{ {operation} }} }}\n', "",
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/files/{fileName}"}],
    )

    path_findings = [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert len(path_findings) == 1
    assert path_findings[0]["rule_id"] == "kotlin-graph-route-path-traversal"
    assert skipped == []


def test_kotlin_graph_path_flow_keeps_files_copy_input_stream_quiet(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(request: javax.servlet.http.HttpServletRequest) { '
        'java.nio.file.Files.copy(request.inputStream, java.nio.file.Path.of("/srv/destination")) } }\n',
        "",
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/files"}],
    )

    assert not [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert skipped == []


def test_kotlin_graph_path_flow_keeps_sanitized_files_copy_destination_remains_tainted(tmp_path):
    repo = _kotlin_repo(
        tmp_path,
        'class Controller { fun handler(fileName: String) { '
        'val safe = java.io.File(fileName).name; '
        'java.nio.file.Files.copy(java.nio.file.Path.of("/srv/source"), java.nio.file.Path.of(safe)) } }\n',
        "",
    )

    findings, skipped = find_kotlin_graph_sql_candidates(
        repo, build_call_graph(repo, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/files/{fileName}"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def _swift_repo(tmp_path: Path, handler: str, helper: str) -> Path:
    (tmp_path / "Controller.swift").write_text(handler, encoding="utf-8")
    (tmp_path / "Db.swift").write_text(helper, encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize(
    ("handler", "helper", "expected_rule", "sink_file"),
    [
        (
            'import Vapor\nstruct Controller { func handler(req: Request, destination: String) { req.redirect(to: destination) } }\n',
            "",
            "swift-graph-route-open-redirect",
            "Controller.swift",
        ),
        (
            'import Vapor\nstruct Controller { func handler(req: Request, destination: String) { Redirector.go(req: req, destination: destination) } }\n',
            'import Vapor\nstruct Redirector { static func go(req: Request, destination: String) { req.redirect(to: destination) } }\n',
            "swift-graph-cross-file-open-redirect",
            "Db.swift",
        ),
    ],
)
def test_swift_graph_reports_vapor_redirect_flow_and_maps_it_to_cli(
    tmp_path, handler, helper, expected_rule, sink_file,
):
    repo = _swift_repo(tmp_path, handler, helper)
    endpoint = {"file": "Controller.swift", "handler": "Controller.handler", "path": "/next/{destination}"}
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, [endpoint], repo, build_call_graph(repo, ["swift"]),
    )

    finding, = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-601"]]
    assert finding["rule_id"] == expected_rule
    assert finding["path"] == sink_file
    path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == expected_rule]
    assert path["category"] == "request-input-to-open-redirect"
    assert path["source"]["file"] == "Controller.swift"
    assert path["sink"]["file"] == sink_file


def test_swift_graph_keeps_fixed_vapor_redirect_destination_quiet(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'import Vapor\nstruct Controller { func handler(req: Request, destination: String) { req.redirect(to: "/dashboard") } }\n',
        "",
    )
    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/next/{destination}"}],
    )

    assert not [item for item in findings if item.get("cwe") == ["CWE-601"]]
    assert skipped == []


def test_swift_graph_ignores_custom_redirect_method_on_non_vapor_request(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'import Vapor\nstruct FakeRequest { func redirect(to: String) {} }\n'
        'struct Controller { func handler(req: FakeRequest, destination: String) { req.redirect(to: destination) } }\n',
        "",
    )
    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/next/{destination}"}],
    )

    assert not [item for item in findings if item.get("cwe") == ["CWE-601"]]
    assert skipped == []


@pytest.mark.parametrize(
    ("entity_setting", "expected"), [("true", True), ("false", False), ("", False)],
)
def test_swift_graph_traces_route_xml_to_external_entity_enabled_xmlparser(
    tmp_path, entity_setting, expected,
):
    setting = f"parser.shouldResolveExternalEntities = {entity_setting}\n" if entity_setting else ""
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(xml: String) { Db.parse(xml: xml) } }\n',
        "import Foundation\nclass Db { static func parse(xml: String) {\n"
        "  let parser = XMLParser(data: Data(xml.utf8))\n"
        + f"  {setting}"
        + "  parser.parse()\n} }\n",
    )

    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/xml/{xml}"}],
    )

    xxe = [item for item in findings if item["cwe"] == ["CWE-611"]]
    assert bool(xxe) is expected
    assert skipped == []
    if expected:
        assert xxe[0]["rule_id"] == "swift-graph-cross-file-xxe"
        evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
        endpoints = [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/xml/{xml}"}]
        annotate_route_reachable_findings(
            evidence, build_module_graph(repo)[0], endpoints, repo, build_call_graph(repo, ["swift"]),
        )
        path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == xxe[0]["rule_id"]]
        assert path["category"] == "external-input-to-xxe"


def test_swift_graph_drops_xml_parser_setting_after_parser_reassignment(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(xml: String) { Db.parse(xml: xml) } }\n',
        "import Foundation\nclass Db { static func parse(xml: String) {\n"
        "  var parser = XMLParser(data: Data(xml.utf8))\n"
        "  parser.shouldResolveExternalEntities = true\n"
        "  parser = FakeParser()\n"
        "  parser.parse()\n} }\n",
    )

    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/xml/{xml}"}],
    )

    assert skipped == []
    assert not any(item["cwe"] == ["CWE-611"] for item in findings)


def test_swift_graph_taint_follows_route_parameter_to_cross_file_webkit_html(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(value: String) { Db.render(value: value) } }\n',
        'class Db { static func render(value: String) { webView.loadHTMLString(value, baseURL: nil) } }\n',
    )

    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/render/{value}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "swift-graph-cross-file-reflected-xss"
    assert finding["cwe"] == ["CWE-79"]
    assert finding["path"] == "Db.swift"


@pytest.mark.parametrize(
    ("origin_value", "credentials", "include_credentials", "expected"),
    [
        ('req.headers.first(name: "Origin") ?? ""', '"true"', True, True),
        ('req.headers.first(name: "origin") ?? ""', '"true"', True, True),
        ('"https://trusted.example"', '"true"', True, False),
        ('req.query["origin"] ?? ""', '"true"', True, False),
        ('req.headers.first(name: "Origin") ?? ""', '"false"', True, False),
        ('req.headers.first(name: "Origin") ?? ""', '"true"', False, False),
    ],
)
def test_swift_native_graph_detects_only_credentialed_cors_origin_reflection(
    tmp_path, origin_value, credentials, include_credentials, expected,
):
    handler = (
        "import Vapor\n"
        "struct Controller {\n"
        "  func handler(_ req: Request) -> Response {\n"
        "    let response = Response()\n"
        f'    response.headers.replaceOrAdd(name: "Access-Control-Allow-Origin", value: {origin_value})\n'
        + (f'    response.headers.replaceOrAdd(name: "Access-Control-Allow-Credentials", value: {credentials})\n' if include_credentials else "")
        + "    return response\n  }\n}"
    )
    repo = _swift_repo(tmp_path, handler, "import Vapor\nstruct Db {}\n")

    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/cors", "framework": "vapor"}],
    )

    assert skipped == []
    cors = [item for item in findings if item["rule_id"] == "swift-graph-cors-origin-reflection"]
    assert bool(cors) is expected
    if expected:
        assert cors[0]["cwe"] == ["CWE-942"]
        assert cors[0]["flow_hops"] == []


@pytest.mark.parametrize(
    ("initial", "branch"),
    [
        ('req.headers.first(name: "Origin") ?? ""', '      origin = "https://trusted.example"\n'),
        ('"https://trusted.example"', '      origin = req.headers.first(name: "Origin") ?? ""\n'),
    ],
)
def test_swift_cors_reflection_preserves_origin_alias_across_conditional_writes(tmp_path, initial, branch):
    repo = _swift_repo(
        tmp_path,
        "import Vapor\n"
        "struct Controller {\n"
        "  func handler(_ req: Request) -> Response {\n"
        f"    var origin = {initial}\n"
        "    if condition {\n"
        + branch
        + "    }\n"
        + "    let response = Response()\n"
        + '    response.headers.replaceOrAdd(name: "Access-Control-Allow-Origin", value: origin)\n'
        + '    response.headers.replaceOrAdd(name: "Access-Control-Allow-Credentials", value: "true")\n'
        + "    return response\n  }\n}",
        "import Vapor\nstruct Db {}\n",
    )
    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/cors", "framework": "vapor"}],
    )
    assert skipped == []
    assert any(item["rule_id"] == "swift-graph-cors-origin-reflection" for item in findings)


@pytest.mark.parametrize(
    "returned_expression,expected",
    [
        ('request.headers.first(name: "Origin") ?? ""', True),
        ('"https://trusted.example"', False),
    ],
)
def test_swift_cors_origin_provenance_flows_through_resolved_helper_return(
    tmp_path, returned_expression, expected,
):
    repo = _swift_repo(
        tmp_path,
        "import Vapor\n"
        "struct Controller {\n"
        "  func handler(_ req: Request) -> Response {\n"
        "    let origin = Origin.get(req)\n"
        "    let response = Response()\n"
        '    response.headers.replaceOrAdd(name: "Access-Control-Allow-Origin", value: origin)\n'
        '    response.headers.replaceOrAdd(name: "Access-Control-Allow-Credentials", value: "true")\n'
        "    return response\n  }\n}\n",
        "import Vapor\n"
        "struct Origin {\n"
        "  static func get(_ request: Request) -> String { return " + returned_expression + " }\n"
        "}\n",
    )

    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/cors", "framework": "vapor"}],
    )

    assert skipped == []
    assert any(item["rule_id"] == "swift-graph-cors-origin-reflection" for item in findings) is expected


def test_swift_cors_reflection_is_mapped_to_cli_dataflow(tmp_path):
    repo = _swift_repo(
        tmp_path,
        "import Vapor\n"
        "struct Controller {\n"
        "  func handler(_ req: Request) -> Response {\n"
        "    let response = Response()\n"
        '    response.headers.replaceOrAdd(name: "Access-Control-Allow-Origin", value: req.headers.first(name: "Origin") ?? "")\n'
        '    response.headers.replaceOrAdd(name: "Access-Control-Allow-Credentials", value: "true")\n'
        "    return response\n  }\n}",
        "import Vapor\nstruct Db {}\n",
    )
    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/cors", "framework": "vapor"}]

    annotate_route_reachable_findings(
        result, build_module_graph(repo)[0], endpoints, repo, build_call_graph(repo, ["swift"]),
    )

    finding, = [item for item in result["findings"] if item["rule_id"] == "swift-graph-cors-origin-reflection"]
    path, = [item for item in result["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "request-input-to-cors-origin-reflection"
    assert path["source"]["file"] == "Controller.swift"
    assert path["sink"]["file"] == "Controller.swift"


def test_swift_graph_taint_parses_empty_tuple_values_without_offset_drift(tmp_path):
    source = b"func validate() { return .success(()); sink() }\n"
    (tmp_path / "Validation.swift").write_bytes(source)

    functions, skipped = _swift_functions(tmp_path)
    tree = _parse_source(Parser(SWIFT_LANGUAGE), source)
    sink = next(node for node in graph_taint._walk(tree.root_node) if source[node.start_byte:node.end_byte] == b"sink")

    assert any(function.name == "validate" for items in functions.values() for function in items)
    assert skipped == []
    assert sink.start_byte == source.index(b"sink")


def test_swift_graph_taint_parses_compile_time_error_directive(tmp_path):
    repo = _swift_repo(
        tmp_path,
        '#error("Foundation is required for this platform")\n'
        'struct Controller { func handler(value: String) { Db.render(value: value) } }\n',
        'class Db { static func render(value: String) { webView.loadHTMLString(value, baseURL: nil) } }\n',
    )

    findings, skipped = find_swift_graph_sql_candidates(
        repo,
        build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/render/{value}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "swift-graph-cross-file-reflected-xss"
    assert finding["path"] == "Db.swift"


def test_swift_graph_taint_keeps_swiftsoup_clean_webkit_html_quiet(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(value: String) { Db.render(value: value) } }\n',
        'class Db { static func render(value: String) { let safe = try? SwiftSoup.clean(value); webView.loadHTMLString(safe ?? "", baseURL: nil) } }\n',
    )

    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/render/{value}"}],
    )

    assert findings == []
    assert skipped == []


def test_swift_graph_taint_uses_unique_html_sanitizer_return_summary(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(value: String) { Db.render(value: Db.safe(value: value)) } }\n',
        'class Db { static func safe(value: String) -> String { SwiftSoup.clean(value) }\n'
        'static func render(value: String) { webView.loadHTMLString(value, baseURL: nil) } }\n',
    )

    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/render/{value}"}],
    )

    assert skipped == []
    assert findings == []


def test_swift_graph_taint_keeps_mixed_html_sanitizer_return_tainted(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(value: String) { Db.render(value: Db.safe(value: value, trusted: true)) } }\n',
        'class Db { static func safe(value: String, trusted: Bool) -> String { '
        'if trusted { return SwiftSoup.clean(value) }; return value }\n'
        'static func render(value: String) { webView.loadHTMLString(value, baseURL: nil) } }\n',
    )

    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/render/{value}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "swift-graph-cross-file-reflected-xss"
    assert finding["path"] == "Db.swift"


def test_swift_graph_taint_follows_route_parameter_to_cross_file_sql(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(itemId: String) { Db.run(value: itemId) } }\n',
        'struct Db { static func run(value: String) { database.execute(sql: "SELECT * FROM items WHERE id=" + value) } }\n',
    )

    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/items/{itemId}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "swift-graph-cross-file-sql-injection"
    assert finding["path"] == "Db.swift"


def test_swift_graph_tracks_vapor_bson_document_into_cross_file_mongodb_filter_and_cli(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'import Vapor\nimport MongoSwift\n'
        'struct Controller { func handler(req: Request, collection: MongoCollection<BSONDocument>) async throws { '
        'let filter = try req.content.decode(BSONDocument.self); '
        'try await Store.search(filter: filter, collection: collection) } }\n',
        'import MongoSwift\nstruct Store { static func search(filter: BSONDocument, collection: MongoCollection<BSONDocument>) async throws { '
        'try await collection.find(filter).first() } }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/users"}]

    annotate_route_reachable_findings(
        evidence, modules, endpoints, repo, build_call_graph(repo, ["swift"]),
    )

    finding, = [item for item in evidence["findings"] if item["rule_id"] == "swift-graph-cross-file-nosql-injection"]
    assert finding["cwe"] == ["CWE-943"]
    assert finding["path"] == "Db.swift"
    path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "request-input-to-nosql-injection"
    assert path["source"]["file"] == "Controller.swift"
    assert path["sink"]["file"] == "Db.swift"


@pytest.mark.parametrize(
    ("filter_type", "receiver_type", "expected"),
    [
        ("String", "MongoCollection<BSONDocument>", False),
        ("BSONDocument", "FakeCollection<BSONDocument>", False),
    ],
)
def test_swift_graph_keeps_scalar_and_non_mongodb_find_calls_quiet(
    tmp_path, filter_type, receiver_type, expected,
):
    repo = _swift_repo(
        tmp_path,
        'import Vapor\nimport MongoSwift\n'
        'struct Controller { func handler(req: Request, collection: ' + receiver_type + ') async throws { '
        'let filter = try req.content.decode(' + filter_type + '.self); '
        'try await collection.find(filter).first() } }\n',
        "",
    )
    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/users"}],
    )

    assert skipped == []
    assert bool([item for item in findings if item["cwe"] == ["CWE-943"]]) is expected


def test_swift_graph_taint_seeds_vapor_request_object_before_cross_file_helper(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'import Vapor\n'
        'struct Controller { func handler(request: Request) { Db.run(request) }\n'
        'func routes(_ app: Application) { app.get("items", use: handler) } }\n',
        'import Vapor\nstruct Db { static func run(_ req: Request) { '
        'database.execute("SELECT * FROM items WHERE id=" + (try! req.query.get(String.self, at: "id"))) } }\n',
    )

    endpoints = map_api_endpoints(repo)["endpoints"]
    assert any(
        item["file"] == "Controller.swift" and item["handler"] == "handler" and item["framework"] == "vapor"
        for item in endpoints
    )
    findings, skipped = find_swift_graph_sql_candidates(repo, build_call_graph(repo, ["swift"]), endpoints)

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "swift-graph-cross-file-sql-injection"
    assert finding["flow_source"]["file"] == "Controller.swift"
    assert finding["path"] == "Db.swift"


def test_swift_graph_taint_does_not_seed_vapor_response_object(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'import Vapor\nstruct Controller { func handler(_ response: Response) { Db.run(response) } }\n',
        'import Vapor\nstruct Db { static func run(_ response: Response) { '
        'database.execute("SELECT * FROM items WHERE id=" + String(response.status.code)) } }\n',
    )

    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/items", "framework": "vapor"}],
    )

    assert findings == []
    assert skipped == []


def test_swift_graph_taint_seeds_kitura_request_before_cross_file_helper(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'import Kitura\n'
        'struct Controller { func handler(request: RouterRequest) { Db.run(request) } }\n',
        'import Kitura\nstruct Db { static func run(_ req: RouterRequest) { '
        'database.execute("SELECT * FROM items WHERE id=" + req.queryParameters["id"]!) } }\n',
    )

    endpoints = [{
        "file": "Controller.swift", "handler": "Controller.handler", "path": "/items",
        "framework": "kitura",
    }]
    findings, skipped = find_swift_graph_sql_candidates(repo, build_call_graph(repo, ["swift"]), endpoints)

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "swift-graph-cross-file-sql-injection"
    assert finding["flow_source"]["file"] == "Controller.swift"
    assert finding["path"] == "Db.swift"


def test_swift_graph_taint_does_not_seed_kitura_response_object(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'import Kitura\n'
        'struct Controller { func handler(response: RouterResponse) { Db.run(response) } }\n',
        'import Kitura\nstruct Db { static func run(_ response: RouterResponse) { '
        'database.execute("SELECT * FROM items WHERE id=" + String(response.statusCode)) } }\n',
    )

    endpoints = [{
        "file": "Controller.swift", "handler": "Controller.handler", "path": "/items",
        "framework": "kitura",
    }]
    findings, skipped = find_swift_graph_sql_candidates(repo, build_call_graph(repo, ["swift"]), endpoints)

    assert findings == []
    assert skipped == []


def test_swift_graph_taint_tracks_object_field_alias_to_sql(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(itemId: String) { Db.run(value: itemId) } }\n',
        'struct Db { static func run(value: String) { state.query = value; '
        'database.execute(sql: "SELECT * FROM items WHERE id=" + state.query) } }\n',
    )
    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/items/{itemId}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "swift-graph-cross-file-sql-injection"
    assert finding["path"] == "Db.swift"


def test_swift_graph_taint_does_not_match_field_name_inside_fixed_sql_literal(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(itemId: String) { Db.run(value: itemId) } }\n',
        'struct Db { static func run(value: String) { state.query = value; '
        'database.execute(sql: "SELECT * FROM items WHERE id=state.query") } }\n',
    )

    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/items/{itemId}"}],
    )

    assert findings == []
    assert skipped == []


def test_swift_graph_taint_follows_route_parameter_to_cross_file_ssrf(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(url: String) { Db.fetch(url: url) } }\n',
        'struct Db { static func fetch(url: String) async { URLSession.shared.data(from: URL(string: url)!) } }\n',
    )

    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/proxy/{url}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "swift-graph-cross-file-ssrf"
    assert finding["cwe"] == ["CWE-918"]
    assert finding["path"] == "Db.swift"


def test_swift_graph_taint_follows_route_parameter_to_cross_file_file_read(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(fileName: String) { Storage.read(name: fileName) } }\n',
        'struct Storage { static func read(name: String) { FileManager.default.contents(atPath: name) } }\n',
    )

    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/files/{fileName}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "swift-graph-cross-file-path-traversal"
    assert finding["cwe"] == ["CWE-22"]


def test_swift_graph_taint_keeps_last_path_component_control_remains_tainted(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(fileName: String) { Storage.read(name: fileName) } }\n',
        'import Foundation\nstruct Storage { static func read(name: String) { let safe = URL(fileURLWithPath: name).lastPathComponent; '
        'FileManager.default.contents(atPath: safe) } }\n',
    )

    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/files/{fileName}"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def test_swift_graph_does_not_trust_custom_last_path_component_property(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(fileName: String) { Storage.read(name: fileName) } }\n',
        'struct FakePath { let lastPathComponent: String }\n'
        'struct Storage { static func read(name: String) { let fake = FakePath(lastPathComponent: name); '
        'FileManager.default.contents(atPath: fake.lastPathComponent) } }\n',
    )

    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/files/{fileName}"}],
    )

    assert skipped == []
    assert [finding["cwe"] for finding in findings] == [["CWE-22"]]


def test_swift_graph_taint_keeps_cross_file_path_sanitizer_return_remains_tainted(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(fileName: String) { Storage.read(name: Storage.safe(name: fileName)) } }\n',
        'import Foundation\nstruct Storage { static func safe(name: String) -> String { '
        'return URL(fileURLWithPath: name).lastPathComponent }; '
        'static func read(name: String) { FileManager.default.contents(atPath: name) } }\n',
    )

    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/files/{fileName}"}],
    )

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def test_swift_graph_taint_keeps_mixed_cross_file_path_sanitizer_return_tainted(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(fileName: String) { Storage.read(name: Storage.safe(name: fileName, '
        'trusted: true)) } }\n',
        'import Foundation\nstruct Storage { static func safe(name: String, trusted: Bool) -> String { '
        'if trusted { return URL(fileURLWithPath: name).lastPathComponent }; return name }; '
        'static func read(name: String) { FileManager.default.contents(atPath: name) } }\n',
    )

    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/files/{fileName}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "swift-graph-cross-file-path-traversal"
    assert finding["path"] == "Db.swift"


def test_swift_graph_taint_keeps_fixed_outbound_url_quiet(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(url: String) { Db.fetch(url: url) } }\n',
        'struct Db { static func fetch(url: String) async { URLSession.shared.data(from: URL(string: "https://api.example.test/status")!) } }\n',
    )

    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/proxy/{url}"}],
    )

    assert findings == []
    assert skipped == []


def test_swift_graph_taint_keeps_bound_query_quiet(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(itemId: String) { Db.run(value: itemId) } }\n',
        'struct Db { static func run(value: String) { database.query(sql: "SELECT * FROM items WHERE id = ?", arguments: [value]) } }\n',
    )

    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/items/{itemId}"}],
    )

    assert findings == []
    assert skipped == []


def test_swift_graph_taint_follows_route_parameter_to_cross_file_shell_command(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(command: String) { Runner.run(value: command) } }\n',
        'struct Runner { static func run(value: String) { system("tool " + value) } }\n',
    )

    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/run/{command}"}],
    )

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "swift-graph-cross-file-command-injection"
    assert finding["cwe"] == ["CWE-78"]
    assert finding["path"] == "Db.swift"


def test_swift_graph_taint_keeps_fixed_system_command_quiet(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(command: String) { Runner.run(value: command) } }\n',
        'struct Runner { static func run(value: String) { system("echo fixed") } }\n',
    )

    findings, skipped = find_swift_graph_sql_candidates(
        repo, build_call_graph(repo, ["swift"]),
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/run/{command}"}],
    )

    assert findings == []
    assert skipped == []


def test_swift_native_graph_command_flow_is_mapped_to_cli_dataflow(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(command: String) { Runner.run(value: command) } }\n',
        'struct Runner { static func run(value: String) { system("tool " + value) } }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/run/{command}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["swift"]))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "swift-graph-cross-file-command-injection"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-command-injection"


def test_swift_graph_taint_is_integrated_into_route_dataflow(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(itemId: String) { Db.run(value: itemId) } }\n',
        'struct Db { static func run(value: String) { database.execute(sql: "SELECT * FROM items WHERE id=" + value) } }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/items/{itemId}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["swift"]))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "swift-graph-cross-file-sql-injection"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-sql"


def test_swift_graph_xss_is_integrated_into_route_dataflow(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(value: String) { Db.render(value: value) } }\n',
        'class Db { static func render(value: String) { webView.loadHTMLString(value, baseURL: nil) } }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/render/{value}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["swift"]))

    assert evidence["findings"][0]["rule_id"] == "swift-graph-cross-file-reflected-xss"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-xss"


def test_swift_native_path_flow_is_mapped_into_cli_dataflow(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(fileName: String) { Storage.read(name: fileName) } }\n',
        'struct Storage { static func read(name: String) { FileManager.default.contents(atPath: name) } }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/files/{fileName}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["swift"]))

    assert evidence["findings"][0]["rule_id"] == "swift-graph-cross-file-path-traversal"
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-path-traversal"


def test_swift_route_local_path_flow_and_file_name_candidate(tmp_path):
    repo = _swift_repo(
        tmp_path, 'struct Controller { func handler(fileName: String) { FileManager.default.contents(atPath: fileName) } }\n', "",
    )
    endpoints = [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/files/{fileName}"}]
    findings, skipped = find_swift_graph_sql_candidates(repo, build_call_graph(repo, ["swift"]), endpoints)

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "swift-graph-route-path-traversal"
    assert finding["cwe"] == ["CWE-22"]
    _assert_route_local_path_dataflow(repo, "swift", endpoints[0], "swift-graph-route-path-traversal")

    safe_root = tmp_path / "safe"
    safe_root.mkdir()
    safe_repo = _swift_repo(
        safe_root,
        'import Foundation\nstruct Controller { func handler(fileName: String) { let safe = URL(fileURLWithPath: fileName).lastPathComponent; FileManager.default.contents(atPath: safe) } }\n',
        "",
    )
    safe_findings, safe_skipped = find_swift_graph_sql_candidates(
        safe_repo, build_call_graph(safe_repo, ["swift"]), endpoints,
    )
    assert _assert_path_traversal_candidate(safe_findings)
    assert safe_skipped == []


@pytest.mark.parametrize(
    ("separator", "root_overwrite", "candidate_overwrite", "expected"),
    [
        ('"/"', "", "", False),
        ('""', "", "", True),
        ('"/"', "rootPath = fileName;", "", True),
        ('"/"', "", "candidate = fileName;", True),
    ],
)
def test_swift_graph_resolved_path_prefix_proof_requires_exact_stable_values(
    tmp_path, separator, root_overwrite, candidate_overwrite, expected,
):
    repo = _swift_repo(
        tmp_path,
        'import Foundation\nstruct Controller { func handler(fileName: String) { '
        'var rootPath = Foundation.URL(fileURLWithPath: "/srv/files").resolvingSymlinksInPath().standardizedFileURL.path; '
        f'{root_overwrite} '
        'var candidate = Foundation.URL(fileURLWithPath: fileName).resolvingSymlinksInPath().standardizedFileURL.path; '
        f'if candidate.hasPrefix(rootPath + {separator}) {{ {candidate_overwrite} '
        'Foundation.FileManager.default.contents(atPath: candidate) } } }\n',
        "",
    )
    endpoints = [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/files/{fileName}"}]
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, endpoints, repo, build_call_graph(repo, ["swift"]),
    )

    path_findings = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-22"]]
    path_flows = [item for item in evidence["dataflow_paths"] if item.get("category") == "request-input-to-path-traversal"]
    assert bool(path_findings) is expected
    assert bool(path_flows) is expected
    assert evidence["tools_skipped"] == []


def test_swift_cross_file_resolved_path_prefix_proof_keeps_safe_cli_flow_quiet(tmp_path):
    repo = _swift_repo(
        tmp_path,
        'import Foundation\nstruct Controller { func handler(fileName: String) { Storage.read(name: fileName) } }\n',
        'import Foundation\nstruct Storage { static func read(name: String) { '
        'let rootPath = Foundation.URL(fileURLWithPath: "/srv/files").resolvingSymlinksInPath().standardizedFileURL.path; '
        'let candidate = Foundation.URL(fileURLWithPath: name).resolvingSymlinksInPath().standardizedFileURL.path; '
        'if candidate.hasPrefix(rootPath + "/") { Foundation.FileManager.default.contents(atPath: candidate) } } }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules,
        [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/files/{fileName}"}],
        repo, build_call_graph(repo, ["swift"]),
    )

    assert not [item for item in evidence["findings"] if item.get("cwe") == ["CWE-22"]]
    assert not [item for item in evidence["dataflow_paths"] if item.get("category") == "request-input-to-path-traversal"]
    assert evidence["tools_skipped"] == []


def _c_repo(tmp_path: Path, suffix: str, main: str, helper: str) -> Path:
    (tmp_path / f"main{suffix}").write_text(main, encoding="utf-8")
    (tmp_path / f"helper{suffix}").write_text(helper, encoding="utf-8")
    return tmp_path


def test_c_graph_memory_taint_follows_argv_to_cross_file_strcpy(tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        'int main(int argc, char **argv) { copy(argv[1]); return 0; }\n',
        'void copy(const char *value) { char out[8]; strcpy(out, value); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    assert skipped == []
    finding, = findings
    assert finding["cwe"] == ["CWE-120"]
    assert finding["path"] == "helper.c"
    assert finding["confidence"] == "MEDIUM"
    assert finding["severity"] == "warning"
    assert finding["hint"] is False
    assert finding["evidence_type"] == "tainted_fixed_buffer_write_candidate"
    assert finding["buffer_candidate"] == {
        "write_api": "strcpy", "destination": "out", "capacity_bytes": 8,
    }


def test_cpp_graph_memory_taint_follows_getenv_to_cross_file_sprintf(tmp_path):
    repo = _c_repo(
        tmp_path, ".cpp",
        '#include <cstdlib>\nvoid formatValue(const char *); int main() { formatValue(std::getenv("INPUT")); }\n',
        '#include <cstdio>\nvoid formatValue(const char *value) { char out[8]; sprintf(out, "%s", value); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert skipped == []
    finding, = findings
    assert finding["path"] == "helper.cpp"
    assert finding["cwe"] == ["CWE-120"]
    assert finding["confidence"] == "MEDIUM"
    assert finding["buffer_candidate"]["capacity_bytes"] == 8


def test_cpp_graph_taint_keeps_cross_file_filename_sanitizer_return_remains_tainted(tmp_path):
    repo = _c_repo(
        tmp_path, ".cpp",
        '#include <cstdlib>\nvoid read_file(const char *); int main() { read_file(std::getenv("INPUT")); }\n',
        '#include <filesystem>\n#include <cstdio>\n'
        'std::string safe_name(const char *value) { return std::filesystem::path(value).filename().string(); }\n'
        'void read_file(const char *value) { auto safe = safe_name(value); std::fopen(safe.c_str(), "r"); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert skipped == []
    assert _assert_path_traversal_candidate(findings)


def test_cpp_graph_does_not_trust_custom_filename_as_path_sanitizer(tmp_path):
    repo = _c_repo(
        tmp_path, ".cpp",
        '#include <cstdlib>\nvoid read_file(const char *); int main() { read_file(std::getenv("INPUT")); }\n',
        '#include <cstdio>\n'
        'struct FakePath { const char *value; const char *filename() const { return value; } };\n'
        'const char *safe_name(const char *value) { return FakePath{value}.filename(); }\n'
        'void read_file(const char *value) { auto safe = safe_name(value); std::fopen(safe, "r"); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert skipped == []
    assert [item["rule_id"] for item in findings if item["cwe"] == ["CWE-22"]] == [
        "c-cpp-graph-external-input-path-traversal",
    ]


@pytest.mark.parametrize(
    "operation",
    [
        'std::filesystem::copy(std::getenv("SOURCE"), "/srv/destination");',
        'std::filesystem::copy_file("/srv/source", std::getenv("DESTINATION"));',
        'std::filesystem::remove_all(std::getenv("PATH"));',
        'std::filesystem::create_directory(std::getenv("PATH"));',
        'std::filesystem::create_directories(std::getenv("PATH"));',
    ],
)
def test_cpp_graph_path_flow_checks_both_filesystem_copy_paths(tmp_path, operation):
    repo = _c_repo(
        tmp_path, ".cpp", '#include <cstdlib>\n#include <filesystem>\n'
        f'int main() {{ {operation} return 0; }}\n', "",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    path_findings = [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert len(path_findings) == 1
    assert path_findings[0]["rule_id"] == "c-cpp-graph-external-input-path-traversal"
    assert skipped == []


def test_cpp_graph_path_flow_keeps_filesystem_copy_filename_control_remains_tainted(tmp_path):
    repo = _c_repo(
        tmp_path, ".cpp", '#include <cstdlib>\n#include <filesystem>\n'
        'int main() { auto safe = std::filesystem::path(std::getenv("DESTINATION")).filename(); '
        'std::filesystem::copy_file("/srv/source", safe); return 0; }\n', "",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert _assert_path_traversal_candidate(findings)
    assert skipped == []


def test_cpp_graph_taint_keeps_mixed_cross_file_filename_return_tainted(tmp_path):
    repo = _c_repo(
        tmp_path, ".cpp",
        '#include <cstdlib>\nvoid read_file(const char *); int main() { read_file(std::getenv("INPUT")); }\n',
        '#include <filesystem>\n#include <cstdio>\n'
        'std::string maybe_safe(const char *value, bool safe) { '
        'if (safe) return std::filesystem::path(value).filename().string(); return value; }\n'
        'void read_file(const char *value) { auto path = maybe_safe(value, false); std::fopen(path.c_str(), "r"); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert skipped == []
    assert any(item["rule_id"] == "c-cpp-graph-external-input-path-traversal" for item in findings), findings


def test_cpp_graph_memory_taint_ignores_forward_declarations_without_bodies(tmp_path):
    repo = _c_repo(
        tmp_path, ".cpp",
        '#include <iostream>\nvoid copy_input(const char *); void declared(std::istream&); '
        'int main() { char input[32]; std::cin >> input; copy_input(input); return 0; }\n',
        '#include <cstring>\nvoid copy_input(const char *value) { char output[8]; strcpy(output, value); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert skipped == []
    assert any(item["cwe"] == ["CWE-120"] for item in findings)


@pytest.mark.parametrize(
    "reader",
    [
        "std::fgets(input, sizeof(input), stdin);",
        "std::fread(input, 1, sizeof(input), stdin);",
    ],
)
def test_cpp_graph_memory_taint_tracks_namespaced_stdio_buffer_reads(tmp_path, reader):
    repo = tmp_path
    (repo / "input.cpp").write_text(
        "#include <cstdio>\n#include <cstring>\n"
        f"void copy_input() {{ char input[256]; char destination[8]; {reader} "
        "std::strcat(destination, input); }\n",
        encoding="utf-8",
    )
    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))
    assert skipped == []


@pytest.mark.parametrize(
    "suffix,language,reader,source_expression",
    [
        (".c", "c", "readv(0, &vectors, 1);", "vectors.iov_base"),
        (".cpp", "cpp", "::readv(0, &vectors, 1);", "vectors.iov_base"),
        (".c", "c", "recvmsg(0, &message, 0);", "message.msg_iov[0].iov_base"),
        (".cpp", "cpp", "::recvmsg(0, &message, 0);", "message.msg_iov[0].iov_base"),
    ],
)
def test_c_cpp_graph_memory_taint_tracks_vector_and_message_reads(
    tmp_path, suffix, language, reader, source_expression,
):
    source = tmp_path / f"input{suffix}"
    source.write_text(
        "struct iovec { void *iov_base; unsigned long iov_len; };\n"
        "struct msghdr { struct iovec *msg_iov; unsigned long msg_iovlen; };\n"
        "#include <string.h>\n"
        "void copy_input(int socket_fd) { char input[256]; char destination[8]; "
        "struct iovec vectors = {input, sizeof(input)}; "
        "struct msghdr message = {&vectors, 1}; "
        f"{reader} strcpy(destination, (char *){source_expression}); }}\n",
        encoding="utf-8",
    )

    findings, skipped = find_c_cpp_memory_candidates(tmp_path, build_call_graph(tmp_path, [language]))

    assert skipped == []
    assert any(finding.get("cwe") == ["CWE-120"] for finding in findings), findings
    assert any(item.get("cwe") == ["CWE-120"] for item in findings), findings


@pytest.mark.parametrize(
    "reader,source_expression",
    [
        ("readv(0, &vectors, 1);", "vectors.iov_base"),
        ("recvmsg(0, &message, 0);", "message.msg_iov[0].iov_base"),
    ],
)
def test_c_graph_memory_taint_keeps_bounded_vector_and_message_reads_quiet(
    tmp_path, reader, source_expression,
):
    (tmp_path / "input.c").write_text(
        "struct iovec { void *iov_base; unsigned long iov_len; };\n"
        "struct msghdr { struct iovec *msg_iov; unsigned long msg_iovlen; };\n"
        "#include <stdio.h>\n"
        "void copy_input(int socket_fd) { char input[256]; char destination[8]; "
        "struct iovec vectors = {input, sizeof(input)}; "
        "struct msghdr message = {&vectors, 1}; "
        f"{reader} snprintf(destination, sizeof(destination), \"%s\", (char *){source_expression}); }}\n",
        encoding="utf-8",
    )

    findings, skipped = find_c_cpp_memory_candidates(tmp_path, build_call_graph(tmp_path, ["c"]))

    assert findings == []
    assert skipped == []


def test_c_graph_memory_taint_follows_vector_and_message_reads_across_calls(tmp_path):
    (tmp_path / "main.c").write_text(
        "struct iovec { void *iov_base; unsigned long iov_len; };\n"
        "struct msghdr { struct iovec *msg_iov; unsigned long msg_iovlen; };\n"
        "void copy_input(const char *);\n"
        "void handle(int socket_fd) { char vector_bytes[128]; char message_bytes[128]; "
        "struct iovec vectors = {vector_bytes, sizeof(vector_bytes)}; "
        "struct msghdr message = {&vectors, 1}; readv(socket_fd, &vectors, 1); "
        "copy_input((char *)vectors.iov_base); recvmsg(socket_fd, &message, 0); "
        "copy_input((char *)message.msg_iov[0].iov_base); }\n",
        encoding="utf-8",
    )
    (tmp_path / "copy.c").write_text(
        "#include <string.h>\n"
        "void copy_input(const char *input) { char destination[8]; strcpy(destination, input); }\n",
        encoding="utf-8",
    )

    findings, skipped = find_c_cpp_memory_candidates(tmp_path, build_call_graph(tmp_path, ["c"]))

    assert skipped == []
    assert any(item.get("cwe") == ["CWE-120"] and item["path"] == "copy.c" for item in findings), findings


@pytest.mark.parametrize(
    "reader",
    [
        "std::fgets(input, sizeof(input), stdin);",
        "std::fread(input, 1, sizeof(input), stdin);",
    ],
)
def test_cpp_graph_memory_taint_keeps_namespaced_stdio_with_bounded_output_quiet(tmp_path, reader):
    repo = tmp_path
    (repo / "input.cpp").write_text(
        "#include <cstdio>\n#include <cstring>\n"
        f"void copy_input() {{ char input[256]; char destination[512]; {reader} "
        "std::snprintf(destination, sizeof(destination), \"%s\", input); }\n",
        encoding="utf-8",
    )
    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))
    assert findings == []
    assert skipped == []


@pytest.mark.parametrize("reader", [
    "read(0, input, sizeof(input));",
    "recv(0, input, sizeof(input), 0);",
    "std::fgets(input, sizeof(input), stdin);",
    "std::fread(input, 1, sizeof(input), stdin);",
    "std::cin.read(input, sizeof(input));",
])
def test_cpp_graph_memory_taint_follows_stream_input_to_cross_file_unsafe_copy(tmp_path, reader):
    repo = _c_repo(
        tmp_path, ".cpp",
        '#include <cstdio>\n#include <iostream>\n#include <sys/socket.h>\n#include <unistd.h>\n'
        'void copy_input(const char *); int main() { char input[64]; '
        f'{reader} copy_input(input); return 0; }}\n',
        '#include <cstring>\nvoid copy_input(const char *value) { char output[8]; strcpy(output, value); }\n',
    )

    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    annotate_route_reachable_findings(
        evidence, [], [], repo, build_call_graph(repo, ["cpp"]),
    )

    assert evidence["tools_skipped"] == []
    finding, = [item for item in evidence["findings"] if item["rule_id"] == "c-cpp-graph-untrusted-buffer-operation"]
    assert finding["cwe"] == ["CWE-120"]
    assert finding["path"] == "helper.cpp"
    path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "request-input-to-buffer"
    assert path["source"]["file"] == "main.cpp"
    assert path["sink"]["file"] == "helper.cpp"


def test_cpp_graph_memory_taint_keeps_bounded_snprintf_quiet(tmp_path):
    repo = _c_repo(
        tmp_path, ".cpp",
        '#include <cstdlib>\nvoid formatValue(const char *); int main() { formatValue(std::getenv("INPUT")); }\n',
        '#include <cstdio>\nvoid formatValue(const char *value) { char out[8]; snprintf(out, sizeof(out), "%s", value); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert findings == []
    assert skipped == []


def test_c_graph_memory_taint_follows_argv_to_printf_format_string(tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <stdio.h>\nint main(int argc, char **argv) { if (argc > 1) printf(argv[1]); return 0; }\n',
        'void safe_format(const char *value) { printf("%s", value); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "c-cpp-graph-untrusted-format-string"
    assert finding["cwe"] == ["CWE-134"]
    assert finding["path"] == "main.c"


def test_cpp_graph_memory_taint_keeps_fixed_printf_format_quiet(tmp_path):
    repo = _c_repo(
        tmp_path, ".cpp",
        '#include <cstdio>\nint main(int argc, char **argv) { if (argc > 1) std::printf("%s", argv[1]); return 0; }\n',
        'void safe_format(const char *value) { std::printf("%s", value); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert findings == []
    assert skipped == []


def test_c_graph_memory_taint_tracks_sscanf_output_into_dynamic_format_string(tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <stdio.h>\nint main(int argc, char **argv) { int id; char format[64]; if (argc < 2) return 1; if (sscanf(argv[1], "%9d", &id) != 1) return 1; snprintf(format, sizeof(format), "%%%d$d", id); printf(format, id); return 0; }\n',
        'void fixed(const char *value) { printf("%s", value); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "c-cpp-graph-untrusted-format-string"
    assert finding["cwe"] == ["CWE-134"]


def test_c_graph_taint_follows_environment_input_to_cross_file_curl_url(tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <stdlib.h>\nvoid configure(const char *); int main() { configure(getenv("TARGET_URL")); return 0; }\n',
        '#include <curl/curl.h>\nvoid configure(const char *url) { CURL *client = curl_easy_init(); curl_easy_setopt(client, CURLOPT_URL, url); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "c-cpp-graph-untrusted-ssrf-url"
    assert finding["cwe"] == ["CWE-918"]
    assert finding["path"] == "helper.c"


def test_cpp_graph_taint_follows_environment_input_to_cross_file_curl_url(tmp_path):
    repo = _c_repo(
        tmp_path, ".cpp",
        '#include <cstdlib>\nvoid configure(const char *); int main() { configure(std::getenv("TARGET_URL")); return 0; }\n',
        '#include <curl/curl.h>\nvoid configure(const char *url) { CURL *client = curl_easy_init(); curl_easy_setopt(client, CURLOPT_URL, url); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "c-cpp-graph-untrusted-ssrf-url"
    assert finding["cwe"] == ["CWE-918"]
    assert finding["path"] == "helper.cpp"


def test_c_cpp_graph_taint_keeps_fixed_curl_url_quiet(tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <stdlib.h>\nvoid configure(const char *); int main() { configure(getenv("TARGET_URL")); return 0; }\n',
        '#include <curl/curl.h>\nvoid configure(const char *_url) { CURL *client = curl_easy_init(); curl_easy_setopt(client, CURLOPT_URL, "https://api.example.test/status"); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    assert findings == []
    assert skipped == []


def test_c_graph_taint_follows_environment_input_to_cross_file_shell_command(tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <stdlib.h>\nvoid run_command(const char *); int main() { run_command(getenv("COMMAND")); return 0; }\n',
        '#include <stdlib.h>\nvoid run_command(const char *value) { system(value); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "c-cpp-graph-cross-file-command-injection"
    assert finding["cwe"] == ["CWE-78"]
    assert finding["path"] == "helper.c"


def test_cpp_graph_taint_follows_environment_input_to_cross_file_shell_command(tmp_path):
    repo = _c_repo(
        tmp_path, ".cpp",
        '#include <cstdlib>\nvoid run_command(const char *); int main() { run_command(std::getenv("COMMAND")); return 0; }\n',
        '#include <cstdlib>\nvoid run_command(const char *value) { system(value); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "c-cpp-graph-cross-file-command-injection"
    assert finding["cwe"] == ["CWE-78"]
    assert finding["path"] == "helper.cpp"


def test_c_cpp_graph_taint_keeps_fixed_shell_command_quiet(tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <stdlib.h>\nvoid run_command(const char *); int main() { run_command(getenv("COMMAND")); return 0; }\n',
        '#include <stdlib.h>\nvoid run_command(const char *value) { system("echo fixed"); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    assert findings == []
    assert skipped == []


def test_c_cpp_native_graph_command_flow_is_mapped_to_cli_dataflow(tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <stdlib.h>\nvoid run_command(const char *); int main() { run_command(getenv("COMMAND")); return 0; }\n',
        '#include <stdlib.h>\nvoid run_command(const char *value) { system(value); }\n',
    )
    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(result, [], [], repo, build_call_graph(repo, ["c"]))

    finding, = result["findings"]
    assert finding["rule_id"] == "c-cpp-graph-cross-file-command-injection"
    assert result["dataflow_paths"][0]["category"] == "external-input-to-command-injection"


def test_c_native_graph_path_flow_is_mapped_to_cli_dataflow(tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <stdlib.h>\nvoid read_path(const char *); int main() { read_path(getenv("PATH_INPUT")); return 0; }\n',
        '#include <stdio.h>\nvoid read_path(const char *path) { fopen(path, "r"); }\n',
    )
    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(result, [], [], repo, build_call_graph(repo, ["c"]))

    finding, = result["findings"]
    assert finding["rule_id"] == "c-cpp-graph-external-input-path-traversal"
    assert finding["cwe"] == ["CWE-22"]
    assert result["dataflow_paths"][0]["category"] == "external-input-to-path-traversal"


@pytest.mark.parametrize("boundary_check, expected_finding", [
    ("", True),
    (" || (real_path[strlen(base_path)] != '/' && real_path[strlen(base_path)] != '\\0')", False),
])
def test_c_graph_only_clears_path_taint_after_proven_canonical_containment_guard(
    tmp_path, boundary_check, expected_finding,
):
    source = tmp_path / "app.c"
    source.write_text(
        "#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>\n#include <limits.h>\n"
        '#define ROOT "/srv/files/"\n'
        "int is_valid_path(const char *filename) {\n"
        "  char real_path[PATH_MAX]; char base_path[PATH_MAX];\n"
        "  if (realpath(filename, real_path) == NULL) return 0;\n"
        "  if (realpath(ROOT, base_path) == NULL) return 0;\n"
        f"  if (strncmp(real_path, base_path, strlen(base_path)) != 0{boundary_check}) return 0;\n"
        "  return 1;\n"
        "}\n"
        "int main(int argc, char **argv) { char path[PATH_MAX];\n"
        "  snprintf(path, sizeof(path), \"%s%s\", ROOT, argv[1]);\n"
        "  if (!is_valid_path(path)) return 1;\n"
        "  FILE *file = fopen(path, \"r\"); return file == NULL;\n"
        "}\n",
        encoding="utf-8",
    )

    findings, skipped = find_c_cpp_memory_candidates(tmp_path, build_call_graph(tmp_path, ["c"]))
    path_findings = [item for item in findings if item["cwe"] == ["CWE-22"]]

    assert bool(path_findings) is expected_finding
    assert skipped == []


@pytest.mark.parametrize("clear_argument, expected_path_finding", [(True, False), (False, True)])
def test_c_graph_clears_only_argv_path_value_proven_empty_before_formatting(
    tmp_path, clear_argument, expected_path_finding,
):
    clear = "argv[1][0] = '\\0'; " if clear_argument else ""
    repo = _c_repo(
        tmp_path, ".c",
        '#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>\n#include <limits.h>\n'
        'int main(int argc, char **argv) { const char public_root[] = "/srv/files"; '
        'if (argc != 2) return 1; '
        f"{clear}"
        'char path[PATH_MAX]; snprintf(path, sizeof(path), "%s/%s", public_root, argv[1]); '
        'FILE *file = fopen(path, "r"); return file == NULL; }\n',
        "",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    path_findings = [finding for finding in findings if finding["cwe"] == ["CWE-22"]]
    assert bool(path_findings) is expected_path_finding
    assert skipped == []


def test_c_graph_reports_proven_signed_integer_overflow_and_keeps_safe_arithmetic_quiet(tmp_path):
    (tmp_path / "vulnerable").mkdir()
    (tmp_path / "safe").mkdir()
    (tmp_path / "conversion").mkdir()
    (tmp_path / "chain").mkdir()
    vulnerable = _c_repo(
        tmp_path / "vulnerable", ".c",
        "int main(void) { int value = 2147483647; int result = value + 1; return result; }\n",
        "",
    )
    safe = _c_repo(
        tmp_path / "safe", ".c",
        "int main(void) { int value = 2147483647; int result = value - 1; return result; }\n",
        "",
    )
    conversion = _c_repo(
        tmp_path / "conversion", ".c",
        '#include <stdlib.h>\nint main(void) { int result = atoi("3000000000"); return result; }\n',
        "",
    )
    chain = _c_repo(
        tmp_path / "chain", ".c",
        "int main(void) { int x = 77; int y = x * x * x; int z = y * y; return z; }\n",
        "",
    )

    findings, skipped = find_c_cpp_memory_candidates(vulnerable, build_call_graph(vulnerable, ["c"]))
    safe_findings, safe_skipped = find_c_cpp_memory_candidates(safe, build_call_graph(safe, ["c"]))
    conversion_findings, conversion_skipped = find_c_cpp_memory_candidates(
        conversion, build_call_graph(conversion, ["c"]),
    )
    chain_findings, chain_skipped = find_c_cpp_memory_candidates(chain, build_call_graph(chain, ["c"]))

    overflow, = [finding for finding in findings if finding["cwe"] == ["CWE-190"]]
    assert overflow["rule_id"] == "c-cpp-graph-signed-integer-overflow"
    assert overflow["proof"] == {"operator": "+", "left": 2147483647, "right": 1, "result": 2147483648, "bits": 32}
    assert skipped == []
    assert not [finding for finding in safe_findings if finding["cwe"] == ["CWE-190"]]
    assert safe_skipped == []
    conversion_finding, = [finding for finding in conversion_findings if finding["cwe"] == ["CWE-190"]]
    assert conversion_finding["proof"] == {"operation": "atoi", "input": 3000000000, "bits": 32}
    assert conversion_skipped == []
    chain_findings = [finding for finding in chain_findings if finding["cwe"] == ["CWE-190"]]
    assert any(finding["proof"]["result"] == 77**6 for finding in chain_findings)
    assert chain_skipped == []


def test_c_graph_marks_untrusted_multiplication_reaching_malloc_as_overflow_hint(tmp_path):
    (tmp_path / "tainted").mkdir()
    (tmp_path / "safe").mkdir()
    tainted = _c_repo(
        tmp_path / "tainted", ".c",
        '#include <stdlib.h>\nint main(int argc, char **argv) { '
        'int count = atoi(argv[1]); int *items = malloc(count * sizeof(int)); '
        'int *resized = realloc(items, count * sizeof(int)); '
        'return resized == 0 || argc < 1; }\n',
        "",
    )
    safe = _c_repo(
        tmp_path / "safe", ".c",
        '#include <stdlib.h>\nint main(void) { int *items = malloc(8 * sizeof(int)); '
        'return items == 0; }\n',
        "",
    )

    findings, skipped = find_c_cpp_memory_candidates(tainted, build_call_graph(tainted, ["c"]))
    safe_findings, safe_skipped = find_c_cpp_memory_candidates(safe, build_call_graph(safe, ["c"]))

    candidates = [finding for finding in findings if finding["rule_id"] == "c-cpp-graph-untrusted-allocation-size-overflow"]
    assert {finding["proof"]["allocation"] for finding in candidates} == {"malloc", "realloc"}
    assert all(finding["confidence"] == "MEDIUM" and finding["hint"] is True for finding in candidates)
    assert all(finding["proof"]["size_expression"] == "count * sizeof(int)" for finding in candidates)
    assert skipped == []
    assert not [finding for finding in safe_findings if finding["rule_id"] == "c-cpp-graph-untrusted-allocation-size-overflow"]
    assert safe_skipped == []


def test_cpp_graph_path_flow_follows_external_input_to_open(tmp_path):
    repo = _c_repo(
        tmp_path, ".cpp",
        '#include <cstdlib>\nvoid read_path(const char *); int main() { read_path(std::getenv("PATH_INPUT")); return 0; }\n',
        '#include <cstdio>\nvoid read_path(const char *path) { std::fopen(path, "r"); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "c-cpp-graph-external-input-path-traversal"
    assert finding["path"] == "helper.cpp"


def test_c_graph_taint_follows_external_input_to_cross_file_sql_text(tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <stdlib.h>\nvoid run_query(const char *); int main() { run_query(getenv("QUERY")); return 0; }\n',
        '#include <sqlite3.h>\nvoid run_query(const char *sql) { sqlite3_exec(db, sql, 0, 0, 0); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "c-cpp-graph-cross-file-sql-injection"
    assert finding["cwe"] == ["CWE-89"]
    assert finding["path"] == "helper.c"


@pytest.mark.parametrize(
    ("suffix", "language", "read", "printf"),
    [
        (".c", "c", 'getenv("QUERY_STRING")', "printf"),
        (".cpp", "cpp", 'std::getenv("QUERY_STRING")', "std::printf"),
    ],
)
def test_c_cpp_graph_taint_follows_cgi_input_to_html_response(tmp_path, suffix, language, read, printf):
    repo = _c_repo(
        tmp_path, suffix,
        '#include <stdlib.h>\nvoid emit(const char *); '
        f'int main() {{ emit({read}); return 0; }}\n',
        '#include <stdio.h>\nvoid emit(const char *value) { '
        f'{printf}("Content-Type: text/html\\r\\n\\r\\n%s", value); }}\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "c-cpp-graph-cross-file-xss"]
    assert finding["cwe"] == ["CWE-79"]
    assert finding["path"] == f"helper{suffix}"
    assert finding["flow_hops"][0]["callee"] == "emit"


@pytest.mark.parametrize(
    ("suffix", "language", "header", "source", "printf"),
    [
        (".c", "c", "#include <stdio.h>\n#include <stdlib.h>", 'getenv("QUERY_STRING")', "printf"),
        (".cpp", "cpp", "#include <cstdio>\n#include <cstdlib>", 'std::getenv("QUERY_STRING")', "std::printf"),
    ],
)
@pytest.mark.parametrize(
    ("content_type", "header_after_body", "expected"),
    [("text/html", False, True), ("text/plain", False, False), (None, False, False), ("text/html", True, False)],
)
def test_c_cpp_graph_taint_requires_html_header_before_separate_body_output(
    tmp_path, suffix, language, header, source, printf, content_type, header_after_body, expected,
):
    header_write = (
        f'{printf}("Content-Type: {content_type}\\r\\n\\r\\n"); '
        if content_type else ""
    )
    response_write = f'{printf}("%s", value); '
    repo = _c_repo(
        tmp_path, suffix,
        f'{header}\nvoid emit(const char *); int main() {{ emit({source}); return 0; }}\n',
        f'#include <stdio.h>\nvoid emit(const char *value) {{ '
        f'{response_write if header_after_body else header_write + response_write}'
        f'{header_write if header_after_body else ""}'
        f'}}\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    matches = [item for item in findings if item["rule_id"] == "c-cpp-graph-cross-file-xss"]
    assert bool(matches) is expected


@pytest.mark.parametrize(
    ("suffix", "language", "header", "source", "printf", "puts", "fputs"),
    [
        (".c", "c", "#include <stdio.h>\n#include <stdlib.h>", 'getenv("QUERY_STRING")', "printf", "puts", "fputs"),
        (".cpp", "cpp", "#include <cstdio>\n#include <cstdlib>", 'std::getenv("QUERY_STRING")', "std::printf", "std::puts", "std::fputs"),
    ],
)
@pytest.mark.parametrize(
    ("header_call", "expected"),
    [
        ('{puts}("Content-Type: text/html\\r\\n\\r\\n");', True),
        ('{fputs}("Content-Type: text/html\\r\\n\\r\\n", stdout);', True),
        ('{fputs}("Content-Type: text/html\\r\\n\\r\\n", stderr);', False),
        ('{puts}("Content-Type: text/plain\\r\\nX-Note: text/html\\r\\n\\r\\n");', False),
    ],
)
def test_c_cpp_graph_xss_tracks_only_response_header_writers(
    tmp_path, suffix, language, header, source, printf, puts, fputs, header_call, expected,
):
    header_write = header_call.format(puts=puts, fputs=fputs)
    repo = _c_repo(
        tmp_path, suffix,
        f'{header}\nvoid emit(const char *); int main() {{ emit({source}); return 0; }}\n',
        f'#include <stdio.h>\nvoid emit(const char *value) {{ {header_write} {printf}("%s", value); }}\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    matches = [item for item in findings if item["rule_id"] == "c-cpp-graph-cross-file-xss"]
    assert bool(matches) is expected


@pytest.mark.parametrize(
    ("suffix", "language", "header", "source"),
    [
        (
            ".c", "c", "#include <stdlib.h>",
            'MHD_lookup_connection_value(connection, MHD_GET_ARGUMENT_KIND, "q")',
        ),
        (
            ".cpp", "cpp", "#include <string>",
            'request.url_params.get("q")',
        ),
    ],
)
def test_c_cpp_graph_taint_follows_http_request_sources_to_html_response(
    tmp_path, suffix, language, header, source,
):
    repo = _c_repo(
        tmp_path, suffix,
        f'{header}\nvoid emit(const char *);\n'
        f'void handler(struct MHD_Connection *connection) {{ const char *value = {source}; emit(value); }}\n'
        if language == "c" else
        f'{header}\nvoid emit(const char *);\n'
        f'void handler(const Request &request) {{ auto value = {source}; emit(value); }}\n',
        '#include <stdio.h>\nvoid emit(const char *value) { '
        'printf("Content-Type: text/html\\r\\n\\r\\n%s", value); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "c-cpp-graph-cross-file-xss"]
    assert finding["cwe"] == ["CWE-79"]
    assert finding["flow_source"]["file"] == f"main{suffix}"


@pytest.mark.parametrize(
    ("suffix", "language", "header", "signature", "source"),
    [
        (
            ".c", "c", "#include <stdlib.h>",
            "void handler(struct MHD_Connection *connection)",
            'MHD_lookup_connection_value(connection, MHD_GET_ARGUMENT_KIND, "q")',
        ),
        (
            ".cpp", "cpp", "#include <string>",
            "void handler(const Request &request)",
            'request.url_params.get("q")',
        ),
    ],
)
def test_c_cpp_graph_taint_respects_encoded_http_sources_before_cross_file_call(
    tmp_path, suffix, language, header, signature, source,
):
    repo = _c_repo(
        tmp_path, suffix,
        f'{header}\n#include <libxml/HTMLparser.h>\nvoid emit(const char *);\n'
        f'{signature} {{ const char *value = {source}; '
        'const xmlChar *safe = xmlEncodeSpecialChars(NULL, (const xmlChar *)value); '
        'emit((const char *)safe); }\n',
        '#include <stdio.h>\nvoid emit(const char *value) { '
        'printf("Content-Type: text/html\\r\\n\\r\\n%s", value); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    assert not any(item["rule_id"] == "c-cpp-graph-cross-file-xss" for item in findings)


@pytest.mark.parametrize(
    ("suffix", "language", "read", "printf"),
    [
        (".c", "c", 'getenv("QUERY_STRING")', "printf"),
        (".cpp", "cpp", 'std::getenv("QUERY_STRING")', "std::printf"),
    ],
)
def test_c_cpp_graph_taint_keeps_encoded_cgi_html_response_quiet(tmp_path, suffix, language, read, printf):
    repo = _c_repo(
        tmp_path, suffix,
        '#include <stdlib.h>\nvoid emit(const char *); '
        f'int main() {{ emit({read}); return 0; }}\n',
        '#include <stdio.h>\n#include <libxml/HTMLparser.h>\n'
        'void emit(const char *value) { const xmlChar *safe = xmlEncodeSpecialChars(NULL, '
        f'value); {printf}("Content-Type: text/html\\r\\n\\r\\n%s", safe); }}\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    assert not any(item["rule_id"] == "c-cpp-graph-cross-file-xss" for item in findings)


@pytest.mark.parametrize(
    ("suffix", "language", "getenv", "printf"),
    [
        (".c", "c", "getenv", "printf"),
        (".cpp", "cpp", "std::getenv", "std::printf"),
    ],
)
def test_c_cpp_graph_taint_respects_html_encoding_before_cross_file_call(
    tmp_path, suffix, language, getenv, printf,
):
    repo = _c_repo(
        tmp_path, suffix,
        '#include <stdlib.h>\n#include <libxml/HTMLparser.h>\nvoid emit(const char *); '
        f'int main() {{ const xmlChar *safe = xmlEncodeSpecialChars(NULL, (const xmlChar *){getenv}("QUERY_STRING")); '
        'emit((const char *)safe); return 0; }\n',
        '#include <stdio.h>\nvoid emit(const char *value) { '
        f'{printf}("Content-Type: text/html\\r\\n\\r\\n%s", value); }}\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    assert not any(item["rule_id"] == "c-cpp-graph-cross-file-xss" for item in findings)


@pytest.mark.parametrize(
    ("suffix", "language", "source", "unsafe_flags", "safe_flags"),
    [
        (".c", "c", 'getenv("XML")', "XML_PARSE_NOENT | XML_PARSE_NONET", "XML_PARSE_NONET"),
        (".cpp", "cpp", 'std::getenv("XML")', "XML_PARSE_DTDLOAD", "XML_PARSE_NOENT | XML_PARSE_NO_XXE"),
    ],
)
def test_c_cpp_graph_follows_external_xml_to_entity_processing_and_cli_category(
    tmp_path, suffix, language, source, unsafe_flags, safe_flags,
):
    null = "NULL" if suffix == ".c" else "nullptr"
    repo = _c_repo(
        tmp_path, suffix,
        '#include <stdlib.h>\nvoid parse_xml(const char *); '
        f'int main() {{ parse_xml({source}); return 0; }}\n',
        '#include <libxml/parser.h>\n#include <string.h>\n'
        'void parse_xml(const char *value) { xmlReadMemory(value, strlen(value), "input.xml", '
        f'{null}, {unsafe_flags}); }}\n',
    )
    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))
    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "c-cpp-graph-xxe"]
    assert finding["cwe"] == ["CWE-611"]
    assert finding["path"] == f"helper{suffix}"

    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    annotate_route_reachable_findings(result, [], [], repo, build_call_graph(repo, [language]))
    mapped, = [item for item in result["findings"] if item["rule_id"] == "c-cpp-graph-xxe"]
    path, = [item for item in result["dataflow_paths"] if item["rule_id"] == mapped["rule_id"]]
    assert path["category"] == "external-input-to-xxe"

    safe_dir = tmp_path / "safe"
    safe_dir.mkdir()
    safe_repo = _c_repo(
        safe_dir, suffix,
        '#include <stdlib.h>\nvoid parse_xml(const char *); '
        f'int main() {{ parse_xml({source}); return 0; }}\n',
        '#include <libxml/parser.h>\n#include <string.h>\n'
        'void parse_xml(const char *value) { xmlReadMemory(value, strlen(value), "input.xml", '
        f'{null}, {safe_flags}); }}\n',
    )
    safe_findings, safe_skipped = find_c_cpp_memory_candidates(safe_repo, build_call_graph(safe_repo, [language]))
    assert safe_skipped == []
    assert not any(item["rule_id"] == "c-cpp-graph-xxe" for item in safe_findings)


@pytest.mark.parametrize(
    ("suffix", "language", "source"),
    [
        (".c", "c", 'getenv("QUERY_STRING")'),
        (".cpp", "cpp", 'std::getenv("QUERY_STRING")'),
    ],
)
def test_c_cpp_graph_follows_external_input_to_cgi_header_and_cli_dataflow(
    tmp_path, suffix, language, source,
):
    repo = _c_repo(
        tmp_path,
        suffix,
        '#include <stdlib.h>\nvoid emit_header(const char *); '
        f'int main() {{ emit_header({source}); return 0; }}\n',
        '#include <stdio.h>\nvoid emit_header(const char *value) { '
        'printf("X-User: %s\\r\\n\\r\\n", value); }\n',
    )

    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    annotate_route_reachable_findings(result, [], [], repo, build_call_graph(repo, [language]))

    finding, = [item for item in result["findings"] if item["rule_id"] == "c-cpp-graph-header-injection"]
    assert finding["cwe"] == ["CWE-113"]
    path, = [item for item in result["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "request-input-to-header-log-injection"
    assert path["sink"] == {"file": finding["path"], "line": finding["line"]}


def test_c_cpp_graph_keeps_body_value_out_of_header_injection_category(tmp_path):
    repo = _c_repo(
        tmp_path,
        ".c",
        '#include <stdlib.h>\nvoid emit_body(const char *); '
        'int main() { emit_body(getenv("QUERY_STRING")); return 0; }\n',
        '#include <stdio.h>\nvoid emit_body(const char *value) { '
        'printf("Content-Type: text/plain\\r\\n\\r\\n%s", value); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    assert skipped == []
    assert not any(item["rule_id"] == "c-cpp-graph-header-injection" for item in findings)


@pytest.mark.parametrize(
    ("suffix", "language", "source"),
    [
        (".c", "c", 'getenv("QUERY_STRING")'),
        (".cpp", "cpp", 'std::getenv("QUERY_STRING")'),
    ],
)
def test_c_cpp_graph_follows_external_input_to_log_sink_and_cli_dataflow(
    tmp_path, suffix, language, source,
):
    repo = _c_repo(
        tmp_path,
        suffix,
        '#include <stdlib.h>\n#include <syslog.h>\nvoid write_log(const char *); '
        f'int main() {{ write_log({source}); return 0; }}\n',
        '#include <syslog.h>\nvoid write_log(const char *value) { syslog(LOG_INFO, "user: %s", value); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "c-cpp-graph-log-injection"]
    assert finding["cwe"] == ["CWE-117"]
    assert finding["flow_source"]["file"] == "main" + suffix
    assert finding["path"] == "helper" + suffix

    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    annotate_route_reachable_findings(result, [], [], repo, build_call_graph(repo, [language]))

    mapped, = [item for item in result["findings"] if item["rule_id"] == "c-cpp-graph-log-injection"]
    path, = [item for item in result["dataflow_paths"] if item["rule_id"] == mapped["rule_id"]]
    assert path["category"] == "external-input-to-log-injection"
    assert path["sink"] == {"file": mapped["path"], "line": mapped["line"]}


@pytest.mark.parametrize(
    ("suffix", "language", "source", "sink"),
    [
        (".c", "c", 'getenv("QUERY_STRING")', 'fprintf(stderr, "%s", value);'),
        (".c", "c", 'getenv("QUERY_STRING")', 'fputs(value, stderr);'),
        (".cpp", "cpp", 'std::getenv("QUERY_STRING")', 'std::fprintf(stderr, "%s", value);'),
        (".cpp", "cpp", 'std::getenv("QUERY_STRING")', 'std::fputs(value, stderr);'),
    ],
)
def test_c_cpp_graph_detects_external_input_at_standard_error_log_sinks(
    tmp_path, suffix, language, source, sink,
):
    repo = _c_repo(
        tmp_path,
        suffix,
        '#include <stdlib.h>\n#include <stdio.h>\nvoid write_log(const char *); '
        f'int main() {{ write_log({source}); return 0; }}\n',
        '#include <stdio.h>\nvoid write_log(const char *value) { ' + sink + ' }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "c-cpp-graph-log-injection"]
    assert finding["cwe"] == ["CWE-117"]
    assert finding["path"] == "helper" + suffix


def test_c_cpp_graph_does_not_treat_ordinary_stdout_as_a_log_sink(tmp_path):
    repo = _c_repo(
        tmp_path,
        ".c",
        '#include <stdlib.h>\\nvoid show(const char *); '
        'int main() { show(getenv("QUERY_STRING")); return 0; }\\n',
        '#include <stdio.h>\\nvoid show(const char *value) { printf("%s", value); }\\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    assert skipped == []
    assert not any(item["rule_id"] == "c-cpp-graph-log-injection" for item in findings)


def test_c_cpp_graph_xss_flow_is_mapped_to_cli_dataflow(tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <stdlib.h>\nvoid emit(const char *); '
        'int main() { emit(getenv("QUERY_STRING")); return 0; }\n',
        '#include <stdio.h>\nvoid emit(const char *value) { '
        'printf("Content-Type: text/html\\r\\n\\r\\n%s", value); }\n',
    )
    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(result, [], [], repo, build_call_graph(repo, ["c"]))

    finding, = [item for item in result["findings"] if item["rule_id"] == "c-cpp-graph-cross-file-xss"]
    assert result["dataflow_paths"][0]["category"] == "external-input-to-xss"
    assert result["dataflow_paths"][0]["sink"] == {"file": finding["path"], "line": finding["line"]}


def test_cpp_graph_recognizes_literal_regex_crlf_removal_for_header_and_logs(tmp_path):
    repo = _c_repo(
        tmp_path,
        ".cpp",
        '#include <cstdlib>\n#include <cstdio>\n#include <string>\n#include <regex>\n'
        '#include <syslog.h>\nvoid emit(const char *); '
        'int main() { emit(std::getenv("QUERY_STRING")); return 0; }\n',
        '#include <cstdio>\n#include <string>\n#include <regex>\n#include <syslog.h>\n'
        'void emit(const char *value) { '
        'syslog(LOG_INFO, "user=%s", std::regex_replace(std::string(value), std::regex("[\\r\\n]"), "").c_str()); '
        'printf("X-User: %s\\r\\n\\r\\n", std::regex_replace(std::string(value), std::regex("[\\r\\n]"), "").c_str()); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert skipped == []
    assert not any(
        item["rule_id"] in {"c-cpp-graph-log-injection", "c-cpp-graph-header-injection"}
        for item in findings
    )


@pytest.mark.parametrize("pattern, replacement", [
    ("[\\r]", ""),
    ("[\\r\\n]", "\\r"),
])
def test_cpp_graph_does_not_trust_partial_or_repolluting_regex_sanitizers(tmp_path, pattern, replacement):
    repo = _c_repo(
        tmp_path,
        ".cpp",
        '#include <cstdlib>\n#include <string>\n#include <regex>\n#include <syslog.h>\n'
        'void emit(const char *); int main() { emit(std::getenv("QUERY_STRING")); return 0; }\n',
        '#include <cstdio>\n#include <string>\n#include <regex>\n#include <syslog.h>\n'
        'void emit(const char *value) { '
        'syslog(LOG_INFO, "user=%s", std::regex_replace(std::string(value), std::regex("' + pattern + '"), "' + replacement + '").c_str()); '
        'printf("X-User: %s\\r\\n\\r\\n", std::regex_replace(std::string(value), std::regex("' + pattern + '"), "' + replacement + '").c_str()); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert skipped == []
    assert {item["rule_id"] for item in findings} >= {
        "c-cpp-graph-log-injection", "c-cpp-graph-header-injection",
    }


def test_cpp_graph_does_not_trust_sanitized_subexpression_with_raw_copy(tmp_path):
    repo = _c_repo(
        tmp_path,
        ".cpp",
        '#include <cstdlib>\n#include <string>\n#include <regex>\n#include <syslog.h>\n'
        'void emit(const char *); int main() { emit(std::getenv("QUERY_STRING")); return 0; }\n',
        '#include <cstdio>\n#include <string>\n#include <regex>\n#include <syslog.h>\n'
        'void emit(const char *value) { '
        'syslog(LOG_INFO, "user=%s", (std::regex_replace(std::string(value), std::regex("[\\r\\n]"), "") + std::string(value)).c_str()); '
        'printf("X-User: %s\\r\\n\\r\\n", (std::regex_replace(std::string(value), std::regex("[\\r\\n]"), "") + std::string(value)).c_str()); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert skipped == []
    assert {item["rule_id"] for item in findings} >= {
        "c-cpp-graph-log-injection", "c-cpp-graph-header-injection",
    }


def test_c_graph_recognizes_strcspn_crlf_truncation_before_header_and_log_sinks(tmp_path):
    repo = _c_repo(
        tmp_path,
        ".c",
        '#include <stdio.h>\n#include <string.h>\n#include <syslog.h>\nvoid emit(char *); '
        'int main() { char value[128]; fgets(value, sizeof(value), stdin); emit(value); return 0; }\n',
        '#include <stdio.h>\n#include <string.h>\n#include <syslog.h>\n'
        'void emit(char *value) { value[strcspn(value, "\\r\\n")] = \'\\0\'; '
        'syslog(LOG_INFO, "user=%s", value); printf("X-User: %s\\r\\n\\r\\n", value); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    assert skipped == []
    assert not any(
        item["rule_id"] in {"c-cpp-graph-log-injection", "c-cpp-graph-header-injection"}
        for item in findings
    )


def test_c_graph_does_not_accept_strcspn_truncation_after_a_later_raw_write(tmp_path):
    repo = _c_repo(
        tmp_path,
        ".c",
        '#include <stdio.h>\n#include <string.h>\n#include <syslog.h>\nvoid emit(char *); '
        'int main() { char value[128]; fgets(value, sizeof(value), stdin); emit(value); return 0; }\n',
        '#include <stdio.h>\n#include <string.h>\n#include <syslog.h>\n'
        'void emit(char *value) { value[strcspn(value, "\\r\\n")] = \'\\0\'; value[0] = \'\\r\'; '
        'syslog(LOG_INFO, "user=%s", value); printf("X-User: %s\\r\\n\\r\\n", value); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    assert skipped == []
    assert {item["rule_id"] for item in findings} >= {
        "c-cpp-graph-log-injection", "c-cpp-graph-header-injection",
    }


@pytest.mark.parametrize(
    ("suffix", "language", "main", "helper"),
    [
        (
            ".c", "c",
            '#include <stdio.h>\n#include <string.h>\n#include <syslog.h>\nvoid emit(char *); '
            'int main() { char value[128]; fgets(value, sizeof(value), stdin); emit(value); return 0; }\n',
            '#include <stdio.h>\n#include <string.h>\n#include <syslog.h>\n'
            'char *clean(char *value) { value[strcspn(value, "\\r\\n")] = \'\\0\'; return value; } '
            'void emit(char *value) { syslog(LOG_INFO, "user=%s", clean(value)); '
            'printf("X-User: %s\\r\\n\\r\\n", clean(value)); }\n',
        ),
        (
            ".cpp", "cpp",
            '#include <cstdlib>\n#include <cstdio>\n#include <string>\n#include <regex>\n#include <syslog.h>\n'
            'void emit(const char *); int main() { emit(std::getenv("QUERY_STRING")); return 0; }\n',
            '#include <cstdio>\n#include <string>\n#include <regex>\n#include <syslog.h>\n'
            'std::string clean(const char *value) { return std::regex_replace(std::string(value), std::regex("[\\r\\n]"), ""); } '
            'void emit(const char *value) { syslog(LOG_INFO, "user=%s", clean(value).c_str()); '
            'printf("X-User: %s\\r\\n\\r\\n", clean(value).c_str()); }\n',
        ),
    ],
)
def test_c_cpp_graph_proves_resolved_sanitizer_wrapper_before_header_and_log_sinks(
    tmp_path, suffix, language, main, helper,
):
    repo = _c_repo(tmp_path, suffix, main, helper)

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    assert not any(
        item["rule_id"] in {"c-cpp-graph-log-injection", "c-cpp-graph-header-injection"}
        for item in findings
    )


def test_c_cpp_graph_does_not_trust_unproven_sanitizer_wrapper(tmp_path):
    repo = _c_repo(
        tmp_path,
        ".c",
        '#include <stdio.h>\n#include <syslog.h>\nvoid emit(char *); '
        'int main() { char value[128]; fgets(value, sizeof(value), stdin); emit(value); return 0; }\n',
        '#include <stdio.h>\n#include <syslog.h>\n'
        'char *clean(char *value) { return value; } '
        'void emit(char *value) { syslog(LOG_INFO, "user=%s", clean(value)); '
        'printf("X-User: %s\\r\\n\\r\\n", clean(value)); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    assert skipped == []
    assert {item["rule_id"] for item in findings} >= {
        "c-cpp-graph-log-injection", "c-cpp-graph-header-injection",
    }


def test_c_graph_does_not_accept_conditional_strcspn_sanitization(tmp_path):
    repo = _c_repo(
        tmp_path,
        ".c",
        '#include <stdio.h>\n#include <string.h>\n#include <syslog.h>\nvoid emit(char *, int); '
        'int main() { char value[128]; fgets(value, sizeof(value), stdin); emit(value, 0); return 0; }\n',
        '#include <stdio.h>\n#include <string.h>\n#include <syslog.h>\n'
        'void emit(char *value, int clean) { if (clean) { value[strcspn(value, "\\r\\n")] = \'\\0\'; } '
        'syslog(LOG_INFO, "user=%s", value); printf("X-User: %s\\r\\n\\r\\n", value); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    assert skipped == []
    assert {item["rule_id"] for item in findings} >= {
        "c-cpp-graph-log-injection", "c-cpp-graph-header-injection",
    }


@pytest.mark.parametrize(
    ("suffix", "language", "input_expression"),
    [(".c", "c", 'getenv("QUERY")'), (".cpp", "cpp", 'std::getenv("QUERY")')],
)
def test_c_cpp_graph_taint_tracks_object_field_alias_to_sql(tmp_path, suffix, language, input_expression):
    repo = _c_repo(
        tmp_path, suffix,
        '#include <stdlib.h>\nvoid run_query(const char *); '
        f'int main() {{ run_query({input_expression}); return 0; }}\n',
        '#include <sqlite3.h>\nvoid run_query(const char *value) { state.query = value; '
        'sqlite3_exec(db, state.query, 0, 0, 0); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "c-cpp-graph-cross-file-sql-injection"]
    assert finding["cwe"] == ["CWE-89"]
    assert finding["path"] == f"helper{suffix}"


@pytest.mark.parametrize("read_line", [
    'std::string input; std::getline(std::cin, input); run_query(input.c_str());',
    'char input[128]; std::cin.getline(input, sizeof(input)); run_query(input);',
    'char input[128]; std::cin.read(input, sizeof(input)); run_query(input);',
    'char input[128]; std::scanf("%127s", input); run_query(input);',
    'char input[128]; std::fscanf(stdin, "%127s", input); run_query(input);',
    'char input[128]; std::fgets(input, sizeof(input), stdin); run_query(input);',
    'char input[128]; std::gets(input); run_query(input);',
    'char input[128]; std::fread(input, 1, sizeof(input), stdin); run_query(input);',
    'char input[128]; std::scanf("%127s", input); run_query(input);',
    'std::string input; ::std::getline(std::cin, input); run_query(input.c_str());',
    'char input[128]; ::std::cin.read(input, sizeof(input)); run_query(input);',
    'const char *text = std::getenv("QUERY"); char input[128]; std::sscanf(text, "%127s", input); run_query(input);',
])
def test_cpp_graph_taint_follows_stream_input_to_cross_file_sql_text(tmp_path, read_line):
    repo = _c_repo(
        tmp_path, ".cpp",
        '#include <iostream>\n#include <string>\nvoid run_query(const char *); int main() { ' + read_line + ' return 0; }\n',
        '#include <sqlite3.h>\nvoid run_query(const char *sql) { sqlite3_exec(db, sql, 0, 0, 0); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "c-cpp-graph-cross-file-sql-injection"]
    assert finding["cwe"] == ["CWE-89"]
    assert finding["path"] == "helper.cpp"


def test_cpp_graph_taint_does_not_treat_project_read_as_stdin(tmp_path):
    repo = _c_repo(
        tmp_path, ".cpp",
        '#include <string>\nclass Reader { public: void read(char *buffer, int size) { if (size) buffer[0] = \'x\'; } };\n'
        'void run_query(const char *); int main() { char input[128]; Reader reader; '
        'reader.read(input, sizeof(input)); run_query(input); return 0; }\n',
        '#include <sqlite3.h>\nvoid run_query(const char *sql) { sqlite3_exec(db, sql, 0, 0, 0); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert skipped == []
    assert not any(item["rule_id"] == "c-cpp-graph-cross-file-sql-injection" for item in findings)


@pytest.mark.parametrize("read_expression", [
    "std::cin >> input;",
    "std::cin >> input >> second;",
])
def test_cpp_graph_taint_follows_stream_extraction_to_cross_file_sql_text(tmp_path, read_expression):
    repo = _c_repo(
        tmp_path, ".cpp",
        '#include <iostream>\n#include <string>\nvoid run_query(const char *); '
        'int main() { std::string input, second; ' + read_expression + ' run_query(input.c_str()); return 0; }\n',
        '#include <sqlite3.h>\nvoid run_query(const char *sql) { sqlite3_exec(db, sql, 0, 0, 0); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "c-cpp-graph-cross-file-sql-injection"]
    assert finding["cwe"] == ["CWE-89"]
    assert finding["path"] == "helper.cpp"


def test_cpp_graph_taint_keeps_output_stream_and_integer_shift_quiet(tmp_path):
    repo = _c_repo(
        tmp_path, ".cpp",
        '#include <iostream>\nvoid run_query(const char *); int main() { int value = 8; '
        'std::cout << value; int shifted = value >> 1; run_query("select 1"); return shifted; }\n',
        '#include <sqlite3.h>\nvoid run_query(const char *sql) { sqlite3_exec(db, sql, 0, 0, 0); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert findings == []
    assert skipped == []


def test_cpp_graph_taint_keeps_fixed_sql_text_with_bound_value_quiet(tmp_path):
    repo = _c_repo(
        tmp_path, ".cpp",
        '#include <cstdlib>\nvoid bind_filter(const char *); int main() { bind_filter(std::getenv("FILTER")); return 0; }\n',
        '#include <sqlite3.h>\nvoid bind_filter(const char *value) { sqlite3_stmt *stmt; sqlite3_prepare_v2(db, "select * from items where name = ?", -1, &stmt, nullptr); sqlite3_bind_text(stmt, 1, value, -1, SQLITE_TRANSIENT); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert findings == []
    assert skipped == []


@pytest.mark.parametrize("suffix,include", [
    (".c", "#include <stdlib.h>"),
    (".cpp", "#include <cstdlib>"),
])
def test_c_cpp_graph_sql_taint_flows_through_query_string_builder(tmp_path, suffix, include):
    getenv = "getenv" if suffix == ".c" else "std::getenv"
    repo = _c_repo(
        tmp_path, suffix,
        f'{include}\nvoid run_query(const char *); int main() {{ run_query({getenv}("FILTER")); return 0; }}\n',
        '#include <stdio.h>\n#include <sqlite3.h>\nvoid run_query(const char *value) { char query[256]; snprintf(query, sizeof(query), "select * from items where name = \'%s\'", value); sqlite3_exec(db, query, 0, 0, 0); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c" if suffix == ".c" else "cpp"]))

    assert skipped == []
    sql_findings = [finding for finding in findings if finding["rule_id"] == "c-cpp-graph-cross-file-sql-injection"]
    assert len(sql_findings) == 1
    assert sql_findings[0]["cwe"] == ["CWE-89"]


@pytest.mark.parametrize("sink_call", [
    "sqlite3_prepare16_v2(db, sql, -1, &stmt, nullptr)",
    "sqlite3_prepare16_v3(db, sql, -1, 0, &stmt, nullptr)",
    "mysql_stmt_prepare(stmt, sql, strlen(sql))",
    'PQprepare(connection, "lookup", sql, 0, nullptr)',
    "SQLExecDirectW(statement, sql, SQL_NTS)",
    "SQLPrepareW(statement, sql, SQL_NTS)",
])
def test_c_cpp_graph_tracks_tainted_sql_into_wide_and_prepared_api_sinks(tmp_path, sink_call):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <stdlib.h>\nvoid run_query(const char *); '
        'int main(void) { run_query(getenv("QUERY")); return 0; }\n',
        f"void run_query(const char *sql) {{ {sink_call}; }}\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    sql_findings = [finding for finding in findings if finding["rule_id"] == "c-cpp-graph-cross-file-sql-injection"]
    assert len(sql_findings) == 1
    assert sql_findings[0]["cwe"] == ["CWE-89"]
    assert skipped == []


def test_c_cpp_graph_sql_builder_overwrite_stops_taint(tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <stdlib.h>\nvoid run_query(const char *); int main() { run_query(getenv("FILTER")); return 0; }\n',
        '#include <stdio.h>\n#include <sqlite3.h>\nvoid run_query(const char *value) { char query[256]; snprintf(query, sizeof(query), "select * from items where name = \'%s\'", value); snprintf(query, sizeof(query), "select * from items"); sqlite3_exec(db, query, 0, 0, 0); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    assert not any(finding["rule_id"] == "c-cpp-graph-cross-file-sql-injection" for finding in findings)
    assert skipped == []


@pytest.mark.parametrize("suffix,language,include", [
    (".c", "c", "#include <stdlib.h>"),
    (".cpp", "cpp", "#include <cstdlib>"),
])
def test_c_cpp_graph_sql_mysql_escaped_value_is_not_safe_as_complete_query(tmp_path, suffix, language, include):
    getenv = "getenv" if language == "c" else "std::getenv"
    repo = _c_repo(
        tmp_path, suffix,
        f'{include}\nvoid run_query(const char *); int main() {{ run_query({getenv}("FILTER")); return 0; }}\n',
        '#include <mysql/mysql.h>\n#include <string.h>\nvoid run_query(const char *value) { char escaped[512]; unsigned long length = mysql_real_escape_string(connection, escaped, value, strlen(value)); escaped[length] = \'\\0\'; mysql_query(connection, escaped); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert any(finding["rule_id"] == "c-cpp-graph-cross-file-sql-injection" for finding in findings)
    assert skipped == []


@pytest.mark.parametrize("suffix,language,include", [
    (".c", "c", "#include <stdlib.h>"),
    (".cpp", "cpp", "#include <cstdlib>"),
])
def test_c_cpp_graph_sql_mysql_escaped_value_in_quoted_literal_is_quiet(tmp_path, suffix, language, include):
    getenv = "getenv" if language == "c" else "std::getenv"
    repo = _c_repo(
        tmp_path, suffix,
        f'{include}\nvoid run_query(const char *); int main() {{ run_query({getenv}("FILTER")); return 0; }}\n',
        '#include <mysql/mysql.h>\n#include <string.h>\n'
        'void run_query(const char *value) { char escaped[512]; '
        'unsigned long length = mysql_real_escape_string(connection, escaped, value, strlen(value)); '
        "escaped[length] = '\\0'; char query[1024]; "
        "const char *format = \"SELECT * FROM users WHERE name = '%s'\"; "
        'snprintf(query, sizeof(query), format, escaped); mysql_query(connection, query); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert not any(finding["rule_id"] == "c-cpp-graph-cross-file-sql-injection" for finding in findings)
    assert skipped == []


@pytest.mark.parametrize("suffix,language,include", [
    (".c", "c", "#include <stdlib.h>"),
    (".cpp", "cpp", "#include <cstdlib>"),
])
def test_c_cpp_graph_sql_mysql_escape_does_not_trust_mutable_query_format(tmp_path, suffix, language, include):
    getenv = "getenv" if language == "c" else "std::getenv"
    repo = _c_repo(
        tmp_path, suffix,
        f'{include}\n#include <string.h>\n'
        f'void main() {{ const char *value = {getenv}("FILTER"); char escaped[512]; '
        'mysql_real_escape_string(connection, escaped, value, strlen(value)); '
        'char *format = "SELECT \'%s\'"; if (value[0]) format = "SELECT %s"; '
        'char query[1024]; snprintf(query, sizeof(query), format, escaped); '
        'mysql_query(connection, query); }\n',
        "",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert any(finding["rule_id"] == "c-cpp-graph-cross-file-sql-injection" for finding in findings)
    assert skipped == []


@pytest.mark.parametrize("suffix,language,include", [
    (".c", "c", "#include <stdlib.h>"),
    (".cpp", "cpp", "#include <cstdlib>"),
])
def test_c_cpp_graph_accepts_proven_digit_validator_guard(tmp_path, suffix, language, include):
    getenv = "getenv" if language == "c" else "std::getenv"
    repo = _c_repo(
        tmp_path, suffix,
        f'{include}\nvoid run_query(const char *); int main() {{ run_query({getenv}("FILTER")); return 0; }}\n',
        "int is_digits(const char *id) { for (int i = 0; id[i] != '\\0'; i++) { if (id[i] < '0' || id[i] > '9') return 0; } return 1; }\n"
        "void run_query(const char *id) { if (!is_digits(id)) { return; } mysql_query(connection, id); }\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert not any(finding["rule_id"] == "c-cpp-graph-cross-file-sql-injection" for finding in findings)
    assert skipped == []


@pytest.mark.parametrize("suffix", [".c", ".cpp"])
def test_c_cpp_sql_suppression_requires_sink_reachable_proof(tmp_path, suffix):
    repo = _c_repo(
        tmp_path, suffix,
        '''#include <stdio.h>
#include <stdlib.h>
#include <string.h>
int validate_id(const char *id) { for (int i = 0; id[i] != '\\0'; i++) { if (id[i] < '0' || id[i] > '9') return 0; } return 1; }
int main(int argc, char **argv) {
    const char *id = argv[1];
    if (!validate_id(id)) return 1;
    char sql[256];
    snprintf(sql, sizeof sql, "SELECT %s", id);
    mysql_query(connection, sql);
    char escaped[512];
    mysql_real_escape_string(connection, escaped, id, strlen(id));
    snprintf(sql, sizeof sql, "SELECT %s", escaped);
    mysql_query(connection, sql);
    snprintf(sql, sizeof sql, "SELECT '%s'", escaped);
    mysql_query(connection, sql);
    mysql_query(connection, argv[1]);
    const char *maybe_id = argv[2];
    if (argc > 2) { if (!validate_id(maybe_id)) return 1; }
    mysql_query(connection, maybe_id);
    return 0;
}
''',
        "",
    )

    proven = proven_c_cpp_sql_sinks(repo)
    filename = f"main{suffix}"
    rule_id = "sql-injection-c-hint" if suffix == ".c" else "sql-injection-cpp-hint"

    assert {(filename, 9), (filename, 10), (filename, 15), (filename, 16)} <= proven
    assert not any(path == filename and line in {13, 14, 17} for path, line in proven)
    assert (filename, 21) not in proven
    retained = filter_proven_c_cpp_sql_findings(
        [
            {"check_id": f"custom.rules.{rule_id}", "path": filename, "start": {"line": 9}},
            {"rule_id": rule_id, "path": filename, "start": {"line": 13}},
            {"rule_id": rule_id, "path": filename, "start": {"line": 15}},
            {"rule_id": rule_id, "path": filename, "start": {"line": 17}},
            {"rule_id": rule_id, "path": filename, "start": {"line": 21}},
            {"rule_id": "sql-injection-c-hint", "path": "outside.c", "start": {"line": 9}},
        ],
        repo,
    )
    assert [(item["path"], item["start"]["line"]) for item in retained] == [
        (filename, 13), (filename, 17), (filename, 21), ("outside.c", 9),
    ]


def test_c_graph_digit_validator_proof_is_scoped_to_resolved_local_definition(tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <stdio.h>\n#include <stdlib.h>\n'
        'int validate_id(const char *id) { for (int i = 0; id[i] != \'\\0\'; i++) '
        "{ if (id[i] < '0' || id[i] > '9') return 0; } return 1; }\n"
        'int main() { char id[32]; '
        'fgets(id, sizeof(id), stdin); if (!validate_id(id)) return 1; '
        'mysql_query(connection, id); return 0; }\n',
        'int validate_id(const char *id) { return 1; }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    assert not any(finding["rule_id"] == "c-cpp-graph-cross-file-sql-injection" for finding in findings)
    assert skipped == []


def test_c_graph_digit_validator_accepts_strlen_bounded_loop_for_nul_terminated_input(tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>\n#include <ctype.h>\n'
        'int is_digits(char *value) { for (int i = 0; i < strlen(value); i++) '
        "{ if (!isdigit(value[i])) return 0; } return 1; }\n"
        'int main() { char input[32]; char command[128]; fgets(input, sizeof(input), stdin); '
        'if (!is_digits(input)) return 1; int count = atoi(input); '
        'snprintf(command, sizeof(command), "head -n %d", count); system(command); return 0; }\n',
        "",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    assert not any(finding["rule_id"] == "c-cpp-graph-cross-file-command-injection" for finding in findings)
    assert skipped == []


@pytest.mark.parametrize(
    "guard_expression, expected_format_finding",
    [("!is_text(argv[1])", False), ("is_text(argv[1])", True), ("!is_text(argv[2])", True)],
)
def test_c_graph_alphabetic_validator_only_proves_matching_format_argument(
    tmp_path, guard_expression, expected_format_finding,
):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <stdio.h>\n#include <string.h>\n#include <ctype.h>\n'
        'int is_text(char *input) { for (int i = 0; i < strlen(input); i++) '
        '{ if (!isalpha(input[i])) return 0; } return 1; }\n'
        f'int main(int argc, char **argv) {{ if (argc < {3 if "argv[2]" in guard_expression else 2}) return 1; '
        f'if ({guard_expression}) return 1; printf(argv[1]); return 0; }}\n',
        "",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    format_findings = [finding for finding in findings if finding["cwe"] == ["CWE-134"]]
    assert bool(format_findings) is expected_format_finding
    assert skipped == []


@pytest.mark.parametrize(
    "cleanup_offset, append_after_cleanup, expected_command_finding",
    [("SIZE_CMD - 1", False, False), ("SIZE_CMD", False, True), ("SIZE_CMD - 1", True, True)],
)
def test_c_graph_only_clears_shell_taint_after_full_allowlist_cleanup(
    tmp_path, cleanup_offset, append_after_cleanup, expected_command_finding,
):
    source = r'''#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <ctype.h>
#define SIZE_CMD 10
const char cmd[SIZE_CMD] = "/bin/cat ";
void cleanup(char *value) { char buf[BUFSIZ] = ""; char *c = value, *b = buf;
for (; *c != '\0'; c++) { if (isalnum(*c) || *c == '/' || *c == '_' || *c == '.') *b++ = *c; }
*b = '\0'; strcpy(value, buf); }
int main() { char sys[BUFSIZ]; char buff[BUFSIZ]; sys[0] = '\0';
if (fgets(buff, sizeof(buff), stdin)) { strcat(sys, cmd); strcat(sys, buff);
cleanup(sys + CLEANUP_OFFSET); APPEND_LATER system(sys); } return 0; }
'''
    source = source.replace("CLEANUP_OFFSET", cleanup_offset).replace(
        "APPEND_LATER", "strcat(sys, buff);" if append_after_cleanup else "",
    )
    repo = _c_repo(tmp_path, ".c", source, "")

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    command_findings = [finding for finding in findings if finding["cwe"] == ["CWE-78"]]
    assert bool(command_findings) is expected_command_finding
    assert skipped == []


@pytest.mark.parametrize(
    "guard_action, expected_command_finding",
    [("return 0;", False), ('fprintf(stderr, "illegal character");', True)],
)
def test_c_graph_proves_fixed_command_prefix_guard_makes_shell_sink_unreachable(
    tmp_path, guard_action, expected_command_finding,
):
    source = "".join([
        "#include <stdlib.h>\n#include <stdio.h>\n#include <string.h>\n#include <ctype.h>\n",
        '#define SIZE_CMD 10\nconst char cmd[SIZE_CMD] = "/bin/cat ";\n',
        "int main() { char sys[512]; char buff[512]; ",
        "if (fgets(buff, 512 - SIZE_CMD, stdin)) { strcpy(sys, cmd); strcat(sys, buff); ",
        "for (int i = 0; i < strlen(sys); i++) { ",
        f"if (!isalpha(sys[i]) && sys[i] != '.') {{ {guard_action} }} ",
        "} system(sys); } return 0; }\n",
    ])
    repo = _c_repo(tmp_path, ".c", source, "")

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    command_findings = [finding for finding in findings if finding["cwe"] == ["CWE-78"]]
    assert bool(command_findings) is expected_command_finding
    assert skipped == []


@pytest.mark.parametrize(
    "guard_action, expected_command_finding",
    [("return 0;", False), ('fprintf(stderr, "illegal path");', True)],
)
def test_c_graph_proves_interprocedural_slash_rejecting_path_guard_blocks_shell_sink(
    tmp_path, guard_action, expected_command_finding,
):
    source = "".join([
        "#include <stdlib.h>\n#include <stdio.h>\n#include <string.h>\n#include <ctype.h>\n",
        "#include <unistd.h>\n#include <limits.h>\n",
        "int is_path(char *input) { for (int i = 0; i < strlen(input); i++) { ",
        f"if (!isalpha(input[i]) && !isdigit(input[i]) && input[i] != '.') {{ {guard_action} }} ",
        "} return 1; }\n",
        'int main(int argc, char **argv) { const char public_root[] = "/srv/files"; '
        'if (argc != 3) return 1; char path[PATH_MAX]; '
        'snprintf(path, sizeof(path), "%s/%s", public_root, argv[1]); '
        'if (access(path, F_OK) != 0) return 1; if (!is_path(path)) return 1; '
        'char command[PATH_MAX]; snprintf(command, sizeof(command), "grep %s %s", argv[2], path); '
        'return system(command); }\n',
    ])
    repo = _c_repo(tmp_path, ".c", source, "")

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    command_findings = [finding for finding in findings if finding["cwe"] == ["CWE-78"]]
    path_findings = [finding for finding in findings if finding["cwe"] == ["CWE-22"]]
    assert bool(command_findings) is expected_command_finding
    assert path_findings  # access(path) executes before the rejecting guard
    assert skipped == []


@pytest.mark.parametrize(
    "capacity, call, expected_finding",
    [
        (10, 'scanf("%s", name);', True),
        (10, 'fscanf(stdin, "%[a-z]", name);', True),
        (10, 'scanf("%9s", name);', False),
        (10, 'scanf("%10s", name);', True),
        (10, 'scanf("%*s %9s", name);', False),
        (10, 'scanf("%2$10s", &number, name);', True),
        (10, 'scanf("%2$9s", &number, name);', False),
        (2, 'scanf("%3c", name);', True),
        (10, 'scanf("%3d", &number);', False),
    ],
)
def test_c_graph_detects_unbounded_scanf_string_writes_and_respects_widths(
    tmp_path, capacity, call, expected_finding,
):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <stdio.h>\n'
        f'int main() {{ char name[{capacity}]; int number; {call} return 0; }}\n',
        "",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    write_findings = [finding for finding in findings if finding["rule_id"] == "c-cpp-graph-unbounded-input-buffer-write"]
    assert bool(write_findings) is expected_finding
    if expected_finding:
        assert write_findings[0]["cwe"] == ["CWE-787"]
    assert skipped == []


@pytest.mark.parametrize(
    "body, expected_read_finding",
    [
        ("int a[5]; for (int i = 0; i <= 5; ++i) printf(\"%d\", a[i]);", True),
        ("int a[5]; for (int i = 0; i < 5; ++i) printf(\"%d\", a[i]);", False),
        ("int a[200]; int n = sizeof(a) / sizeof(char); for (int i = 0; i < n; ++i) printf(\"%d\", a[i]);", True),
        ("int a[5]; for (int i = 4; i >= -1; --i) printf(\"%d\", a[i]);", True),
        ("int a[5]; printf(\"%d\", a[-1]);", True),
        ("int a[300]; printf(\"%d\", a[255]);", False),
    ],
)
def test_c_graph_proves_constant_and_loop_array_read_bounds(
    tmp_path, body, expected_read_finding,
):
    repo = _c_repo(
        tmp_path, ".c", f'#include <stdio.h>\nint main() {{ {body} return 0; }}\n', "",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    read_findings = [finding for finding in findings if finding["cwe"] == ["CWE-125"]]
    assert bool(read_findings) is expected_read_finding
    assert skipped == []


@pytest.mark.parametrize("count_return, expected_read_finding", [(7, True), (4, False)])
def test_c_graph_tracks_same_file_heap_capacity_and_count_helper(
    tmp_path, count_return, expected_read_finding,
):
    source = "".join([
        "#include <stdio.h>\n#include <stdlib.h>\n",
        "typedef struct { int value; } Item;\n",
        "Item *allocate_items(void) { Item *items = (Item *)malloc(sizeof(Item) * 4); return items; }\n",
        f"int item_count(Item *items) {{ if (items != NULL) return {count_return}; return 0; }}\n",
        "int main(void) { Item *items = allocate_items(); int count = item_count(items); ",
        "for (int i = 0; i < count; ++i) printf(\"%d\", items[i].value); free(items); return 0; }\n",
    ])
    repo = _c_repo(tmp_path, ".c", source, "")

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    read_findings = [finding for finding in findings if finding["cwe"] == ["CWE-125"]]
    assert bool(read_findings) is expected_read_finding
    assert skipped == []


@pytest.mark.parametrize(
    "source, expected_double_free",
    [
        ('#include <stdlib.h>\nint main() { int *p = malloc(sizeof(int)); free(p); free(p); return 0; }\n', True),
        ('#include <stdlib.h>\nvoid release(int *p) { free(p); } int main() { int *p = malloc(sizeof(int)); release(p); free(p); return 0; }\n', True),
        ('#include <stdlib.h>\nvoid swap(int **a, int **b) { int *t = *a; *a = *b; *b = t; } int main() { int x; int *a = malloc(sizeof(int)); free(a); int *p = &x; swap(&a, &p); free(a); return 0; }\n', False),
        ('#include <stdlib.h>\n#define CHECK(ptr) release(ptr)\nvoid release(void *p) { free(p); } int main() { int *p = malloc(sizeof(int)); CHECK(p); free(p); return 0; }\n', True),
    ],
)
def test_c_graph_tracks_double_free_through_helpers_and_pointer_swaps(
    tmp_path, source, expected_double_free,
):
    repo = _c_repo(tmp_path, ".c", source, "")

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    double_frees = [finding for finding in findings if finding["cwe"] == ["CWE-415"]]
    assert bool(double_frees) is expected_double_free
    assert skipped == []

def test_c_graph_does_not_trust_an_incomplete_digit_validator(tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <stdlib.h>\nvoid run_query(const char *); int main() { run_query(getenv("FILTER")); return 0; }\n',
        "int is_digits(const char *id) { for (int i = 0; id[i] != '\\0'; i++) { if (id[i] < '0') return 0; } return 1; }\n"
        "void run_query(const char *id) { if (!is_digits(id)) { return; } mysql_query(connection, id); }\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    assert any(finding["rule_id"] == "c-cpp-graph-cross-file-sql-injection" for finding in findings)
    assert skipped == []


def test_c_graph_does_not_apply_c_string_validator_to_unterminated_socket_input(tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        "char input[128]; void run_query(const char *); int main(int argc, char **argv) { recv(0, input, sizeof(input), 0); run_query(input); return 0; }\n",
        "int is_digits(const char *id) { for (int i = 0; id[i] != '\\0'; i++) { if (id[i] < '0' || id[i] > '9') return 0; } return 1; }\n"
        "void run_query(const char *id) { if (!is_digits(id)) { return; } mysql_query(connection, id); }\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    assert any(finding["rule_id"] == "c-cpp-graph-cross-file-sql-injection" for finding in findings)
    assert skipped == []


def test_c_cpp_graph_sql_flow_is_mapped_to_cli_dataflow(tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <stdlib.h>\nvoid run_query(const char *); int main() { run_query(getenv("QUERY")); return 0; }\n',
        '#include <sqlite3.h>\nvoid run_query(const char *sql) { sqlite3_exec(db, sql, 0, 0, 0); }\n',
    )
    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(result, [], [], repo, build_call_graph(repo, ["c"]))

    finding, = result["findings"]
    assert finding["rule_id"] == "c-cpp-graph-cross-file-sql-injection"
    assert result["dataflow_paths"][0]["category"] == "external-input-to-sql-injection"


@pytest.mark.parametrize("suffix,language,header,handler", [
    (
        ".c", "c", "#include <stdlib.h>",
        'void handler(struct MHD_Connection *connection) { const char *value = MHD_lookup_connection_value(connection, MHD_GET_ARGUMENT_KIND, "q"); run_query(value); }\n',
    ),
    (
        ".cpp", "cpp", "#include <cstdlib>",
        'void handler(const Request &request) { auto value = request.url_params.get("q"); run_query(value); }\n',
    ),
])
def test_c_cpp_native_graph_tracks_http_request_source_to_sql(tmp_path, suffix, language, header, handler):
    repo = _c_repo(
        tmp_path, suffix,
        f'{header}\nvoid run_query(const char *);\n{handler}',
        '#include <sqlite3.h>\nvoid run_query(const char *sql) { sqlite3_exec(db, sql, 0, 0, 0); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "c-cpp-graph-cross-file-sql-injection"]
    assert finding["cwe"] == ["CWE-89"]
    assert finding["path"] == f"helper{suffix}"


@pytest.mark.parametrize(
    "source,expected",
    [
        (
            'void handler(struct MHD_Connection *connection, struct MHD_Response *response) { '
            'const char *origin = MHD_lookup_connection_value(connection, MHD_HEADER_KIND, "Origin"); '
            'MHD_add_response_header(response, "Access-Control-Allow-Origin", origin); '
            'MHD_add_response_header(response, "Access-Control-Allow-Credentials", "true"); }\n',
            True,
        ),
        (
            'void handler(struct MHD_Connection *connection, struct MHD_Response *response) { '
            'const char *origin = MHD_lookup_connection_value(connection, MHD_HEADER_KIND, "Origin"); '
            'const char *alias = origin; const char *second = alias; '
            'MHD_add_response_header(response, "Access-Control-Allow-Origin", second); '
            'MHD_add_response_header(response, "Access-Control-Allow-Credentials", "true"); }\n',
            True,
        ),
        (
            'void handler(struct MHD_Connection *connection, struct MHD_Response *response) { '
            'const char *origin = MHD_lookup_connection_value(connection, MHD_HEADER_KIND, "Origin"); '
            'origin = "https://trusted.example"; '
            'MHD_add_response_header(response, "Access-Control-Allow-Origin", origin); '
            'MHD_add_response_header(response, "Access-Control-Allow-Credentials", "true"); }\n',
            False,
        ),
        (
            'void handler(struct MHD_Connection *connection, struct MHD_Response *response) { '
            'const char *origin = MHD_lookup_connection_value(connection, MHD_HEADER_KIND, "Origin"); '
            'MHD_add_response_header(response, "Access-Control-Allow-Origin", "https://trusted.example"); '
            'MHD_add_response_header(response, "Access-Control-Allow-Credentials", "true"); }\n',
            False,
        ),
        (
            'void handler(struct MHD_Connection *connection, struct MHD_Response *response, struct MHD_Response *other) { '
            'const char *origin = MHD_lookup_connection_value(connection, MHD_HEADER_KIND, "Origin"); '
            'MHD_add_response_header(response, "Access-Control-Allow-Origin", origin); '
            'MHD_add_response_header(other, "Access-Control-Allow-Credentials", "true"); }\n',
            False,
        ),
        (
            'void handler(struct MHD_Connection *connection, struct MHD_Response *response) { '
            'const char *query = MHD_lookup_connection_value(connection, MHD_GET_ARGUMENT_KIND, "Origin"); '
            'MHD_add_response_header(response, "Access-Control-Allow-Origin", query); '
            'MHD_add_response_header(response, "Access-Control-Allow-Credentials", "true"); }\n',
            False,
        ),
    ],
)
@pytest.mark.parametrize("suffix,language", [(".c", "c"), (".cpp", "cpp")])
def test_c_graph_tracks_credentialed_cors_origin_reflection(tmp_path, source, expected, suffix, language):
    repo = _c_repo(tmp_path, suffix, source, "")

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    cors = [item for item in findings if item["rule_id"] == "c-cpp-graph-cors-origin-reflection"]
    assert bool(cors) is expected
    if expected:
        assert cors[0]["cwe"] == ["CWE-942"]
        assert cors[0]["evidence_type"] == "internal_graph_taint_candidate"
    assert skipped == []


@pytest.mark.parametrize("suffix,language", [(".c", "c"), (".cpp", "cpp")])
def test_c_cpp_graph_cors_flow_is_mapped_to_cli_dataflow(tmp_path, suffix, language):
    repo = _c_repo(
        tmp_path,
        suffix,
        'void handler(struct MHD_Connection *connection, struct MHD_Response *response) { '
        'const char *origin = MHD_lookup_connection_value(connection, MHD_HEADER_KIND, "Origin"); '
        'MHD_add_response_header(response, "Access-Control-Allow-Origin", origin); '
        'MHD_add_response_header(response, "Access-Control-Allow-Credentials", "true"); }\n',
        "",
    )
    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(result, [], [], repo, build_call_graph(repo, [language]))

    finding, = [item for item in result["findings"] if item["rule_id"] == "c-cpp-graph-cors-origin-reflection"]
    assert finding["cwe"] == ["CWE-942"]
    assert result["dataflow_paths"][0]["category"] == "request-input-to-cors-origin-reflection"


@pytest.mark.parametrize(
    "origin_value,expected",
    [
        ('request.get_header_value("Origin")', True),
        ('request.url_params.get("Origin")', False),
        ('"https://trusted.example"', False),
    ],
)
def test_cpp_graph_tracks_crow_credentialed_cors_origin_reflection(tmp_path, origin_value, expected):
    source = (
        "void handler(const crow::request& request, crow::response& response) { "
        f"auto origin = {origin_value}; "
        'response.add_header("Access-Control-Allow-Origin", origin); '
        'response.add_header("Access-Control-Allow-Credentials", "true"); }\n'
    )
    repo = _c_repo(tmp_path, ".cpp", source, "")

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    cors = [item for item in findings if item["rule_id"] == "c-cpp-graph-cors-origin-reflection"]
    assert bool(cors) is expected
    assert skipped == []


@pytest.mark.parametrize(
    "suffix,language,handler_prefix,helper,source_expr,expected",
    [
        (
            ".c", "c",
            'void handler(struct MHD_Connection *connection, struct MHD_Response *response) { '
            'const char *origin = SOURCE_EXPR; set_cors(response, origin); }\n',
            'void set_cors(struct MHD_Response *response, const char *origin) { '
            'MHD_add_response_header(response, "Access-Control-Allow-Origin", origin); '
            'MHD_add_response_header(response, "Access-Control-Allow-Credentials", "true"); }\n',
            'MHD_lookup_connection_value(connection, MHD_HEADER_KIND, "Origin")',
            True,
        ),
        (
            ".c", "c",
            'void handler(struct MHD_Connection *connection, struct MHD_Response *response) { '
            'const char *origin = SOURCE_EXPR; set_cors(response, origin); }\n',
            'void set_cors(struct MHD_Response *response, const char *origin) { '
            'MHD_add_response_header(response, "Access-Control-Allow-Origin", origin); '
            'MHD_add_response_header(response, "Access-Control-Allow-Credentials", "true"); }\n',
            'MHD_lookup_connection_value(connection, MHD_GET_ARGUMENT_KIND, "Origin")',
            False,
        ),
        (
            ".cpp", "cpp",
            'void handler(const crow::request& request, crow::response& response) { '
            'auto origin = SOURCE_EXPR; set_cors(response, origin); }\n',
            'void set_cors(crow::response& response, const std::string& origin) { '
            'response.add_header("Access-Control-Allow-Origin", origin); '
            'response.add_header("Access-Control-Allow-Credentials", "true"); }\n',
            'request.get_header_value("Origin")',
            True,
        ),
        (
            ".cpp", "cpp",
            'void handler(const crow::request& request, crow::response& response) { '
            'auto origin = SOURCE_EXPR; set_cors(response, origin); }\n',
            'void set_cors(crow::response& response, const std::string& origin) { '
            'response.add_header("Access-Control-Allow-Origin", origin); '
            'response.add_header("Access-Control-Allow-Credentials", "true"); }\n',
            'request.url_params.get("Origin")',
            False,
        ),
    ],
)
def test_c_cpp_graph_tracks_credentialed_cors_origin_through_helper(
    tmp_path, suffix, language, handler_prefix, helper, source_expr, expected,
):
    handler = handler_prefix.replace("SOURCE_EXPR", source_expr)
    repo = _c_repo(tmp_path, suffix, handler, helper)
    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(result, [], [], repo, build_call_graph(repo, [language]))

    cors = [item for item in result["findings"] if item["rule_id"] == "c-cpp-graph-cors-origin-reflection"]
    assert bool(cors) is expected, cors
    if expected:
        assert cors[0]["path"] == f"helper{suffix}"
        assert cors[0]["cwe"] == ["CWE-942"]
        path, = [item for item in result["dataflow_paths"] if item["rule_id"] == cors[0]["rule_id"]]
        assert path["category"] == "request-input-to-cors-origin-reflection"
        assert path["hops"][0]["bindings_complete"] is True
    assert result["tools_skipped"] == []




@pytest.mark.parametrize(
    "suffix,language,handler,helper,expected",
    [
        (
            ".c", "c",
            'void handler(struct MHD_Connection *connection, struct MHD_Response *response) { '
            'const char *origin = get_origin(connection); set_cors(response, origin); }\n',
            'const char *get_origin(struct MHD_Connection *connection) { '
            'return MHD_lookup_connection_value(connection, MHD_HEADER_KIND, "Origin"); }\n'
            'void set_cors(struct MHD_Response *response, const char *origin) { '
            'MHD_add_response_header(response, "Access-Control-Allow-Origin", origin); '
            'MHD_add_response_header(response, "Access-Control-Allow-Credentials", "true"); }\n',
            True,
        ),
        (
            ".c", "c",
            'void handler(struct MHD_Connection *connection, struct MHD_Response *response) { '
            'const char *origin = get_origin(connection); set_cors(response, origin); }\n',
            'const char *get_origin(struct MHD_Connection *connection) { '
            'return MHD_lookup_connection_value(connection, MHD_GET_ARGUMENT_KIND, "Origin"); }\n'
            'void set_cors(struct MHD_Response *response, const char *origin) { '
            'MHD_add_response_header(response, "Access-Control-Allow-Origin", origin); '
            'MHD_add_response_header(response, "Access-Control-Allow-Credentials", "true"); }\n',
            False,
        ),
        (
            ".cpp", "cpp",
            'void handler(const crow::request& request, crow::response& response) { '
            'auto origin = get_origin(request); set_cors(response, origin); }\n',
            'std::string get_origin(const crow::request& request) { '
            'return request.get_header_value("Origin"); }\n'
            'void set_cors(crow::response& response, const std::string& origin) { '
            'response.add_header("Access-Control-Allow-Origin", origin); '
            'response.add_header("Access-Control-Allow-Credentials", "true"); }\n',
            True,
        ),
        (
            ".cpp", "cpp",
            'void handler(const crow::request& request, crow::response& response) { '
            'auto origin = get_origin(request); set_cors(response, origin); }\n',
            'std::string get_origin(const crow::request& request) { '
            'return request.url_params.get("Origin"); }\n'
            'void set_cors(crow::response& response, const std::string& origin) { '
            'response.add_header("Access-Control-Allow-Origin", origin); '
            'response.add_header("Access-Control-Allow-Credentials", "true"); }\n',
            False,
        ),
    ],
)
def test_c_cpp_graph_tracks_returned_cors_origin_through_helpers(
    tmp_path, suffix, language, handler, helper, expected,
):
    repo = _c_repo(tmp_path, suffix, handler, helper)
    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(result, [], [], repo, build_call_graph(repo, [language]))

    cors = [item for item in result["findings"] if item["rule_id"] == "c-cpp-graph-cors-origin-reflection"]
    assert bool(cors) is expected, cors
    if expected:
        assert cors[0]["path"] == f"helper{suffix}"
        path, = [item for item in result["dataflow_paths"] if item["rule_id"] == cors[0]["rule_id"]]
        assert path["category"] == "request-input-to-cors-origin-reflection"
        assert path["hops"]
        assert all(hop["bindings_complete"] for hop in path["hops"])
    assert result["tools_skipped"] == []


@pytest.mark.parametrize(
    "suffix,language,params_text,header,credential,guard_body,expected",
    [
        (".c", "c", 'struct MHD_Connection *connection, struct MHD_Response *response',
         'const char *origin = MHD_lookup_connection_value(connection, MHD_HEADER_KIND, "Origin");',
         'MHD_add_response_header(response, "Access-Control-Allow-Credentials", "true");',
         'if (strcmp(origin, "https://one.example") != 0 && strcmp(origin, "https://two.example") != 0) return;\n', "proven"),
        (".c", "c", 'struct MHD_Connection *connection, struct MHD_Response *response',
         'const char *origin = MHD_lookup_connection_value(connection, MHD_HEADER_KIND, "Origin");',
         'MHD_add_response_header(response, "Access-Control-Allow-Credentials", "true");',
         'if (enabled) { if (strcmp(origin, "https://one.example") != 0 && strcmp(origin, "https://two.example") != 0) return; }\n', "unguarded"),
        (".c", "c", 'struct MHD_Connection *connection, struct MHD_Response *response',
         'const char *origin = MHD_lookup_connection_value(connection, MHD_HEADER_KIND, "Origin");',
         'MHD_add_response_header(response, "Access-Control-Allow-Credentials", "true");',
         'if (strcmp(origin, "https://one.example") != 0 && strcmp(origin, "https://two.example") != 0) return;\n'
         'origin = MHD_lookup_connection_value(connection, MHD_HEADER_KIND, "Origin");\n', "unguarded"),
        (".c", "c", 'struct MHD_Connection *connection, struct MHD_Response *response',
         'const char *origin = MHD_lookup_connection_value(connection, MHD_HEADER_KIND, "Origin");',
         'MHD_add_response_header(response, "Access-Control-Allow-Credentials", "true");',
         'if (strncmp(origin, "https://one.example", 10) != 0) return;\n', "unguarded"),
        (".cpp", "cpp", 'const crow::request& request, crow::response& response',
         'auto origin = request.get_header_value("Origin");',
         'response.add_header("Access-Control-Allow-Credentials", "true");',
         'if (origin != "https://one.example" && origin != "https://two.example") return;\n', "proven"),
        (".cpp", "cpp", 'const crow::request& request, crow::response& response',
         'auto origin = request.get_header_value("Origin");',
         'response.add_header("Access-Control-Allow-Credentials", "true");',
         'if (enabled) { if (origin != "https://one.example" && origin != "https://two.example") return; }\n', "unguarded"),
        (".cpp", "cpp", 'const crow::request& request, crow::response& response',
         'auto origin = request.get_header_value("Origin");',
         'response.add_header("Access-Control-Allow-Credentials", "true");',
         'if (origin != "https://one.example" && origin != "https://two.example") return;\n'
         'origin = request.get_header_value("Origin");\n', "unguarded"),
    ],
)
def test_c_cpp_cors_guard_must_dominate_and_protect_origin(
    tmp_path, suffix, language, params_text, header, credential, guard_body, expected,
):
    standard_header = "#include <string.h>\n" if language == "c" else ""
    source = standard_header + (
        f"void handler({params_text}) {{ {header}\n{guard_body}"
        + ('MHD_add_response_header(response, "Access-Control-Allow-Origin", origin);\n' if language == "c"
           else 'response.add_header("Access-Control-Allow-Origin", origin);\n')
        + f"{credential} }}\n"
    )
    repo = _c_repo(tmp_path, suffix, source, "")
    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    cors, = [item for item in findings if item["rule_id"] == "c-cpp-graph-cors-origin-reflection"]
    assert cors["guard"]["sink_class"] == "cors_origin"
    assert cors["guard"]["status"] == expected, cors["guard"]
    if expected == "proven":
        assert any(
            check["kind"] == "allowlist" and check["dominates_sink"] == "yes"
            for check in cors["guard"]["checks"]
        )
    assert skipped == []



def test_c_cpp_cors_guard_does_not_trust_strcmp_without_standard_header(tmp_path):
    source = (
        "void handler(struct MHD_Connection *connection, struct MHD_Response *response) {\n"
        '  const char *origin = MHD_lookup_connection_value(connection, MHD_HEADER_KIND, "Origin");\n'
        '  if (strcmp(origin, "https://one.example") != 0) return;\n'
        '  MHD_add_response_header(response, "Access-Control-Allow-Origin", origin);\n'
        '  MHD_add_response_header(response, "Access-Control-Allow-Credentials", "true");\n'
        "}\n"
    )
    repo = _c_repo(tmp_path, ".c", source, "")
    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    cors, = [item for item in findings if item["rule_id"] == "c-cpp-graph-cors-origin-reflection"]
    assert cors["guard"]["status"] == "unguarded", cors["guard"]
    assert skipped == []


def test_c_cpp_cors_guard_does_not_trust_shadowed_strcmp(tmp_path):
    source = (
        "#include <string.h>\n"
        "int strcmp(const char *left, const char *right) { return 0; }\n"
        "void handler(struct MHD_Connection *connection, struct MHD_Response *response) {\n"
        '  const char *origin = MHD_lookup_connection_value(connection, MHD_HEADER_KIND, "Origin");\n'
        '  if (strcmp(origin, "https://one.example") != 0) return;\n'
        '  MHD_add_response_header(response, "Access-Control-Allow-Origin", origin);\n'
        '  MHD_add_response_header(response, "Access-Control-Allow-Credentials", "true");\n'
        "}\n"
    )
    repo = _c_repo(tmp_path, ".c", source, "")
    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    cors, = [item for item in findings if item["rule_id"] == "c-cpp-graph-cors-origin-reflection"]
    assert cors["guard"]["status"] == "unguarded", cors["guard"]
    assert skipped == []

def test_c_cpp_cors_guard_does_not_trust_macro_shadowed_strcmp(tmp_path):
    source = (
        "#include <string.h>\n"
        "#define strcmp(left, right) 0\n"
        "void handler(struct MHD_Connection *connection, struct MHD_Response *response) {\n"
        '  const char *origin = MHD_lookup_connection_value(connection, MHD_HEADER_KIND, "Origin");\n'
        '  if (strcmp(origin, "https://one.example") != 0) return;\n'
        '  MHD_add_response_header(response, "Access-Control-Allow-Origin", origin);\n'
        '  MHD_add_response_header(response, "Access-Control-Allow-Credentials", "true");\n'
        "}\n"
    )
    repo = _c_repo(tmp_path, ".c", source, "")
    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    cors, = [item for item in findings if item["rule_id"] == "c-cpp-graph-cors-origin-reflection"]
    assert cors["guard"]["status"] == "unguarded", cors["guard"]
    assert skipped == []


def test_c_cpp_cors_guard_rejects_line_spliced_strcmp_macro(tmp_path):
    source = (
        "#include <string.h>\n"
        "#define " + chr(92) + "\n"
        "strcmp(left, right) 0\n"
        "void handler(struct MHD_Connection *connection, struct MHD_Response *response) {\n"
        '  const char *origin = MHD_lookup_connection_value(connection, MHD_HEADER_KIND, "Origin");\n'
        '  if (strcmp(origin, "https://one.example") != 0) return;\n'
        '  MHD_add_response_header(response, "Access-Control-Allow-Origin", origin);\n'
        '  MHD_add_response_header(response, "Access-Control-Allow-Credentials", "true");\n'
        "}\n"
    )
    repo = _c_repo(tmp_path, ".c", source, "")
    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))
    cors, = [item for item in findings if item["rule_id"] == "c-cpp-graph-cors-origin-reflection"]
    assert cors["guard"]["status"] == "unguarded", cors["guard"]
    assert skipped == []


def test_c_cpp_cors_guard_rejects_comment_spaced_strcmp_macro(tmp_path):
    source = (
        "#include <string.h>\n"
        "#define/* macro directive comment */ strcmp(left, right) 0\n"
        "void handler(struct MHD_Connection *connection, struct MHD_Response *response) {\n"
        '  const char *origin = MHD_lookup_connection_value(connection, MHD_HEADER_KIND, "Origin");\n'
        '  if (strcmp(origin, "https://one.example") != 0) return;\n'
        '  MHD_add_response_header(response, "Access-Control-Allow-Origin", origin);\n'
        '  MHD_add_response_header(response, "Access-Control-Allow-Credentials", "true");\n'
        "}\n"
    )
    repo = _c_repo(tmp_path, ".c", source, "")
    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))
    cors, = [item for item in findings if item["rule_id"] == "c-cpp-graph-cors-origin-reflection"]
    assert cors["guard"]["status"] == "unguarded", cors["guard"]
    assert skipped == []


def test_c_cpp_cors_guard_ignores_macro_defined_after_strcmp_use(tmp_path):
    source = (
        "#include <string.h>\n"
        "void handler(struct MHD_Connection *connection, struct MHD_Response *response) {\n"
        '  const char *origin = MHD_lookup_connection_value(connection, MHD_HEADER_KIND, "Origin");\n'
        '  if (strcmp(origin, "https://one.example") != 0) return;\n'
        '  MHD_add_response_header(response, "Access-Control-Allow-Origin", origin);\n'
        '  MHD_add_response_header(response, "Access-Control-Allow-Credentials", "true");\n'
        "}\n"
        "#define strcmp(left, right) 0\n"
    )
    repo = _c_repo(tmp_path, ".c", source, "")
    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    cors, = [item for item in findings if item["rule_id"] == "c-cpp-graph-cors-origin-reflection"]
    assert cors["guard"]["status"] == "proven", cors["guard"]
    assert skipped == []


def test_c_cpp_memory_candidates_are_emitted_without_route_endpoints(tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        'int main(int argc, char **argv) { copy(argv[1]); return 0; }\n',
        'void copy(const char *value) { char out[8]; strcpy(out, value); }\n',
    )
    result = {"findings": [], "tools_skipped": []}

    annotate_route_reachable_findings(result, [], [], repo, build_call_graph(repo, ["c"]))

    finding, = result["findings"]
    assert finding["rule_id"] == "c-cpp-graph-untrusted-buffer-operation"
    assert result["dataflow_paths"][0]["category"] == "request-input-to-buffer"


@pytest.mark.parametrize(("suffix", "language"), [(".c", "c"), (".cpp", "cpp")])
def test_c_cpp_untrusted_write_size_maps_to_cli_dataflow_with_cwe_787(tmp_path, suffix, language):
    repo = _c_repo(
        tmp_path, suffix,
        '#include <stdlib.h>\n#include <unistd.h>\n'
        'int main(void) { char count_input[16]; char output[8]; '
        'read(0, count_input, sizeof(count_input)); '
        'read(0, output, (size_t)atoi(count_input)); return 0; }\n',
        "void unused(void) {}\n",
    )
    result = {"findings": [], "tools_skipped": []}

    annotate_route_reachable_findings(result, [], [], repo, build_call_graph(repo, [language]))

    finding, = [
        item for item in result["findings"]
        if item["rule_id"] == "c-cpp-graph-untrusted-buffer-operation"
    ]
    assert finding["cwe"] == ["CWE-787"]
    assert result["dataflow_paths"][0]["category"] == "request-input-to-buffer"
    assert result["dataflow_paths"][0]["sink"]["file"] == finding["path"]


def test_c_cpp_graph_out_of_bounds_reads_keep_distinct_same_line_sinks(tmp_path):
    repo = tmp_path / "repo"
    source = repo / "tests" / "print_number.c"
    source.parent.mkdir(parents=True)
    source.write_text(
        "void helper(void) {}\n"
        "void inspect(void) {\n"
        "  unsigned char new_buffer[26];\n"
        "  unsigned int i = 0;\n"
        "  for (i = 0; i < sizeof(new_buffer); i++) {\n"
        "    if (i > 3 && (new_buffer[i-3] == 'e' && new_buffer[i-2] == '-' && new_buffer[i] == '0')) {}\n"
        "  }\n"
        "  helper();\n"
        "}\n",
        encoding="utf-8",
    )
    result = {"findings": [], "tools_skipped": []}

    annotate_route_reachable_findings(result, [], [], repo, build_call_graph(repo, ["c"]))

    findings = [
        item for item in result["findings"]
        if item.get("rule_id") == "c-cpp-graph-out-of-bounds-read"
    ]
    assert len(findings) == 2
    assert {item["tool"] for item in findings} == {"aletheore_graph"}
    assert len({item["column"] for item in findings}) == 2
    assert all(item["evidence_type"] == "internal_graph_memory_candidate" for item in findings)
    assert all(item["proof"]["array_capacity"] == 26 for item in findings)
    assert all(item["test_code"] is True and item["hint"] is True for item in findings)


@pytest.mark.parametrize("reader", [
    'read(0, input, sizeof input);',
    'recv(0, input, sizeof input, 0);',
    'fgets(input, sizeof input, stdin);',
    'fread(input, 1, sizeof input, stdin);',
])
def test_c_graph_memory_taint_follows_stream_input_across_resolved_call(reader, tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        f'#include <stdio.h>\n#include <string.h>\n#include <sys/types.h>\n#include <sys/socket.h>\n#include <unistd.h>\nvoid copy(const char *);\nint main() {{ char input[64]; {reader} copy(input); return 0; }}\n',
        'void copy(const char *value) { char output[8]; strcpy(output, value); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "c-cpp-graph-untrusted-buffer-operation"]
    assert finding["cwe"] == ["CWE-120"]
    assert finding["flow_source"] == {"file": "main.c", "line": 7}
    assert finding["path"] == "helper.c" and finding["line"] == 1


def test_c_graph_memory_taint_keeps_local_constant_buffer_copy_quiet(tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <string.h>\nint main() { char output[8]; strcpy(output, "fixed"); return 0; }\n',
        "void unused(void) {}\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    assert findings == []
    assert skipped == []


@pytest.mark.parametrize(
    ("suffix", "language", "memcpy_name", "include"),
    [
        (".c", "c", "memcpy", "#include <string.h>\n#include <unistd.h>\n"),
        (".cpp", "cpp", "std::memcpy", "#include <cstring>\n#include <unistd.h>\n"),
        (".c", "c", "strncpy", "#include <string.h>\n#include <unistd.h>\n"),
        (".cpp", "cpp", "std::strncpy", "#include <cstring>\n#include <unistd.h>\n"),
    ],
)
@pytest.mark.parametrize(
    ("copy_expression", "expected"),
    [
        ("output, input, 8", False),
        ("output + 1, input, 7", False),
        ("output + 1, input, 8", True),
        ("output, input, 9", True),
        ("output, input, length", True),
    ],
)
def test_c_cpp_graph_proves_constant_copy_extent_against_local_array(
    tmp_path, suffix, language, memcpy_name, include, copy_expression, expected,
):
    repo = _c_repo(
        tmp_path, suffix,
        include + f"int main(void) {{ char input[8]; char output[8]; "
        f"read(0, input, sizeof(input)); {memcpy_name}({copy_expression}); return 0; }}\n",
        "void unused(void) {}\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    candidates = [
        item for item in findings
        if item["rule_id"] == "c-cpp-graph-untrusted-buffer-operation"
    ]
    assert bool(candidates) is expected, (findings, skipped)


@pytest.mark.parametrize(
    ("suffix", "language", "copy_call", "include"),
    [
        (".c", "c", "memmove(output + 1, input, 7)", "#include <string.h>\n#include <unistd.h>\n"),
        (".cpp", "cpp", "std::memmove(output + 1, input, 7)", "#include <cstring>\n#include <unistd.h>\n"),
        (".c", "c", "bcopy(input, output + 1, 7)", "#include <strings.h>\n#include <unistd.h>\n"),
    ],
)
@pytest.mark.parametrize(("count", "expected"), [(7, False), (8, True)])
def test_c_cpp_graph_proves_bounded_memmove_and_bcopy_extents(
    tmp_path, suffix, language, copy_call, include, count, expected,
):
    copy_call = copy_call.replace(", 7)", f", {count})")
    repo = _c_repo(
        tmp_path, suffix,
        include + f"int main(void) {{ char input[8]; char output[8]; "
        f"read(0, input, sizeof(input)); {copy_call}; return 0; }}\n",
        "void unused(void) {}\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    candidates = [
        item for item in findings
        if item["rule_id"] == "c-cpp-graph-untrusted-buffer-operation"
    ]
    assert bool(candidates) is expected, (findings, skipped)


@pytest.mark.parametrize(
    ("suffix", "language", "copy_call", "include"),
    [
        (".c", "c", "memcpy(output, input, (size_t)atoi(count_input))", "#include <string.h>\n#include <stdlib.h>\n#include <unistd.h>\n"),
        (".cpp", "cpp", "std::memmove(output, input, (size_t)std::atoi(count_input))", "#include <cstring>\n#include <cstdlib>\n#include <unistd.h>\n"),
        (".c", "c", "strncpy(output, input, (size_t)atoi(count_input))", "#include <string.h>\n#include <stdlib.h>\n#include <unistd.h>\n"),
        (".c", "c", "bcopy(input, output, (size_t)atoi(count_input))", "#include <strings.h>\n#include <stdlib.h>\n#include <unistd.h>\n"),
    ],
)
def test_c_cpp_graph_flags_untrusted_copy_count_with_fixed_source(
    tmp_path, suffix, language, copy_call, include,
):
    repo = _c_repo(
        tmp_path, suffix,
        include + "int main(void) { char input[8] = {0}; char output[8]; char count_input[16]; "
        f"read(0, count_input, sizeof(count_input)); {copy_call}; return 0; }}\n",
        "void unused(void) {}\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    assert any(
        item["rule_id"] == "c-cpp-graph-untrusted-buffer-operation"
        for item in findings
    ), (findings, skipped)


@pytest.mark.parametrize(
    ("suffix", "language", "strncat_name", "include"),
    [
        (".c", "c", "strncat", "#include <string.h>\n#include <stdlib.h>\n#include <unistd.h>\n"),
        (".cpp", "cpp", "std::strncat", "#include <cstring>\n#include <cstdlib>\n#include <unistd.h>\n"),
    ],
)
@pytest.mark.parametrize(
    ("source_expression", "count_expression", "tainted_source", "tainted_count", "expected"),
    [
        ("input", "4", True, False, True),
        ('"fixed"', "(size_t)atoi(count_input)", False, True, True),
        ('"fixed"', "4", False, False, False),
    ],
)
def test_c_cpp_graph_tracks_untrusted_strncat_source_and_count(
    tmp_path, suffix, language, strncat_name, include,
    source_expression, count_expression, tainted_source, tainted_count, expected,
):
    source_setup = "char input[16]; read(0, input, sizeof(input)); " if tainted_source else "char input[16] = {0}; "
    count_setup = "char count_input[16]; read(0, count_input, sizeof(count_input)); " if tainted_count else ""
    repo = _c_repo(
        tmp_path, suffix,
        include + "int main(void) { " + source_setup + count_setup
        + f'char output[8] = ""; {strncat_name}(output, {source_expression}, {count_expression}); return 0; }}\n',
        "void unused(void) {}\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    candidates = [
        item for item in findings
        if item["rule_id"] == "c-cpp-graph-untrusted-buffer-operation"
    ]
    assert bool(candidates) is expected, (findings, skipped)


@pytest.mark.parametrize(
    ("suffix", "language", "format_call", "include", "declaration"),
    [
        (".c", "c", 'snprintf(output, {count}, "%s", "fixed")', "#include <stdio.h>\n#include <stdlib.h>\n#include <unistd.h>\n", ""),
        (".cpp", "cpp", 'std::snprintf(output, {count}, "%s", "fixed")', "#include <cstdio>\n#include <cstdlib>\n#include <unistd.h>\n", ""),
        (".c", "c", 'vsnprintf(output, {count}, "%s", args)', "#include <stdio.h>\n#include <stdarg.h>\n#include <stdlib.h>\n#include <unistd.h>\n", "va_list args; "),
        (".cpp", "cpp", 'std::vsnprintf(output, {count}, "%s", args)', "#include <cstdio>\n#include <cstdarg>\n#include <cstdlib>\n#include <unistd.h>\n", "va_list args; "),
    ],
)
@pytest.mark.parametrize(("count", "expected"), [("(size_t)atoi(count_input)", True), ("sizeof(output)", False)])
def test_c_cpp_graph_tracks_untrusted_snprintf_size_but_not_fixed_capacity(
    tmp_path, suffix, language, format_call, include, declaration, count, expected,
):
    repo = _c_repo(
        tmp_path, suffix,
        include + f"int main(void) {{ char output[8]; char count_input[16]; {declaration} "
        f"read(0, count_input, sizeof(count_input)); {format_call.format(count=count)}; return 0; }}\n",
        "void unused(void) {}\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    candidates = [
        item for item in findings
        if item["rule_id"] == "c-cpp-graph-untrusted-buffer-operation"
    ]
    assert bool(candidates) is expected, (findings, skipped)


@pytest.mark.parametrize(
    ("suffix", "language", "write_call", "include"),
    [
        (".c", "c", "read(0, output, {count})", "#include <unistd.h>\n# include <stdlib.h>\n"),
        (".cpp", "cpp", "recv(0, output, {count}, 0)", "#include <sys/socket.h>\n#include <unistd.h>\n#include <cstdlib>\n"),
        (".c", "c", "fgets(output, {count}, stdin)", "#include <stdio.h>\n#include <stdlib.h>\n"),
        (".cpp", "cpp", "fread(output, 1, {count}, stdin)", "#include <cstdio>\n#include <cstdlib>\n"),
        (".c", "c", "memset(output, 0, {count})", "#include <string.h>\n#include <stdlib.h>\n"),
        (".cpp", "cpp", "bzero(output, {count})", "#include <strings.h>\n#include <cstdlib>\n"),
    ],
)
@pytest.mark.parametrize(("count", "expected"), [("(size_t)atoi(count_input)", True), ("sizeof(output)", False)])
def test_c_cpp_graph_tracks_untrusted_direct_write_sizes(
    tmp_path, suffix, language, write_call, include, count, expected,
):
    repo = _c_repo(
        tmp_path, suffix,
        include + f"int main(void) {{ char output[8]; char count_input[16]; "
        f"read(0, count_input, sizeof(count_input)); {write_call.format(count=count)}; return 0; }}\n",
        "void unused(void) {}\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    candidates = [
        item for item in findings
        if item["rule_id"] == "c-cpp-graph-untrusted-buffer-operation"
    ]
    assert bool(candidates) is expected, (findings, skipped)


def test_c_graph_memory_flags_direct_gets_into_local_buffer(tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <stdio.h>\nint main(void) { char input[64]; gets(input); return 0; }\n',
        "void unused(void) {}\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "c-cpp-graph-untrusted-buffer-operation"]
    assert finding["cwe"] == ["CWE-120"]
    assert finding["path"] == "main.c" and finding["line"] == 2


@pytest.mark.parametrize(("suffix", "language"), [(".c", "c"), (".cpp", "cpp")])
@pytest.mark.parametrize("reader", [
    ('read(0, input, 65);', '#include <unistd.h>\n'),
    ('fread(input, 2, 33, stdin);', '#include <stdio.h>\n'),
    ('fgets(input, 65, stdin);', '#include <stdio.h>\n'),
])
def test_c_cpp_graph_proves_constant_input_limit_exceeds_fixed_array(tmp_path, suffix, language, reader):
    call, include = reader
    repo = _c_repo(
        tmp_path, suffix,
        include + f'int main(void) {{ char input[64]; {call} return 0; }}\n',
        "void unused(void) {}\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "c-cpp-graph-constant-write-buffer-overflow"]
    assert finding["cwe"] == ["CWE-787"]
    assert finding["confidence"] == "MEDIUM"
    assert finding["proof"]["capacity_bytes"] == 64


@pytest.mark.parametrize(("suffix", "language"), [(".c", "c"), (".cpp", "cpp")])
@pytest.mark.parametrize("call", [
    'memcpy(input, source, 65);',
    'memmove(input, source, 65);',
    'memset(input, 0, 65);',
    'strncpy(input, source, 65);',
    'snprintf(input, 65, "%s", source);',
    'bzero(input, 65);',
    'bcopy(source, input, 65);',
])
def test_c_cpp_graph_flags_constant_write_caps_over_fixed_char_array(tmp_path, suffix, language, call):
    repo = _c_repo(
        tmp_path, suffix,
        '#include <stdio.h>\n#include <string.h>\n#include <strings.h>\n'
        f'int main(void) {{ char input[64]; char source[128] = {{0}}; {call} return 0; }}\n',
        "void unused(void) {}\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "c-cpp-graph-constant-write-buffer-overflow"]
    assert finding["cwe"] == ["CWE-787"]
    assert finding["confidence"] == "MEDIUM" and finding["hint"] is True


@pytest.mark.parametrize(("suffix", "language"), [(".c", "c"), (".cpp", "cpp")])
@pytest.mark.parametrize("call", [
    'read(0, input, 64);',
    'fread(input, 1, 64, stdin);',
    'fgets(input, 64, stdin);',
])
def test_c_cpp_graph_keeps_constant_input_limits_within_fixed_array_quiet(tmp_path, suffix, language, call):
    repo = _c_repo(
        tmp_path, suffix,
        '#include <stdio.h>\n#include <unistd.h>\n'
        f'int main(void) {{ char input[64]; {call} return 0; }}\n',
        "void unused(void) {}\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    assert not any(item["rule_id"] == "c-cpp-graph-constant-write-buffer-overflow" for item in findings)


@pytest.mark.parametrize(("suffix", "language"), [(".c", "c"), (".cpp", "cpp")])
@pytest.mark.parametrize("call", [
    'memcpy(input, source, 64);',
    'memset(input, 0, 64);',
    'strncpy(input, source, 64);',
    'snprintf(input, 64, "%s", source);',
])
def test_c_cpp_graph_keeps_constant_write_caps_at_array_capacity_quiet(tmp_path, suffix, language, call):
    repo = _c_repo(
        tmp_path, suffix,
        '#include <stdio.h>\n#include <string.h>\n'
        f'int main(void) {{ char input[64]; char source[128] = {{0}}; {call} return 0; }}\n',
        "void unused(void) {}\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    assert not any(item["rule_id"] == "c-cpp-graph-constant-write-buffer-overflow" for item in findings)


def test_c_graph_constant_input_overflow_is_mapped_to_cli_dataflow(tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <unistd.h>\nint main(void) { char input[8]; read(0, input, 32); return 0; }\n',
        "void unused(void) {}\n",
    )
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(evidence, [], [], repo, build_call_graph(repo, ["c"]))

    finding, = [
        item for item in evidence["findings"]
        if item["rule_id"] == "c-cpp-graph-constant-write-buffer-overflow"
    ]
    assert finding["confidence"] == "MEDIUM" and finding["hint"] is True
    path, = [item for item in evidence["dataflow_paths"] if item["rule_id"] == finding["rule_id"]]
    assert path["category"] == "constant-cap-write-to-buffer"


@pytest.mark.parametrize(("suffix", "language"), [(".c", "c"), (".cpp", "cpp")])
@pytest.mark.parametrize("call", [
    'read(0, input, sizeof(input));',
    'read(0, input, limit);',
])
def test_c_cpp_graph_leaves_symbolic_input_caps_unresolved(tmp_path, suffix, language, call):
    repo = _c_repo(
        tmp_path, suffix,
        '#include <stdio.h>\n#include <unistd.h>\n'
        f'int main(void) {{ char input[64]; {call} return 0; }}\n',
        "void unused(void) {}\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    assert not any(item["rule_id"] == "c-cpp-graph-constant-write-buffer-overflow" for item in findings)


@pytest.mark.parametrize(("suffix", "language"), [(".c", "c"), (".cpp", "cpp")])
def test_c_cpp_graph_does_not_assume_custom_read_has_standard_write_semantics(tmp_path, suffix, language):
    repo = _c_repo(
        tmp_path, suffix,
        "void read(int fd, char *buffer, int count) { if (fd && count) buffer[0] = 0; }\n"
        "int main(void) { char input[8]; read(0, input, 32); return 0; }\n",
        "void unused(void) {}\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    assert not any(item["rule_id"] == "c-cpp-graph-constant-write-buffer-overflow" for item in findings)


def test_cpp_graph_keeps_explicitly_qualified_read_with_local_read_definition(tmp_path):
    repo = _c_repo(
        tmp_path, ".cpp",
        "void read(int, char *, int); namespace other { void read(int, char *, int); }\n"
        "int main() { char input[8]; other::read(0, input, 32); return 0; }\n",
        "void unused() {}\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert skipped == []
    finding, = [item for item in findings if item["rule_id"] == "c-cpp-graph-constant-write-buffer-overflow"]
    assert finding["proof"]["write_api"] == "read"


def test_cpp_graph_keeps_global_qualified_memcpy_with_same_named_project_helper(tmp_path):
    repo = _c_repo(
        tmp_path, ".cpp",
        "#include <cstring>\n"
        "namespace project { void memcpy(char *, const char *, int) {} "
        "void strcpy(char *, const char *) {} }\n"
        "int main() { char input[8]; char source[64]; ::memcpy(input, source, 32); "
        "project::memcpy(input, source, 32); char small[8]; char roomy[64]; "
        "::strcpy(small, \"this literal is too long\"); "
        "project::strcpy(roomy, \"this literal is too long\"); return 0; }\n",
        "void unused() {}\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert skipped == []
    overflows = [
        item for item in findings
        if item["rule_id"] == "c-cpp-graph-constant-write-buffer-overflow"
    ]
    assert len(overflows) == 1
    assert overflows[0]["proof"]["write_api"] == "memcpy"
    assert overflows[0]["proof"]["write_limit_bytes"] == 32
    string_overflows = [
        item for item in findings
        if item["rule_id"] == "c-cpp-graph-constant-buffer-overflow"
    ]
    assert len(string_overflows) == 1
    assert string_overflows[0]["proof"]["destination"] == "small"


@pytest.mark.parametrize(("suffix", "language"), [(".c", "c"), (".cpp", "cpp")])
def test_c_cpp_graph_does_not_assume_cross_file_custom_read_is_posix(tmp_path, suffix, language):
    repo = _c_repo(
        tmp_path, suffix,
        "void read(int fd, char *buffer, int count);\n"
        "int main(void) { char input[8]; read(0, input, 32); return 0; }\n",
        "void read(int fd, char *buffer, int count) { if (fd && count) buffer[0] = 0; }\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    assert not any(item["rule_id"] == "c-cpp-graph-constant-write-buffer-overflow" for item in findings)


@pytest.mark.parametrize(("suffix", "language"), [(".c", "c"), (".cpp", "cpp")])
def test_c_cpp_graph_does_not_apply_inner_array_capacity_after_scope(tmp_path, suffix, language):
    repo = _c_repo(
        tmp_path, suffix,
        '#include <unistd.h>\n'
        "void f(int fd, char *buf) { { char buf[8]; } read(fd, buf, 64); }\n",
        "void unused(void) {}\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    assert not any(item["rule_id"] == "c-cpp-graph-constant-write-buffer-overflow" for item in findings)


@pytest.mark.parametrize(("suffix", "language"), [(".c", "c"), (".cpp", "cpp")])
def test_c_cpp_graph_ignores_inner_shadowed_array_for_helper_count_hint(tmp_path, suffix, language):
    repo = _c_repo(
        tmp_path, suffix,
        "void fill(double *buf, int count) { for (int i = 0; i < count; ++i) buf[i] = 0; }\n"
        "void caller(double *buf) { { double buf[8]; } fill(buf, sizeof(buf) / sizeof(float)); }\n",
        "void unused(void) {}\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    assert not any(item["rule_id"] == "c-cpp-graph-array-element-count-mismatch" for item in findings)


@pytest.mark.parametrize(("suffix", "language"), [(".c", "c"), (".cpp", "cpp")])
def test_c_cpp_graph_flags_helper_count_divided_by_wrong_element_type_as_hint(suffix, language, tmp_path, monkeypatch):
    from aletheore.static_analysis import graph_taint_c_cpp

    repo = _c_repo(
        tmp_path,
        suffix,
        """int main(void) {
    double vulnerable[200];
    fillArray(vulnerable, sizeof(vulnerable) / sizeof(float));
    double correctly_counted[200];
    fillArray(correctly_counted, sizeof(correctly_counted) / sizeof(double));
    double under_counted[200];
    fillArray(under_counted, sizeof(under_counted) / sizeof(long double));
    return 0;
}
""",
        """void fillArray(double *arr, int n) {
    for (int i = 0; i < n; ++i) {
        arr[i] = 1.0;
    }
}
""",
    )

    binding_calls = []
    original_scope_bindings = graph_taint_c_cpp._c_scope_bindings

    def count_scope_bindings(function):
        binding_calls.append(function["path"])
        return original_scope_bindings(function)

    monkeypatch.setattr(graph_taint_c_cpp, "_c_scope_bindings", count_scope_bindings)
    graph = build_call_graph(repo, [language])
    findings, skipped = find_c_cpp_memory_candidates(repo, graph)

    assert skipped == []
    assert binding_calls.count(f"main{suffix}") == 1
    finding, = [item for item in findings if item["rule_id"] == "c-cpp-graph-array-element-count-mismatch"]
    assert finding["path"] == f"main{suffix}"
    assert finding["line"] == 3
    assert finding["confidence"] == "LOW"
    assert finding["severity"] == "info"
    assert finding["hint"] is True
    assert finding["proof"]["array_element_type"] == "double"
    assert finding["proof"]["count_divisor_type"] == "float"
    assert finding["proof"]["portable_size_order_proven"] is False

    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    annotate_route_reachable_findings(result, [], [], repo, graph)
    surfaced, = [
        item for item in result["findings"]
        if item["rule_id"] == "c-cpp-graph-array-element-count-mismatch"
    ]
    assert surfaced["hint"] is True
    assert "sizeof(float)" in surfaced["message"]
    assert result["tier_counts"]["INFO"] == 1
    assert result["dataflow_paths"] == []


@pytest.mark.parametrize(
    ("suffix", "language", "copy_name", "header"),
    [
        (".c", "c", "strcpy", "#include <string.h>\n"),
        (".cpp", "cpp", "std::strcpy", "#include <cstring>\n"),
    ],
)
def test_c_cpp_graph_proves_constant_string_exceeds_fixed_array_capacity(
    suffix, language, copy_name, header, tmp_path
):
    repo = _c_repo(
        tmp_path,
        suffix,
        header
        + f'''int main() {{
  char too_small[10];
  {copy_name}(too_small, "Is_this_too_long_for_this_array_buffer?");
  char exact[6];
  {copy_name}(exact, "12345");
  char roomy[64];
  {copy_name}(roomy, "Is_this_too_long_for_this_array_buffer?");
  return 0;
}}
void unknown_capacity(char *destination) {{
  {copy_name}(destination, "Is_this_too_long_for_this_array_buffer?");
}}
''',
        "void unused(void) {}\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    finding, = [
        item for item in findings
        if item["rule_id"] == "c-cpp-graph-constant-buffer-overflow"
    ]
    assert finding["path"] == f"main{suffix}"
    assert finding["line"] == 4
    assert finding["confidence"] == "HIGH"
    assert finding["hint"] is False
    assert finding["proof"] == {
        "destination": "too_small",
        "capacity_bytes": 10,
        "literal_bytes_with_terminator": 40,
    }

    semgrep_finding = {
        "tool": "semgrep",
        "rule_id": "c-memory-unsafe-copy-taint",
        "severity": "warning",
        "type": "vulnerability",
        "category": "security",
        "cwe": ["CWE-120"],
        "path": f"main{suffix}",
        "line": 4,
        "message": "A copied string may exceed its destination.",
    }
    evidence = {"findings": [semgrep_finding], "dataflow_paths": [], "tools_skipped": []}
    annotate_route_reachable_findings(evidence, [], [], repo, build_call_graph(repo, [language]))
    finding, = evidence["findings"]
    assert finding["rule_id"] == "c-memory-unsafe-copy-taint"
    assert finding["also_matched_by"] == ["c-cpp-graph-constant-buffer-overflow"]
    assert finding["corroborating_evidence"][0]["proof"]["capacity_bytes"] == 10
    assert finding["confidence"] == "HIGH"
    assert finding["hint"] is False
    assert "exceeds the fixed local array capacity" in finding["confidence_basis"]
    assert evidence["dataflow_paths"][0]["category"] == "constant-to-buffer-copy"


@pytest.mark.parametrize(
    ("suffix", "language", "memcpy", "memmove", "header"),
    [
        (".c", "c", "memcpy", "memmove", "#include <string.h>\n"),
        (".cpp", "cpp", "std::memcpy", "std::memmove", "#include <cstring>\n"),
    ],
)
def test_c_cpp_graph_proves_constant_memcpy_and_memmove_overflow(
    suffix, language, memcpy, memmove, header, tmp_path
):
    repo = _c_repo(
        tmp_path, suffix,
        header
        + f'''int bad_copy() {{ char out[4]; {memcpy}(out, "abcdef", 6U); return 0; }}
int bad_move() {{ char out[4]; {memmove}(out, "abcdef", 6); return 0; }}
int safe_capacity() {{ char out[8]; {memcpy}(out, "abcdef", 6); return 0; }}
int safe_count() {{ char out[4]; {memcpy}(out, "abcdef", 3); return 0; }}
int exact_count() {{ char out[4]; {memcpy}(out, "abcdef", sizeof(out)); return 0; }}
void dynamic_count(const char *value, unsigned long count) {{ char out[4]; {memcpy}(out, value, count); }}
''',
        "void unused(void) {}\n",
    )

    graph = build_call_graph(repo, [language])
    findings, skipped = find_c_cpp_memory_candidates(repo, graph)

    assert skipped == []
    overflows = [
        finding for finding in findings
        if finding["rule_id"] == "c-cpp-graph-constant-buffer-overflow"
    ]
    assert [(finding["path"], finding["line"]) for finding in overflows] == [
        (f"main{suffix}", 2), (f"main{suffix}", 3),
    ]
    assert [finding["proof"] for finding in overflows] == [
        {
            "destination": "out", "capacity_bytes": 4, "copy_bytes": 6,
            "source_literal_bytes_with_terminator": 7,
        },
        {
            "destination": "out", "capacity_bytes": 4, "copy_bytes": 6,
            "source_literal_bytes_with_terminator": 7,
        },
    ]
    result = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    annotate_route_reachable_findings(result, [], [], repo, graph)
    assert len([
        finding for finding in result["findings"]
        if finding["rule_id"] == "c-cpp-graph-constant-buffer-overflow"
    ]) == 2
    assert {item["category"] for item in result["dataflow_paths"]} == {"constant-to-buffer-copy"}


def test_c_graph_memory_candidates_detect_use_after_free_string_read(tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <stdlib.h>\n#include <stdio.h>\nvoid show(char *value) { free(value); puts(value); }\n',
        'void safe(char *value) { free(value); value = NULL; }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "c-cpp-graph-use-after-free"
    assert finding["cwe"] == ["CWE-416"]
    assert finding["path"] == "main.c"


def test_cpp_graph_memory_candidates_detect_use_after_delete_member_access(tmp_path):
    repo = _c_repo(
        tmp_path, ".cpp",
        '#include <string>\nvoid show(std::string *value) { delete value; value->size(); }\n',
        'void safe(std::string *value) { delete value; value = nullptr; }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert skipped == []
    finding, = findings
    assert finding["rule_id"] == "c-cpp-graph-use-after-free"
    assert finding["cwe"] == ["CWE-416"]
    assert finding["path"] == "main.cpp"


def test_cpp_graph_memory_candidates_detect_use_after_delete_field_read(tmp_path):
    repo = _c_repo(
        tmp_path, ".cpp",
        "struct Item { int value; };\n"
        "int show(Item *item) { delete item; return item->value; }\n"
        "int safe(Item *item) { delete item; item = new Item{7}; return item->value; }\n",
        "",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert skipped == []
    finding, = [
        item for item in findings
        if item["rule_id"] == "c-cpp-graph-use-after-free"
    ]
    assert finding["cwe"] == ["CWE-416"]
    assert finding["path"] == "main.cpp"


def test_cpp_graph_memory_candidates_detect_use_after_unique_ptr_reset(tmp_path):
    repo = _c_repo(
        tmp_path, ".cpp",
        "#include <memory>\n"
        "int unsafe(std::unique_ptr<int> value) { value.reset(); return *value; }\n"
        "int unsafe_alias(std::unique_ptr<int> value) { int *raw = value.get(); value.reset(); return *raw; }\n"
        "int safe(std::unique_ptr<int> value) { value.reset(); value = std::make_unique<int>(1); return *value; }\n"
        "int unsafe_local() { std::unique_ptr<int> value = std::make_unique<int>(1); int *raw = value.get(); value.reset(); return *raw; }\n",
        "",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert skipped == []
    uaf = [finding for finding in findings if finding["rule_id"] == "c-cpp-graph-use-after-free"]
    assert [(finding["path"], finding["line"]) for finding in uaf] == [
        ("main.cpp", 2), ("main.cpp", 3), ("main.cpp", 5),
    ]


def test_cpp_unique_ptr_reset_releases_stale_raw_alias(tmp_path):
    repo = _c_repo(
        tmp_path, ".cpp",
        "#include <memory>\n"
        "int unsafe() { std::unique_ptr<int> value = std::make_unique<int>(1); "
        "int *raw = value.get(); value.reset(nullptr); return *raw; }\n"
        "int unsafe_null_macro() { std::unique_ptr<int> value = std::make_unique<int>(1); "
        "int *raw = value.get(); value.reset(NULL); return *raw; }\n"
        "int unsafe_zero() { std::unique_ptr<int> value = std::make_unique<int>(1); "
        "int *raw = value.get(); value.reset(0); return *raw; }\n"
        "int unsafe_replace() { std::unique_ptr<int> value = std::make_unique<int>(1); "
        "int *raw = value.get(); value.reset(new int(2)); return *raw; }\n"
        "int safe() { std::unique_ptr<int> value = std::make_unique<int>(1); "
        "value.reset(new int(2)); return *value; }\n",
        "",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert skipped == []
    uaf = [finding for finding in findings if finding["rule_id"] == "c-cpp-graph-use-after-free"]
    assert [(finding["path"], finding["line"]) for finding in uaf] == [
        ("main.cpp", 2), ("main.cpp", 3), ("main.cpp", 4), ("main.cpp", 5),
    ]


def test_cpp_unique_ptr_reset_candidate_is_mapped_into_cli_dataflow(tmp_path):
    repo = _c_repo(
        tmp_path, ".cpp",
        "#include <memory>\n"
        "int read_after_reset(std::unique_ptr<int> value) { value.reset(); return *value; }\n",
        "",
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(evidence, modules, [], repo, build_call_graph(repo, ["cpp"]))

    assert evidence["findings"][0]["rule_id"] == "c-cpp-graph-use-after-free"
    assert evidence["dataflow_paths"][0]["category"] == "use-after-free"


def test_cpp_graph_use_after_unique_ptr_reset_follows_resolved_reference_helper(tmp_path):
    repo = _c_repo(
        tmp_path, ".cpp",
        "#include <memory>\n"
        "void reset_value(std::unique_ptr<int>& value);\n"
        "void wrapper(std::unique_ptr<int>& value);\n"
        "void replace_value(std::unique_ptr<int>& value);\n"
        "void replace_wrapper(std::unique_ptr<int>& value);\n"
        "int unsafe(std::unique_ptr<int> value) { int *raw = value.get(); reset_value(value); return *raw; }\n"
        "int unsafe_wrapped(std::unique_ptr<int> value) { int *raw = value.get(); wrapper(value); return *raw; }\n"
        "int unsafe_replaced(std::unique_ptr<int> value) { int *raw = value.get(); replace_value(value); return *raw; }\n"
        "int safe_replaced(std::unique_ptr<int> value) { replace_value(value); return *value; }\n"
        "int unsafe_replaced_wrapped(std::unique_ptr<int> value) { int *raw = value.get(); replace_wrapper(value); return *raw; }\n"
        "int safe_replaced_wrapped(std::unique_ptr<int> value) { replace_wrapper(value); return *value; }\n"
        "int safe(std::unique_ptr<int> value) { reset_value(value); value = std::make_unique<int>(1); return *value; }\n",
        "#include <memory>\n"
        "void reset_value(std::unique_ptr<int>& value) { value.reset(); }\n"
        "void wrapper(std::unique_ptr<int>& value) { reset_value(value); }\n"
        "void replace_value(std::unique_ptr<int>& value) { value.reset(new int(2)); }\n"
        "void replace_wrapper(std::unique_ptr<int>& value) { replace_value(value); }\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))

    assert skipped == []
    uaf = [finding for finding in findings if finding["rule_id"] == "c-cpp-graph-use-after-free"]
    assert [(finding["path"], finding["line"]) for finding in uaf] == [
        ("main.cpp", 6), ("main.cpp", 7), ("main.cpp", 8), ("main.cpp", 10),
    ]


@pytest.mark.parametrize("suffix,language", [(".c", "c"), (".cpp", "cpp")])
def test_c_cpp_graph_use_after_free_follows_resolved_helper_and_pointer_alias(tmp_path, suffix, language):
    repo = _c_repo(
        tmp_path,
        suffix,
        "#include <stdlib.h>\n#include <stdio.h>\n"
        "void release_value(int *value);\n"
        "void unsafe(int *value) { int *alias = value; release_value(value); printf(\"%d\", *alias); }\n"
        "void safe(int *value) { release_value(value); value = malloc(sizeof(int)); printf(\"%d\", *value); free(value); }\n",
        "#include <stdlib.h>\nvoid release_value(int *value) { free(value); }\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    uaf = [finding for finding in findings if finding["rule_id"] == "c-cpp-graph-use-after-free"]
    assert len(uaf) == 1
    assert uaf[0]["line"] == 4


@pytest.mark.parametrize("suffix,language", [(".c", "c"), (".cpp", "cpp")])
def test_c_cpp_graph_free_summary_ignores_parameter_reassigned_before_free(tmp_path, suffix, language):
    repo = _c_repo(
        tmp_path,
        suffix,
        "void release_value(char *value);\n"
        "void caller(char *value) { release_value(value); value[0] = 'x'; }\n",
        "#include <stdlib.h>\n"
        "void release_value(char *value) { value = malloc(8); free(value); }\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    assert not any(finding["rule_id"] == "c-cpp-graph-use-after-free" for finding in findings)


@pytest.mark.parametrize("suffix,language", [(".c", "c"), (".cpp", "cpp")])
def test_c_cpp_graph_use_after_free_composes_resolved_helper_summaries(tmp_path, suffix, language):
    repo = _c_repo(
        tmp_path,
        suffix,
        "void wrapper(char *value);\n"
        "void caller(char *value) { wrapper(value); value[0] = 'x'; }\n",
        "#include <stdlib.h>\n"
        "static void release_value(char *value) { free(value); }\n"
        "void wrapper(char *value) { release_value(value); }\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    uaf = [finding for finding in findings if finding["rule_id"] == "c-cpp-graph-use-after-free"]
    caller_finding, = [finding for finding in uaf if finding["path"] == f"main{suffix}"]
    assert caller_finding["line"] == 2


@pytest.mark.parametrize("suffix,language", [(".c", "c"), (".cpp", "cpp")])
@pytest.mark.parametrize("wrapper_body", [
    "if (condition) { release_value(value); }",
    "condition && release_value(value);",
    "if (condition) { free(value); }",
    "condition && (free(value), 1);",
    "return; release_value(value);",
    "return; free(value);",
    "if (condition) { return; } release_value(value);",
    "if (condition) { return; } free(value);",
])
def test_c_cpp_graph_free_summary_ignores_conditional_or_unreachable_helper_calls(
    tmp_path, suffix, language, wrapper_body
):
    repo = _c_repo(
        tmp_path,
        suffix,
        "void wrapper(char *value, int condition);\n"
        "void caller(char *value) { wrapper(value, 0); value[0] = 'x'; }\n",
        "#include <stdlib.h>\n"
        "int release_value(char *value) { free(value); return 1; }\n"
        "void wrapper(char *value, int condition) { " + wrapper_body + " }\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    assert not any(
        finding["rule_id"] == "c-cpp-graph-use-after-free" and finding["path"] == f"main{suffix}"
        for finding in findings
    )


@pytest.mark.parametrize("suffix,language", [(".c", "c"), (".cpp", "cpp")])
@pytest.mark.parametrize("mutation", ["value++", "++value", "value--", "--value"])
def test_c_cpp_graph_free_summary_ignores_updated_parameter(tmp_path, suffix, language, mutation):
    repo = _c_repo(
        tmp_path,
        suffix,
        "void shift_and_release(char *value);\n"
        "void caller(char *value) { shift_and_release(value); value[0] = 'x'; }\n",
        "#include <stdlib.h>\n"
        f"void shift_and_release(char *value) {{ {mutation}; free(value); }}\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    assert not any(finding["rule_id"] == "c-cpp-graph-use-after-free" for finding in findings)


@pytest.mark.parametrize("suffix,language", [(".c", "c"), (".cpp", "cpp")])
def test_c_cpp_graph_use_after_free_tracks_proven_pointer_swap(tmp_path, suffix, language):
    repo = _c_repo(
        tmp_path, suffix,
        "void swap_ptr(int **left, int **right) { int *temporary = *left; *left = *right; *right = temporary; }\n"
        "int safe_after_swap(int *a, int *b) { if (!a || !b) { free(a); free(b); return 0; } free(a); swap_ptr(&a, &b); return *a; }\n"
        "int bad_after_swap(int *a, int *b) { if (!a || !b) { free(a); free(b); return 0; } free(a); swap_ptr(&a, &b); return *b; }\n"
        "int safe_else_cleanup(int *a, int *b) { if (a && b) {} else { free(a); free(b); return 0; } free(a); swap_ptr(&a, &b); return *a; }\n",
        "",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    uaf = [finding for finding in findings if finding["rule_id"] == "c-cpp-graph-use-after-free"]
    assert len(uaf) == 1
    assert uaf[0]["line"] == 3


def test_c_cpp_graph_memory_use_after_free_is_mapped_into_cli_dataflow(tmp_path):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <stdlib.h>\n#include <stdio.h>\nvoid show(char *value) { free(value); puts(value); }\n',
        'void safe(char *value) { free(value); value = NULL; }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(evidence, modules, [], repo, build_call_graph(repo, ["c"]))

    assert evidence["findings"][0]["rule_id"] == "c-cpp-graph-use-after-free"
    assert evidence["dataflow_paths"][0]["category"] == "use-after-free"


@pytest.mark.parametrize("sink,expected_cwe", [
    ('logger.info(value)', "CWE-117"),
    ('response.headers.add(name: "X-User", value: value)', "CWE-113"),
])
def test_swift_native_header_log_flow_is_mapped_to_cli_dataflow(tmp_path, sink, expected_cwe):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(value: String) { Db.emit(value: value) } }\n',
        'class Db { static func emit(value: String) { ' + sink + ' } }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/emit/{value}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["swift"]))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "swift-graph-cross-file-header-log-injection"
    assert finding["cwe"] == [expected_cwe]
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-header-log-injection"


@pytest.mark.parametrize("sink", [
    'logger.info(value.replacingOccurrences(of: "\\r", with: "").replacingOccurrences(of: "\\n", with: ""))',
    'response.headers.add(name: "X-User", value: value.replacingOccurrences(of: "\\r", with: "").replacingOccurrences(of: "\\n", with: ""))',
    'cache.info(value)',
])
def test_swift_native_header_log_flow_keeps_sanitized_or_unrelated_calls_quiet(tmp_path, sink):
    repo = _swift_repo(
        tmp_path,
        'struct Controller { func handler(value: String) { Db.emit(value: value) } }\n',
        'class Db { static func emit(value: String) { ' + sink + ' } }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "Controller.swift", "handler": "Controller.handler", "path": "/emit/{value}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["swift"]))

    assert evidence["findings"] == []


@pytest.mark.parametrize("sink", [
    'tracing::info!("user {}", value);',
    'logger.info(value);',
])
def test_rust_native_log_flow_is_mapped_to_cli_dataflow(tmp_path, sink):
    repo = _rust_repo(
        tmp_path,
        'pub fn handler(value: String) { db::emit(value); }\n',
        'pub fn emit(value: String) { ' + sink + ' }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "src/lib.rs", "handler": "handler", "path": "/emit/{value}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["rust"]))

    finding, = evidence["findings"]
    assert finding["rule_id"] == "rust-graph-cross-file-header-log-injection"
    assert finding["cwe"] == ["CWE-117"]
    assert evidence["dataflow_paths"][0]["category"] == "request-input-to-header-log-injection"


@pytest.mark.parametrize("sink", [
    r'tracing::info!("user {}", value.replace(\'\r\', "").replace(\'\n\', ""));',
    r'logger.info(value.replace(\'\r\', "").replace(\'\n\', ""));',
    'tracing::info!("service ready");',
    'metrics::info!("user {}", value);',
])
def test_rust_native_log_macro_flow_keeps_sanitized_or_unrelated_calls_quiet(tmp_path, sink):
    repo = _rust_repo(
        tmp_path,
        'pub fn handler(value: String) { db::emit(value); }\n',
        'pub fn emit(value: String) { ' + sink + ' }\n',
    )
    modules, _graph, _warnings = build_module_graph(repo)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}
    endpoints = [{"file": "src/lib.rs", "handler": "handler", "path": "/emit/{value}"}]

    annotate_route_reachable_findings(evidence, modules, endpoints, repo, build_call_graph(repo, ["rust"]))

    assert evidence["findings"] == []



def test_python_graph_taint_does_not_share_route_parameters_between_qualified_handlers(tmp_path):
    (tmp_path / "app.py").write_text(
        "from db import public_query, internal_query\n"
        "class PublicController:\n"
        "    def handle(self, item):\n        public_query(item)\n"
        "class InternalController:\n"
        "    def handle(self, item):\n        internal_query(item)\n",
        encoding="utf-8",
    )
    (tmp_path / "db.py").write_text(
        'def public_query(value):\n    cursor.execute("SELECT * FROM items WHERE id=" + value)\n'
        'def internal_query(value):\n    cursor.execute("SELECT * FROM staff WHERE id=" + value)\n',
        encoding="utf-8",
    )
    endpoints = [
        {
            "file": "app.py", "handler": "handle", "qualified_handler": "PublicController.handle",
            "path": "/items/<item>", "framework": "flask",
        },
        {
            "file": "app.py", "handler": "handle", "qualified_handler": "InternalController.handle",
            "path": "/internal", "framework": "flask",
        },
    ]

    findings, skipped = find_python_graph_sql_candidates(tmp_path, build_call_graph(tmp_path), endpoints)

    assert skipped == []
    assert len(findings) == 1
    assert findings[0]["path"] == "db.py"
    assert findings[0]["line"] == 2

@pytest.mark.parametrize(
    ("suffix", "language", "scanf_name", "system_name", "include"),
    [
        (".c", "c", "scanf", "system", "#include <stdio.h>\n#include <stdlib.h>\n"),
        (".cpp", "cpp", "std::scanf", "std::system", "#include <cstdio>\n#include <cstdlib>\n"),
    ],
)
@pytest.mark.parametrize(
    ("format_and_outputs", "command_decl"),
    [
        ('"%d %31s", &number, command', "int number; char command[32];"),
        ('"%*d %31s", command', "char command[32];"),
        ('"%1$d %2$s", &number, command', "int number; char command[32];"),
    ],
)
def test_c_cpp_graph_taints_each_scanf_output_into_command_sink(
    tmp_path, suffix, language, scanf_name, system_name, include,
    format_and_outputs, command_decl,
):
    repo = _c_repo(
        tmp_path, suffix,
        include + f"int main(void) {{ {command_decl} {scanf_name}({format_and_outputs}); "
        f"{system_name}(command); return 0; }}\n",
        "void unused(void) {}\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    assert any(
        item["rule_id"] == "c-cpp-graph-cross-file-command-injection"
        for item in findings
    ), (findings, skipped)


@pytest.mark.parametrize(("format_text", "expected"), [("%2$10s", True), ("%2$9s", False)])
def test_c_graph_checks_positional_scanf_width_against_second_output(tmp_path, format_text, expected):
    repo = _c_repo(
        tmp_path, ".c",
        '#include <stdio.h>\nint main(void) { int number; char name[10]; '
        f'scanf("{format_text}", &number, name); return 0; }}\n',
        "",
    )
    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["c"]))
    assert skipped == []
    assert any(item["rule_id"] == "c-cpp-graph-unbounded-input-buffer-write" for item in findings) is expected


@pytest.mark.parametrize(("read_count", "expected"), [("count", True), ("sizeof(output)", False)])
def test_cpp_graph_tracks_untrusted_std_stream_read_count(tmp_path, read_count, expected):
    count_setup = "std::streamsize count; std::cin >> count; " if read_count == "count" else ""
    repo = _c_repo(
        tmp_path, ".cpp",
        "#include <iostream>\nint main() { char output[8]; " + count_setup
        + f"std::cin.read(output, {read_count}); return 0; }}\n",
        "void unused() {}\n",
    )
    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, ["cpp"]))
    assert skipped == []
    candidates = [item for item in findings if item["rule_id"] == "c-cpp-graph-untrusted-buffer-operation"]
    assert bool(candidates) is expected, (findings, skipped)

@pytest.mark.parametrize(
    ("suffix", "language", "fscanf_name", "sscanf_name", "system_name", "include"),
    [
        (".c", "c", "fscanf", "sscanf", "system", "#include <stdio.h>\n#include <stdlib.h>\n"),
        (".cpp", "cpp", "std::fscanf", "std::sscanf", "std::system", "#include <cstdio>\n#include <cstdlib>\n"),
    ],
)
@pytest.mark.parametrize(
    "scan_call",
    [
        '{fscanf_name}(stdin, "%d %31s", &number, command);',
        '{sscanf_name}(input, "%d %31s", &number, command);',
    ],
)
def test_c_cpp_graph_taints_later_fscanf_and_sscanf_outputs_into_command_sink(
    tmp_path, suffix, language, fscanf_name, sscanf_name, system_name, include, scan_call,
):
    scan_call = scan_call.format(fscanf_name=fscanf_name, sscanf_name=sscanf_name)
    repo = _c_repo(
        tmp_path, suffix,
        include + f'int main(void) {{ int number; char command[32]; char input[] = "0"; '
        f'{scan_call} {system_name}(command); return 0; }}\n',
        "void unused(void) {}\n",
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert skipped == []
    assert any(
        item["rule_id"] == "c-cpp-graph-cross-file-command-injection"
        for item in findings
    ), (findings, skipped)
