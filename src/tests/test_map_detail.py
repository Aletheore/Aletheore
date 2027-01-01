import pytest

from aletheore.map_detail import subsystem_impact

# a imports b, b imports c, d stands alone.
MAP = {
    "nodes": [{"id": i} for i in ("a", "b", "c", "d")],
    "edges": [{"a": "a", "b": "b", "n": 3}, {"a": "b", "b": "c", "n": 1}],
}


def test_breaks_follows_importers_transitively_with_distances():
    result = subsystem_impact(MAP, "c", "breaks")
    assert result["nodes"] == ["b", "a"]
    assert result["distance"] == {"b": 1, "a": 2}
    assert result["exact"] is True


def test_depends_on_follows_imports_transitively():
    result = subsystem_impact(MAP, "a", "depends_on")
    assert result["nodes"] == ["b", "c"]
    assert result["distance"] == {"b": 1, "c": 2}


def test_edges_on_the_affected_paths_are_returned():
    result = subsystem_impact(MAP, "c", "breaks")
    assert {(e["a"], e["b"]) for e in result["edges"]} == {("a", "b"), ("b", "c")}


def test_nothing_affected_returns_empty_not_error():
    result = subsystem_impact(MAP, "a", "breaks")
    assert result["nodes"] == [] and result["edges"] == []
    assert subsystem_impact(MAP, "d", "depends_on")["nodes"] == []


def test_cycle_terminates_and_excludes_the_target():
    cyclic = {"nodes": [{"id": "x"}, {"id": "y"}], "edges": [{"a": "x", "b": "y", "n": 1}, {"a": "y", "b": "x", "n": 1}]}
    result = subsystem_impact(cyclic, "x", "breaks")
    assert result["nodes"] == ["y"]


def test_unknown_target_and_direction_are_clear_errors():
    with pytest.raises(ValueError, match="unknown subsystem"):
        subsystem_impact(MAP, "nope", "breaks")
    with pytest.raises(ValueError, match="direction"):
        subsystem_impact(MAP, "a", "sideways")


import json
import os

from aletheore.map_detail import SourceError, node_detail, read_source


def detail_evidence():
    fn = lambda name, a, b: {"name": name, "start_line": a, "end_line": b, "params": "(x)"}
    return {
        "repository": {
            "modules": [
                {"path": "app/web/views.py", "imports": [], "imported_by": ["app/web/urls.py"],
                 "symbols": {"functions": [fn("outer", 1, 30), fn("inner", 10, 20)], "classes": [{"name": "View", "start_line": 40, "end_line": 60}]}},
                {"path": "app/web/urls.py", "imports": ["app/web/views.py"], "imported_by": [], "symbols": {"functions": [fn("route", 1, 5)]}},
                {"path": "app/db/models.py", "imports": [], "imported_by": [], "symbols": {"functions": []}},
                {"path": "tests/test_views.py", "imports": [], "imported_by": [], "symbols": {"functions": []}},
            ],
            "dependency_graph": {"edges": []},
            "dead_code": {"unreachable_modules": []},
            "api_endpoints": {"endpoints": []},
        },
        "git": {
            "hotspots": [{"path": "app/web/urls.py", "churn_count": 5}, {"path": "app/web/views.py", "churn_count": 50}],
            "file_ownership": {"app/web/views.py": [{"email": "a@b.c", "names": ["A", "Ada Lovelace"], "percent": 0.9}]},
        },
        "security": {
            "secrets": {"findings": [
                {"path": "app/web/views.py", "line": 15, "pattern": "stripe_key", "likely_placeholder": False, "accepted": False},
                {"path": "app/web/views.py", "line": 16, "pattern": "stripe_key", "likely_placeholder": True, "accepted": False},
            ]},
            "static_analysis": {"findings": [
                {"tool": "semgrep", "rule_id": "vendor.rule.id", "severity": "major", "type": "vulnerability",
                 "path": "app/web/views.py", "line": 45, "message": "Unsafe call"},
            ]},
        },
    }


def test_node_detail_lists_files_ranked_by_churn():
    detail = node_detail(detail_evidence(), "app/web")
    assert [f["path"] for f in detail["files"]] == ["app/web/views.py", "app/web/urls.py"]
    assert detail["files"][0]["churn"] == 50
    assert detail["files"][0]["imported_by"] == 1


def test_node_detail_preserves_http_candidate_directions():
    evidence = detail_evidence()
    evidence['repository']['http_clients'] = {'checked':True, 'matches':[{'call_file':'app/web/views.py','call_line':8,'endpoint_file':'app/web/urls.py','endpoint_line':12,'method':'GET','literal_path':'/users','confidence':'inferred','ambiguous':True,'evidence_type':'contract-candidate'}]}
    files = {f['path']:f for f in node_detail(evidence,'app/web')['files']}
    outgoing = files['app/web/views.py']['http_candidates'][0]
    incoming = files['app/web/urls.py']['http_candidates'][0]
    assert outgoing['direction']=='outgoing' and outgoing['other_file']=='app/web/urls.py'
    assert incoming['direction']=='incoming' and incoming['other_line']==8
    assert outgoing['contract'] and outgoing['ambiguous'] and outgoing['confidence']=='inferred'


def test_findings_pinned_to_the_innermost_function_by_line_range():
    views = node_detail(detail_evidence(), "app/web")["files"][0]
    secret = [f for f in views["findings"] if f["kind"] == "secret"]
    assert len(secret) == 1 and secret[0]["line"] == 15 and secret[0]["fn"] == "inner"
    code = [f for f in views["findings"] if f["kind"] == "code"][0]
    assert code["fn"] == "View" and code["severity"] == "major" and code["message"] == "Unsafe call"


def test_functions_and_classes_carry_line_ranges():
    funcs = {f["name"]: f for f in node_detail(detail_evidence(), "app/web")["files"][0]["funcs"]}
    assert funcs["outer"]["l0"] == 1 and funcs["outer"]["l1"] == 30 and funcs["outer"]["kind"] == "function"
    assert funcs["View"]["kind"] == "class"


def test_owner_is_the_top_authors_name_not_email():
    views = node_detail(detail_evidence(), "app/web")["files"][0]
    assert views["owner"] == "Ada Lovelace"
    assert node_detail(detail_evidence(), "app/web")["files"][1]["owner"] is None


def test_detail_never_exposes_scanner_names_or_rule_ids():
    text = json.dumps(node_detail(detail_evidence(), "app/web"))
    assert "semgrep" not in text and "vendor.rule.id" not in text and '"tool"' not in text and "rule_id" not in text


def test_node_detail_unknown_node_is_a_clear_error():
    with pytest.raises(ValueError, match="unknown subsystem"):
        node_detail(detail_evidence(), "nope")


def test_node_detail_hides_tests_unless_asked():
    with pytest.raises(ValueError):
        node_detail(detail_evidence(), "tests")
    assert node_detail(detail_evidence(), "tests", include_tests=True)["files"][0]["path"] == "tests/test_views.py"


def make_repo(tmp_path):
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "a.py").write_text("one\ntwo\nthree\n")
    return repo


def test_read_source_returns_lines(tmp_path):
    result = read_source(make_repo(tmp_path), "pkg/a.py")
    assert result == {"path": "pkg/a.py", "lines": ["one", "two", "three"], "truncated": False}


@pytest.mark.parametrize("bad", ["../secret.txt", "pkg/../../secret.txt", "/etc/passwd", "..\\x", "C:/x", "", "a\0b"])
def test_read_source_rejects_unsafe_paths(tmp_path, bad):
    (tmp_path / "secret.txt").write_text("x")
    with pytest.raises(SourceError):
        read_source(make_repo(tmp_path), bad)


def test_read_source_rejects_symlink_leaving_the_repo(tmp_path):
    repo = make_repo(tmp_path)
    (tmp_path / "outside.txt").write_text("secret")
    os.symlink(tmp_path / "outside.txt", repo / "pkg" / "link.py")
    with pytest.raises(SourceError):
        read_source(repo, "pkg/link.py")


def test_read_source_limits_to_scanned_files_when_given_a_list(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "pkg" / "b.py").write_text("x")
    assert read_source(repo, "pkg/a.py", allowed={"pkg/a.py"})["lines"][0] == "one"
    with pytest.raises(SourceError):
        read_source(repo, "pkg/b.py", allowed={"pkg/a.py"})


def test_read_source_replaces_undecodable_bytes(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "pkg" / "latin.py").write_bytes(b"caf\xe9\nok\n")
    assert read_source(repo, "pkg/latin.py")["lines"][1] == "ok"


def test_read_source_refuses_binary_files(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "pkg" / "blob.bin").write_bytes(b"\x00\x01\x02")
    with pytest.raises(SourceError, match="binary"):
        read_source(repo, "pkg/blob.bin")


def test_read_source_truncates_at_max_lines(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "pkg" / "big.py").write_text("\n".join(str(i) for i in range(50)))
    result = read_source(repo, "pkg/big.py", max_lines=10)
    assert len(result["lines"]) == 10 and result["truncated"] is True


def graph_evidence():
    mod = lambda p: {"path": p, "imports": [], "imported_by": [], "symbols": {"functions": []}}
    return {
        "repository": {
            "modules": [mod(p) for p in (
                "app/web/views.py", "app/web/urls.py", "app/web/forms.py", "app/web/lonely.py",
                "app/db/models.py", "site/src/page.py")],
            "dependency_graph": {"edges": [
                ["app/web/urls.py", "app/web/views.py"],
                ["app/web/views.py", "app/web/forms.py"],
                ["app/web/views.py", "app/db/models.py"],
                ["site/src/page.py", "app/web/views.py"],
                ["site/src/page.py", "app/web/urls.py"],
            ]},
            "dead_code": {"unreachable_modules": []},
            "api_endpoints": {"endpoints": []},
        },
        "git": {"hotspots": [{"path": "app/web/forms.py", "churn_count": 90}, {"path": "app/web/lonely.py", "churn_count": 1}]},
        "security": {"secrets": {"findings": []}},
    }


def test_graph_places_importers_left_of_what_they_import():
    graph = node_detail(graph_evidence(), "app/web")["graph"]
    cols = {n["path"]: n["col"] for n in graph["nodes"] if not n["standalone"]}
    assert cols["app/web/urls.py"] < cols["app/web/views.py"] < cols["app/web/forms.py"]
    assert {(e["a"], e["b"]) for e in graph["edges"]} == {
        ("app/web/urls.py", "app/web/views.py"), ("app/web/views.py", "app/web/forms.py")}


def test_graph_flags_files_with_no_links_as_standalone():
    graph = node_detail(graph_evidence(), "app/web")["graph"]
    standalone = [n["path"] for n in graph["nodes"] if n["standalone"]]
    assert standalone == ["app/web/lonely.py"]


def test_graph_counts_links_to_and_from_other_subsystems():
    graph = node_detail(graph_evidence(), "app/web")["graph"]
    assert graph["used_by"] == [{"id": "site/src", "n": 2}]
    assert graph["uses"] == [{"id": "app/db", "n": 1}]


def test_graph_caps_visible_files_keeping_the_important_ones():
    graph = node_detail(graph_evidence(), "app/web", graph_limit=3)["graph"]
    shown = {n["path"] for n in graph["nodes"]}
    assert len(shown) == 3 and graph["hidden"] == 1
    assert "app/web/forms.py" in shown and "app/web/views.py" in shown
    assert "app/web/lonely.py" not in shown


def test_graph_edges_only_join_visible_files():
    graph = node_detail(graph_evidence(), "app/web", graph_limit=2)["graph"]
    shown = {n["path"] for n in graph["nodes"]}
    assert all(e["a"] in shown and e["b"] in shown for e in graph["edges"])


# ---------------------------------------------------------------- file and function impact
import subprocess

from aletheore.map_detail import impact


def impact_repo(tmp_path):
    files = {
        "app/a.py": "from app.b import helper\n\ndef run():\n    return helper()\n",
        "app/b.py": "from app.c import base\n\ndef helper():\n    return base()\n",
        "app/c.py": "def base():\n    return 1\n",
        "app/d.py": "def helper():\n    return 2\n",
        "web/page.py": "from app.b import helper\nvalue = helper()\n",
    }
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    fn = lambda name, l0, l1: {"name": name, "start_line": l0, "end_line": l1, "params": "()", "is_public": True}
    mod = lambda path, imports, by, fns: {"path": path, "imports": imports, "imported_by": by, "symbols": {"functions": fns}}
    evidence = {
        "repository": {
            "modules": [
                mod("app/a.py", ["app/b.py"], [], [fn("run", 3, 4)]),
                mod("app/b.py", ["app/c.py"], ["app/a.py", "web/page.py"], [fn("helper", 3, 4)]),
                mod("app/c.py", [], ["app/b.py"], [fn("base", 1, 2)]),
                mod("app/d.py", [], [], [fn("helper", 1, 2)]),
                mod("web/page.py", ["app/b.py"], [], []),
            ],
            "dependency_graph": {"edges": [["app/a.py", "app/b.py"], ["app/b.py", "app/c.py"], ["web/page.py", "app/b.py"]]},
            "dead_code": {"unreachable_modules": []},
            "api_endpoints": {"endpoints": []},
        },
        "git": {"hotspots": []},
        "security": {"secrets": {"findings": []}},
    }
    return evidence


def test_file_breaks_lists_transitive_importers_with_distance_and_subsystem(tmp_path):
    result = impact(impact_repo(tmp_path), tmp_path, kind="file", target="app/c.py", direction="breaks")
    got = {n["path"]: n["distance"] for n in result["nodes"]}
    assert got == {"app/b.py": 1, "app/a.py": 2, "web/page.py": 2}
    assert result["exact"] is True and result["callers"] == []
    assert {n["path"]: n["subsystem"] for n in result["nodes"]}["web/page.py"] == "web"


def test_file_depends_on_follows_imports(tmp_path):
    result = impact(impact_repo(tmp_path), tmp_path, kind="file", target="app/a.py", direction="depends_on")
    assert {n["path"]: n["distance"] for n in result["nodes"]} == {"app/b.py": 1, "app/c.py": 2}


def test_function_impact_is_marked_approximate_and_lists_callers(tmp_path):
    result = impact(impact_repo(tmp_path), tmp_path, kind="function", target="base", direction="breaks")
    assert result["exact"] is False
    assert [(c["path"], c["line"]) for c in result["callers"]] == [("app/b.py", 1), ("app/b.py", 4)]
    assert result["definitions"] == [{"path": "app/c.py", "line": 1}]
    assert result["ambiguous"] is False


def test_function_defined_in_two_files_returns_both_definitions_not_merged(tmp_path):
    result = impact(impact_repo(tmp_path), tmp_path, kind="function", target="helper", direction="breaks")
    assert {d["path"] for d in result["definitions"]} == {"app/b.py", "app/d.py"}
    assert result["ambiguous"] is True
    assert {c["path"] for c in result["callers"]} >= {"app/a.py", "web/page.py"}


def test_unknown_target_and_bad_arguments_are_clear_errors(tmp_path):
    ev = impact_repo(tmp_path)
    for kind, target in (("file", "nope.py"), ("function", "nope")):
        with pytest.raises(ValueError, match="unknown"):
            impact(ev, tmp_path, kind=kind, target=target, direction="breaks")
    with pytest.raises(ValueError, match="kind"):
        impact(ev, tmp_path, kind="repo", target="x", direction="breaks")
    with pytest.raises(ValueError, match="breaks"):
        impact(ev, tmp_path, kind="function", target="base", direction="depends_on")


def test_file_impact_matches_dependents_of(tmp_path):
    from aletheore.dependents import dependents_of

    ev = impact_repo(tmp_path)
    expected, _direct = dependents_of(ev, "app/c.py")
    got = impact(ev, tmp_path, kind="file", target="app/c.py", direction="breaks")
    assert sorted(n["path"] for n in got["nodes"]) == expected


def test_function_callers_only_include_scanned_code_and_count_other_mentions(tmp_path):
    ev = impact_repo(tmp_path)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/notes.md").write_text("call base() here\n")
    result = impact(ev, tmp_path, kind="function", target="base", direction="breaks")
    assert all(c["path"].endswith(".py") for c in result["callers"])
    assert result["other_mentions"] == 0  # plain scan only reads scanned modules, so docs are never seen


def test_graph_nodes_are_always_among_the_returned_files_even_past_the_file_cap(monkeypatch):
    import aletheore.map_detail as md

    monkeypatch.setattr(md, "MAX_DETAIL_FILES", 3)
    ev = graph_evidence()  # 4 files in app/web; forms.py has the highest churn, lonely.py the lowest
    detail = node_detail(ev, "app/web")
    returned = {f["path"] for f in detail["files"]}
    assert len(detail["files"]) >= 3 and detail["truncated"] is True
    assert {n["path"] for n in detail["graph"]["nodes"]} <= returned


# ---------------------------------------------------------------- confidence labels (Task 7)
def labelled_evidence():
    ev = graph_evidence()
    ev["repository"]["api_endpoints"] = {"checked": True, "endpoints": [
        {"file": "app/web/views.py", "method": "GET", "path": "/ok", "handler": "index"},
        {"file": "app/web/views.py", "method": "POST", "path": "/mystery", "handler": None},
    ]}
    ev["git"]["file_ownership"] = {"app/web/views.py": [{"email": "a@x.io", "names": ["Ada L"], "percent": 90}]}
    return ev


def test_unresolved_endpoint_flagged():
    files = {f["path"]: f for f in node_detail(labelled_evidence(), "app/web")["files"]}
    eps = {e["path"]: e["confidence"] for e in files["app/web/views.py"]["endpoints"]}
    assert eps == {"/ok": "exact", "/mystery": "unresolved"}
    assert files["app/web/forms.py"]["endpoints"] == []


def test_unknown_owner_label():
    files = {f["path"]: f for f in node_detail(labelled_evidence(), "app/web")["files"]}
    assert files["app/web/views.py"]["owner_confidence"] == "known"
    assert files["app/web/forms.py"]["owner"] is None
    assert files["app/web/forms.py"]["owner_confidence"] == "unknown"


def test_function_callers_carry_approximate_flag_and_file_nodes_exact(tmp_path):
    ev = impact_repo(tmp_path)
    fn = impact(ev, tmp_path, kind="function", target="helper", direction="breaks")
    assert fn["confidence"] == "approximate"
    assert fn["callers"] and all(c["confidence"] == "approximate" for c in fn["callers"])
    file_result = impact(ev, tmp_path, kind="file", target="app/c.py", direction="breaks")
    assert file_result["confidence"] == "exact"
    assert all(n["confidence"] == "exact" for n in file_result["nodes"])


def test_map_totals_say_when_endpoints_were_never_scanned():
    from aletheore.map_model import build_map

    skipped = graph_evidence()
    skipped["repository"]["api_endpoints"] = {"checked": False, "reason": "skipped", "endpoints": []}
    assert build_map(skipped)["totals"]["endpoints_checked"] is False
    assert build_map(labelled_evidence())["totals"]["endpoints_checked"] is True


# ---------------------------------------------------------------- exact callers from the scan's call graph
def _fn_ev(call_graph):
    def mod(path, fns):
        return {"path": path, "language": "python", "imports": [], "imported_by": [],
                "symbols": {"functions": [{"name": n, "start_line": a, "end_line": b} for n, a, b in fns], "classes": []}}
    ev = {"repository": {"modules": [mod("a.py", [("helper", 1, 2)]), mod("b.py", [("run", 4, 5)]), mod("c.py", [("other", 1, 2)])]}}
    if call_graph is not None:
        ev["repository"]["call_graph"] = call_graph
    return ev


def test_function_callers_are_exact_where_the_scan_resolved_the_call(tmp_path):
    from aletheore.map_detail import impact

    (tmp_path / "a.py").write_text("def helper():\n    pass\n")
    (tmp_path / "b.py").write_text("from a import helper\n\n\ndef run():\n    helper()\n")
    (tmp_path / "c.py").write_text("def other(helper):\n    helper()\n")
    graph = {"checked": True, "files": ["a.py", "b.py", "c.py"], "edges": [[1, "run", 5, 0, "helper", 1, 0], [2, "other", 2, 0, "helper", 1, 1]]}
    got = impact(_fn_ev(graph), tmp_path, kind="function", target="helper", direction="breaks")
    by_site = {(c["path"], c["line"]): c["confidence"] for c in got["callers"]}
    assert by_site[("b.py", 5)] == "exact" and by_site[("c.py", 2)] == "approximate"      # confidence 1 (inferred) is not shown as exact
    assert got["exact_callers"] == 1 and got["exact"] is False


def test_function_callers_stay_approximate_without_a_call_graph(tmp_path):
    from aletheore.map_detail import impact

    (tmp_path / "a.py").write_text("def helper():\n    pass\n\n\nhelper()\n")
    got = impact(_fn_ev(None), tmp_path, kind="function", target="helper", direction="breaks")
    assert got["exact_callers"] == 0 and all(c["confidence"] == "approximate" for c in got["callers"])


def test_function_callers_treat_scip_exact_confidence_2_as_exact(tmp_path):
    from aletheore.map_detail import impact

    (tmp_path / "a.py").write_text("def helper():\n    pass\n")
    (tmp_path / "b.py").write_text("from a import helper\n\n\ndef run():\n    helper()\n")
    graph = {"checked": True, "files": ["a.py", "b.py"], "edges": [[1, "run", 5, 0, "helper", 1, 2]]}
    got = impact(_fn_ev(graph), tmp_path, kind="function", target="helper", direction="breaks")
    by_site = {(c["path"], c["line"]): c["confidence"] for c in got["callers"]}
    assert by_site[("b.py", 5)] == "exact"
    assert got["exact_callers"] == 1 and got["exact"] is False
