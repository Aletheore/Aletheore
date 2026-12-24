"""Code that runs outside a named function: top-level statements, static blocks, initialisers, property accessors, operators."""
import pytest

from aletheore.call_edges import build_call_graph
from aletheore.function_facts import retrieve, scan, store
from aletheore.function_facts.datamodel import extract_types
from aletheore.function_facts.engine import extract_file
from aletheore.function_facts.model import MODULE
from aletheore.function_facts.spec import spec_for
from tests.behavior.constructs import DIR, FILES


def _functions(path: str, code: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for fn in extract_file(path, code.encode(), spec_for(path)).functions:
        out.setdefault(fn.qualified_name, []).extend(c.callee_text for c in fn.calls)
    return out


@pytest.mark.parametrize("language", [lang for lang in FILES if lang != "c"])
def test_top_level_calls_belong_to_the_module(language):
    name = FILES[language]
    found = _functions(name, (DIR / name).read_text(encoding="utf-8"))
    assert any(callee.lower().endswith("schedule") for callee in found[MODULE])


def test_functions_are_not_repeated_inside_the_module():
    assert _functions("a.py", "def f():\n    inner_only()\nf()\n") == {"f": ["inner_only"], MODULE: ["f"]}


@pytest.mark.parametrize("path,code", [("a.py", "import os\n\ndef f():\n    g()\n"), ("a.c", "int x = 5;\nvoid f(void) { g(); }\n"), ("A.java", "class A { void f() { g(); } }")])
def test_a_file_that_runs_nothing_has_no_module(path, code):
    assert MODULE not in _functions(path, code)


def test_the_module_does_not_quote_the_file_as_its_signature():
    (fn,) = extract_file("a.py", b"x = 1\ny = 2\n", spec_for("a.py")).functions
    assert (fn.qualified_name, fn.signature, fn.docstring, fn.start_line, fn.end_line) == (MODULE, "", None, 1, 2)


@pytest.mark.parametrize("path,code,name", [
    ("A.java", "class A { static { boot(); } }", MODULE),
    ("a.js", "class A { static { boot(); } }", MODULE),
    ("a.py", "class A:\n    x = 1\n    boot()\n", MODULE),
    ("a.py", "class A:\n    if FLAG:\n        boot()\n", MODULE),
    ("a.rs", "impl A { const X: u8 = boot(); }", MODULE),
    ("a.cpp", "namespace n { int x = boot(); }", MODULE),
    ("a.cs", "namespace N { class A { static A() { boot(); } } }", "A.A"),
    ("A.java", "class A { { boot(); } }", "A.<init>"),
    ("A.java", "record R(int x) { R { boot(); } }", "R.R"),
    ("a.kt", "class A {\n  init { boot() }\n}\n", "A.<init>"),
    ("a.kt", "class A {\n  val x: Int\n    get() { return boot() }\n}\n", "A.x.get"),
    ("a.kt", "class A {\n  var x = 1\n    set(value) { boot(value) }\n}\n", "A.x.set"),
    ("a.cs", "class A { int X { get { return boot(); } } }", "A.X.get"),
    ("a.cs", "class A { int X { set { boot(value); } } }", "A.X.set"),
    ("a.cs", "class A { int X => boot(); }", "A.X.get"),
    ("a.cs", "class A { int this[int i] => boot(i); }", "A.this[].get"),
    ("a.cs", "class A { ~A() { boot(); } }", "A.~A"),
    ("a.cs", "class A { public static A operator +(A a, A b) { return boot(a); } }", "A.operator +"),
    ("a.swift", "class A { var x: Int { return boot() } }", "A.x.get"),
    ("a.swift", "class A { var x: Int { get { return boot() } } }", "A.x.get"),
    ("a.swift", "class A { var x: Int { get { return 1 } set { boot(newValue) } } }", "A.x.set"),
    ("a.swift", "class A { var x = 1 { didSet { boot() } } }", "A.x.didSet"),
    ("a.swift", "class A { deinit { boot() } }", "A.deinit"),
    ("a.swift", "class A { subscript(i: Int) -> Int { return boot(i) } }", "A.subscript.get"),
    ("a.php", "<?php class A { public string $x { get => boot(); } }", "A.x.get"),
    ("a.php", "<?php enum E { case A; function m() { boot(); } }", "E.m"),
])
def test_code_outside_a_named_method_is_found(path, code, name):
    assert _functions(path, code).get(name) == ["boot"]


def test_an_anonymous_class_initialiser_stays_with_its_method():
    assert _functions("A.java", "class A { void f() { g(new HashMap() {{ put(1); }}); } }")["A.f"] == ["g", "new HashMap", "put"]


def test_automatic_properties_are_not_functions():
    assert _functions("a.cs", "class A { public int X { get; set; } }") == {}


@pytest.mark.parametrize("path,code,annotation", [
    ("a.ts", '@Controller("x")\nexport class A { x = 1 }', '@Controller("x")'),
    ("a.ts", '@Controller("x")\nclass A { x = 1 }', '@Controller("x")'),
    ("a.ts", 'export @Controller("x") class A {}', '@Controller("x")'),
    ("a.js", '@Controller("x")\nclass A {}', '@Controller("x")'),
    ("a.cs", "[Authorize]\nclass A { }", "[Authorize]"),
    ("a.php", '<?php #[Route("x")] class A { }', '#[Route("x")]'),
    ("a.swift", "@MainActor final class A { }", "@MainActor"),
    ("a.cpp", 'class [[deprecated("x")]] A { int y; };', '[[deprecated("x")]]'),
    ("A.java", "@RestController class A { }", "@RestController"),
])
def test_a_class_keeps_its_annotations_even_without_fields(path, code, annotation):
    (record,) = [t for t in extract_types(path, code.encode(), spec_for(path)) if t.name == "A"]
    assert annotation in record.annotations


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "a.py").write_text('LIMIT = "only"\n\ndef job():\n    return 1\n\njob()\nscheduler_start("nightly report export")\n', encoding="utf-8")
    assert scan.refresh(tmp_path, build_call_graph(tmp_path)) is not None
    return tmp_path


def test_module_calls_are_linked_through_the_call_graph(repo):
    (f,) = store.load(repo)
    module = next(fn for fn in f.functions if fn.qualified_name == MODULE)
    assert [(c.callee_text, c.resolved_name) for c in module.calls] == [("job", "job"), ("scheduler_start", None)]


def test_module_code_is_not_offered_as_an_answer(repo):
    assert all(c.function.qualified_name != MODULE for c in retrieve.rank("where is the nightly report export scheduler start", repo))


def test_a_lone_constant_is_kept(repo):
    (f,) = store.load(repo)
    assert [(x.name, x.default) for t in f.types if t.kind == "constants" for x in t.fields] == [("LIMIT", "'only'")]


def test_rust_macros_are_calls_and_formatting_ones_are_not():
    assert _functions("a.rs", 'fn f() { error!("x"); sqlx::query!("SELECT 1"); let a = vec![1]; let b = format!("x"); assert!(a); }') == {"f": ["error!", "sqlx::query!"]}


@pytest.mark.parametrize("code,text", [("exit(2);", "exit(2)"), ("exit;", "exit"), ("if ($x) { exit(2); }", "exit(2)")])
def test_php_exit_is_recorded(code, text):
    (fn,) = extract_file("a.php", f"<?php function f($x) {{ {code} }}".encode(), spec_for("a.php")).functions
    assert text in [r.exc_type for r in fn.raises]


@pytest.mark.parametrize("code,value", [("std::thread t(work);", "(work)"), ("std::thread t(work, 3);", "(work, 3)"), ("std::thread t{work};", "{work}")])
def test_a_cpp_object_built_in_place_keeps_its_type(code, value):
    (fn,) = extract_file("a.cpp", f"void f() {{ {code} }}".encode(), spec_for("a.cpp")).functions
    assert [(s.target, s.key, s.value) for s in fn.settings] == [("std::thread", "t", value)]
