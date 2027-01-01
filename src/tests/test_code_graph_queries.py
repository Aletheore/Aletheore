from pathlib import Path

import pytest

from aletheore.code_graph import queries
from aletheore.code_graph.model import CodeGraphRows, EdgeRow, GraphMeta, SymbolRow
from aletheore.code_graph.store import SQLiteCodeGraphStore

META = GraphMeta("2026-12-14T00:00:00+00:00", "abc", "0.11.0", 2)


def S(path, name, qual=None, start=1, end=2):
    q = qual or name
    return SymbolRow(f"{path}::{q}", path, name, q, "function", start, end, True)


def E(src, dst, conf="resolved", line=1):
    return EdgeRow(src, dst, dst.split("::")[0] if dst else "", dst.split("::")[-1] if dst else "", "calls", conf, line, 0)


def make(tmp_path: Path, symbols, edges, languages=None) -> SQLiteCodeGraphStore:
    files = {}
    for s in symbols:
        files.setdefault(s.path, ((languages or {}).get(s.path, "python"), "fp-" + s.path))
    st = SQLiteCodeGraphStore(tmp_path / "g.db")
    st.apply(CodeGraphRows(files, symbols, edges), META)
    return st


def chain(tmp_path):
    syms = [S("a.py", "a"), S("b.py", "b"), S("c.py", "c"), S("d.py", "d"), S("tests/test_a.py", "test_a")]
    edges = [E("a.py::a", "b.py::b", "resolved"), E("b.py::b", "c.py::c", "inferred"), E("a.py::a", "d.py::d", "resolved"),
             E("d.py::d", "c.py::c", "resolved"), E("tests/test_a.py::test_a", "a.py::a")]
    return make(tmp_path, syms, edges)


def test_path_prefers_fewest_hops_then_stronger_confidence(tmp_path):
    st = chain(tmp_path)
    r = queries.find_path(st, "a.py::a", "c.py::c")
    assert r["found"] and [h["dst"] for h in r["hops"]] == ["b.py::b", "c.py::c"] or [h["dst"] for h in r["hops"]] == ["d.py::d", "c.py::c"]
    assert [h["dst"] for h in r["hops"]] == ["d.py::d", "c.py::c"]  # both are 2 hops; the one without an inferred hop wins
    assert r["weakest"]["confidence"] == "resolved"


def test_weakest_hop_is_reported(tmp_path):
    st = make(tmp_path, [S("a.py", "a"), S("b.py", "b"), S("c.py", "c")],
              [E("a.py::a", "b.py::b"), E("b.py::b", "c.py::c", "inferred")])
    r = queries.find_path(st, "a.py::a", "c.py::c")
    assert r["weakest"] == {"src": "b.py::b", "dst": "c.py::c", "confidence": "inferred", "path": "b.py", "line": 1, "kind": "calls"}


def test_path_follows_edge_direction_by_default_and_any_direction_on_request(tmp_path):
    st = chain(tmp_path)
    assert queries.find_path(st, "c.py::c", "a.py::a")["found"] is False
    assert queries.find_path(st, "c.py::c", "a.py::a", any_direction=True)["found"] is True


def test_path_with_a_cycle_terminates(tmp_path):
    st = make(tmp_path, [S("a.py", "a"), S("b.py", "b"), S("c.py", "c")],
              [E("a.py::a", "b.py::b"), E("b.py::b", "a.py::a"), E("b.py::b", "c.py::c")])
    assert [h["dst"] for h in queries.find_path(st, "a.py::a", "c.py::c")["hops"]] == ["b.py::b", "c.py::c"]
    assert queries.find_path(st, "a.py::a", "zz.py::z")["found"] is False


def test_no_path_reports_searched_count_not_an_error(tmp_path):
    st = chain(tmp_path)
    r = queries.find_path(st, "c.py::c", "a.py::a")
    assert r == {"found": False, "src": "c.py::c", "dst": "a.py::a", "hops": [], "weakest": None, "searched": 0}


def test_search_fetches_frontier_batches_not_the_whole_graph(tmp_path):
    st = chain(tmp_path)
    calls = []
    real = st.edges_from
    st.edges_from = lambda ids, kinds=None: calls.append(list(ids)) or real(ids, kinds)
    queries.find_path(st, "a.py::a", "c.py::c")
    assert len(calls) <= 3


def test_ambiguous_selector_returns_all_definitions(tmp_path):
    st = make(tmp_path, [S("a.py", "f"), S("b.py", "f")], [])
    assert [s.id for s in queries.resolve_selector(st, "f")] == ["a.py::f", "b.py::f"]
    assert [s.id for s in queries.resolve_selector(st, "b.py:f")] == ["b.py::f"]


def test_class_method_selector(tmp_path):
    st = make(tmp_path, [S("a.py", "get", "A.get"), S("b.py", "get", "B.get")], [])
    assert [s.id for s in queries.resolve_selector(st, "A.get")] == ["a.py::A.get"]
    assert [s.id for s in queries.resolve_selector(st, "a.py::A.get")] == ["a.py::A.get"]


def test_unknown_selector_error_suggests_closest(tmp_path):
    st = make(tmp_path, [S("a.py", "process_order")], [])
    with pytest.raises(queries.GraphQueryError) as ei:
        queries.resolve_selector(st, "process_ordr")
    assert "process_order" in str(ei.value)


def test_explain_counts_and_lists_tests_reaching_the_symbol(tmp_path):
    st = chain(tmp_path)
    r = queries.explain(st, st.symbol("a.py::a"))
    assert r["callees"]["by_confidence"] == {"resolved": 2} and r["callers"]["total"] == 1
    assert r["tests"] == ["tests/test_a.py"]
    r2 = queries.explain(st, st.symbol("c.py::c"))
    assert r2["tests"] == []  # test_a is three reverse hops from c; the walk stops at two


def test_explain_notes_a_language_with_no_edges(tmp_path):
    st = make(tmp_path, [S("x.swift", "f")], [], languages={"x.swift": "swift"})
    assert "no call edges" in queries.explain(st, st.symbol("x.swift::f"))["note"]


def test_neighbors_depth_and_direction_bounds(tmp_path):
    st = chain(tmp_path)
    down1 = queries.neighbors(st, "a.py::a", 1, "down")
    assert sorted(n["id"] for n in down1["levels"][0]["nodes"]) == ["b.py::b", "d.py::d"] and len(down1["levels"]) == 1
    down2 = queries.neighbors(st, "a.py::a", 2, "down")
    assert [n["id"] for n in down2["levels"][1]["nodes"]] == ["c.py::c"]
    up = queries.neighbors(st, "c.py::c", 1, "up")
    assert sorted(n["id"] for n in up["levels"][0]["nodes"]) == ["b.py::b", "d.py::d"]


def test_freshness(tmp_path):
    st = chain(tmp_path)
    assert queries.freshness(st, None)["stale"] is False
    ev = {"scanned_at": "2026-12-14T00:00:30+00:00", "repository": {"scan_state": {"commit": "abc"}}}
    assert queries.freshness(st, ev)["stale"] is False
    ev["repository"]["scan_state"]["commit"] = "zzz"
    assert queries.freshness(st, ev)["stale"] is True
    ev = {"scanned_at": "2026-12-14T01:00:00+00:00", "repository": {"scan_state": {"commit": "abc"}}}
    assert queries.freshness(st, ev)["stale"] is True


def _git_repo(tmp_path):
    import subprocess

    run = lambda *a: subprocess.run(["git", "-C", str(tmp_path), *a], check=True, capture_output=True)  # noqa: E731
    run("init", "-q")
    run("config", "user.email", "t@t")
    run("config", "user.name", "t")
    (tmp_path / "x.py").write_text("def f():\n    pass\n")
    run("add", ".")
    run("commit", "-qm", "one")
    return run


def test_freshness_flags_a_commit_or_edit_made_after_the_scan(tmp_path):
    from aletheore.scan_state import scan_state

    run = _git_repo(tmp_path)
    head = scan_state(tmp_path)["commit"]
    st = SQLiteCodeGraphStore(tmp_path / ".aletheore" / "g.db")
    st.apply(CodeGraphRows({"x.py": ("python", "a")}, [S("x.py", "f")], []), GraphMeta("2026-12-14T00:00:00+00:00", head, "0.11.0", 2))
    ev = {"scanned_at": "2026-12-14T00:00:01+00:00", "repository": {"scan_state": {"commit": head, "dirty": False}}}
    assert queries.freshness(st, ev, tmp_path)["stale"] is False
    (tmp_path / "x.py").write_text("def f():\n    return 1\n")
    assert queries.freshness(st, ev, tmp_path)["stale"] is True
    run("commit", "-qam", "two")
    assert "commit" in queries.freshness(st, ev, tmp_path)["reason"]


def test_searched_counts_edges_examined(tmp_path):
    st = chain(tmp_path)
    assert queries.find_path(st, "a.py::a", "c.py::c")["searched"] == 4


def test_absolute_file_selector_resolves_against_the_repo(tmp_path):
    st = make(tmp_path, [S("pkg/a.py", "get"), S("pkg/b.py", "get")], [])
    assert [s.id for s in queries.resolve_selector(st, "C:\\repo\\pkg\\a.py:get", repo="C:\\repo")] == ["pkg/a.py::get"]
    assert [s.id for s in queries.resolve_selector(st, "/work/r/pkg/b.py:get", repo="/work/r")] == ["pkg/b.py::get"]


def test_explain_names_each_caller_by_its_own_name_not_the_explained_symbol(tmp_path):
    st = chain(tmp_path)
    r = queries.explain(st, st.symbol("b.py::b"))
    assert {row["id"]: row["name"] for row in r["callers"]["rows"]} == {"a.py::a": "a"}
    assert {row["id"]: row["name"] for row in r["callees"]["rows"]} == {"c.py::c": "c"}


def test_explain_lists_facts_recorded_inside_the_symbol(tmp_path):
    from aletheore.code_graph.model import FactRow

    st = SQLiteCodeGraphStore(tmp_path / "g.db")
    sy = S("a.py", "f")
    st.apply(CodeGraphRows({"a.py": ("python", "x")}, [sy], [], [FactRow("a.py", "repository.error_handling.raise_sites", 0, 2, "Boom", "a.py::f", "{}")]), META)
    r = queries.explain(st, st.symbol("a.py::f"))
    assert r["facts"]["total"] == 1 and r["facts"]["by_kind"] == {"repository.error_handling.raise_sites": 1}


def test_calls_matching_lists_a_repeated_edge_once_and_filters_by_symbol(tmp_path):
    st = make(tmp_path, [S("a.py", "f"), S("b.py", "g")], [E("a.py::f", "b.py::g"), E("a.py::f", "b.py::g")])
    both = st.calls_matching("b.py", None, "callers")
    assert len(both) == 1 and both[0]["callee"] == "g"
    assert st.calls_matching("b.py", "g", "callers") == both and st.calls_matching("b.py", "h", "callers") == []
    assert len(st.calls_matching("a.py", None, "callees")) == 1


def test_ref_summary_falls_back_to_src_symbol_name_when_src_name_empty(tmp_path):
    syms = [S("a.py", "Caller"), S("b.py", "Target")]
    ref = EdgeRow("a.py::Caller", "b.py::Target", "b.py", "Target", "type_ref", "exact", 1, 0, src_name="")
    st = make(tmp_path, syms, [ref])
    r = queries.explain(st, st.symbol("b.py::Target"))
    assert r["referenced_by"]["rows"] == [
        {
            "id": "a.py::Caller",
            "path": "a.py",
            "name": "Caller",
            "confidence": "exact",
            "line": 1,
            "kind": "type_ref",
        }
    ]


def test_neighbors_keeps_strongest_confidence_across_duplicate_edges(tmp_path):
    syms = [S("a.py", "a"), S("b.py", "b")]
    edges = [
        E("a.py::a", "b.py::b", conf="exact", line=1),
        E("a.py::a", "b.py::b", conf="inferred", line=2),
        EdgeRow("b.py::b", "a.py::a", "a.py", "a", "calls", "inferred", 5, 0),
        EdgeRow("b.py::b", "a.py::a", "a.py", "a", "calls", "resolved", 6, 0),
    ]
    st = make(tmp_path, syms, edges)
    down = queries.neighbors(st, "a.py::a", 1, "down")
    assert down["levels"][0]["nodes"] == [{"id": "b.py::b", "confidence": "exact"}]
    up = queries.neighbors(st, "a.py::a", 1, "up")
    assert up["levels"][0]["nodes"] == [{"id": "b.py::b", "confidence": "resolved"}]


def test_freshness_handles_naive_and_non_string_timestamps(tmp_path):
    st = SQLiteCodeGraphStore(tmp_path / "g.db")
    st.apply(CodeGraphRows({}, [], []), GraphMeta("2026-01-01T00:00:00", "abc", "0.11.0", 2))
    assert queries.freshness(st, {"scanned_at": "2026-01-01T00:00:00+00:00"})["stale"] is False
    assert queries.freshness(st, {"scanned_at": None}) == {"stale": False, "reason": None}
