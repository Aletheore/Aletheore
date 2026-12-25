import pytest
from aletheore.call_edges import build_call_graph


def _edges(tmp_path, files):
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    return {(e.caller, e.callee_file, e.callee_line, e.confidence) for e in build_call_graph(tmp_path, ["c"]).edges}


def test_an_include_guard_does_not_make_a_definition_conditional(tmp_path):
    header = "#ifndef U_H\n#define U_H\nstatic int helper(void){return 1;}\n#endif\n"
    files = {"u.h": header, "a.c": '#include "u.h"\nint f(void){return helper();}\n'}
    assert _edges(tmp_path, files) == {("f", "u.h", 3, "resolved")}


def test_the_only_definition_under_an_ifdef_is_an_inferred_edge(tmp_path):
    files = {"a.c": "#ifdef FOO\nint helper(void){return 1;}\n#endif\nint f(void){return helper();}\n"}
    assert _edges(tmp_path, files) == {("f", "a.c", 2, "inferred")}


def test_alternative_definitions_under_ifdef_else_stay_unresolved(tmp_path):
    files = {"a.c": "#ifdef FOO\nint helper(void){return 1;}\n#else\nint helper(void){return 2;}\n#endif\n"
                    "int f(void){return helper();}\n"}
    assert _edges(tmp_path, files) == set()


def test_a_parenthesised_function_name_is_still_a_call_to_it(tmp_path):
    files = {"a.c": "int helper(void){return 1;}\nint f(void){return (helper)();}\n"}
    assert _edges(tmp_path, files) == {("f", "a.c", 1, "resolved")}


def test_a_call_through_a_parenthesised_parameter_is_not_an_edge(tmp_path):
    files = {"a.c": "int helper(void){return 1;}\nint f(int (*helper)(void)){return (helper)();}\n"}
    assert _edges(tmp_path, files) == set()


def test_a_parenthesised_name_skips_the_macro_of_that_name(tmp_path):
    files = {"a.c": "int helper(int x){return x;}\nint other(int x){return x;}\n#define helper(x) other(x)\n"
                    "int f(void){return (helper)(1);}\n"}
    assert _edges(tmp_path, files) == {("f", "a.c", 1, "resolved")}


def test_a_parenthesised_file_scope_pointer_is_not_another_files_function(tmp_path):
    files = {"a.c": "static int real(void){return 1;}\nstatic int (*helper)(void) = real;\n"
                    "int f(void){return (helper)();}\n",
             "b.c": "int helper(void){return 2;}\n"}
    assert _edges(tmp_path, files) == set()


def test_a_definition_under_if_0_is_never_the_target(tmp_path):
    files = {"a.c": "#if 0\nint helper(void){return 1;}\n#endif\nint f(void){return helper();}\n"}
    assert _edges(tmp_path, files) == set()


def test_elifdef_is_an_alternative_branch(tmp_path):
    files = {"a.c": "#ifndef FEATURE\n#define FEATURE\nint helper(void){return 1;}\n#elifdef OTHER\n"
                    "int helper(void){return 2;}\n#endif\nint f(void){return helper();}\n"}
    assert _edges(tmp_path, files) == set()


def test_a_guard_on_an_already_defined_macro_is_not_a_guard(tmp_path):
    files = {"a.c": "#define FEATURE 1\n#ifndef FEATURE\n#define FEATURE 0\nstatic int helper(void){return 1;}\n#endif\n"
                    "int f(void){return helper();}\n",
             "b.c": "int helper(void){return 2;}\n"}
    assert not any(e[3] == "resolved" for e in _edges(tmp_path, files))


def test_an_object_like_macro_alias_is_not_linked_to_its_own_name(tmp_path):
    files = {"a.c": "int helper(void){return 1;}\nint other(void){return 2;}\n#define helper other\n"
                    "int f(void){return (helper)();}\n"}
    assert not any(e[2] == 1 for e in _edges(tmp_path, files))


def test_a_file_scope_pointer_called_plainly_is_not_another_files_function(tmp_path):
    files = {"a.c": "static int (*run)(int);\nint f(void){return run(1);}\n", "b.c": "int run(int x){return x;}\n"}
    assert _edges(tmp_path, files) == set()


def test_a_prototype_returning_a_function_pointer_is_still_a_function(tmp_path):
    files = {"a.c": "int (*helper(void))(int);\nint (*helper(void))(int){return 0;}\n"
                    "int f(void){return (helper)() != 0;}\n"}
    assert {(e[0], e[2]) for e in _edges(tmp_path, files)} == {("f", 2)}


@pytest.mark.parametrize("body", [
    "#define helper other\n#undef helper\nint f(void){return helper();}\n",
    "int f(void){return helper();}\n#define helper other\n",
], ids=["undefined-again", "defined-later"])
def test_an_alias_macro_only_applies_where_it_is_active(tmp_path, body):
    edges = _edges(tmp_path, {"a.c": "int helper(void){return 1;}\n" + body})
    assert {(e[0], e[2]) for e in edges} == {("f", 1)}


def test_a_function_like_macro_still_expands_over_an_object_of_the_same_name(tmp_path):
    source = "int real(int x){return x;}\nint (*run)(int);\n#define run(x) real(x)\nint f(void){return run(1);}\n"
    assert {(e[0], e[2]) for e in _edges(tmp_path, {"a.c": source})} == {("f", 1)}


def test_a_definition_in_the_other_branch_is_not_the_target(tmp_path):
    source = ("int helper(void);\n#ifdef F\nint helper(void){return 1;}\n#else\n"
              "int f(void){return helper();}\n#endif\n")
    assert _edges(tmp_path, {"a.c": source}) == set()
