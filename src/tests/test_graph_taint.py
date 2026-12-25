Warning: truncated output (original token count: 162739)
Total output lines: 15398

from dataclasses import replace
from pathlib import Path

import pytest
from tree_sitter import Parser

from aletheore.call_edges import build_call_graph
from aletheore.call_edges.model import CallEdge, CallGraph
from aletheore.endpoints import map_api_endpoints
from aletheore.scanner.graph import PHP_LANGUAGE, SWIFT_LANGUAGE, build_module_graph
from aletheore.scip.merge import merge_scip
from aletheore.scip.reader import ROLE_DEFINITION, ROLE_IMPORT
from aletheore.static_analysis import annotate_route_reachable_findings
from aletheore.static_analysis.graph_taint import find_python_graph_sql_candidates
from aletheore.static_analysis.graph_taint_javascript import find_javascript_graph_sql_candidates, _js_functions, _js_ssrf_sink
from aletheore.static_analysis.graph_taint_java import find_java_graph_sql_candidates, _java_standard_collection_kind
from aletheore.static_analysis.graph_taint_csharp import find_csharp_graph_sql_candidates
from aletheore.static_analysis.graph_taint_go import find_go_graph_sql_candidates, _go_functions
from aletheore.static_analysis.graph_taint_php import find_php_graph_sql_candidates, _php_functions, _php_is_path_sanitizer
from aletheore.static_analysis.graph_taint_ruby import find_ruby_graph_sql_candidates
from aletheore.static_analysis.graph_taint_rust import find_rust_graph_sql_candidates, _rust_functions
from aletheore.static_analysis.graph_taint_kotlin import find_kotlin_graph_sql_candidates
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
        "path": "db.py", "line": 2, "message": "SQL input reaches execute",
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


def test_javascript_graph_taint_keeps_basename_control_quiet(tmp_path):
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

    assert findings == []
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

    findings, skipped = find_javascript_gra…112739 tokens truncated…"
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
def test_c_cpp_graph_sql_mysql_escaped_output_is_quiet(tmp_path, suffix, language, include):
    getenv = "getenv" if language == "c" else "std::getenv"
    repo = _c_repo(
        tmp_path, suffix,
        f'{include}\nvoid run_query(const char *); int main() {{ run_query({getenv}("FILTER")); return 0; }}\n',
        '#include <mysql/mysql.h>\n#include <string.h>\nvoid run_query(const char *value) { char escaped[512]; unsigned long length = mysql_real_escape_string(connection, escaped, value, strlen(value)); escaped[length] = \'\\0\'; mysql_query(connection, escaped); }\n',
    )

    findings, skipped = find_c_cpp_memory_candidates(repo, build_call_graph(repo, [language]))

    assert not any(finding["rule_id"] == "c-cpp-graph-cross-file-sql-injection" for finding in findings)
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

    assert {(filename, 9), (filename, 10), (filename, 13), (filename, 14)} <= proven
    assert not any(path == filename and line == 15 for path, line in proven)
    assert (filename, 18) not in proven
    retained = filter_proven_c_cpp_sql_findings(
        [
            {"check_id": f"custom.rules.{rule_id}", "path": filename, "start": {"line": 9}},
            {"rule_id": rule_id, "path": filename, "start": {"line": 15}},
            {"rule_id": rule_id, "path": filename, "start": {"line": 18}},
            {"rule_id": "sql-injection-c-hint", "path": "outside.c", "start": {"line": 9}},
        ],
        repo,
    )
    assert [(item["path"], item["start"]["line"]) for item in retained] == [
        (filename, 15), (filename, 18), ("outside.c", 9),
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
