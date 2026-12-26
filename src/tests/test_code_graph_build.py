from aletheore.call_edges.model import CallEdge, CallGraph
from aletheore.code_graph.build import build_rows


def F(name, start, end, public=True):
    return {"name": name, "start_line": start, "end_line": end, "is_public": public}


def mod(path, funcs=(), classes=(), language="python"):
    return {"path": path, "language": language, "symbols": {"functions": list(funcs), "classes": list(classes)}}


def graph(*edges):
    return CallGraph(edges=set(edges))


def E(cf, caller, line, tf, callee, cl, conf="resolved", col=0):
    return CallEdge(cf, caller, line, tf, callee, conf, cl, col)


def ids(rows):
    return sorted(s.id for s in rows.symbols)


def test_ids_are_path_qualname():
    r = build_rows([mod("m.py", [F("get", 3, 4)], [F("A", 2, 5)])], graph())
    assert ids(r) == ["m.py::A", "m.py::A.get"]


def test_duplicate_names_get_line_suffix():
    r = build_rows([mod("m.py", [F("f", 1, 2), F("f", 5, 6)])], graph())
    assert ids(r) == ["m.py::f", "m.py::f@5"]


def test_module_caller_gets_a_module_symbol():
    r = build_rows([mod("a.py", [F("f", 1, 2)]), mod("b.py")], graph(E("b.py", "<module>", 3, "a.py", "f", 1)))
    assert "b.py::<module>" in ids(r)
    [e] = r.edges
    assert (e.src_id, e.dst_id, e.kind, e.confidence, e.line) == ("b.py::<module>", "a.py::f", "calls", "resolved", 3)


def test_edge_maps_to_the_definition_not_a_same_line_neighbour():
    mods = [mod("a.py", [F("f", 1, 3), F("g", 5, 7)]), mod("b.py", [F("h", 1, 4)])]
    r = build_rows(mods, graph(E("b.py", "h", 2, "a.py", "g", 5)))
    [e] = r.edges
    assert (e.src_id, e.dst_id) == ("b.py::h", "a.py::g")


def test_constructor_edge_maps_to_the_constructor_symbol():
    mods = [mod("a.py", [F("__init__", 3, 4)], [F("A", 2, 5)]), mod("b.py", [F("h", 1, 4)])]
    r = build_rows(mods, graph(E("b.py", "h", 2, "a.py", "A.__init__", 3)))
    [e] = r.edges
    assert e.dst_id == "a.py::A.__init__"


def test_unmappable_target_keeps_file_and_name_with_null_dst_id():
    r = build_rows([mod("a.py", [F("f", 1, 2)]), mod("b.py", [F("h", 1, 4)])],
                   graph(E("b.py", "h", 2, "a.py", "gone", 50)))
    [e] = r.edges
    assert e.dst_id is None and (e.dst_path, e.dst_name) == ("a.py", "gone")


def test_go_receiver_method_qualname_comes_from_the_edge():
    mods = [mod("s.go", [F("Start", 3, 5)], language="go"), mod("m.go", [F("main", 1, 4)], language="go")]
    r = build_rows(mods, graph(E("m.go", "main", 2, "s.go", "Server.Start", 3)))
    assert "s.go::Start" in ids(r)
    assert [x.qualname for x in r.symbols if x.name == "Start"] == ["Server.Start"]
    assert r.edges[0].dst_id == "s.go::Start"


def test_ids_do_not_depend_on_whether_anything_calls_a_receiver_method():
    mods = [mod("s.go", [F("Start", 3, 5)], language="go"), mod("m.go", [F("main", 1, 4)], language="go")]
    called = build_rows(mods, graph(E("m.go", "main", 2, "s.go", "Server.Start", 3)))
    alone = build_rows(mods, graph())
    assert {s.id for s in called.symbols} == {s.id for s in alone.symbols}


def test_fingerprint_changes_only_when_symbols_or_outgoing_edges_change():
    base = [mod("a.py", [F("f", 1, 2)]), mod("b.py", [F("h", 1, 4)])]
    g = graph(E("b.py", "h", 2, "a.py", "f", 1))
    r1 = build_rows(base, g)
    r2 = build_rows(base, graph(E("b.py", "h", 2, "a.py", "f", 1)))
    assert r1.files == r2.files
    r3 = build_rows(base, graph(E("b.py", "h", 3, "a.py", "f", 1)))
    assert r3.files["b.py"] != r1.files["b.py"] and r3.files["a.py"] == r1.files["a.py"]


def test_same_name_on_the_same_line_still_gets_unique_ids():
    r = build_rows([mod("m.js", [F("a", 1, 1), F("a", 1, 1), F("a", 1, 1)])], graph())
    assert len(set(ids(r))) == 3


def test_fingerprint_changes_when_only_a_receiver_methods_qualname_changes():
    mods = [mod("s.go", [F("Start", 3, 5)], language="go"), mod("m.go", [F("main", 1, 4)], language="go")]
    called = build_rows(mods, graph(E("m.go", "main", 2, "s.go", "Server.Start", 3)))
    alone = build_rows(mods, graph())
    assert called.files["s.go"] != alone.files["s.go"]


def test_import_edges_are_file_to_file_in_source_order():
    m1 = mod("a.py"); m1["imports"] = ["c.py", "b.py"]
    r = build_rows([m1, mod("b.py"), mod("c.py")], graph())
    imp = [e for e in r.edges if e.kind == "imports"]
    assert [(e.src_id, e.dst_id, e.col) for e in imp] == [("a.py", "c.py", 0), ("a.py", "b.py", 1)]
    assert all(e.confidence == "resolved" for e in imp)


def test_same_line_classes_do_not_mutually_enclose_and_same_start_picks_innermost_class():
    r_sibs = build_rows([mod("m.js", [], [F("A", 1, 1), F("B", 1, 1)])], graph())
    assert sorted(ids(r_sibs)) == ["m.js::A", "m.js::B"]

    r_nested = build_rows([mod("a.py", [F("m", 3, 5)], [F("Outer", 1, 20), F("Inner", 1, 10)])], graph())
    assert "a.py::Outer.Inner.m" in ids(r_nested)
