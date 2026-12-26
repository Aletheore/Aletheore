import pytest

from aletheore.static_analysis.java_constant_branch import finding_uses_only_proven_dead_java_input
from aletheore.static_analysis.semgrep_scanner import _filter_proven_dead_java_findings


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


def test_constant_dead_input_is_recognized_at_ldap_search_sink(tmp_path):
    path = tmp_path / "LdapExample.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class LdapExample { void run(HttpServletRequest request, javax.naming.directory.DirContext ctx) throws Exception {\n"
        'String input = request.getParameter("q");\n'
        'String filter = (7 * 18) + 106 > 200 ? "fixed" : input;\n'
        'ctx.search("ou=users", filter, new javax.naming.directory.SearchControls());\n'
        "} }\n",
        encoding="utf-8",
    )
    assert finding_uses_only_proven_dead_java_input(path, 5)


def test_live_input_at_ldap_search_sink_remains_a_finding(tmp_path):
    path = tmp_path / "LdapExample.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class LdapExample { void run(HttpServletRequest request, javax.naming.directory.DirContext ctx) throws Exception {\n"
        'String filter = request.getParameter("q");\n'
        'ctx.search("ou=users", filter, new javax.naming.directory.SearchControls());\n'
        "} }\n",
        encoding="utf-8",
    )
    assert not finding_uses_only_proven_dead_java_input(path, 4)


@pytest.mark.parametrize("rule_id", ["path-traversal-java-hint", "java-graph-route-path-traversal"])
def test_constant_dead_request_path_is_proven_safe_at_file_constructor(tmp_path, rule_id):
    path = tmp_path / "PathExample.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class PathExample {\n"
        "  void run(HttpServletRequest request) throws Exception {\n"
        '    String input = request.getParameter("path");\n'
        "    int count = 106;\n"
        '    String path = (7 * 18) + count > 200 ? "fixed.txt" : input;\n'
        "    new java.io.FileInputStream(new java.io.File(path));\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    assert finding_uses_only_proven_dead_java_input(path, 7)
    finding = {
        "check_id": f"local.{rule_id}",
        "path": str(path),
        "start": {"line": 7, "col": 5},
    }
    assert _filter_proven_dead_java_findings([finding], tmp_path) == []


@pytest.mark.parametrize("rule_id", ["path-traversal-java-hint", "java-graph-route-path-traversal"])
def test_live_request_path_remains_a_path_traversal_finding(tmp_path, rule_id):
    path = tmp_path / "PathExample.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class PathExample {\n"
        "  void run(HttpServletRequest request) throws Exception {\n"
        '    String path = request.getParameter("path");\n'
        "    new java.io.FileInputStream(new java.io.File(path));\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    assert not finding_uses_only_proven_dead_java_input(path, 5)
    finding = {
        "check_id": f"local.{rule_id}",
        "path": str(path),
        "start": {"line": 5, "col": 5},
    }
    assert _filter_proven_dead_java_findings([finding], tmp_path) == [finding]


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


def test_unique_helper_constant_return_proves_file_receiver_safe(tmp_path):
    path = tmp_path / "PathHelper.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class PathHelper {\n"
        "  static class Test {\n"
        "    String choose(String input) {\n"
        "      String result; int n = 106;\n"
        '      if ((7 * 18) + n > 200) result = "fixed.txt"; else result = input;\n'
        "      return result;\n"
        "    }\n"
        "  }\n"
        "  void run(HttpServletRequest request) {\n"
        '    String input = request.getParameter("path");\n'
        '    java.io.File fileTarget = new java.io.File(new Test().choose(input));\n'
        "    fileTarget.exists();\n"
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


def test_unique_helper_return_independent_of_tainted_argument_is_proven_safe(tmp_path):
    path = tmp_path / "IndependentHelper.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class IndependentHelper {\n"
        "  static class Test {\n"
        "    String choose(String input) {\n"
        "      String observed = input.toString();\n"
        "      String fixed = \"constant\";\n"
        "      String result = decorate(fixed);\n"
        "      return result;\n"
        "    }\n"
        "    String decorate(String value) { return value; }\n"
        "  }\n"
        "  void run(HttpServletRequest request, java.sql.Statement statement) {\n"
        "    String input = request.getParameter(\"q\");\n"
        "    String query = new Test().choose(input);\n"
        "    statement.execute(query);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    assert finding_uses_only_proven_dead_java_input(path, 15)


def test_unique_helper_return_dependent_on_tainted_argument_keeps_finding(tmp_path):
    path = tmp_path / "DependentHelper.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class DependentHelper {\n"
        "  static class Test {\n"
        "    String choose(String input) { return decorate(input); }\n"
        "    String decorate(String value) { return value; }\n"
        "  }\n"
        "  void run(HttpServletRequest request, java.sql.Statement statement) {\n"
        "    String input = request.getParameter(\"q\");\n"
        "    String query = new Test().choose(input);\n"
        "    statement.execute(query);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    assert not finding_uses_only_proven_dead_java_input(path, 10)


def test_helper_with_tainted_side_effect_on_return_receiver_keeps_finding(tmp_path):
    path = tmp_path / "MutatingHelper.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class MutatingHelper {\n"
        "  static class Box {\n"
        "    String value;\n"
        "    void set(String next) { value = next; }\n"
        "    String render(String fixed) { return fixed; }\n"
        "  }\n"
        "  static class Test {\n"
        "    String choose(String input) {\n"
        "      Box box = new Box();\n"
        "      box.set(input);\n"
        "      return box.render(\"fixed\");\n"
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
    assert not finding_uses_only_proven_dead_java_input(path, 18)


def test_helper_with_tainted_static_side_effect_keeps_finding(tmp_path):
    path = tmp_path / "StaticSideEffectHelper.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class StaticSideEffectHelper {\n"
        "  static class Test {\n"
        "    String choose(String input) {\n"
        "      remember(input);\n"
        "      return \"fixed\";\n"
        "    }\n"
        "  }\n"
        "  static void remember(String value) { }\n"
        "  void run(HttpServletRequest request, java.sql.Statement statement) {\n"
        "    String input = request.getParameter(\"q\");\n"
        "    String query = new Test().choose(input);\n"
        "    statement.execute(query);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    assert not finding_uses_only_proven_dead_java_input(path, 13)


def _check_static_switch_helper(tmp_path, switch_index: int) -> bool:
    path = tmp_path / "StaticHelper.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class StaticHelper {\n"
        "  static String choose(String input) {\n"
        '    String choice = "ABC";\n'
        "    char selected = choice.charAt(" + str(switch_index) + ");\n"
        "    String result;\n"
        "    switch (selected) { case 'A': result = input; break; case 'B': result = \"fixed\"; break; default: result = input; break; }\n"
        "    return result;\n"
        "  }\n"
        "  void run(HttpServletRequest request, java.sql.Statement statement) {\n"
        '    String input = request.getParameter("q");\n'
        "    String query = choose(input);\n"
        "    statement.execute(query);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    return finding_uses_only_proven_dead_java_input(path, 13)


def test_unique_same_class_static_helper_constant_switch_filters_sql_hit(tmp_path):
    assert _check_static_switch_helper(tmp_path, 1)


def test_unique_same_class_static_helper_selected_tainted_switch_keeps_sql_hit(tmp_path):
    assert not _check_static_switch_helper(tmp_path, 0)


def _check_map_helper(tmp_path, returned_key: str) -> bool:
    path = tmp_path / "MapExample.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class MapExample {\n"
        "  static class Test {\n"
        "    String choose(String input) {\n"
        '      java.util.HashMap<String, String> values = new java.util.HashMap<>();\n'
        '      values.put("safe-key", "safe");\n'
        '      values.put("user-key", input);\n'
        f'      String result = (String) values.get("{returned_key}");\n'
        "      return result;\n"
        "    }\n"
        "  }\n"
        "  void run(HttpServletRequest request, java.sql.Statement statement) {\n"
        '    String input = request.getParameter("q");\n'
        "    String query = new Test().choose(input);\n"
        "    statement.execute(query);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    return finding_uses_only_proven_dead_java_input(path, 15)


def test_unique_helper_map_lookup_of_safe_literal_filters_sql_hit(tmp_path):
    assert _check_map_helper(tmp_path, "safe-key")


def test_unique_helper_map_lookup_of_tainted_value_keeps_sql_hit(tmp_path):
    assert not _check_map_helper(tmp_path, "user-key")


def _check_map_array_alias(tmp_path, key: str) -> bool:
    path = tmp_path / "MapArrayAlias.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "import javax.servlet.http.HttpServletResponse;\n"
        "class MapArrayAlias {\n"
        "  void run(HttpServletRequest request, HttpServletResponse response) throws Exception {\n"
        '    String input = request.getParameter("q");\n'
        '    java.util.HashMap<String, String> values = new java.util.HashMap<>();\n'
        '    values.put("safe-key", "safe");\n'
        '    values.put("user-key", input);\n'
        f'    String result = values.get("{key}");\n'
        '    Object[] args = {result, "constant"};\n'
        '    response.getWriter().printf("%s", args);\n'
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    return finding_uses_only_proven_dead_java_input(path, 11)


def test_safe_map_value_proof_follows_local_array_alias(tmp_path):
    assert _check_map_array_alias(tmp_path, "safe-key")


def test_tainted_map_value_proof_does_not_follow_as_safe_alias(tmp_path):
    assert not _check_map_array_alias(tmp_path, "user-key")


def _check_list_helper(tmp_path, remove_tainted: bool) -> bool:
    path = tmp_path / "ListExample.java"
    remove = 'values.remove(1);' if remove_tainted else ''
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class ListExample {\n"
        "  static class Test {\n"
        "    String choose(String input) {\n"
        '      java.util.ArrayList<String> values = new java.util.ArrayList<>();\n'
        '      String result = "safe";\n'
        "      if (input != null) {\n"
        '        values.add("safe"); values.add(input); values.add("also-safe");\n'
        f"        {remove}\n"
        "        result = values.get(1);\n"
        "      }\n"
        "      return result;\n"
        "    }\n"
        "  }\n"
        "  void run(HttpServletRequest request, java.sql.Statement statement) {\n"
        '    String input = request.getParameter("q");\n'
        "    String query = new Test().choose(input);\n"
        "    statement.execute(query);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    return finding_uses_only_proven_dead_java_input(path, 18)


def test_unique_helper_list_lookup_after_tainted_item_removal_filters_sql_hit(tmp_path):
    assert _check_list_helper(tmp_path, True)


def test_unique_helper_list_lookup_of_tainted_item_keeps_sql_hit(tmp_path):
    assert not _check_list_helper(tmp_path, False)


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
    assert _filter_proven_dead_java_findings([item], tmp_path) == []
    ldap_item = {**item, "check_id": "local.jvm-ldap-injection"}
    assert _filter_proven_dead_java_findings([ldap_item], tmp_path) == []
    other = {**item, "check_id": "local.some-other-rule"}
    assert _filter_proven_dead_java_findings([other], tmp_path) == [other]


def test_java_command_filter_removes_only_command_input_proven_dead(tmp_path):
    path = tmp_path / "CommandExample.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class CommandExample { void run(HttpServletRequest request) throws Exception {\n"
        'String input = request.getParameter("cmd");\n'
        'String command;\n'
        'if (false) command = input; else command = "echo safe";\n'
        "Runtime.getRuntime().exec(command);\n"
        "} }\n",
        encoding="utf-8",
    )
    finding = {
        "check_id": "local.java-runtime-exec-command-injection",
        "path": str(path),
        "start": {"line": 6, "col": 1},
    }
    assert finding_uses_only_proven_dead_java_input(path, 6)
    assert _filter_proven_dead_java_findings([finding], tmp_path) == []


def test_java_command_filter_keeps_live_request_command(tmp_path):
    path = tmp_path / "CommandExample.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class CommandExample { void run(HttpServletRequest request) throws Exception {\n"
        'String command = request.getParameter("cmd");\n'
        "Runtime.getRuntime().exec(command);\n"
        "} }\n",
        encoding="utf-8",
    )
    finding = {
        "check_id": "local.java-runtime-exec-command-injection",
        "path": str(path),
        "start": {"line": 4, "col": 1},
    }
    assert not finding_uses_only_proven_dead_java_input(path, 4)
    assert _filter_proven_dead_java_findings([finding], tmp_path) == [finding]


def test_java_command_filter_proves_dead_input_through_unique_helper(tmp_path):
    path = tmp_path / "CommandExample.java"
    path.write_text(
        "class CommandExample {\n"
        "  void run(Wrapper wrapper) throws Exception {\n"
        '    String value = wrapper.read();\n'
        '    String command = new Helper().choose(value);\n'
        "    Runtime.getRuntime().exec(command);\n"
        "  }\n"
        "  static class Helper {\n"
        "    String choose(String input) {\n"
        "      String output;\n"
        '      if (false) output = input; else output = "echo safe";\n'
        "      return output;\n"
        "    }\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    finding = {
        "check_id": "local.java-runtime-exec-command-injection",
        "path": str(path),
        "start": {"line": 5, "col": 5},
    }
    assert finding_uses_only_proven_dead_java_input(path, 5)
    assert _filter_proven_dead_java_findings([finding], tmp_path) == []


def test_java_command_filter_keeps_live_helper_passthrough(tmp_path):
    path = tmp_path / "CommandExample.java"
    path.write_text(
        "class CommandExample {\n"
        "  void run(Wrapper wrapper) throws Exception {\n"
        '    String value = wrapper.read();\n'
        '    String command = new Helper().choose(value);\n'
        "    Runtime.getRuntime().exec(command);\n"
        "  }\n"
        "  static class Helper {\n"
        "    String choose(String input) { return input; }\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    finding = {
        "check_id": "local.java-runtime-exec-command-injection",
        "path": str(path),
        "start": {"line": 5, "col": 5},
    }
    assert not finding_uses_only_proven_dead_java_input(path, 5)
    assert _filter_proven_dead_java_findings([finding], tmp_path) == [finding]


def test_java_command_filter_tracks_request_sources_through_wrappers(tmp_path):
    path = tmp_path / "CommandExample.java"
    path.write_text(
        "class CommandExample { void run(javax.servlet.http.HttpServletRequest request) throws Exception {\n"
        "  SeparateClassRequest raw = new SeparateClassRequest(request);\n"
        "  SeparateClassRequest wrapper = raw;\n"
        '  String input = wrapper.getTheParameter("cmd");\n'
        '  String command = (7 * 18 + 106 > 200) ? "echo safe" : input;\n'
        "  Runtime.getRuntime().exec(command);\n"
        "} }\n",
        encoding="utf-8",
    )
    finding = {
        "check_id": "local.java-runtime-exec-command-injection",
        "path": str(path),
        "start": {"line": 6, "col": 3},
    }

    assert finding_uses_only_proven_dead_java_input(path, 6)
    assert _filter_proven_dead_java_findings([finding], tmp_path) == []


def test_java_command_filter_keeps_request_wrapper_input_on_unknown_branch(tmp_path):
    path = tmp_path / "CommandExample.java"
    path.write_text(
        "class CommandExample { void run(javax.servlet.http.HttpServletRequest request, boolean enabled) throws Exception {\n"
        "  SeparateClassRequest wrapper = new SeparateClassRequest(request);\n"
        '  String input = wrapper.getTheParameter("cmd");\n'
        '  String command = enabled ? "echo safe" : input;\n'
        "  Runtime.getRuntime().exec(command);\n"
        "} }\n",
        encoding="utf-8",
    )
    finding = {
        "check_id": "local.java-runtime-exec-command-injection",
        "path": str(path),
        "start": {"line": 5, "col": 3},
    }

    assert not finding_uses_only_proven_dead_java_input(path, 5)
    assert _filter_proven_dead_java_findings([finding], tmp_path) == [finding]


def test_scanner_filter_removes_java_xss_only_when_response_value_is_proven_dead(tmp_path):
    path = tmp_path / "Example.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class Example { void run(HttpServletRequest request, javax.servlet.http.HttpServletResponse response) throws Exception {\n"
        'String input = request.getParameter("q");\n'
        'String value = false ? input : "fixed";\n'
        "response.getWriter().write(value);\n"
        "} }\n",
        encoding="utf-8",
    )
    safe = {
        "check_id": "local.java-xss-taint",
        "path": str(path),
        "start": {"line": 5, "col": 1},
    }
    assert _filter_proven_dead_java_findings([safe], tmp_path) == []

    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class Example { void run(HttpServletRequest request, javax.servlet.http.HttpServletResponse response, boolean flag) throws Exception {\n"
        'String input = request.getParameter("q");\n'
        'String value = flag ? input : "fixed";\n'
        "response.getWriter().write(value);\n"
        "} }\n",
        encoding="utf-8",
    )
    assert _filter_proven_dead_java_findings([safe], tmp_path) == [safe]


def test_java_xss_filter_understands_printf_output_arguments(tmp_path):
    path = tmp_path / "Example.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class Example { void run(HttpServletRequest request, javax.servlet.http.HttpServletResponse response) throws Exception {\n"
        'String input = request.getParameter("q");\n'
        'String format = true ? "constant" : input;\n'
        'response.getWriter().printf(java.util.Locale.US, format, "safe");\n'
        "} }\n",
        encoding="utf-8",
    )
    finding = {
        "check_id": "local.java-xss-taint",
        "path": str(path),
        "start": {"line": 5, "col": 1},
    }
    assert _filter_proven_dead_java_findings([finding], tmp_path) == []


def test_java_xss_filter_follows_html_encoding_inside_same_file_helper(tmp_path):
    path = tmp_path / "Example.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class Example {\n"
        " void run(HttpServletRequest request, javax.servlet.http.HttpServletResponse response) throws Exception {\n"
        '  String input = request.getParameter("q");\n'
        '  String value = new Helper().clean(input);\n'
        "  response.getWriter().println(value);\n"
        " }\n"
        " class Helper { String clean(String raw) {\n"
        "  String safe = org.springframework.web.util.HtmlUtils.htmlEscape(raw);\n"
        "  return safe;\n"
        " } }\n"
        "}\n",
        encoding="utf-8",
    )
    finding = {
        "check_id": "local.java-xss-taint",
        "path": str(path),
        "start": {"line": 7, "col": 1},
    }
    assert _filter_proven_dead_java_findings([finding], tmp_path) == []


def test_java_xss_filter_keeps_same_file_helper_that_returns_raw_input(tmp_path):
    path = tmp_path / "Example.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class Example {\n"
        " void run(HttpServletRequest request, javax.servlet.http.HttpServletResponse response) throws Exception {\n"
        '  String input = request.getParameter("q");\n'
        '  String value = new Helper().clean(input);\n'
        "  response.getWriter().println(value);\n"
        " }\n"
        " class Helper { String clean(String raw) { return raw; } }\n"
        "}\n",
        encoding="utf-8",
    )
    finding = {
        "check_id": "local.java-xss-taint",
        "path": str(path),
        "start": {"line": 6, "col": 1},
    }
    assert _filter_proven_dead_java_findings([finding], tmp_path) == [finding]


@pytest.mark.parametrize(
    "collection_setup,lookup,expected_safe",
    [
        (
            'java.util.HashMap<String, String> values = new java.util.HashMap<>(); '
            'values.put("safe", "constant"); values.put("tainted", input);',
            'String output = values.get("safe");',
            True,
        ),
        (
            'java.util.HashMap<String, String> values = new java.util.HashMap<>(); '
            'values.put("safe", "constant"); values.put("tainted", input);',
            'String output = values.get("tainted");',
            False,
        ),
        (
            'java.util.ArrayList<String> values = new java.util.ArrayList<>(); '
            'values.add("safe"); values.add(input);',
            'String output = values.get(0);',
            True,
        ),
        (
            'java.util.ArrayList<String> values = new java.util.ArrayList<>(); '
            'values.add("safe"); values.add(input);',
            'String output = values.get(1);',
            False,
        ),
    ],
)
def test_java_xss_filter_uses_exact_collection_output_at_writer_sink(
    tmp_path, collection_setup, lookup, expected_safe,
):
    path = tmp_path / "CollectionXss.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class CollectionXss { void run(HttpServletRequest request, javax.servlet.http.HttpServletResponse response) throws Exception {\n"
        '  String input = request.getParameter("q");\n'
        f"  {collection_setup}\n"
        f"  {lookup}\n"
        "  response.getWriter().write(output, 0, output.length());\n"
        "} }\n",
        encoding="utf-8",
    )

    finding = {
        "check_id": "local.java-xss-taint",
        "path": str(path),
        "start": {"line": 6, "col": 1},
    }
    filtered = _filter_proven_dead_java_findings([finding], tmp_path)
    assert (filtered == []) is expected_safe


@pytest.mark.parametrize("assignment,expected_safe", [
    ('output = transform("constant");', True),
    ('output = transform(input);', False),
])
def test_java_xss_filter_distinguishes_constant_and_tainted_call_arguments(
    tmp_path, assignment, expected_safe,
):
    path = tmp_path / "CallXss.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class CallXss { String transform(String value) { return value; }\n"
        "void run(HttpServletRequest request, javax.servlet.http.HttpServletResponse response) throws Exception {\n"
        '  String input = request.getParameter("q");\n'
        '  String output = "initial";\n'
        f"  {assignment}\n"
        "  response.getWriter().print(output);\n"
        "} }\n",
        encoding="utf-8",
    )

    finding = {
        "check_id": "local.java-xss-taint",
        "path": str(path),
        "start": {"line": 7, "col": 1},
    }
    filtered = _filter_proven_dead_java_findings([finding], tmp_path)
    assert (filtered == []) is expected_safe


@pytest.mark.parametrize(
    "writer_body,expected_safe",
    [
        ('response.getWriter().print("constant");', True),
        ('response.getWriter().print(input);', False),
        (
            'response.getWriter().print("constant"); '
            'response.getWriter().println(input);',
            False,
        ),
    ],
)
def test_java_xss_filter_source_location_checks_every_writer_sink(
    tmp_path, writer_body, expected_safe,
):
    path = tmp_path / "SourceLocationXss.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class SourceLocationXss { void run(HttpServletRequest request, javax.servlet.http.HttpServletResponse response) throws Exception {\n"
        '  String input = request.getParameter("q");\n'
        f"  {writer_body}\n"
        "} }\n",
        encoding="utf-8",
    )

    finding = {
        "check_id": "local.java-xss-taint",
        "path": str(path),
        "start": {"line": 3, "col": 3},
    }
    filtered = _filter_proven_dead_java_findings([finding], tmp_path)
    assert (filtered == []) is expected_safe


@pytest.mark.parametrize(
    "body",
    [
        "return org.springframework.web.util.HtmlUtils.htmlEscape(raw) + raw;",
        "return raw.isEmpty() ? org.springframework.web.util.HtmlUtils.htmlEscape(raw) : raw;",
        "return String.join(\",\", org.springframework.web.util.HtmlUtils.htmlEscape(raw), raw);",
        "String safe = org.springframework.web.util.HtmlUtils.htmlEscape(raw) + raw; return safe;",
    ],
)
def test_java_xss_filter_keeps_helper_that_mixes_encoded_and_raw_input(tmp_path, body):
    path = tmp_path / "Example.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class Example {\n"
        " void run(HttpServletRequest request, javax.servlet.http.HttpServletResponse response) throws Exception {\n"
        '  String input = request.getParameter("q");\n'
        '  String value = new Helper().clean(input);\n'
        "  response.getWriter().println(value);\n"
        " }\n"
        f" class Helper {{ String clean(String raw) {{ {body} }} }}\n"
        "}\n",
        encoding="utf-8",
    )
    finding = {
        "check_id": "local.java-xss-taint",
        "path": str(path),
        "start": {"line": 6, "col": 1},
    }
    assert _filter_proven_dead_java_findings([finding], tmp_path) == [finding]


def test_java_xss_filter_follows_parenthesized_html_encoding_return(tmp_path):
    path = tmp_path / "Example.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class Example {\n"
        " void run(HttpServletRequest request, javax.servlet.http.HttpServletResponse response) throws Exception {\n"
        '  String input = request.getParameter("q");\n'
        '  String value = new Helper().clean(input);\n'
        "  response.getWriter().println(value);\n"
        " }\n"
        " class Helper { String clean(String raw) {\n"
        "  return (org.springframework.web.util.HtmlUtils.htmlEscape(raw));\n"
        " } }\n"
        "}\n",
        encoding="utf-8",
    )
    finding = {
        "check_id": "local.java-xss-taint",
        "path": str(path),
        "start": {"line": 6, "col": 1},
    }
    assert _filter_proven_dead_java_findings([finding], tmp_path) == []


def test_list_helper_with_indexed_insert_of_tainted_item_keeps_sql_hit(tmp_path):
    path = tmp_path / "ListExample.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class ListExample {\n"
        "  static class Test {\n"
        "    String choose(String input) {\n"
        '      java.util.ArrayList<String> values = new java.util.ArrayList<>();\n'
        '      String result = "safe";\n'
        "      if (input != null) {\n"
        '        values.add("safe"); values.add(0, input);\n'
        "        result = values.get(0);\n"
        "      }\n"
        "      return result;\n"
        "    }\n"
        "  }\n"
        "  void run(HttpServletRequest request, java.sql.Statement statement) {\n"
        '    String input = request.getParameter("q");\n'
        "    String query = new Test().choose(input);\n"
        "    statement.execute(query);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    assert not finding_uses_only_proven_dead_java_input(path, 17)


def test_java_xss_filter_keeps_list_value_inserted_at_an_index(tmp_path):
    path = tmp_path / "Example.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "import javax.servlet.http.HttpServletResponse;\n"
        "import java.util.ArrayList;\n"
        "import java.util.List;\n"
        "class Example {\n"
        " void run(HttpServletRequest request, HttpServletResponse response) throws Exception {\n"
        '  String input = request.getParameter("q");\n'
        "  List<String> values = new ArrayList<>();\n"
        '  values.add("safe");\n'
        "  values.add(0, input);\n"
        "  String output = values.get(0);\n"
        "  response.getWriter().write(output);\n"
        " }\n"
        "}\n",
        encoding="utf-8",
    )
    finding = {
        "check_id": "local.java-xss-taint",
        "path": str(path),
        "start": {"line": 12, "col": 1},
    }
    assert _filter_proven_dead_java_findings([finding], tmp_path) == [finding]


def test_safe_list_alias_assigned_only_in_a_branch_keeps_finding(tmp_path):
    path = tmp_path / "BranchAlias.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "import javax.servlet.http.HttpServletResponse;\n"
        "class BranchAlias {\n"
        "  void run(HttpServletRequest request, HttpServletResponse response) throws Exception {\n"
        '    String input = request.getParameter("q");\n'
        "    java.util.HashMap<String, String> values = new java.util.HashMap<>();\n"
        '    values.put("safe-key", "safe");\n'
        '    values.put("user-key", input);\n'
        '    String result = values.get("safe-key");\n'
        "    String output = input;\n"
        '    if (request.getHeader("x") != null) output = result.toString();\n'
        '    response.getWriter().printf("%s", output);\n'
        "  }\n"
        "}\n",
        encoding="utf-8",
    )

    assert not finding_uses_only_proven_dead_java_input(path, 12)


def test_xpath_filter_drops_request_input_from_proven_constant_dead_branch(tmp_path):
    path = tmp_path / "XPathDeadBranch.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class XPathDeadBranch {\n"
        "  void run(HttpServletRequest request, javax.xml.xpath.XPath xpath, org.w3c.dom.Document doc) throws Exception {\n"
        '    String input = request.getParameter("id");\n'
        "    int value = 86; String expression;\n"
        '    if ((7 * 42) - value > 200) expression = "/safe"; else expression = input;\n'
        "    xpath.evaluate(expression, doc);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    finding = {
        "check_id": "local.java-xpath-injection",
        "path": str(path),
        "start": {"line": 7, "col": 5},
    }

    assert finding_uses_only_proven_dead_java_input(path, 7, sink_method_names={"evaluate", "compile"})
    assert _filter_proven_dead_java_findings([finding], tmp_path) == []


def test_xpath_filter_keeps_request_input_from_live_constant_branch(tmp_path):
    path = tmp_path / "XPathLiveBranch.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class XPathLiveBranch {\n"
        "  void run(HttpServletRequest request, javax.xml.xpath.XPath xpath, org.w3c.dom.Document doc) throws Exception {\n"
        '    String input = request.getParameter("id");\n'
        "    int value = 86; String expression;\n"
        '    if ((7 * 42) - value > 200) expression = input; else expression = "/safe";\n'
        "    xpath.evaluate(expression, doc);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    finding = {
        "check_id": "local.java-xpath-injection",
        "path": str(path),
        "start": {"line": 7, "col": 5},
    }

    assert not finding_uses_only_proven_dead_java_input(path, 7, sink_method_names={"evaluate", "compile"})
    assert _filter_proven_dead_java_findings([finding], tmp_path) == [finding]


def test_xpath_filter_drops_constant_return_from_unique_same_file_helper(tmp_path):
    path = tmp_path / "XPathHelper.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class XPathHelper {\n"
        "  class Helper {\n"
        "    String choose(String input) {\n"
        "      int value = 86; String expression;\n"
        '      if ((7 * 42) - value > 200) expression = "/safe"; else expression = input;\n'
        "      return expression;\n"
        "    }\n"
        "  }\n"
        "  void run(HttpServletRequest request, javax.xml.xpath.XPath xpath, org.w3c.dom.Document doc) throws Exception {\n"
        '    String input = request.getParameter("id");\n'
        "    String expression = new Helper().choose(input);\n"
        "    xpath.evaluate(expression, doc);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    finding = {
        "check_id": "local.java-xpath-injection",
        "path": str(path),
        "start": {"line": 13, "col": 5},
    }

    assert finding_uses_only_proven_dead_java_input(path, 13, sink_method_names={"evaluate", "compile"})
    assert _filter_proven_dead_java_findings([finding], tmp_path) == []


def test_java_path_filter_proves_header_name_source_is_dead_in_constant_branch(tmp_path):
    path = tmp_path / "HeaderNamePath.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class HeaderNamePath {\n"
        "  void run(HttpServletRequest request) throws Exception {\n"
        "    java.util.Enumeration<String> names = request.getHeaderNames();\n"
        '    String param = "";\n'
        "    while (names.hasMoreElements()) {\n"
        "      String name = names.nextElement();\n"
        "      param = name;\n"
        "    }\n"
        "    int count = 106;\n"
        '    String path = (7 * 18) + count > 200 ? "fixed.txt" : param;\n'
        "    new java.io.FileOutputStream(path);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    finding = {
        "check_id": "local.path-traversal-java-hint",
        "path": str(path),
        "start": {"line": 12, "col": 5},
    }

    assert finding_uses_only_proven_dead_java_input(path, 12)
    assert _filter_proven_dead_java_findings([finding], tmp_path) == []


def test_java_path_filter_proves_same_file_helper_ignores_request_argument(tmp_path):
    path = tmp_path / "ConstantHelperPath.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class ConstantHelperPath {\n"
        "  void run(HttpServletRequest request) throws Exception {\n"
        '    String input = request.getParameter("path");\n'
        "    String path = new Helper().fixed(input);\n"
        "    new java.io.FileOutputStream(path);\n"
        "  }\n"
        "  class Helper {\n"
        '    String fixed(String input) { String value = "fixed.txt"; return value; }\n'
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    finding = {
        "check_id": "local.path-traversal-java-hint",
        "path": str(path),
        "start": {"line": 6, "col": 5},
    }

    assert finding_uses_only_proven_dead_java_input(path, 6)
    assert _filter_proven_dead_java_findings([finding], tmp_path) == []


def test_java_path_filter_keeps_header_name_selected_by_live_constant_branch(tmp_path):
    path = tmp_path / "LiveHeaderNamePath.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class LiveHeaderNamePath {\n"
        "  void run(HttpServletRequest request) throws Exception {\n"
        "    java.util.Enumeration<String> names = request.getHeaderNames();\n"
        '    String param = "";\n'
        "    while (names.hasMoreElements()) {\n"
        "      String name = names.nextElement();\n"
        "      param = name;\n"
        "    }\n"
        "    int count = 106;\n"
        '    String path = (7 * 18) + count > 200 ? param : "fixed.txt";\n'
        "    new java.io.FileOutputStream(path);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    finding = {
        "check_id": "local.path-traversal-java-hint",
        "path": str(path),
        "start": {"line": 12, "col": 5},
    }

    assert not finding_uses_only_proven_dead_java_input(path, 12)
    assert _filter_proven_dead_java_findings([finding], tmp_path) == [finding]


def test_java_path_filter_keeps_request_values_from_enhanced_for_binding(tmp_path):
    path = tmp_path / "RequestValuesPath.java"
    path.write_text(
        "import javax.servlet.http.HttpServletRequest;\n"
        "class RequestValuesPath {\n"
        "  void run(HttpServletRequest request) throws Exception {\n"
        '    String[] values = request.getParameterValues("path");\n'
        '    String path = "fixed.txt";\n'
        "    for (String value : values) { path = value; }\n"
        "    new java.io.FileOutputStream(path);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    finding = {
        "check_id": "local.path-traversal-java-hint",
        "path": str(path),
        "start": {"line": 7, "col": 5},
    }

    assert not finding_uses_only_proven_dead_java_input(path, 7)
    assert _filter_proven_dead_java_findings([finding], tmp_path) == [finding]
