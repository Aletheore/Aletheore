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
