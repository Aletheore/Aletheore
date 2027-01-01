from pathlib import Path

from aletheore.static_analysis.java_graph_taint import java_graph_xss_findings, java_raw_html_printer_findings


def test_java_raw_html_printer_flags_public_unmodified_parameter_forward(tmp_path):
    (tmp_path / "XHTMLWikiPrinter.java").write_text(
        "class XHTMLWikiPrinter extends XMLWikiPrinter {\n"
        "  @Override public void printRaw(String raw) {\n"
        "    super.printRaw(raw);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "SafeHTMLPrinter.java").write_text(
        "class SafeHTMLPrinter extends XMLWikiPrinter {\n"
        "  @Override public void printRaw(String raw) {\n"
        "    raw = escapeMacroClosingSyntax(raw);\n"
        "    super.printRaw(raw);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "XMLPrinter.java").write_text(
        "class XMLPrinter extends BasePrinter {\n"
        "  @Override public void printRaw(String raw) { super.printRaw(raw); }\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "TrimHTMLPrinter.java").write_text(
        "class TrimHTMLPrinter extends XMLWikiPrinter {\n"
        "  @Override public void printRaw(String raw) {\n"
        "    raw = raw.trim();\n"
        "    super.printRaw(raw);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "ConditionalHTMLPrinter.java").write_text(
        "class ConditionalHTMLPrinter extends XMLWikiPrinter {\n"
        "  @Override public void printRaw(String raw) {\n"
        "    if (shouldEscape()) raw = escapeMacroClosingSyntax(raw);\n"
        "    super.printRaw(raw);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )

    findings = java_raw_html_printer_findings(tmp_path)

    assert {
        (Path(item["path"]).name, item["start"]["line"])
        for item in findings
    } == {
        ("XHTMLWikiPrinter.java", 3),
        ("TrimHTMLPrinter.java", 4),
        ("ConditionalHTMLPrinter.java", 4),
    }
    assert all(item["check_id"] == "java-raw-html-printer-parameter" for item in findings)
    assert all(item["extra"]["metadata"]["cwe"] == "CWE-95" for item in findings)
    assert all(item["extra"]["metadata"]["confidence"] == "MEDIUM" for item in findings)


def test_java_raw_html_printer_reuses_unchanged_file_cache_and_invalidates_edits(tmp_path, monkeypatch):
    from aletheore.static_analysis import java_graph_taint

    (tmp_path / ".aletheore").mkdir()
    source = tmp_path / "XHTMLWikiPrinter.java"
    source.write_text(
        "class XHTMLWikiPrinter extends XMLWikiPrinter {\n"
        "  public void printRaw(String raw) { super.printRaw(raw); }\n"
        "}\n",
        encoding="utf-8",
    )
    real_parser = java_graph_taint.Parser
    parse_count = 0

    class CountingParser:
        def __init__(self, language):
            self.parser = real_parser(language)

        def parse(self, contents):
            nonlocal parse_count
            parse_count += 1
            return self.parser.parse(contents)

    monkeypatch.setattr(java_graph_taint, "Parser", CountingParser)

    first = java_graph_taint.java_raw_html_printer_findings(tmp_path)
    assert len(first) == 1
    assert first[0]["path"] == "XHTMLWikiPrinter.java"
    assert parse_count == 1

    second = java_graph_taint.java_raw_html_printer_findings(tmp_path)
    assert len(second) == 1
    assert parse_count == 1

    source.write_text(
        "class XHTMLWikiPrinter extends XMLWikiPrinter {\n"
        "  public void printRaw(String raw) { raw = escapeMacroClosingSyntax(raw); super.printRaw(raw); }\n"
        "}\n",
        encoding="utf-8",
    )
    third = java_graph_taint.java_raw_html_printer_findings(tmp_path)
    assert third == []
    assert parse_count == 2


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


def test_java_graph_does_not_propagate_taint_through_proven_constant_helper_return(tmp_path):
    _repo(tmp_path, "return request.getParameter(key);")
    (tmp_path / "ConstantOutput.java").write_text(
        "package sample;\n"
        "class ConstantOutput {\n"
        " static String clean(String value) {\n"
        "  StringBuilder scratch = new StringBuilder(value);\n"
        "  java.util.Map<String, String> ignored = new java.util.HashMap<>();\n"
        "  ignored.put(\"input\", scratch.toString());\n"
        "  String fixed = \"fixed\"; return fixed;\n"
        " }\n"
        "}\n",
        encoding="utf-8",
    )
    handler = tmp_path / "Handler.java"
    handler.write_text(
        handler.read_text(encoding="utf-8").replace(
            "response.getWriter().println(value);",
            "String output = ConstantOutput.clean(value); response.getWriter().println(output);",
        ),
        encoding="utf-8",
    )

    assert java_graph_xss_findings(tmp_path) == []


def test_java_graph_keeps_taint_through_helper_that_returns_its_parameter(tmp_path):
    _repo(tmp_path, "return request.getParameter(key);")
    (tmp_path / "Echo.java").write_text(
        "package sample;\n"
        "class Echo {\n"
        " static String pass(String value) { return value; }\n"
        "}\n",
        encoding="utf-8",
    )
    handler = tmp_path / "Handler.java"
    handler.write_text(
        handler.read_text(encoding="utf-8").replace(
            "response.getWriter().println(value);",
            "String output = Echo.pass(value); response.getWriter().println(output);",
        ),
        encoding="utf-8",
    )

    findings = java_graph_xss_findings(tmp_path)

    assert [(item["check_id"], item["start"]["line"]) for item in findings] == [
        ("java-xss-taint", 7)
    ]


def test_java_graph_keeps_taint_through_helper_collection_mutation(tmp_path):
    _repo(tmp_path, "return request.getParameter(key);")
    (tmp_path / "CollectionEcho.java").write_text(
        "package sample;\n"
        "class CollectionEcho {\n"
        " static String pass(String value) {\n"
        "  java.util.List<String> values = new java.util.ArrayList<>();\n"
        "  values.add(value); return values.get(0);\n"
        " }\n"
        "}\n",
        encoding="utf-8",
    )
    handler = tmp_path / "Handler.java"
    handler.write_text(
        handler.read_text(encoding="utf-8").replace(
            "response.getWriter().println(value);",
            "String output = CollectionEcho.pass(value); response.getWriter().println(output);",
        ),
        encoding="utf-8",
    )

    findings = java_graph_xss_findings(tmp_path)

    assert [(item["check_id"], item["start"]["line"]) for item in findings] == [
        ("java-xss-taint", 7)
    ]


def test_java_graph_keeps_unknown_field_write_helper_tainted(tmp_path):
    _repo(tmp_path, "return request.getParameter(key);")
    (tmp_path / "FieldEcho.java").write_text(
        "package sample;\n"
        "class FieldEcho {\n"
        " private String output;\n"
        " String pass(String value) { this.output = value; return this.output; }\n"
        "}\n",
        encoding="utf-8",
    )
    handler = tmp_path / "Handler.java"
    handler.write_text(
        handler.read_text(encoding="utf-8").replace(
            "response.getWriter().println(value);",
            "String output = new FieldEcho().pass(value); response.getWriter().println(output);",
        ),
        encoding="utf-8",
    )

    findings = java_graph_xss_findings(tmp_path)

    assert [(item["check_id"], item["start"]["line"]) for item in findings] == [
        ("java-xss-taint", 7)
    ]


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


def _handler_with(tmp_path, replacement: str) -> None:
    _repo(tmp_path, "return request.getParameter(key);")
    handler = tmp_path / "Handler.java"
    handler.write_text(
        handler.read_text(encoding="utf-8").replace(
            '  String value = new RequestValue(request).read("q");\n'
            "  response.getWriter().println(value);\n",
            replacement,
        ),
        encoding="utf-8",
    )


def test_java_graph_tracks_list_mutations_inside_one_guarded_branch(tmp_path):
    _handler_with(
        tmp_path,
        '  String value = new RequestValue(request).read("q");\n'
        '  String output = "safe";\n'
        "  if (value != null) {\n"
        "   java.util.List<String> values = new java.util.ArrayList<>();\n"
        '   values.add("safe"); values.add(value); values.add("fixed");\n'
        "   values.remove(0); output = values.get(1);\n"
        "  }\n"
        "  response.getWriter().println(output);\n",
    )

    assert _lines(tmp_path) == []


def _lines(tmp_path) -> list[int]:
    return sorted(item["start"]["line"] for item in java_graph_xss_findings(tmp_path))


def test_java_graph_keeps_raw_value_next_to_encoded_copy(tmp_path):
    _handler_with(
        tmp_path,
        '  String value = new RequestValue(request).read("q");\n'
        "  value = org.owasp.encoder.Encode.forHtml(value) + value;\n"
        "  response.getWriter().println(value);\n",
    )

    assert _lines(tmp_path) == [8]


def test_java_graph_treats_encoded_value_inside_markup_as_safe(tmp_path):
    _handler_with(
        tmp_path,
        '  String value = new RequestValue(request).read("q");\n'
        '  value = "<b>" + org.owasp.encoder.Encode.forHtml(value) + "</b>";\n'
        "  response.getWriter().println(value);\n",
    )

    assert _lines(tmp_path) == []


def test_java_graph_reports_sink_on_the_source_line(tmp_path):
    _handler_with(
        tmp_path,
        '  String value = new RequestValue(request).read("q"); response.getWriter().println(value);\n',
    )

    assert _lines(tmp_path) == [6]


def test_java_graph_checks_each_sink_against_the_taint_at_that_point(tmp_path):
    _handler_with(
        tmp_path,
        '  String value = new RequestValue(request).read("q");\n'
        "  response.getWriter().println(value);\n"
        "  value = org.owasp.encoder.Encode.forHtml(value);\n"
        "  response.getWriter().println(value);\n",
    )

    assert _lines(tmp_path) == [7]


def test_java_graph_ignores_sink_before_value_becomes_tainted(tmp_path):
    _handler_with(
        tmp_path,
        '  String value = "safe";\n'
        "  response.getWriter().println(value);\n"
        '  String other = new RequestValue(request).read("q");\n'
        "  value = other;\n",
    )

    assert _lines(tmp_path) == []


def test_java_graph_picks_the_call_on_the_edge_column(tmp_path):
    _handler_with(
        tmp_path,
        "  RequestValue reader = new RequestValue(request);\n"
        '  String first = reader.read("a"); String second = reader.read("b");\n'
        "  response.getWriter().println(second);\n",
    )

    assert _lines(tmp_path) == [8]


_LIST = "java.util.List<String>"


def test_java_graph_follows_list_created_by_assignment(tmp_path):
    _handler_with(
        tmp_path,
        '  String value = new RequestValue(request).read("q");\n'
        f"  {_LIST} values;\n"
        "  values = new java.util.ArrayList<>();\n"
        "  values.add(value);\n"
        "  String output = values.get(0);\n"
        "  response.getWriter().println(output);\n",
    )

    assert _lines(tmp_path) == [11]


def test_java_graph_keeps_list_value_after_conditional_remove(tmp_path):
    _handler_with(
        tmp_path,
        '  boolean flag = request.getHeader("x") != null;\n'
        '  String value = new RequestValue(request).read("q");\n'
        f"  {_LIST} values = new java.util.ArrayList<>();\n"
        '  values.add("safe"); values.add(value);\n'
        "  if (flag) values.remove(0);\n"
        "  String output = values.get(0);\n"
        "  response.getWriter().println(output);\n",
    )

    assert _lines(tmp_path) == [12]


def test_java_graph_keeps_list_value_after_conditional_insert(tmp_path):
    _handler_with(
        tmp_path,
        '  boolean flag = request.getHeader("x") != null;\n'
        '  String value = new RequestValue(request).read("q");\n'
        f"  {_LIST} values = new java.util.ArrayList<>();\n"
        "  values.add(value);\n"
        '  if (flag) values.add(0, "safe");\n'
        "  String output = values.get(0);\n"
        "  response.getWriter().println(output);\n",
    )

    assert _lines(tmp_path) == [12]


def test_java_graph_keeps_list_value_written_by_set(tmp_path):
    _handler_with(
        tmp_path,
        '  String value = new RequestValue(request).read("q");\n'
        f"  {_LIST} values = new java.util.ArrayList<>();\n"
        '  values.add("safe");\n'
        "  values.set(0, value);\n"
        "  String output = values.get(0);\n"
        "  response.getWriter().println(output);\n",
    )

    assert _lines(tmp_path) == [11]


def test_java_graph_keeps_taint_next_to_a_safe_list_read(tmp_path):
    _handler_with(
        tmp_path,
        '  String value = new RequestValue(request).read("q");\n'
        f"  {_LIST} values = new java.util.ArrayList<>();\n"
        f"  {_LIST} others = new java.util.ArrayList<>();\n"
        '  values.add("safe"); others.add("safe"); others.add(value);\n'
        "  String output = String.join(values.get(0), others.get(1));\n"
        "  String mixed = values.get(0) + value;\n"
        "  response.getWriter().println(output);\n"
        "  response.getWriter().println(mixed);\n",
    )

    assert _lines(tmp_path) == [12, 13]


def test_java_graph_checks_list_read_passed_straight_to_the_writer(tmp_path):
    _handler_with(
        tmp_path,
        '  String value = new RequestValue(request).read("q");\n'
        f"  {_LIST} values = new java.util.ArrayList<>();\n"
        '  values.add("safe"); values.add(value);\n'
        "  response.getWriter().println(values.get(1));\n"
        "  response.getWriter().println(values.get(0));\n",
    )

    assert _lines(tmp_path) == [9]


def test_java_graph_ignores_tainted_index_into_a_safe_list(tmp_path):
    _handler_with(
        tmp_path,
        '  String value = new RequestValue(request).read("q");\n'
        "  int index = value.length();\n"
        f"  {_LIST} values = new java.util.ArrayList<>();\n"
        '  values.add("a"); values.add("b");\n'
        '  values.add(index, "c");\n'
        "  values.remove(index);\n"
        "  String output = values.get(0);\n"
        "  response.getWriter().println(output);\n",
    )

    assert _lines(tmp_path) == []


def test_java_graph_follows_taint_through_a_list_alias(tmp_path):
    _handler_with(
        tmp_path,
        '  String value = new RequestValue(request).read("q");\n'
        f"  {_LIST} first = new java.util.ArrayList<>();\n"
        "  first.add(value);\n"
        f"  {_LIST} second = new java.util.ArrayList<>();\n"
        "  second = first;\n"
        "  response.getWriter().println(second.get(0));\n",
    )

    assert _lines(tmp_path) == [11]


def test_java_graph_follows_taint_added_after_a_list_alias(tmp_path):
    _handler_with(
        tmp_path,
        '  String value = new RequestValue(request).read("q");\n'
        f"  {_LIST} first = new java.util.ArrayList<>();\n"
        f"  {_LIST} second = new java.util.ArrayList<>();\n"
        "  second = first;\n"
        "  first.add(value);\n"
        "  response.getWriter().println(second.get(0));\n",
    )

    assert _lines(tmp_path) == [11]


def test_java_graph_clears_a_tainted_list_name_pointed_at_a_clean_list(tmp_path):
    _handler_with(
        tmp_path,
        '  String value = new RequestValue(request).read("q");\n'
        f"  {_LIST} first = new java.util.ArrayList<>();\n"
        "  first.add(value);\n"
        f"  {_LIST} second = new java.util.ArrayList<>();\n"
        '  second.add("safe");\n'
        "  first = second;\n"
        "  response.getWriter().println(second.get(0));\n"
        "  response.getWriter().println(first.get(0));\n",
    )

    assert _lines(tmp_path) == []


def test_java_graph_keeps_field_list_taint_past_a_shadowing_local_in_a_branch(tmp_path):
    _handler_with(
        tmp_path,
        '  String value = new RequestValue(request).read("q");\n'
        "  values = new java.util.ArrayList<>();\n"
        "  values.add(value);\n"
        f'  if (request.getHeader("x") != null) {{ {_LIST} values = new java.util.ArrayList<>(); }}\n'
        "  response.getWriter().println(values.get(0));\n",
    )

    assert _lines(tmp_path) == [10]


def test_java_graph_keeps_branches_of_one_if_apart_in_the_list_model(tmp_path):
    _handler_with(
        tmp_path,
        '  boolean flag = request.getHeader("x") != null;\n'
        '  String value = new RequestValue(request).read("q");\n'
        f"  {_LIST} values = new java.util.ArrayList<>();\n"
        '  if (flag) { values.add("safe"); }\n'
        "  else { values.add(value); response.getWriter().println(values.get(0)); }\n",
    )

    assert _lines(tmp_path) == [10]


def test_java_graph_keeps_switch_cases_apart_in_the_list_model(tmp_path):
    _handler_with(
        tmp_path,
        '  int mode = request.getIntHeader("x");\n'
        '  String value = new RequestValue(request).read("q");\n'
        f"  {_LIST} values = new java.util.ArrayList<>();\n"
        "  switch (mode) {\n"
        '   case 1: values.add("safe"); break;\n'
        "   default: values.add(value); response.getWriter().println(values.get(0)); break;\n"
        "  }\n",
    )

    assert _lines(tmp_path) == [11]
