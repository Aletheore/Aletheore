"""Statements that change what a function does without being a call, an `if` or a `return`."""
import pytest

from aletheore.function_facts.engine import extract_file
from aletheore.function_facts.model import compared
from aletheore.function_facts.spec import spec_for


def _facts(path, code):
    return extract_file(path, code.encode(), spec_for(path)).functions


def _fn(path, code, name="f"):
    return next(fn for fn in _facts(path, code) if fn.qualified_name.split(".")[-1] == name)


RUST = "fn f(x: i32) {{ {} go(); }}"
JAVA = "class A {{ void f(X x) {{ {} go(); }} }}"
CHANGES = [
    ("a.py", "def f(x):\n    assert x\n    go()\n", "def f(x):\n    go()\n"), ("a.py", "def f(x):\n    assert x > 1, 'a'\n", "def f(x):\n    assert x > 2, 'a'\n"),
    ("A.java", JAVA.format("assert x.ok;"), JAVA.format("")), ("A.java", JAVA.format("assert x.ok;"), JAVA.format("assert x.bad;")),
    *[("a.rs", RUST.format(m + "!(x, 1);"), RUST.format("")) for m in ("assert", "assert_eq", "assert_ne", "debug_assert", "panic", "unreachable", "todo", "unimplemented")],
    ("a.rs", RUST.format("assert!(x > 1);"), RUST.format("assert!(x > 2);")), ("a.rs", RUST.format("let v = vec![g(1)];"), RUST.format("let v = vec![g(2)];")),
    ("a.rs", RUST.format("let v = vec![1, 2];"), RUST.format("let v = vec![1, 3];")),
    ("a.py", "def f(x):\n    yield x\n    yield 1\n", "def f(x):\n    yield x\n    yield 2\n"), ("a.py", "def f(x):\n    yield from g\n", "def f(x):\n    yield from h\n"),
    ("a.js", "function* f(x) { yield x }", "function* f(x) { yield 2 }"), ("a.php", "<?php function f($x) { yield $x; }", "<?php function f($x) { yield 2; }"),
    ("A.cs", "class A { IEnumerable<int> f() { yield return 1; } }", "class A { IEnumerable<int> f() { yield return 2; } }"),
    ("a.rb", "def f(x)\n  yield x\n  1\nend\n", "def f(x)\n  1\nend\n"), ("a.rb", "def f(x)\n  yield x\n  1\nend\n", "def f(x)\n  yield 2\n  1\nend\n"),
    ("a.go", "package a\nfunc f(c chan int) { c <- 1 }", "package a\nfunc f(c chan int) { c <- 2 }"), ("a.go", "package a\nfunc f(c, d chan int) { <-c }", "package a\nfunc f(c, d chan int) { <-d }"),
    ("a.go", "package a\nfunc f() []int { x := []int{1, 2}; return x }", "package a\nfunc f() []int { x := []int{1, 3}; return x }"),
    ("a.php", "<?php function f($x) { echo $x; }", "<?php function f($x) { echo 'a'; }"), ("a.php", "<?php function f() { print 'a'; }", "<?php function f() { print 'b'; }"),
    ("a.php", "<?php function f() { include 'a.php'; }", "<?php function f() { include 'b.php'; }"),
    ("a.php", "<?php function f() { require_once 'a.php'; }", "<?php function f() { require_once 'b.php'; }"),
    ("a.rb", "class A\n  ROLES = %w[a b]\nend\n", "class A\n  ROLES = %w[a c]\nend\n"), ("a.rb", "class A\n  ROLES = [:a, :b]\nend\n", "class A\n  ROLES = [:a, :c]\nend\n"),
    ("a.py", "def f(x):\n    g(y := 3)\n", "def f(x):\n    g(y := 4)\n"), ("a.py", "def f(x):\n    while (y := 3) > x:\n        pass\n", "def f(x):\n    while (y := 4) > x:\n        pass\n"),
    ("a.py", "def f():\n    x = [1, 2]\n    return x\n", "def f():\n    x = [1, 3]\n    return x\n"), ("a.js", "function f() { const x = [1, 2]; return x }", "function f() { const x = [1, 3]; return x }"),
    ("a.rb", "def f\n  x = [1, 2]\n  x\nend\n", "def f\n  x = [1, 3]\n  x\nend\n"), ("a.php", "<?php function f() { $x = [1, 2]; return $x; }", "<?php function f() { $x = [1, 3]; return $x; }"),
    ("a.kt", "fun f() { val x = listOf(1, 2); g(x) }", "fun f() { val x = listOf(1, 3); g(x) }"), ("a.swift", "func f() { let x = [1, 2]; g(x) }", "func f() { let x = [1, 3]; g(x) }"),
    ("a.rs", RUST.format("let v = [1, 2];"), RUST.format("let v = [1, 3];")), ("A.java", JAVA.format("int[] v = {1, 2};"), JAVA.format("int[] v = {1, 3};")),
    ("A.cs", "class A { void f() { var v = new[] { 1, 2 }; } }", "class A { void f() { var v = new[] { 1, 3 }; } }"), ("a.c", "void f(void) { int v[] = {1, 2}; g(v); }", "void f(void) { int v[] = {1, 3}; g(v); }"),
]


@pytest.mark.parametrize("path,one,two", CHANGES)
def test_a_changed_statement_changes_the_facts(path, one, two):
    assert [compared(fn) for fn in _facts(path, one)] != [compared(fn) for fn in _facts(path, two)]


def test_an_assert_is_a_guard():
    (guard,) = _fn("a.py", "def f(x):\n    assert x > 1, 'too small'\n").guards
    assert (guard.condition, guard.action) == ("not (x > 1)", "assert x > 1, 'too small'")
    (guard,) = _fn("a.rs", "fn f(x: i32) { assert_eq!(x, 1); }").guards
    assert (guard.condition, guard.action) == ("x != 1", "assert_eq!(x, 1)")


def test_a_rust_panic_is_raised():
    assert [(r.exc_type, r.message) for r in _fn("a.rs", 'fn f() { panic!("no {}", 1); }').raises] == [("panic!", '"no {}", 1')]


def test_calls_inside_a_value_macro_are_calls():
    code = 'fn f(s: S) { let v = vec![g(1), s.h(2).k()]; println!("{}", m::n(3)); }'
    assert [c.callee_text for c in _fn("a.rs", code).calls] == ["g", "s.h", "s.h(2).k", "println!", "m::n"]


def test_a_ruby_block_that_is_yielded_to_is_not_known():
    assert "dynamic" in _fn("a.rb", "def f(x)\n  yield x\nend\n").flags


def test_an_include_of_a_computed_file_is_dynamic():
    assert "dynamic" in _fn("a.php", "<?php function f($p) { include $p; }").flags
    assert "dynamic" not in _fn("a.php", "<?php function f() { include __DIR__ . '/a.php'; }").flags
