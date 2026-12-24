"""A function keeps its name when code around it moves or is reformatted, and versions of functions that share a name are paired."""
import pytest

from aletheore.function_facts import model
from aletheore.function_facts.engine import extract_file
from aletheore.function_facts.model import paired
from aletheore.function_facts.spec import spec_for


def _facts(path, code):
    return [fn for fn in extract_file(path, code.encode(), spec_for(path)).functions if fn.qualified_name != "<module>"]


def _names(path, code):
    return [fn.qualified_name for fn in _facts(path, code)]


@pytest.mark.parametrize("path,code,name", [
    ("a.js", "export default () => { a() }", "default"), ("a.js", "(function () { z() })()", "<called>"), ("a.js", "function f() { return () => { a() } }", "f.<returned>"),
    ("a.go", "package a\nfunc f() { h(func() { k() }) }", "f.h(...)"), ("a.go", "package a\nfunc f() { go func() { k() }() }", "f.<called>"),
    ("a.go", "package a\nfunc f() { x := func() { k() } }", "f.x"), ("a.go", "package a\nvar X = func() { k() }", "X"), ("a.go", "package a\nfunc f() func() { return func() { k() } }", "f.<returned>"),
    ("a.php", "<?php function f() { array_map(function ($y) { g($y); }, $z); }", "f.array_map(...)"), ("a.php", "<?php function f() { $x = function () { g(); }; }", "f.$x"),
    ("a.js", 'router.post("/users", function () { a() })', "router.post('/users')"), ("a.js", 'it("it\'s", () => { a() })', 'it("it\'s")'),
])
def test_an_anonymous_function_is_named_by_its_place(path, code, name):
    assert name in _names(path, code)
    moved = code.replace("package a\n", "package a\n\n\n").replace("<?php ", "<?php\n\n")
    assert _names(path, moved if moved != code else "\n\n" + code) == _names(path, code)


def test_two_anonymous_functions_in_one_place_have_two_names():
    assert _names("a.js", "(() => { a() })(); (() => { b() })()") == ["<called>", "<called>#2"]


@pytest.mark.parametrize("one,two", [
    ("router.post('/users', x => a())", 'router.post("/users", x => a())'), ("q.a('b').then(x => a())", 'q\n  .a("b")\n  .then(x => a())'),
    ("const o = { 'a': () => b() }", "const o = { a: () => b() }"),
])
def test_formatting_does_not_change_a_name(one, two):
    assert _names("a.js", one) == _names("a.js", two)


def test_a_kotlin_signature_ends_before_the_body():
    (fn,) = _facts("a.kt", "fun f(a: Int): Int { val z = g(a); return h(z) }")
    assert fn.signature == "fun f(a: Int): Int"


def _pairs(path, one, two):
    return [(a and a.start_line, b and b.start_line) for a, b in paired(_facts(path, one), _facts(path, two))]


def test_functions_that_share_a_name_are_paired_by_what_they_do():
    one = "class A {\n void f(int a) { g(a); }\n void f(String a) { h(a); }\n}"
    two = "class A {\n void f(long a) { k(a); }\n void f(int a) { g(a); }\n void f(String a) { h(a, 1); }\n}"
    assert _pairs("A.java", one, two) == [(2, 3), (3, 4), (None, 2)]


def test_a_callback_put_in_front_does_not_shift_the_others():
    one = "q.map(x => a(x))\nq.map(x => b(x))\n"
    assert _pairs("a.js", one, "q.map(x => c(x))\n" + one) == [(1, 2), (2, 3), (None, 1)]
    assert _pairs("a.js", "(() => a())();\n(() => b())();\n", "(() => b())();\n") == [(1, None), (2, 1)]


def test_a_changed_function_is_paired_with_itself():
    assert _pairs("a.py", "def f():\n    a()\ndef g():\n    b()\n", "def g():\n    c()\n") == [(1, None), (3, 1)]


def test_an_edited_callback_keeps_its_partner_when_another_is_added():
    one = "use(() => { x(1); y(); });\n"
    assert _pairs("a.js", one, "use(() => { z(); });\nuse(() => { x(2); y(); });\n") == [(1, 2), (None, 1)]


def test_an_edited_callback_keeps_its_partner_when_another_is_removed():
    assert _pairs("a.js", "use(() => { z(); });\nuse(() => { x(1); y(); });\n", "use(() => { x(2); y(); });\n") == [(1, None), (2, 1)]


def test_many_functions_with_one_name_are_read_once(monkeypatch):
    seen = []
    monkeypatch.setattr(model, "compared", lambda fn, real=model.compared: seen.append(fn) or real(fn))
    one, two = ("".join(f"use(() => {{ a{i}({i * k}); }});\n" for i in range(300)) for k in (1, 2))
    assert len(_pairs("a.js", one, two)) == 300
    assert len(seen) == 600
