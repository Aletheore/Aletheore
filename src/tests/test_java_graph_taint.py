from aletheore.static_analysis.java_graph_taint import java_graph_xss_findings


def _repo(tmp_path, helper_body: str) -> None:
    (tmp_path / "RequestValue.java").write_text(
        "package sample;\n"
        "import javax.servlet.http.HttpServletRequest;\n"
        "public class RequestValue {\n"
        " private final HttpServletRequest request;\n"
        " public RequestValue(HttpServletRequest request) { this.request = request; }\n"
        f" public String read(String key) {{ {helper_body} }}\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "Handler.java").write_text(
        "package sample;\n"
        "import javax.servlet.http.HttpServletRequest;\n"
        "import javax.servlet.http.HttpServletResponse;\n"
        "class Handler {\n"
        " void handle(HttpServletRequest request, HttpServletResponse response) throws Exception {\n"
        '  String value = new RequestValue(request).read("q");\n'
        "  response.getWriter().println(value);\n"
        " }\n"
        "}\n",
        encoding="utf-8",
    )


def test_java_graph_follows_resolved_request_wrapper_to_response_sink(tmp_path):
    _repo(tmp_path, "return request.getParameter(key);")

    findings = java_graph_xss_findings(tmp_path)

    assert [(item["check_id"], item["start"]["line"]) for item in findings] == [("java-xss-taint", 7)]


def test_java_graph_does_not_treat_constant_helper_as_request_source(tmp_path):
    _repo(tmp_path, 'return "safe";')

    assert java_graph_xss_findings(tmp_path) == []


def test_java_graph_does_not_report_request_value_without_response_sink(tmp_path):
    _repo(tmp_path, "return request.getParameter(key);")
    handler = tmp_path / "Handler.java"
    handler.write_text(
        handler.read_text(encoding="utf-8").replace(
            "response.getWriter().println(value);", "System.out.println(value);"
        ),
        encoding="utf-8",
    )

    assert java_graph_xss_findings(tmp_path) == []


def test_java_graph_does_not_report_helper_return_encoded_for_html(tmp_path):
    _repo(tmp_path, "return org.owasp.encoder.Encode.forHtml(request.getParameter(key));")

    assert java_graph_xss_findings(tmp_path) == []


def test_java_graph_does_not_report_caller_value_encoded_before_response(tmp_path):
    _repo(tmp_path, "return request.getParameter(key);")
    handler = tmp_path / "Handler.java"
    handler.write_text(
        handler.read_text(encoding="utf-8").replace(
            "response.getWriter().println(value);",
            "String safe = org.owasp.encoder.Encode.forHtml(value); response.getWriter().println(safe);",
        ),
        encoding="utf-8",
    )

    assert java_graph_xss_findings(tmp_path) == []


def test_java_graph_respects_html_sanitizer_resolved_in_another_file(tmp_path):
    _repo(tmp_path, "return request.getParameter(key);")
    (tmp_path / "HtmlOutput.java").write_text(
        "package sample;\n"
        "class HtmlOutput {\n"
        " static String clean(String value) {\n"
        "  return org.owasp.encoder.Encode.forHtml(value);\n"
        " }\n"
        "}\n",
        encoding="utf-8",
    )
    handler = tmp_path / "Handler.java"
    handler.write_text(
        handler.read_text(encoding="utf-8").replace(
            "response.getWriter().println(value);",
            "String safe = HtmlOutput.clean(value); response.getWriter().println(safe);",
        ),
        encoding="utf-8",
    )

    assert java_graph_xss_findings(tmp_path) == []


def test_java_graph_respects_proven_constant_return_in_another_file(tmp_path):
    _repo(tmp_path, "return request.getParameter(key);")
    (tmp_path / "ConstantOutput.java").write_text(
        "package sample;\n"
        "class ConstantOutput {\n"
        " static String clean(String value) {\n"
        "  String result;\n"
        "  if (false) result = value; else result = \"safe\";\n"
        "  return result;\n"
        " }\n"
        "}\n",
        encoding="utf-8",
    )
    handler = tmp_path / "Handler.java"
    handler.write_text(
        handler.read_text(encoding="utf-8").replace(
            "response.getWriter().println(value);",
            "String safe = ConstantOutput.clean(value); response.getWriter().println(safe);",
        ),
        encoding="utf-8",
    )

    assert java_graph_xss_findings(tmp_path) == []


def test_java_graph_follows_wrapper_source_through_list_mutation(tmp_path):
    _repo(tmp_path, "return request.getParameter(key);")
    handler = tmp_path / "Handler.java"
    handler.write_text(
        handler.read_text(encoding="utf-8").replace(
            "response.getWriter().println(value);",
            "java.util.List<String> values = new java.util.ArrayList<>();\n"
            '  values.add("safe"); values.add(value); values.remove(0);\n'
            "  String output = values.get(0); response.getWriter().println(output);",
        ),
        encoding="utf-8",
    )

    findings = java_graph_xss_findings(tmp_path)

    assert [(item["check_id"], item["start"]["line"]) for item in findings] == [("java-xss-taint", 9)]


def test_java_graph_keeps_taint_removed_before_list_read(tmp_path):
    _repo(tmp_path, "return request.getParameter(key);")
    handler = tmp_path / "Handler.java"
    handler.write_text(
        handler.read_text(encoding="utf-8").replace(
            "response.getWriter().println(value);",
            "java.util.List<String> values = new java.util.ArrayList<>();\n"
            '  values.add(value); values.add("safe"); values.remove(0);\n'
            "  String output = values.get(0); response.getWriter().println(output);",
        ),
        encoding="utf-8",
    )

    assert java_graph_xss_findings(tmp_path) == []
