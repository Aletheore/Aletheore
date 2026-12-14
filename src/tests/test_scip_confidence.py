from aletheore.call_edges.model import CallEdge, CallGraph
from aletheore.call_edges.store import CALL_GRAPH_VERSION, encode_graph, stored_edges
from aletheore.change_impact import CallIndex, Seed, walk_callers
from aletheore.tests_for import CallGraphIndex


def _section(rows, version=3):
    return {"checked": True, "version": version, "languages": ["typescript"], "files": ["a.ts", "b.ts", "c.ts"], "edges": rows, "truncated": False, "stats": {}}


def _seed(file, qual):
    return Seed(file, qual, qual, "modified", (1, 5))


def test_exact_edge_round_trips_through_store():
    g = CallGraph()
    g.add(CallEdge("a.ts", "foo", 2, "b.ts", "bar", "exact", 1, 4))
    g.add(CallEdge("a.ts", "foo", 3, "b.ts", "baz", "resolved", 5, 0))
    section = encode_graph(g, ["typescript"])
    assert section["version"] == CALL_GRAPH_VERSION == 3
    decoded = {(d["callee"], d["confidence"]) for d in stored_edges(section)}
    assert decoded == {("bar", "exact"), ("baz", "resolved")}


def test_version_2_section_still_decodes():
    rows = [[0, "foo", 2, 1, "bar", 1, 0], [0, "foo", 3, 1, "baz", 5, 1]]
    assert [d["confidence"] for d in stored_edges(_section(rows, version=2))] == ["resolved", "inferred"]


def test_change_impact_accepts_exact_edges():
    index = CallIndex(_section([[0, "foo", 2, 1, "bar", 1, 2]]))
    result = walk_callers(index, [_seed("b.ts", "bar")])
    assert [(c["symbol"], c["confidence"]) for c in result["callers"]] == [("foo", "exact")]


def test_weakest_edge_on_a_path_wins():
    # c.ts:top -> a.ts:foo (inferred), a.ts:foo -> b.ts:bar (exact): the path to `top` is only as strong as inferred
    index = CallIndex(_section([[0, "foo", 2, 1, "bar", 1, 2], [2, "top", 1, 0, "foo", 1, 1]]))
    got = {c["symbol"]: c["confidence"] for c in walk_callers(index, [_seed("b.ts", "bar")])["callers"]}
    assert got == {"foo": "exact", "top": "inferred"}


def test_exact_sorts_before_resolved_at_the_same_depth():
    index = CallIndex(_section([[0, "zzz_exact", 2, 1, "bar", 1, 2], [2, "aaa_resolved", 1, 1, "bar", 1, 0]]))
    order = [c["symbol"] for c in walk_callers(index, [_seed("b.ts", "bar")])["callers"]]
    assert order == ["zzz_exact", "aaa_resolved"]


def test_tests_for_follows_exact_edge():
    idx = CallGraphIndex(_section([[0, "test_it", 2, 1, "bar", 1, 2]]))
    assert ("a.ts", "test_it") in idx._callers[("b.ts", "bar")]


def test_air_schema_accepts_exact_edges_key():
    from aletheore.air_schema import validate_evidence
    from tests.air_fixtures import minimal_air_evidence

    ev = minimal_air_evidence()
    ev["repository"]["call_graph"] = {**_section([]), "exact_edges": {"indexes": [], "files_covered": 0, "languages": [], "edges_by_source": {"exact": 0, "tree-sitter": 0}}}
    assert validate_evidence(ev, deep=True) == []
