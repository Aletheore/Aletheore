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


def test_array_arguments_pick_the_array_overload_and_inherited_nested_supertypes_resolve(tmp_path):
    from aletheore.call_edges import build_call_graph
    (tmp_path / "p").mkdir()
    (tmp_path / "p/Hex.java").write_text("package p;\npublic class Hex { public static String enc(byte[] d){return null;} public static String enc(java.nio.ByteBuffer d){return null;} }\n")
    (tmp_path / "p/DU.java").write_text("package p;\npublic class DU { public static byte[] sha(byte[] d){return d;} public static byte[] sha(String s){return null;}\n public static String hex(byte[] data){ return Hex.enc(sha(data)); } }\n")
    (tmp_path / "p/N.java").write_text("package p;\npublic abstract class N { public abstract static class AB<T, B extends AB<T,B>> { B setY(int y){return null;} } }\n")
    (tmp_path / "p/C.java").write_text("package p;\npublic class C extends N { public static class Builder extends AB<C, Builder> { public Builder() { setY(1); } } }\n")
    g = build_call_graph(tmp_path, ["java"])
    callees = {e.callee for e in g.edges}
    assert {"Hex.enc", "DU.sha", "N.AB.setY"} <= callees


def test_a_caught_library_exception_picks_the_throwable_constructor(tmp_path):
    from aletheore.call_edges import build_call_graph
    (tmp_path / "p").mkdir()
    (tmp_path / "p/E.java").write_text("package p;\npublic class E extends RuntimeException {\n public E(String m){super(m);}\n public E(Throwable c){super(c);}\n}\n")
    (tmp_path / "p/U.java").write_text("package p;\nimport java.io.IOException;\npublic class U { void f(){ try { } catch (IOException e) { throw new E(e); } } }\n")
    g = build_call_graph(tmp_path, ["java"])
    assert [(e.caller, e.callee, e.callee_line) for e in g.edges if e.caller == "U.f"] == [("U.f", "E.<init>", 4)]


def test_overloads_that_cannot_be_told_apart_give_an_inferred_edge_to_the_first(tmp_path):
    from aletheore.call_edges import build_call_graph
    (tmp_path / "p").mkdir()
    (tmp_path / "p/W.java").write_text("package p;\npublic class W { public void write(int a){} public void write(long a){} public void write(String a){} }\n")
    (tmp_path / "p/U.java").write_text("package p;\npublic class U { void f(W w, Object v){ w.write(v.unknown()); } }\n")
    g = build_call_graph(tmp_path, ["java"])
    assert [(e.callee, e.confidence, e.callee_line) for e in g.edges if e.caller == "U.f"] == [("W.write", "inferred", 2)]


def test_a_known_argument_type_rules_out_overloads_when_another_argument_is_unknown(tmp_path):
    g = _graph(tmp_path, {
        "p/W.java": "package p;\npublic class W {\n  void put(int a, int b) {}\n  void put(String a, int b) {}\n  void put(String a, String b) {}\n}\n",
        "p/U.java": "package p;\npublic class U {\n  void f(W w, Foreign x) { w.put(\"k\", x.make()); }\n}\n",
    })
    # `"k"` is a String, so put(int, int) cannot be the one; the first of the two that remain is named, as inferred.
    assert [(e.callee, e.confidence, e.callee_line) for e in g.edges if e.caller == "U.f" and e.callee.startswith("W.")] == [("W.put", "inferred", 4)]


def test_malformed_package_declaration_does_not_abort_java_extraction(tmp_path):
    g = _graph(tmp_path, {
        "Broken.java": "package ;\npublic class Broken {}\n",
        "p/A.java": "package p;\npublic class A { void f() {} void g() { f(); } }\n",
    })
    assert g.failed_languages == []
    assert ("A.g", "p/A.java", "A.f") in {(e.caller, e.callee_file, e.callee) for e in g.edges}
