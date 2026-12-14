import os

from aletheore.call_edges.model import CallEdge, CallGraph
from aletheore.scip.merge import merge_scip
from aletheore.scip.reader import ROLE_DEFINITION, read_index_bytes
from aletheore.scip.validate import validate_documents
from tests.scip_fixture import doc, encode_index, occ, sym

PKG = "scip-typescript npm pkg 1.0 "
FOO = PKG + "src/`a.ts`/foo()."
BAR = PKG + "src/`b.ts`/bar()."
BAZ = PKG + "src/`c.ts`/baz()."
F = 17


def _repo(tmp_path):
    (tmp_path / "a.ts").write_text("function foo() {\n  bar();\n}\n")
    (tmp_path / "b.ts").write_text("function bar() {}\n")
    (tmp_path / "c.ts").write_text("function baz() {}\n")


def _index_bytes(**kw):
    a = doc("a.ts", [occ(0, 9, 12, FOO, ROLE_DEFINITION, enclosing=(0, 0, 2, 1)), occ(1, 2, 5, BAR)], [sym(FOO, F)])
    b = doc("b.ts", [occ(0, 9, 12, BAR, ROLE_DEFINITION, enclosing=(0, 0, 0, 17))], [sym(BAR, F)])
    return encode_index(tool="scip-typescript", version="0.4", documents=[a, b], **kw)


def _write(tmp_path, data, name="index.scip"):
    p = tmp_path / name
    p.write_bytes(data)
    return p


def _graph():
    g = CallGraph()
    g.add(CallEdge("a.ts", "foo", 2, "b.ts", "bar", "resolved", 1, 2))
    g.add(CallEdge("c.ts", "baz", 1, "b.ts", "bar", "inferred", 1, 0))
    return g


def test_scip_edge_replaces_the_tree_sitter_edge_at_the_same_site(tmp_path):
    _repo(tmp_path)
    g = _graph()
    merge_scip(g, tmp_path, [_write(tmp_path, _index_bytes())])
    a_edges = {e for e in g.edges if e.caller_file == "a.ts"}
    assert a_edges == {CallEdge("a.ts", "foo", 2, "b.ts", "bar", "exact", 1, 2)}


def test_file_no_index_covers_keeps_tree_sitter_edges(tmp_path):
    _repo(tmp_path)
    g = _graph()
    merge_scip(g, tmp_path, [_write(tmp_path, _index_bytes())])
    assert CallEdge("c.ts", "baz", 1, "b.ts", "bar", "inferred", 1, 0) in g.edges


def test_missing_file_document_rejected_with_reason(tmp_path):
    _repo(tmp_path)
    (tmp_path / "b.ts").unlink()
    idx = read_index_bytes(_index_bytes())
    accepted, rejected, _ = validate_documents(idx, tmp_path, 0.0)
    assert accepted == {"a.ts"} and [(r.path, r.reason) for r in rejected] == [("b.ts", "missing file")]


def test_range_beyond_file_length_rejected(tmp_path):
    _repo(tmp_path)
    (tmp_path / "a.ts").write_text("function foo() {}\n")  # one line; the index refers to line 1 and 2
    idx = read_index_bytes(_index_bytes())
    accepted, rejected, _ = validate_documents(idx, tmp_path, 0.0)
    assert "a.ts" not in accepted and rejected[0].reason == "range outside file"


def test_path_outside_repository_rejected(tmp_path):
    _repo(tmp_path)
    data = encode_index(documents=[doc("../evil.ts", [occ(0, 0, 1, FOO)])])
    _, rejected, _ = validate_documents(read_index_bytes(data), tmp_path, 0.0)
    assert rejected[0].reason == "path outside repository"


def test_stale_flag_when_source_newer_than_index(tmp_path):
    _repo(tmp_path)
    p = _write(tmp_path, _index_bytes())
    os.utime(p, (1000, 1000))
    _, _, stale = validate_documents(read_index_bytes(_index_bytes()), tmp_path, p.stat().st_mtime)
    assert stale is True
    ev = merge_scip(_graph(), tmp_path, [p])
    assert ev["indexes"][0]["stale"] is True


def test_unreadable_index_changes_nothing_and_reports_error(tmp_path):
    _repo(tmp_path)
    g = _graph()
    before = set(g.edges)
    ev = merge_scip(g, tmp_path, [_write(tmp_path, bytes(range(200, 256)) * 3)])
    assert g.edges == before and ev["indexes"][0]["error"] and ev["files_covered"] == 0


def test_two_indexes_same_file_first_wins(tmp_path):
    _repo(tmp_path)
    second = encode_index(tool="other", documents=[doc("a.ts", [occ(0, 9, 12, FOO, ROLE_DEFINITION, enclosing=(0, 0, 2, 1)), occ(1, 2, 5, BAZ)], [sym(FOO, F)]), doc("c.ts", [occ(0, 9, 12, BAZ, ROLE_DEFINITION, enclosing=(0, 0, 0, 17))], [sym(BAZ, F)])])
    g = _graph()
    ev = merge_scip(g, tmp_path, [_write(tmp_path, _index_bytes()), _write(tmp_path, second, "second.scip")])
    assert {e.callee_file for e in g.edges if e.caller_file == "a.ts"} == {"b.ts"}
    assert ev["indexes"][1]["files"] == 1  # only c.ts was new


def test_edges_by_source_counts(tmp_path):
    _repo(tmp_path)
    g = _graph()
    ev = merge_scip(g, tmp_path, [_write(tmp_path, _index_bytes())])
    assert ev["edges_by_source"] == {"exact": 1, "tree-sitter": 1}
    assert ev["files_covered"] == 2 and ev["indexes"][0]["tool"] == "scip-typescript"


def test_no_indexes_returns_none_and_leaves_graph_unchanged(tmp_path):
    g = _graph()
    before = set(g.edges)
    assert merge_scip(g, tmp_path, []) is None and g.edges == before


def test_whole_file_range_ending_after_the_final_newline_is_accepted(tmp_path):
    # rust-analyzer and scip-typescript emit a module/file range ending at (line_count, 0)
    _repo(tmp_path)
    data = encode_index(documents=[doc("a.ts", [occ(0, 9, 12, FOO, ROLE_DEFINITION, enclosing=(0, 0, 3, 0))], [sym(FOO, F)])])
    accepted, rejected, _ = validate_documents(read_index_bytes(data), tmp_path, 0.0)
    assert accepted == {"a.ts"} and rejected == []


def test_column_past_the_end_of_its_line_rejected(tmp_path):
    _repo(tmp_path)
    data = encode_index(documents=[doc("b.ts", [occ(0, 40, 43, BAR)])])  # line 0 of b.ts is 17 bytes long
    _, rejected, _ = validate_documents(read_index_bytes(data), tmp_path, 0.0)
    assert rejected[0].reason == "range outside file"


def test_tree_sitter_edge_kept_where_scip_is_silent(tmp_path):
    _repo(tmp_path)
    g = _graph()
    silent = CallEdge("a.ts", "foo", 3, "c.ts", "baz", "inferred", 1, 0)  # line 3 col 0: the index has no reference there
    g.add(silent)
    merge_scip(g, tmp_path, [_write(tmp_path, _index_bytes())])
    assert silent in g.edges


def test_scip_reference_overrides_the_target_of_a_tree_sitter_edge(tmp_path):
    # the reference resolves to a Property-kind symbol (an arrow function in TS): not "callable" by kind, but
    # tree-sitter says a call happens at this site, so SCIP's resolution is used and tree-sitter's caller name kept
    _repo(tmp_path)
    g = CallGraph()
    g.add(CallEdge("a.ts", "foo", 2, "c.ts", "baz", "resolved", 1, 2))  # tree-sitter guessed baz; the index says bar
    prop = PKG + "src/`b.ts`/bar."
    a = doc("a.ts", [occ(1, 2, 5, prop)], [])
    b = doc("b.ts", [occ(0, 9, 12, prop, ROLE_DEFINITION, enclosing=(0, 0, 0, 17))], [sym(prop, 41)])
    merge_scip(g, tmp_path, [_write(tmp_path, encode_index(tool="t", documents=[a, b]))])
    assert g.edges == {CallEdge("a.ts", "foo", 2, "b.ts", "bar", "exact", 1, 2)}


def test_scip_reference_outside_the_repo_keeps_the_tree_sitter_edge(tmp_path):
    _repo(tmp_path)
    g = CallGraph()
    edge = CallEdge("a.ts", "foo", 2, "c.ts", "baz", "resolved", 1, 2)
    g.add(edge)
    ext = PKG + "node_modules/`lib`/baz()."
    a = doc("a.ts", [occ(1, 2, 5, ext)], [])
    merge_scip(g, tmp_path, [_write(tmp_path, encode_index(tool="t", documents=[a]))])
    assert edge in g.edges


def test_evidence_reports_sites_replaced_and_kept(tmp_path):
    _repo(tmp_path)
    g = _graph()
    g.add(CallEdge("a.ts", "foo", 3, "c.ts", "baz", "inferred", 1, 0))
    ev = merge_scip(g, tmp_path, [_write(tmp_path, _index_bytes())])
    assert (ev["indexes"][0]["replaced"], ev["indexes"][0]["kept"]) == (1, 1)


def test_a_type_reference_does_not_override_a_constructor_edge_in_the_same_file(tmp_path):
    """`new Foo()` references the class symbol; the tree-sitter edge points at the constructor inside the same file.
    Replacing the constructor's line with the class's line is a regression, so the tree-sitter edge stays."""
    from aletheore.scip.convert import ConvertResult
    from aletheore.scip.merge import _merge_sites
    ts = CallEdge("a.cs", "Run", 5, "b.cs", "Foo.Foo", "resolved", 14, 20)
    result = ConvertResult(references={"a.cs": {(5, 20): ("b.cs", "Foo", 9)}}, type_sites={("a.cs", 5, 20)})
    merged, replaced, kept = _merge_sites({ts}, result, {"a.cs"})
    assert merged == {ts} and (replaced, kept) == (0, 1)


def test_a_type_reference_still_overrides_when_it_names_a_different_file(tmp_path):
    from aletheore.scip.convert import ConvertResult
    from aletheore.scip.merge import _merge_sites
    ts = CallEdge("a.cs", "Run", 5, "c.cs", "Other.Other", "inferred", 3, 20)
    result = ConvertResult(references={"a.cs": {(5, 20): ("b.cs", "Foo", 9)}}, type_sites={("a.cs", 5, 20)})
    merged, replaced, kept = _merge_sites({ts}, result, {"a.cs"})
    assert merged == {CallEdge("a.cs", "Run", 5, "b.cs", "Foo", "exact", 9, 20)}
