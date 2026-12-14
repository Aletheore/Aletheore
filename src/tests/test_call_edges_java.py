from pathlib import Path

from aletheore.call_edges import build_call_graph


def _graph(tmp_path: Path, files: dict[str, str]):
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return build_call_graph(tmp_path, ["java"])


def _pairs(graph):
    return {(e.caller, e.callee) for e in graph.edges}


def test_unqualified_static_and_typed_receiver_calls_resolve(tmp_path):
    g = _graph(tmp_path, {
        "p/Util.java": "package p;\npublic class Util { public static int twice(int x) { return x * 2; } }\n",
        "p/Svc.java": "package p;\npublic class Svc {\n  void helper() {}\n  void run(Other o) { helper(); Util.twice(2); o.go(); }\n}\n",
        "p/Other.java": "package p;\npublic class Other { void go() {} }\n",
    })
    pairs = _pairs(g)
    assert ("Svc.run", "Svc.helper") in pairs
    assert ("Svc.run", "Util.twice") in pairs
    assert ("Svc.run", "Other.go") in pairs


def test_inherited_methods_and_overloads_by_argument_type(tmp_path):
    g = _graph(tmp_path, {
        "p/Base.java": "package p;\npublic class Base { void ping() {} }\n",
        "p/Child.java": "package p;\npublic class Child extends Base {\n  void put(String s) {}\n  void put(int n) {}\n  void go() { ping(); put(\"a\"); put(1); }\n}\n",
    })
    lines = {(e.line, e.callee_line) for e in g.edges if e.callee.startswith("Child.put")}
    assert ("Child.go", "Base.ping") in _pairs(g)
    assert lines == {(5, 3), (5, 4)}


def test_a_local_that_shadows_a_field_and_unknown_supertypes_are_not_linked(tmp_path):
    g = _graph(tmp_path, {
        "p/A.java": "package p;\npublic class A { void go() {} }\n",
        "p/B.java": "package p;\npublic class B extends java.util.ArrayList<String> {\n  void go() {}\n  void run() { size(); add(\"x\"); }\n}\n",
    })
    assert not any(e.caller == "B.run" for e in g.edges)


def test_constructors_and_this_super_chains_resolve_but_anonymous_classes_do_not(tmp_path):
    g = _graph(tmp_path, {
        "p/K.java": "package p;\npublic class K {\n  K() { this(1); }\n  K(int a) {}\n  static K make() { return new K(); }\n  static Object anon() { return new K() { }; }\n}\n",
    })
    pairs = _pairs(g)
    assert ("K.K", "K.<init>") in pairs
    assert ("K.make", "K.<init>") in pairs
    assert not any(e.caller == "K.anon" for e in g.edges)


def test_calls_inside_nested_classes_are_edges(tmp_path):
    from aletheore.call_edges import build_call_graph
    (tmp_path / "p").mkdir()
    (tmp_path / "p/JR.java").write_text("package p;\npublic class JR { public int peek() { return 1; } }\n")
    (tmp_path / "p/F.java").write_text("package p;\npublic final class F {\n static class A {\n  void r(JR x) { x.peek(); new B().z(); }\n static class B { void z() {} }\n }\n}\n")
    g = build_call_graph(tmp_path, ["java"])
    assert sorted((e.caller, e.callee) for e in g.edges) == [("F.A.r", "F.A.B.z"), ("F.A.r", "JR.peek")]
