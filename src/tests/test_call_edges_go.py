from pathlib import Path

from aletheore.call_edges import build_call_graph


def _graph(tmp_path: Path, files: dict[str, str]):
    files = {"go.mod": "module example.com/m\n\ngo 1.22\n", **files}
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return build_call_graph(tmp_path, ["go"])


def _pairs(graph):
    return {(e.caller, e.callee_file, e.callee) for e in graph.edges}


def test_package_function_and_cross_package_calls_resolve(tmp_path):
    g = _graph(tmp_path, {
        "util/util.go": "package util\n\nfunc Helper() int { return 1 }\n",
        "main.go": "package main\n\nimport \"example.com/m/util\"\n\nfunc local() {}\n\nfunc main() {\n\tlocal()\n\tutil.Helper()\n}\n",
    })
    assert ("main", "main.go", "local") in _pairs(g)
    assert ("main", "util/util.go", "Helper") in _pairs(g)


def test_method_calls_use_receiver_and_constructor_types(tmp_path):
    g = _graph(tmp_path, {
        "a.go": "package a\n\ntype S struct{ inner *T }\ntype T struct{}\n\nfunc NewS() *S { return &S{inner: &T{}} }\nfunc (s *S) Run() { s.inner.Go() }\nfunc (t *T) Go() {}\n\nfunc use() {\n\tx := NewS()\n\tx.Run()\n}\n",
    })
    pairs = _pairs(g)
    assert ("S.Run", "a.go", "T.Go") in pairs
    assert ("use", "a.go", "S.Run") in pairs


def test_a_closure_parameter_shadows_only_inside_the_closure(tmp_path):
    g = _graph(tmp_path, {
        "a.go": "package a\n\ntype R struct{}\n\nfunc (R) Use() {}\n\ntype Other struct{}\n\nfunc (Other) Use() {}\n\nfunc f(cb func(r Other)) {}\n\nfunc run() {\n\tr := R{}\n\tf(func(r Other) { r.Use() })\n\tr.Use()\n}\n",
    })
    lines = {(e.line, e.callee) for e in g.edges if e.callee.endswith(".Use")}
    assert (15, "Other.Use") in lines
    assert (16, "R.Use") in lines


def test_interface_calls_point_at_the_interface_method_and_embedding_is_followed(tmp_path):
    g = _graph(tmp_path, {
        "a.go": "package a\n\ntype I interface{ Do() }\ntype Base struct{}\n\nfunc (Base) Hello() {}\n\ntype Child struct{ Base }\n\nfunc run(i I, c Child) {\n\ti.Do()\n\tc.Hello()\n}\n",
    })
    pairs = _pairs(g)
    assert ("run", "a.go", "I.Do") in pairs
    assert ("run", "a.go", "Base.Hello") in pairs


def test_a_function_value_or_untyped_receiver_is_left_unresolved(tmp_path):
    g = _graph(tmp_path, {
        "a.go": "package a\n\nfunc helper() {}\n\nfunc run(helper func(), v any) {\n\thelper()\n\tv.Close()\n}\n",
    })
    assert not g.edges


def test_an_unreadable_go_mod_does_not_stop_go_extraction(tmp_path):
    (tmp_path / "go.mod").mkdir()  # reading a directory as a file raises OSError
    (tmp_path / "a.go").write_text("package a\n\nfunc F() {}\n\nfunc G() { F() }\n")
    from aletheore.call_edges import build_call_graph

    assert any(e.caller == "G" and e.callee == "F" for e in build_call_graph(tmp_path, ["go"]).edges)


def test_elements_of_maps_and_slices_type_index_range_and_comma_ok(tmp_path):
    from aletheore.call_edges import build_call_graph
    (tmp_path / "go.mod").write_text("module x\n\ngo 1.21\n")
    (tmp_path / "f.go").write_text(
        "package x\n\ntype FlagValue interface {\n\tHasChanged() bool\n}\ntype V struct {\n\tpflags map[string]FlagValue\n\tlist []FlagValue\n}\n"
        "func (v *V) a(k string) {\n\tflag, ok := v.pflags[k]\n\tif ok && flag.HasChanged() {\n\t}\n\tfor _, f := range v.list {\n\t\tf.HasChanged()\n\t}\n\tv.list[0].HasChanged()\n}\n"
        "func b(xs []FlagValue, m map[int]FlagValue) {\n\txs[1].HasChanged()\n\tm[2].HasChanged()\n\tz := make(map[string]FlagValue)\n\tz[\"a\"].HasChanged()\n}\n"
    )
    g = build_call_graph(tmp_path, ["go"])
    assert sorted(e.line for e in g.edges if e.callee == "FlagValue.HasChanged") == [12, 15, 17, 20, 21, 23]


def test_an_alias_to_an_interface_literal_resolves_its_methods(tmp_path):
    from aletheore.call_edges import build_call_graph
    (tmp_path / "go.mod").write_text("module x\n\ngo 1.21\n")
    (tmp_path / "f.go").write_text(
        "package x\n\ntype tHelper = interface {\n\tHelper()\n}\n\nfunc f(t any) {\n\tif h, ok := t.(tHelper); ok {\n\t\th.Helper()\n\t}\n}\n"
    )
    g = build_call_graph(tmp_path, ["go"])
    assert [(e.caller, e.callee) for e in g.edges] == [("f", "tHelper.Helper")]


def test_malformed_package_clause_does_not_abort_go_extraction(tmp_path):
    from aletheore.call_edges import build_call_graph

    (tmp_path / "broken.go").write_text("package\n")
    (tmp_path / "a.go").write_text("package a\n\nfunc F() {}\n\nfunc G() { F() }\n")
    g = build_call_graph(tmp_path, ["go"])
    assert g.failed_languages == []
    assert any(e.caller == "G" and e.callee == "F" for e in g.edges)
