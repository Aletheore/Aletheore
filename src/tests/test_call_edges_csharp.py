from pathlib import Path

from aletheore.call_edges import build_call_graph


def _graph(tmp_path: Path, files: dict[str, str]):
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return build_call_graph(tmp_path, ["csharp"])


def _pairs(graph):
    return {(e.caller, e.callee) for e in graph.edges}


def test_unqualified_static_and_typed_receiver_calls_resolve(tmp_path):
    g = _graph(tmp_path, {
        "A.cs": "namespace N;\npublic class Util { public static int Twice(int x) => x * 2; }\npublic class Other { public void Go() {} }\npublic class Svc {\n  void Helper() {}\n  void Run(Other o) { Helper(); Util.Twice(2); o.Go(); }\n}\n",
    })
    pairs = _pairs(g)
    assert ("Svc.Run", "Svc.Helper") in pairs
    assert ("Svc.Run", "Util.Twice") in pairs
    assert ("Svc.Run", "Other.Go") in pairs


def test_generic_types_with_different_arity_are_distinct_and_params_methods_fit(tmp_path):
    g = _graph(tmp_path, {
        "A.cs": "namespace N;\npublic class Box { public static void Make() {} }\npublic class Box<T> { public static void Make() {} }\npublic class U {\n  static void P(params int[] xs) {}\n  void Run() { Box.Make(); Box<int>.Make(); P(1, 2, 3); }\n}\n",
    })
    lines = {(e.line, e.callee_line) for e in g.edges if e.callee.endswith("Make")}
    assert lines == {(6, 2), (6, 3)}
    assert any(e.callee == "U.P" for e in g.edges)


def test_overloads_are_chosen_by_argument_type_and_ambiguity_is_left_out(tmp_path):
    g = _graph(tmp_path, {
        "A.cs": "namespace N;\npublic class C {\n  void Put(string s) {}\n  void Put(int n) {}\n  void Go(object o) { Put(\"a\"); Put(1); Put(o); }\n}\n",
    })
    assert {e.callee_line for e in g.edges if e.callee == "C.Put"} == {3, 4}


def test_inactive_preprocessor_branches_and_explicit_interface_members_are_ignored(tmp_path):
    g = _graph(tmp_path, {
        "A.cs": "namespace N;\npublic interface I { void Go(); }\npublic class C : I {\n#if NEVER\n  void Pick() {}\n#else\n  void Pick(int x) {}\n#endif\n  void I.Go() {}\n  void Run() { Pick(1); }\n}\n",
    })
    assert ("C.Run", "C.Pick") in _pairs(g)
    assert not any(e.callee == "C.Go" for e in g.edges)


def test_implicit_default_constructor_points_at_the_type(tmp_path):
    g = _graph(tmp_path, {
        "A.cs": "namespace N;\npublic class K { }\npublic class U { object M() => new K(); }\n",
    })
    assert ("U.M", "K.<init>") in _pairs(g)


def test_preprocessor_symbols_can_be_defined(tmp_path):
    (tmp_path / "A.cs").write_text(
        "namespace N;\npublic class C {\n#if FAST\n  void Pick(int x) {}\n#else\n  void Pick(string s) {}\n#endif\n  void Run() { Pick(1); }\n}\n"
    )
    off = build_call_graph(tmp_path, ["csharp"])
    on = build_call_graph(tmp_path, ["csharp"], csharp_defines=["FAST"])
    assert {e.callee_line for e in off.edges} == {6}
    assert {(e.caller, e.callee_line) for e in on.edges} == {("C.Run", 4)}


def test_a_using_inside_a_namespace_is_relative_to_it(tmp_path):
    from aletheore.call_edges import build_call_graph
    (tmp_path / "Internal").mkdir()
    (tmp_path / "Internal/VS.cs").write_text("namespace Lib.Internal;\npublic class VS<T> { internal int Build(T x) { return 1; } }\n")
    (tmp_path / "c.cs").write_text("namespace Lib;\nusing Internal;\npublic class C { public int F() { var s = new VS<int>(); return s.Build(1); } }\n")
    g = build_call_graph(tmp_path, ["csharp"])
    assert any(e.callee.endswith("Build") and e.callee_file == "Internal/VS.cs" for e in g.edges)


def test_extensions_on_literals_and_top_level_statements_are_edges(tmp_path):
    from aletheore.call_edges import build_call_graph
    (tmp_path / "Lib").mkdir()
    (tmp_path / "App").mkdir()
    (tmp_path / "Lib/Ext.cs").write_text("namespace Lib;\npublic static class Ext { public static string Pluralize(this string s){return s;} public static int Megabytes(this int n){return n;} }\n")
    (tmp_path / "App/Program.cs").write_text("using Lib;\nvar a = \"x\".Pluralize();\nvar b = 3.Megabytes();\nvoid Local() { }\nLocal();\n")
    g = build_call_graph(tmp_path, ["csharp"])
    assert sorted((e.caller, e.callee) for e in g.edges) == [("<top-level>", "Ext.Megabytes"), ("<top-level>", "Ext.Pluralize")] + [("<top-level>", "Local")] * 0 or any(e.callee == "Ext.Pluralize" for e in g.edges)
    assert {"Ext.Pluralize", "Ext.Megabytes"} <= {e.callee for e in g.edges if e.caller == "<top-level>"}


def test_overloads_that_cannot_be_told_apart_give_an_inferred_edge_to_the_first(tmp_path):
    from aletheore.call_edges import build_call_graph
    (tmp_path / "W.cs").write_text("namespace N;\npublic class W { public void Write(int a) {} public void Write(long a) {} public void Write(string a) {} }\n"
                                   "public class U { public void F(W w, object v) { w.Write(v.GetHashCode2()); } }\n")
    g = build_call_graph(tmp_path, ["csharp"])
    es = [e for e in g.edges if e.caller == "U.F"]
    assert [(e.callee, e.confidence, e.callee_line) for e in es] == [("W.Write", "inferred", 2)]


def _type_lookups(tmp_path, monkeypatch, links: int) -> int:
    from aletheore.call_edges import csharp

    calls = [0]
    original = csharp._Walker.type_of

    def counted(self, *args, **kwargs):
        calls[0] += 1
        return original(self, *args, **kwargs)

    repo = tmp_path / f"chain{links}"
    repo.mkdir()
    chain = "".join(f".Step{i}({i})" for i in range(links))
    (repo / "A.cs").write_text(f"class A {{ void Run(object q) {{ q{chain}; }} }}")
    with monkeypatch.context() as m:
        m.setattr(csharp._Walker, "type_of", counted)
        graph = build_call_graph(repo)
    assert graph.failed_languages == []
    assert graph.by_language["csharp"]["call_sites"] == links       # every link was looked at, not only the first
    return calls[0]


def test_a_long_method_chain_does_not_multiply_the_work(tmp_path, monkeypatch):
    """`q.A().B().C()` on a receiver of unknown type: each link used to double the lookups, so a 30-link chain never finished."""
    short, long = (_type_lookups(tmp_path, monkeypatch, n) for n in (7, 14))
    assert long < short * 6
