from pathlib import Path

from aletheore.call_edges import build_call_graph
from aletheore.scanner.graph import build_module_graph
from aletheore.static_analysis import annotate_route_reachable_findings
from aletheore.static_analysis.graph_taint_java import find_java_graph_sql_candidates


def _scan(repo: Path):
    return find_java_graph_sql_candidates(
        repo,
        build_call_graph(repo, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/lookup"}],
    )


def test_java_graph_follows_request_input_to_cross_file_xpath_compile(tmp_path):
    (tmp_path / "Controller.java").write_text(
        "class Controller {\n"
        "  void handler(javax.servlet.http.HttpServletRequest request, javax.xml.xpath.XPath xpath) {\n"
        '    String expression = request.getParameter("name");\n'
        "    Query.compile(expression, xpath);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "Query.java").write_text(
        "class Query {\n"
        "  static void compile(String expression, javax.xml.xpath.XPath xpath) {\n"
        "    xpath.compile(expression);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )

    findings, skipped = _scan(tmp_path)

    xpath_findings = [item for item in findings if item.get("cwe") == ["CWE-643"]]
    assert skipped == []
    assert len(xpath_findings) == 1
    assert xpath_findings[0]["rule_id"] == "java-graph-cross-file-xpath-injection"
    assert xpath_findings[0]["path"] == "Query.java"
    assert xpath_findings[0]["flow_source"] == {"file": "Controller.java", "line": 3}


def test_java_graph_xpath_sink_requires_xpath_receiver_and_tainted_expression(tmp_path):
    (tmp_path / "Controller.java").write_text(
        "class Controller {\n"
        "  void handler(javax.servlet.http.HttpServletRequest request, Engine engine, javax.xml.xpath.XPath xpath, org.w3c.dom.Document doc) throws Exception {\n"
        '    String expression = request.getParameter("name");\n'
        "    engine.evaluate(expression);\n"
        '    xpath.evaluate("/Employees/Employee", doc);\n'
        "  }\n"
        "}\n"
        "class Engine { Object evaluate(String value) { return value; } }\n",
        encoding="utf-8",
    )

    findings, skipped = _scan(tmp_path)

    assert skipped == []
    assert not [item for item in findings if item.get("cwe") == ["CWE-643"]]


def test_java_graph_xpath_flow_keeps_live_branch_and_prunes_constant_dead_branch(tmp_path):
    (tmp_path / "Controller.java").write_text(
        "class Controller {\n"
        "  void handler(javax.servlet.http.HttpServletRequest request, javax.xml.xpath.XPath xpath, org.w3c.dom.Document doc) throws Exception {\n"
        '    String input = request.getParameter("name");\n'
        "    int selected = 86; String live;\n"
        '    if ((7 * 42) - selected > 200) live = input; else live = "/safe";\n'
        "    xpath.evaluate(live, doc);\n"
        "    int fixed = 86; String safe;\n"
        '    if ((7 * 42) - fixed > 200) safe = "/safe"; else safe = input;\n'
        "    xpath.evaluate(safe, doc);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )

    findings, skipped = _scan(tmp_path)

    xpath_findings = [item for item in findings if item.get("cwe") == ["CWE-643"]]
    assert skipped == []
    assert len(xpath_findings) == 1
    assert xpath_findings[0]["line"] == 6


def test_java_graph_resolves_request_source_returned_from_cross_file_wrapper(tmp_path):
    (tmp_path / "Controller.java").write_text(
        "class Controller {\n"
        "  void handler(javax.servlet.http.HttpServletRequest request, javax.xml.xpath.XPath xpath) {\n"
        '    String expression = new RequestValues(request).get("name");\n'
        "    Query.compile(expression, xpath);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "RequestValues.java").write_text(
        "class RequestValues {\n"
        "  private final javax.servlet.http.HttpServletRequest request;\n"
        "  RequestValues(javax.servlet.http.HttpServletRequest request) { this.request = request; }\n"
        "  String get(String name) { return request.getParameter(name); }\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "Query.java").write_text(
        "class Query {\n"
        "  static void compile(String expression, javax.xml.xpath.XPath xpath) {\n"
        "    xpath.compile(expression);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )

    findings, skipped = _scan(tmp_path)

    xpath_findings = [item for item in findings if item.get("cwe") == ["CWE-643"]]
    assert skipped == []
    assert len(xpath_findings) == 1
    assert xpath_findings[0]["rule_id"] == "java-graph-cross-file-xpath-injection"
    assert xpath_findings[0]["flow_source"]["file"] == "RequestValues.java"


def test_java_graph_xpath_flow_is_mapped_into_cli_dataflow(tmp_path):
    (tmp_path / "Controller.java").write_text(
        "class Controller {\n"
        "  void handler(javax.servlet.http.HttpServletRequest request, javax.xml.xpath.XPath xpath) {\n"
        '    String expression = request.getParameter("name");\n'
        "    Query.compile(expression, xpath);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "Query.java").write_text(
        "class Query {\n"
        "  static void compile(String expression, javax.xml.xpath.XPath xpath) {\n"
        "    xpath.compile(expression);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    endpoint = {"file": "Controller.java", "handler": "Controller.handler", "path": "/lookup"}
    modules, _module_graph, _warnings = build_module_graph(tmp_path)
    evidence = {"findings": [], "dataflow_paths": [], "tools_skipped": []}

    annotate_route_reachable_findings(
        evidence, modules, [endpoint], tmp_path, build_call_graph(tmp_path, ["java"]),
    )

    finding, = [item for item in evidence["findings"] if item.get("cwe") == ["CWE-643"]]
    path, = [item for item in evidence["dataflow_paths"] if item.get("category") == "request-input-to-xpath-injection"]
    assert finding["rule_id"] == "java-graph-cross-file-xpath-injection"
    assert path["sink"] == {"file": "Query.java", "line": 3}

