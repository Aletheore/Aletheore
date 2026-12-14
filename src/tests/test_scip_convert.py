from aletheore.call_edges.model import CallEdge
from aletheore.scip.convert import convert_index, qualified_name
from aletheore.scip.reader import ROLE_DEFINITION, ROLE_IMPORT, read_index_bytes
from tests.scip_fixture import doc, encode_index, occ, sym

PKG = "scip-typescript npm pkg 1.0 "
FOO = PKG + "src/`a.ts`/foo()."
BAR = PKG + "src/`b.ts`/Svc#bar()."
CLS = PKG + "src/`b.ts`/Svc#"
FUNCTION, METHOD, CLASS = 17, 26, 7


def _idx(*docs, external=()):
    return read_index_bytes(encode_index(documents=list(docs), external=list(external)))


def _two_files(tmp_path):
    (tmp_path / "a.ts").write_text("function foo() {\n    new Svc().bar(); lodash();\n}\n")
    (tmp_path / "b.ts").write_text("class Svc {\n  bar() {}\n}\n")


def _a_calls_bar(extra_a=(), a_symbols=(sym(FOO, FUNCTION),), bar_kind=METHOD):
    a = doc("a.ts", [occ(0, 9, 12, FOO, ROLE_DEFINITION, enclosing=(0, 0, 2, 1)), occ(1, 14, 17, BAR), *extra_a], list(a_symbols))
    b = doc("b.ts", [occ(0, 6, 9, CLS, ROLE_DEFINITION, enclosing=(0, 0, 2, 1)), occ(1, 2, 5, BAR, ROLE_DEFINITION, enclosing=(1, 2, 1, 10))], [sym(BAR, bar_kind), sym(CLS, CLASS)])
    return _idx(a, b)


def test_reference_inside_function_becomes_exact_edge(tmp_path):
    _two_files(tmp_path)
    r = convert_index(_a_calls_bar(), tmp_path)
    assert r.edges == {CallEdge("a.ts", "foo", 2, "b.ts", "Svc.bar", "exact", 2, 14)}
    assert (r.call_sites, r.external, r.unresolved) == (1, 0, 0)


def test_import_occurrence_is_not_an_edge(tmp_path):
    _two_files(tmp_path)
    r = convert_index(_a_calls_bar(extra_a=[occ(0, 1, 4, BAR, ROLE_IMPORT)]), tmp_path)
    assert len(r.edges) == 1 and r.call_sites == 1


def test_non_callable_reference_is_not_an_edge(tmp_path):
    _two_files(tmp_path)
    r = convert_index(_a_calls_bar(extra_a=[occ(1, 6, 9, CLS)]), tmp_path)
    assert len(r.edges) == 1 and r.call_sites == 1


def test_kind_unset_method_uses_descriptor_suffix(tmp_path):
    _two_files(tmp_path)
    r = convert_index(_a_calls_bar(bar_kind=0), tmp_path)
    assert {(e.caller, e.callee) for e in r.edges} == {("foo", "Svc.bar")}


def test_reference_to_symbol_outside_repo_counts_external(tmp_path):
    _two_files(tmp_path)
    ext = PKG + "node_modules/`lib`/lodash()."
    idx = _idx(doc("a.ts", [occ(0, 9, 12, FOO, ROLE_DEFINITION, enclosing=(0, 0, 2, 1)), occ(1, 21, 27, ext)], [sym(FOO, FUNCTION)]), external=[sym(ext, FUNCTION)])
    r = convert_index(idx, tmp_path)
    assert (len(r.edges), r.external, r.unresolved, r.call_sites) == (0, 1, 0, 1)


def test_reference_outside_any_callable_counts_unresolved(tmp_path):
    _two_files(tmp_path)
    idx = _a_calls_bar(extra_a=[occ(5, 0, 3, BAR)])  # line 5 is outside foo's enclosing range
    r = convert_index(idx, tmp_path)
    assert (len(r.edges), r.unresolved, r.call_sites) == (1, 1, 2)


def test_innermost_enclosing_definition_is_the_caller(tmp_path):
    (tmp_path / "a.ts").write_text("x\n" * 9)
    (tmp_path / "b.ts").write_text("x\n" * 3)
    inner = PKG + "src/`a.ts`/foo().inner()."
    a = doc("a.ts", [occ(0, 9, 12, FOO, ROLE_DEFINITION, enclosing=(0, 0, 8, 1)), occ(2, 11, 16, inner, ROLE_DEFINITION, enclosing=(2, 2, 5, 3)), occ(3, 4, 7, BAR)], [sym(FOO, FUNCTION), sym(inner, FUNCTION)])
    b = doc("b.ts", [occ(1, 2, 5, BAR, ROLE_DEFINITION, enclosing=(1, 2, 1, 10))], [sym(BAR, METHOD)])
    r = convert_index(_idx(a, b), tmp_path)
    assert {e.caller for e in r.edges} == {"foo.inner"}


def test_utf16_column_converted_to_a_byte_column(tmp_path):
    (tmp_path / "a.ts").write_text("function foo() {\n  é\U0001F600 bar();\n}\n", encoding="utf-8")
    (tmp_path / "b.ts").write_text("class Svc {\n  bar() {}\n}\n")
    # UTF-16 units before `bar` on line 2: 2 spaces + e-acute (1) + emoji (2) + space (1) = 6; bytes = 2 + 2 + 4 + 1 = 9
    a = doc("a.ts", [occ(0, 9, 12, FOO, ROLE_DEFINITION, enclosing=(0, 0, 2, 1)), occ(1, 6, 9, BAR)], [sym(FOO, FUNCTION)], encoding=2)
    b = doc("b.ts", [occ(1, 2, 5, BAR, ROLE_DEFINITION, enclosing=(1, 2, 1, 10))], [sym(BAR, METHOD)])
    (edge,) = convert_index(_idx(a, b), tmp_path).edges
    assert edge.col == 9


def test_accepted_filter_limits_documents(tmp_path):
    _two_files(tmp_path)
    r = convert_index(_a_calls_bar(), tmp_path, accepted={"b.ts"})
    assert r.edges == set() and r.call_sites == 0


def test_implementation_relationship_recorded(tmp_path):
    _two_files(tmp_path)
    impl = PKG + "src/`b.ts`/Impl#"
    b = doc("b.ts", [occ(0, 6, 9, impl, ROLE_DEFINITION, enclosing=(0, 0, 2, 1))], [sym(impl, CLASS, implements=[CLS])])
    r = convert_index(_idx(b), tmp_path)
    assert r.inheritance == [("b.ts", "Impl", "implements", CLS)]


def test_qualified_name_from_symbol_string():
    assert qualified_name("scip-typescript npm pkg 1.0 src/`a.ts`/Foo#bar().") == "Foo.bar"
    assert qualified_name("scip-go gomod example.com/m v1 `example.com/m/pkg`/Handle().") == "Handle"
    assert qualified_name("semanticdb maven . . com/acme/Bar#baz(+1).") == "Bar.baz"


def test_go_interface_method_specification_is_callable(tmp_path):
    # found on chi: a call through an interface refers to a MethodSpecification (kind 67), not a Method
    _two_files(tmp_path)
    r = convert_index(_a_calls_bar(bar_kind=67), tmp_path)
    assert {(e.caller, e.callee) for e in r.edges} == {("foo", "Svc.bar")}


def test_references_index_records_every_resolved_site_whatever_the_kind(tmp_path):
    _two_files(tmp_path)
    r = convert_index(_a_calls_bar(extra_a=[occ(1, 6, 9, CLS)]), tmp_path)
    assert r.references["a.ts"][(2, 14)] == ("b.ts", "Svc.bar", 2)
    assert r.references["a.ts"][(2, 6)] == ("b.ts", "Svc", 1)  # a class reference is recorded though it is not an edge


def test_references_index_marks_symbols_defined_outside_the_repo_as_none(tmp_path):
    _two_files(tmp_path)
    ext = PKG + "node_modules/`lib`/lodash()."
    idx = _idx(doc("a.ts", [occ(1, 21, 27, ext)], []))
    assert convert_index(idx, tmp_path).references["a.ts"][(2, 21)] is None


def _src_edges(tmp_path, a_line: str):
    (tmp_path / "a.ts").write_text(f"function foo() {{\n{a_line}\n}}\n")
    (tmp_path / "b.ts").write_text("class Svc {\n  bar() {}\n}\n")
    col = a_line.index("bar")
    a = doc("a.ts", [occ(0, 9, 12, FOO, ROLE_DEFINITION, enclosing=(0, 0, 2, 1)), occ(1, col, col + 3, BAR)], [sym(FOO, FUNCTION)])
    b = doc("b.ts", [occ(1, 2, 5, BAR, ROLE_DEFINITION, enclosing=(1, 2, 1, 10))], [sym(BAR, METHOD)])
    return convert_index(_idx(a, b), tmp_path).edges


def test_function_reference_not_followed_by_a_call_is_not_an_edge(tmp_path):
    # a function passed as a value (a vtable entry, a callback) depends on its target but does not call it here
    assert _src_edges(tmp_path, "  table = { run: bar, other: 1 };") == set()


def test_call_with_generic_arguments_is_an_edge(tmp_path):
    assert len(_src_edges(tmp_path, "  bar<Map<string, number>>(x);")) == 1
    assert len(_src_edges(tmp_path, "  bar::<Vec<u8>>(x);")) == 1


def test_call_with_space_before_parenthesis_is_an_edge(tmp_path):
    assert len(_src_edges(tmp_path, "  bar (x);")) == 1


def test_reference_whose_line_text_is_unavailable_is_kept(tmp_path):
    # no source file to check: the syntactic filter cannot say, so the compiler-resolved edge stands
    r = convert_index(_a_calls_bar(), tmp_path)
    assert len(r.edges) == 1
