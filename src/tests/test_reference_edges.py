"""Reference edges (inherits, type_ref, value_ref) for every call-graph language, and the commands that read them."""
import re
from pathlib import Path

import pytest

from aletheore.call_edges import build_call_graph
from aletheore.change_impact import change_impact
from aletheore.code_graph import queries
from aletheore.code_graph.store import SQLiteCodeGraphStore, default_code_graph_path
from aletheore.tests_for import tests_for_data as _tests_for_data
from tests.test_code_graph_scan import scan
from tests.test_usages import _git_repo

# One small repo per language: a base, a subclass, a type named in a signature, a function handed on as a value.
TOYS = {
    'python': {
        'shapes.py': (
            'class Shape:\n'
            '    pass\n'
            '\n'
            '\n'
            'class Circle(Shape):\n'
            '    def area(self) -> float:\n'
            '        return 1.0\n'
            '\n'
            '\n'
            'def make() -> Shape:\n'
            '    return Circle()\n'
            '\n'
            '\n'
            'def apply(xs):\n'
            '    return list(map(make, xs))\n'
        ),
    },
    'typescript': {
        'shapes.ts': (
            'export class Shape {}\n'
            'export class Circle extends Shape {}\n'
            'export interface Named { name: string }\n'
            "export function make(s: Shape): Named { return { name: 'x' } }\n"
            'export function apply(xs: Shape[]) { return xs.map(make) }\n'
        ),
    },
    'go': {
        'go.mod': (
            'module example.com/shapes\n'
            '\n'
            'go 1.21\n'
        ),
        'shapes.go': (
            'package shapes\n'
            '\n'
            'type Shape struct{}\n'
            '\n'
            'type Circle struct {\n'
            '\tShape\n'
            '}\n'
            '\n'
            'func make2(s *Shape) Circle { return Circle{} }\n'
            '\n'
            'func apply(xs []*Shape, f func(*Shape) Circle) {}\n'
            '\n'
            'func run() { apply(nil, make2) }\n'
        ),
    },
    'java': {
        'src/Shape.java': (
            'public class Shape {}\n'
        ),
        'src/Circle.java': (
            'import java.util.function.Function;\n'
            '\n'
            'public class Circle extends Shape {\n'
            '    static Circle of(Shape s) { return new Circle(); }\n'
            '    Function<Shape, Circle> f = Circle::of;\n'
            '}\n'
        ),
    },
    'csharp': {
        'Shapes.cs': (
            'namespace S {\n'
            '    public class Shape {}\n'
            '    public class Circle : Shape {\n'
            '        public static Circle Of(Shape s) { return new Circle(); }\n'
            '        public System.Func<Shape, Circle> F = Of;\n'
            '    }\n'
            '}\n'
        ),
    },
    'rust': {
        'Cargo.toml': (
            '[package]\n'
            'name = "shapes"\n'
            'version = "0.1.0"\n'
        ),
        'src/lib.rs': (
            'pub trait Shape {}\n'
            'pub struct Circle;\n'
            'impl Shape for Circle {}\n'
            'pub fn make(c: &Circle) -> Circle { Circle }\n'
            'pub fn apply(xs: Vec<Circle>) -> Vec<Circle> { xs.iter().map(make).collect() }\n'
        ),
    },
    'c': {
        'shapes.h': (
            'struct shape { int n; };\n'
            'typedef struct shape shape_t;\n'
            'int area(shape_t *s);\n'
        ),
        'shapes.c': (
            '#include "shapes.h"\n'
            'int area(shape_t *s) { return s->n; }\n'
            'static int (*fp)(shape_t *) = area;\n'
            'int run(struct shape *p) { return fp(p); }\n'
        ),
    },
    'cpp': {
        'shapes.hpp': (
            'namespace geo {\n'
            'class Shape { public: virtual ~Shape() {} };\n'
            'class Circle : public Shape {};\n'
            'int area(const Shape &s);\n'
            '}\n'
        ),
        'shapes.cpp': (
            '#include "shapes.hpp"\n'
            'namespace geo {\n'
            'int area(const Shape &s) { return 1; }\n'
            'int run() { int (*f)(const Shape &) = &area; Circle c; return f(c); }\n'
            '}\n'
        ),
    },
    'ruby': {
        'shapes.rb': (
            'module Named\n'
            'end\n'
            '\n'
            'class Shape\n'
            'end\n'
            '\n'
            'class Circle < Shape\n'
            '  include Named\n'
            '\n'
            '  def area\n'
            '    1\n'
            '  end\n'
            '\n'
            '  def handler\n'
            '    method(:area)\n'
            '  end\n'
            'end\n'
        ),
    },
    'php': {
        'src/Shapes.php': (
            '<?php\n'
            'namespace Geo;\n'
            '\n'
            'interface Named {}\n'
            'class Shape {}\n'
            'class Circle extends Shape implements Named\n'
            '{\n'
            '    public static function of(Shape $s): Circle { return new Circle(); }\n'
            "    public function all(array $xs): array { return array_map([self::class, 'of'], $xs); }\n"
            '}\n'
        ),
    },
    'kotlin': {
        'src/Shapes.kt': (
            'package geo\n'
            '\n'
            'open class Shape\n'
            'class Circle : Shape() {\n'
            '    fun area(): Int = 1\n'
            '}\n'
            '\n'
            'fun make(s: Shape): Circle = Circle()\n'
            '\n'
            'fun apply(xs: List<Shape>): List<Circle> = xs.map(::make)\n'
        ),
    },
    'swift': {
        'Sources/Shapes.swift': (
            'protocol Shape {}\n'
            'struct Circle: Shape {\n'
            '    static func of(_ s: Shape) -> Circle { Circle() }\n'
            '}\n'
            'func apply(_ xs: [Shape]) -> [Circle] { xs.map(Circle.of) }\n'
            'let kind = Circle.self\n'
        ),
    },
}

# (file, line, kind, target) each language must find; more may come with them.
EXPECTED = {
    "python": {("shapes.py", 5, "inherits", "Shape"), ("shapes.py", 10, "type_ref", "Shape"), ("shapes.py", 15, "value_ref", "make")},
    "typescript": {("shapes.ts", 2, "inherits", "Shape"), ("shapes.ts", 4, "type_ref", "Named"), ("shapes.ts", 5, "value_ref", "make")},
    "go": {("shapes.go", 6, "inherits", "Shape"), ("shapes.go", 9, "type_ref", "Shape"), ("shapes.go", 13, "value_ref", "make2")},
    "java": {("src/Circle.java", 3, "inherits", "Shape"), ("src/Circle.java", 4, "type_ref", "Shape"),
             ("src/Circle.java", 5, "value_ref", "Circle.of")},
    "csharp": {("Shapes.cs", 3, "inherits", "Shape"), ("Shapes.cs", 4, "type_ref", "Shape"), ("Shapes.cs", 5, "value_ref", "Circle.Of")},
    "rust": {("src/lib.rs", 3, "inherits", "Shape"), ("src/lib.rs", 4, "type_ref", "Circle"), ("src/lib.rs", 5, "value_ref", "make")},
    "c": {("shapes.c", 2, "type_ref", "shape_t"), ("shapes.c", 3, "value_ref", "area"), ("shapes.c", 4, "type_ref", "shape")},
    "cpp": {("shapes.hpp", 3, "inherits", "geo::Shape"), ("shapes.cpp", 3, "type_ref", "geo::Shape"), ("shapes.cpp", 4, "value_ref", "area"),
            ("shapes.cpp", 4, "type_ref", "geo::Circle")},
    "ruby": {("shapes.rb", 7, "inherits", "Shape"), ("shapes.rb", 8, "inherits", "Named"), ("shapes.rb", 15, "value_ref", "area")},
    "php": {("src/Shapes.php", 6, "inherits", "Geo\\Shape"), ("src/Shapes.php", 6, "inherits", "Geo\\Named"),
            ("src/Shapes.php", 8, "type_ref", "Geo\\Shape"), ("src/Shapes.php", 9, "value_ref", "of")},
    "kotlin": {("src/Shapes.kt", 4, "inherits", "geo.Shape"), ("src/Shapes.kt", 8, "type_ref", "geo.Shape"),
               ("src/Shapes.kt", 10, "value_ref", "make")},
    "swift": {("Sources/Shapes.swift", 2, "inherits", "Shape"), ("Sources/Shapes.swift", 3, "type_ref", "Shape"),
              ("Sources/Shapes.swift", 5, "value_ref", "Circle.of"), ("Sources/Shapes.swift", 6, "type_ref", "Circle")},
}


def _graph(tmp_path: Path, language: str):
    for rel, text in TOYS[language].items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    graph = build_call_graph(tmp_path, [language])
    assert not graph.failed_languages
    return graph


@pytest.mark.parametrize("language", sorted(TOYS))
def test_each_language_finds_its_references(tmp_path, language):
    graph = _graph(tmp_path, language)
    found = {(r.src_file, r.line, r.kind, r.dst) for r in graph.refs}
    assert EXPECTED[language] <= found, sorted(found)
    assert graph.refs_by_language[language]["refs"] == len(graph.refs)


@pytest.mark.parametrize("language", sorted(TOYS))
def test_a_reference_sits_on_the_name_it_targets_and_never_on_a_call(tmp_path, language):
    graph = _graph(tmp_path, language)
    calls = {(e.caller_file, e.line, e.col) for e in graph.edges}
    for r in graph.refs:
        text = (tmp_path / r.src_file).read_text().splitlines()[r.line - 1][r.col:]
        word = re.match(r"[A-Za-z_][A-Za-z0-9_]*", text.lstrip(":~&$'\""))
        # PHP's `self::class` names the enclosing class by keyword; every other edge spells its target
        assert word and word.group(0) in (re.split(r"[^A-Za-z0-9_]+", r.dst)[-1], "self", "static", "parent"), (r, text)
        if r.kind != "inherits":
            # A base named with its constructor (Kotlin `: Shape()`) is both a call and an inherits edge; nothing else is.
            assert (r.src_file, r.line, r.col) not in calls, r
        assert r.kind in ("inherits", "type_ref", "value_ref") and r.confidence == "resolved"


def test_kotlin_resolves_a_class_nested_in_an_enum_body(tmp_path):
    (tmp_path / "K.kt").write_text("package k\n\nenum class Mod(val t: Target) {\n  A(Target.X);\n\n  enum class Target { X }\n}\n")
    graph = build_call_graph(tmp_path, ["kotlin"])
    assert {(r.line, r.dst) for r in graph.refs if r.kind == "type_ref"} >= {(3, "k.Mod.Target"), (4, "k.Mod.Target")}


def test_swift_locals_and_self_hide_names(tmp_path):
    (tmp_path / "A.swift").write_text(
        "struct A {\n  static func make() -> A { A() }\n  func f(make: Int) -> [Int] { [1].map { _ in make } }\n"
        "  func g() -> Self { self }\n  func h(_ xs: [Int]) { if let make = Optional(1) { _ = xs.map { $0 + make } } }\n}\n")
    graph = build_call_graph(tmp_path, ["swift"])
    assert not [r for r in graph.refs if r.kind == "value_ref"]
    assert not [r for r in graph.refs if r.line == 4]


# ---------------------------------------------------------------- the index and the commands that read it

REPO = {
    "app/models.py": "class Base:\n    pass\n\n\nclass User(Base):\n    pass\n\n\ndef load():\n    return 1\n",
    "app/api.py": ("from app.models import Base, User, load\n\n\n"
                   "def register(f):\n    return f\n\n\n"
                   "def route() -> User:\n    return register(load)\n\n\n"
                   "def check(x):\n    return isinstance(x, Base)\n"),
    "tests/test_models.py": "from app.models import Base\n\n\nclass FakeBase(Base):\n    pass\n\n\ndef test_fake():\n    assert FakeBase\n",
}


@pytest.fixture
def indexed(tmp_path):
    repo = _git_repo(tmp_path, REPO)
    return repo, scan(repo)


def _store(repo):
    return SQLiteCodeGraphStore(default_code_graph_path(repo), read_only=True)


def test_the_index_keeps_references_apart_from_calls(indexed):
    repo, _ = indexed
    st = _store(repo)
    try:
        by_kind = st.edges_by_kind()
        summary = st.ref_summary()
        (base,) = [s for s in st.symbols_named("Base") if s.path == "app/models.py"]
        (load,) = [s for s in st.symbols_named("load") if s.path == "app/models.py"]
        (route,) = [s for s in st.symbols_named("route") if s.path == "app/api.py"]
        ex = queries.explain(st, base)
        ex_load = queries.explain(st, load)
        plain = queries.neighbors(st, route.id, 1, "down")
        wide = queries.neighbors(st, route.id, 1, "down", references=True)
        no_path = queries.find_path(st, route.id, load.id)
        path = queries.find_path(st, route.id, load.id, references=True)
    finally:
        st.close()
    # `assert FakeBase` in the test names a class as a value, so two value refs in all
    assert by_kind["inherits"] == 2 and by_kind["value_ref"] == 2 and by_kind["type_ref"] == 2 and by_kind["calls"] == 1
    assert summary["total"] == sum(by_kind[k] for k in ("inherits", "type_ref", "value_ref"))
    assert summary["by_kind"]["inherits"] == 2
    # explain: callers stay calls; who subclasses or names Base is listed under its kind
    assert not ex["callers"]["total"]
    assert ex["referenced_by"]["by_kind"]["inherits"] == 2
    assert {r["kind"] for r in ex["referenced_by"]["rows"]} == {"inherits", "type_ref"}
    assert ex_load["referenced_by"]["by_kind"] == {"value_ref": 1}
    # neighbors and path follow references only when asked
    ids = lambda d: {i for lvl in d["levels"] for i in (lvl["ids"] if "ids" in lvl else [n["id"] for n in lvl["nodes"]])}
    assert load.id not in ids(plain) and load.id in ids(wide)
    assert not no_path["hops"]
    assert [h["kind"] for h in path["hops"]] == ["value_ref"]


def test_impact_lists_subclasses_and_type_users_without_walking_them(indexed):
    repo, ev = indexed
    whole = change_impact(ev, repo, targets=["app/models.py"])
    refs = whole["referenced_by"]
    # The whole file: references from elsewhere only (User inherits Base in the same file and is left out)
    assert [(r["file"], r["symbol"]) for r in refs["subclasses"]] == [("tests/test_models.py", "FakeBase")]
    assert [(r["file"], r["symbol"], r["kind"], r["target"]) for r in refs["type_and_value_users"]] == [
        ("app/api.py", "route", "type_ref", "app/models.py:User"),
        ("app/api.py", "route", "value_ref", "app/models.py:load"),
        ("app/api.py", "check", "type_ref", "app/models.py:Base"),
    ]
    assert refs["total"] == 4 and not refs["truncated"]
    one = change_impact(ev, repo, targets=["app/models.py:load"])["referenced_by"]
    assert [(r["symbol"], r["kind"]) for r in one["type_and_value_users"]] == [("route", "value_ref")] and not one["subclasses"]


def test_tests_for_names_a_test_that_only_subclasses(indexed, monkeypatch):
    repo, ev = indexed
    # Found by its import, so it is not listed a second time under references
    data = _tests_for_data(ev, repo, "app/models.py")
    assert data["likely"] == ["tests/test_models.py"] and data["via_references"] == []
    # With no import, naming or call signal (a test that reaches the class some other way), the subclass alone finds it
    monkeypatch.setattr("aletheore.tests_for._test_signals", lambda *a, **k: (set(), set(), set(), {}))
    data = _tests_for_data(ev, repo, "app/models.py")
    assert data["all"] == [] and data["via_references"] == ["tests/test_models.py"]
    assert _tests_for_data(ev, repo, "app/api.py")["via_references"] == []


def test_without_the_index_references_are_unknown_not_empty(indexed, monkeypatch):
    repo, ev = indexed
    monkeypatch.setenv("ALETHEORE_NO_CODE_GRAPH_READS", "1")
    assert change_impact(ev, repo, targets=["app/models.py"])["referenced_by"] is None
    assert _tests_for_data(ev, repo, "app/models.py")["via_references"] is None


def test_air_json_carries_no_references(indexed):
    _, ev = indexed
    cg = ev["repository"]["call_graph"]
    # Only the one real call (register(load)); `load` handed on, `User` as a return type and the bases stay in the index.
    assert len(cg["edges"]) == 1 and cg["stats"]["edges"] == 1
    assert not {k for k in cg if "ref" in k} and not {k for k in cg["stats"] if "ref" in k}
