"""A file that nothing imports but something calls is in use (issue 1537)."""
from aletheore.dead_code import find_dead_code
from aletheore.scope_filter import scope_result


def _modules(*paths, imported=()):
    return [{"path": p, "imported_by": ["x.rb"] if p in imported else []} for p in paths]


def _graph(*edges):
    """edges: (caller_file, callee_file, confidence code: 0 resolved, 1 inferred, 2 exact)."""
    files = sorted({f for caller, callee, _ in edges for f in (caller, callee)})
    return {
        "checked": True,
        "files": files,
        "edges": [[files.index(a), "f", 7, files.index(b), "g", 1, conf] for a, b, conf in edges],
    }


def _run(tmp_path, modules, graph):
    return find_dead_code(tmp_path, modules, None, call_graph=graph)


def _dead(result):
    return [e["path"] for e in result["unreachable_modules"]]


def test_file_with_a_resolved_caller_is_not_reported(tmp_path):
    mods = _modules("lib/app.rb", "lib/helper.rb", imported=("lib/app.rb",))
    result = _run(tmp_path, mods, _graph(("lib/app.rb", "lib/helper.rb", 0)))
    assert _dead(result) == []
    assert result["reachable_by_call"] == [{"path": "lib/helper.rb", "called_from": "lib/app.rb:7"}]


def test_an_exact_edge_also_counts(tmp_path):
    mods = _modules("lib/app.rb", "lib/helper.rb", imported=("lib/app.rb",))
    assert _dead(_run(tmp_path, mods, _graph(("lib/app.rb", "lib/helper.rb", 2)))) == []


def test_only_inferred_callers_keep_the_finding_and_say_so(tmp_path):
    mods = _modules("lib/app.rb", "lib/helper.rb", imported=("lib/app.rb",))
    (entry,) = _run(tmp_path, mods, _graph(("lib/app.rb", "lib/helper.rb", 1)))["unreachable_modules"]
    assert entry["path"] == "lib/helper.rb"
    assert entry["inferred_caller"] == "lib/app.rb:7"


def test_a_caller_that_is_itself_unused_does_not_count(tmp_path):
    mods = _modules("lib/a.rb", "lib/b.rb")
    result = _run(tmp_path, mods, _graph(("lib/a.rb", "lib/b.rb", 0)))
    assert _dead(result) == ["lib/a.rb", "lib/b.rb"]


def test_rescue_follows_a_chain_in_any_order(tmp_path):
    mods = _modules("lib/c.rb", "lib/b.rb", "lib/app.rb", imported=("lib/app.rb",))
    graph = _graph(("lib/b.rb", "lib/c.rb", 0), ("lib/app.rb", "lib/b.rb", 0))
    assert _dead(_run(tmp_path, mods, graph)) == []


def test_a_test_caller_does_not_count(tmp_path):
    mods = _modules("lib/helper.rb")
    graph = _graph(("test/test_helper.rb", "lib/helper.rb", 0))
    assert _dead(_run(tmp_path, mods, graph)) == ["lib/helper.rb"]


def test_no_edge_and_no_call_graph_leave_findings_as_before(tmp_path):
    mods = _modules("lib/helper.rb")
    for graph in (None, {"checked": False, "reason": "skipped"}, _graph()):
        result = _run(tmp_path, mods, graph)
        assert result["unreachable_modules"] == [{"path": "lib/helper.rb", "reason": "no other module imports this file"}]
        assert result["reachable_by_call"] == []


def test_scoping_a_query_covers_the_new_list():
    result = {"unreachable_modules": [], "entry_points_detected": [], "reachable_by_call": [{"path": "other/a.rb", "called_from": "x.rb:1"}]}
    assert scope_result("dead-code", result, [], ["pkg"], False)["reachable_by_call"] == []


def test_a_watcher_rebuild_keeps_what_the_last_full_scan_cleared(tmp_path, monkeypatch):
    from aletheore import evidence as evidence_module
    from aletheore.watch import _carry_forward_skipped_analysis

    (tmp_path / "app.rb").write_text("x")
    previous = {"dead_code": {
        "unreachable_modules": [{"path": "lib/maybe.rb", "inferred_caller": "app.rb:3"}],
        "reachable_by_call": [{"path": "lib/helper.rb", "called_from": "app.rb:7"},
                              {"path": "lib/gone.rb", "called_from": "deleted.rb:1"}],
    }}
    monkeypatch.setattr(evidence_module, "load_evidence", lambda repo: previous)
    rebuilt = {"dead_code": {"reachable_by_call": [], "unreachable_modules": [
        {"path": "lib/helper.rb"}, {"path": "lib/maybe.rb"}, {"path": "lib/gone.rb"}]}}
    _carry_forward_skipped_analysis(rebuilt, tmp_path)
    assert rebuilt["dead_code"]["unreachable_modules"] == [
        {"path": "lib/maybe.rb", "inferred_caller": "app.rb:3"}, {"path": "lib/gone.rb"}]
    assert rebuilt["dead_code"]["reachable_by_call"] == [{"path": "lib/helper.rb", "called_from": "app.rb:7"}]
