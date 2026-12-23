from aletheore.function_facts.engine import extract_file
from aletheore.function_facts.spec import spec_for


def _fns(src: str, path: str):
    ff = extract_file(path, src.encode(), spec_for(path))
    return {f.qualified_name: f for f in ff.functions}


def test_c_switch_cases_are_recorded_with_their_actions():
    src = (
        "int parse(char c) {\n  switch (c) {\n"
        "  case '{': handler_text(c); return 1;\n"
        "  case '}': handler_field(c);\n    return 2;\n"
        "  default: return -1;\n  }\n}\n"
    )
    g = _fns(src, "a.c")["parse"].guards
    assert [x.condition for x in g] == ["case '{'", "case '}'", "default"]
    assert g[0].action == "handler_text(c); return 1;" and g[1].action == "handler_field(c); return 2;" and g[2].action == "return -1;"
    assert g[1].line == 4


def test_cpp_if_branch_keeps_the_calls_before_the_exit():
    src = "int f(char c) {\n  if (c == '{') {\n    on_text(c);\n    log(c);\n    return 1;\n  }\n  return 0;\n}\n"
    (g,) = _fns(src, "a.cpp")["f"].guards
    assert g.condition == "c == '{'" and g.action == "on_text(c); log(c); return 1;" and g.action_line == 5


def test_a_single_exit_branch_is_unchanged():
    (g,) = _fns("def f(x):\n    if not x:\n        raise ValueError('no')\n    return x\n", "a.py")["f"].guards
    assert g.action == "raise ValueError('no')"


def test_java_ts_go_php_cases():
    java = "class A { int f(int c) { switch (c) { case 1: send(c); return 1; default: return 0; } } }"
    assert [x.condition for x in _fns(java, "A.java")["A.f"].guards] == ["case 1", "default"]
    ts = "function f(c) { switch (c) { case 'a': go(); break; default: return 0; } }"
    assert [x.condition for x in _fns(ts, "a.ts")["f"].guards] == ["case 'a'", "default"]
    go = "package m\nfunc F(c int) int {\n\tswitch c {\n\tcase 1:\n\t\treturn 10\n\tdefault:\n\t\treturn 0\n\t}\n}\n"
    assert [x.condition for x in _fns(go, "a.go")["F"].guards] == ["case 1", "default"]
    php = "<?php\nfunction f($c) { switch ($c) { case 1: send(); return 1; default: return 0; } }\n"
    assert [x.condition for x in _fns(php, "a.php")["f"].guards] == ["case 1", "default"]
    cs = "class A { int F(int c) { switch (c) { case 1: Send(); return 1; default: return 0; } } }"
    assert [x.condition for x in _fns(cs, "A.cs")["A.F"].guards] == ["case 1", "default"]


def test_a_throwing_helper_call_is_an_exit():
    src = "int f(int c) {\n  if (c < 0) throw_format_error(\"bad\");\n  if (!c) FMT_THROW(std::runtime_error(\"zero\"));\n  return c;\n}\n"
    f = _fns(src, "a.cpp")["f"]
    assert [(g.condition, g.action) for g in f.guards] == [("c < 0", 'throw_format_error("bad");'), ("!c", 'FMT_THROW(std::runtime_error("zero"));')]
    assert [r.exc_type for r in f.raises] == ['throw_format_error("bad")', 'FMT_THROW(std::runtime_error("zero"))']
