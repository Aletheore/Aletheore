from aletheore.static_analysis.java_constant_branch import finding_uses_only_proven_dead_java_input
from aletheore.static_analysis.semgrep_scanner import _filter_proven_dead_java_sql_findings


def _check(tmp_path, body: str, sink_line: int) -> bool:
    path = tmp_path / "Example.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class Example { void run(HttpServletRequest request, java.sql.Statement statement, boolean flag) {\n"
        f"{body}\n"
        "} }\n",
        encoding="utf-8",
    )
    return finding_uses_only_proven_dead_java_input(path, sink_line)


def test_constant_if_branch_dead_input_is_recognized(tmp_path):
    assert _check(
        tmp_path,
        'String input = request.getParameter("q");\n'
        'String query;\n'
        'int count = 86;\n'
        'if ((7 * 42) - count > 200) query = "fixed"; else query = input;\n'
        'statement.execute(query);',
        7,
    )


def test_constant_ternary_dead_input_is_recognized(tmp_path):
    assert _check(
        tmp_path,
        'String input = request.getParameter("q");\n'
        'int count = 106;\n'
        'String query = (7 * 18) + count > 200 ? "fixed" : input;\n'
        'statement.execute(query);',
        6,
    )


def test_constant_dead_input_is_recognized_at_spring_jdbc_sinks(tmp_path):
    path = tmp_path / "JdbcExample.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class JdbcExample { void run(HttpServletRequest request, org.springframework.jdbc.core.JdbcTemplate jdbc) {\n"
        'String input = request.getParameter("q");\n'
        'String query;\n'
        'if (false) query = input; else query = "fixed";\n'
        'jdbc.queryForObject(query, String.class);\n'
        "} }\n",
        encoding="utf-8",
    )
    assert finding_uses_only_proven_dead_java_input(path, 6)


def test_live_input_at_spring_jdbc_sink_remains_a_finding(tmp_path):
    path = tmp_path / "JdbcExample.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class JdbcExample { void run(HttpServletRequest request, org.springframework.jdbc.core.JdbcTemplate jdbc) {\n"
        'String query = request.getParameter("q");\n'
        'jdbc.queryForObject(query, String.class);\n'
        "} }\n",
        encoding="utf-8",
    )
    assert not finding_uses_only_proven_dead_java_input(path, 4)


def test_constant_switch_and_char_at_dead_input_are_recognized(tmp_path):
    assert _check(
        tmp_path,
        'String input = request.getParameter("q");\n'
        'String word = "ABC";\n'
        'char target = word.charAt(1);\n'
        'String query;\n'
        "switch (target) { case 'A': query = input; break; case 'B': query = \"fixed\"; break; default: query = input; }\n"
        'statement.execute(query);',
        8,
    )


def test_constant_switch_statement_excludes_unselected_tainted_cases(tmp_path):
    assert _check(
        tmp_path,
        'String input = request.getParameter("q");\n'
        'String choice = "ABC";\n'
        'char target = choice.charAt(1);\n'
        'String query;\n'
        "switch (target) { case 'A': query = input; break; case 'B': query = \"fixed\"; break; case 'C': query = input; break; default: query = \"also fixed\"; break; }\n"
        'statement.execute(query);',
        8,
    )


def test_constant_switch_statement_keeps_selected_tainted_case(tmp_path):
    assert not _check(
        tmp_path,
        'String input = request.getParameter("q");\n'
        'String choice = "ABC";\n'
        'char target = choice.charAt(0);\n'
        'String query;\n'
        "switch (target) { case 'A': query = input; break; case 'B': query = \"fixed\"; break; default: query = \"fixed\"; break; }\n"
        'statement.execute(query);',
        8,
    )


def test_unknown_or_overflowing_conditions_remain_findings(tmp_path):
    assert not _check(
        tmp_path,
        'String input = request.getParameter("q");\n'
        'String query;\n'
        'if (flag) query = "fixed"; else query = input;\n'
        'statement.execute(query);',
        6,
    )
    assert not _check(
        tmp_path,
        'String input = request.getParameter("q");\n'
        'String query;\n'
        'int count = 2147483647;\n'
        'if (count + 1 < 0) query = "fixed"; else query = input;\n'
        'statement.execute(query);',
        7,
    )


def test_reassignment_after_dead_branch_keeps_finding(tmp_path):
    assert not _check(
        tmp_path,
        'String input = request.getParameter("q");\n'
        'String query;\n'
        'if (false) query = input; else query = "fixed";\n'
        'query = request.getParameter("later");\n'
        'statement.execute(query);',
        7,
    )


def test_unique_same_file_helper_constant_return_excludes_tainted_argument(tmp_path):
    path = tmp_path / "Example.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class Example {\n"
        "  static class Test {\n"
        "    String choose(String input) {\n"
        "      String result; int n = 86;\n"
        "      if ((7 * 42) - n > 200) result = \"fixed\"; else result = input;\n"
        "      return result;\n"
        "    }\n"
        "  }\n"
        "  void run(HttpServletRequest request, java.sql.Statement statement) {\n"
        "    String input = request.getParameter(\"q\");\n"
        "    String query = new Test().choose(input);\n"
        "    statement.execute(query);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    assert finding_uses_only_proven_dead_java_input(path, 13)


def test_ambiguous_or_reassigned_helper_result_keeps_finding(tmp_path):
    path = tmp_path / "Example.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class Example {\n"
        "  static class Test {\n"
        "    String choose(String input) {\n"
        "      String result; if (false) result = input; else result = \"fixed\";\n"
        "      return result;\n"
        "    }\n"
        "    String choose(String input, int mode) { return input; }\n"
        "  }\n"
        "  void run(HttpServletRequest request, java.sql.Statement statement) {\n"
        "    String input = request.getParameter(\"q\");\n"
        "    String query = new Test().choose(input);\n"
        "    query = request.getParameter(\"later\");\n"
        "    statement.execute(query);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    assert not finding_uses_only_proven_dead_java_input(path, 14)


def test_scanner_filter_removes_only_proven_dead_java_sql_hit(tmp_path):
    path = tmp_path / "Example.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class Example { void run(HttpServletRequest request, java.sql.Statement statement) {\n"
        'String input = request.getParameter("q");\n'
        'String query;\n'
        'if (false) query = input; else query = "fixed";\n'
        "statement.execute(query);\n"
        "} }\n",
        encoding="utf-8",
    )
    item = {
        "check_id": "local.sql-injection-java-hint",
        "path": str(path),
        "start": {"line": 6, "col": 1},
    }
    assert _filter_proven_dead_java_sql_findings([item], tmp_path) == []
    other = {**item, "check_id": "local.some-other-rule"}
    assert _filter_proven_dead_java_sql_findings([other], tmp_path) == [other]
