import json
from pathlib import Path

from aletheore.usages import usages_data, usages_report
from tests.test_usages import _ev, _git_repo


def _graph(files, edges, languages=("python",), **extra):
    return {"checked": True, "version": 2, "languages": list(languages), "files": files, "edges": edges,
            "truncated": False, "stats": {"by_language": {"python": {"call_sites": 5, "edges": len(edges), "external": 0, "unresolved": 1}}},
            **extra}


def _ev_g(modules, graph):
    ev = _ev(modules)
    if graph is not None:
        ev["repository"]["call_graph"] = graph
    return ev


F = lambda s, e: {"functions": [{"name": "f", "start_line": s, "end_line": e}]}


def _homonym_repo(tmp_path):
    repo = _git_repo(tmp_path, {
        "a.py": "def f():\n    pass\n", "pkg/b.py": "def f():\n    pass\n",
        "c.py": "from a import f\n\ndef main():\n    f()\n", "d.py": "from pkg.b import f\n\ndef go():\n    f()\n",
    })
    graph = _graph(["a.py", "pkg/b.py", "c.py", "d.py"], [[2, "main", 4, 0, "f", 1, 0], [3, "go", 4, 1, "f", 1, 1]])
    ev = _ev_g({"a.py": F(1, 2), "pkg/b.py": F(1, 2), "c.py": {}, "d.py": {}}, graph)
    return repo, ev


def test_homonym_functions_get_separate_groups(tmp_path: Path):
    repo, ev = _homonym_repo(tmp_path)
    data = usages_data(ev, repo, "f")
    by_def = {g["definition"]["path"]: g for g in data["groups"]}
    assert [s["path"] for s in by_def["a.py"]["resolved"]] == ["c.py"]
    assert [s["path"] for s in by_def["pkg/b.py"]["resolved"]] == ["d.py"]
    assert by_def["pkg/b.py"]["resolved"][0]["confidence"] == "inferred"
    assert by_def["a.py"]["resolved"][0]["text"] == "f()" and by_def["a.py"]["resolved"][0]["caller"] == "main"
    text = usages_report(ev, repo, "f")
    assert "Resolved calls (1)" in text and "[inferred]" in text and "in main" in text
    assert "not attributed to any definition" in text


def test_method_and_function_with_the_same_name_are_separate(tmp_path: Path):
    repo = _git_repo(tmp_path, {"m.py": "class A:\n    def get(self):\n        return 1\n\ndef get(k):\n    return k\n\ndef run():\n    return get(1)\n"})
    graph = _graph(["m.py"], [[0, "run", 9, 0, "get", 5, 0]])
    ev = _ev_g({"m.py": {"functions": [{"name": "get", "start_line": 2, "end_line": 3}, {"name": "get", "start_line": 5, "end_line": 6}]}}, graph)
    groups = {g["definition"]["line"]: g for g in usages_data(ev, repo, "get")["groups"]}
    assert groups[2]["resolved"] == []
    assert [(s["path"], s["line"]) for s in groups[5]["resolved"]] == [("m.py", 9)]


def test_module_level_call_is_in_the_remainder_not_lost(tmp_path: Path):
    repo = _git_repo(tmp_path, {"a.py": "def f():\n    pass\n", "n.py": "from a import f\nf()\n"})
    ev = _ev_g({"a.py": F(1, 2), "n.py": {}}, _graph(["a.py", "n.py"], [[1, "x", 1, 0, "zzz", 2, 0]]))
    data = usages_data(ev, repo, "f")
    assert data["groups"][0]["resolved"] == []
    assert ("n.py", 2) in {(h["path"], h["line"]) for h in data["remainder"]["hits"]}
    assert "Textual matches not resolved to a call" in usages_report(ev, repo, "f")


def test_every_old_hit_is_still_present(tmp_path: Path):
    for build in (_homonym_repo,):
        repo, ev = build(tmp_path)
        data = usages_data(ev, repo, "f")
        old = {(u["path"], u["line"]) for u in data["usages"]}
        new = {(s["path"], s["line"]) for g in data["groups"] for s in g["resolved"]} | {
            (h["path"], h["line"]) for h in data["remainder"]["hits"]}
        assert old <= new


def test_no_call_graph_answers_like_before_with_a_reason_line(tmp_path: Path):
    repo = _git_repo(tmp_path, {"a.py": "def f():\n    pass\n", "b.py": "from a import f\nf()\n"})
    text = usages_report(_ev_g({"a.py": F(1, 2), "b.py": {}}, None), repo, "f")
    assert "Used 2 time(s)" in text and "b.py:2: f()" in text
    assert "call graph unavailable" in text and "no call graph in this scan" in text


def test_truncated_graph_still_answers_and_warns(tmp_path: Path):
    repo = _git_repo(tmp_path, {"a.py": "def f():\n    pass\n", "b.py": "from a import f\n\ndef g():\n    f()\n", "c.py": "from a import f\nf()\n"})
    ev = _ev_g({"a.py": F(1, 2), "b.py": {}, "c.py": {}}, _graph(["a.py", "b.py"], [[1, "g", 4, 0, "f", 1, 0]], truncated=True))
    text = usages_report(ev, repo, "f")
    assert "Resolved calls (1, graph truncated: may be incomplete)" in text
    assert "b.py:4: f()" in text and "c.py:2: f()" in text  # the unresolved call is still listed as a textual match


def test_failed_language_falls_back_with_the_reason(tmp_path: Path):
    repo = _git_repo(tmp_path, {"a.py": "def f():\n    pass\n", "b.py": "from a import f\nf()\n"})
    ev = _ev_g({"a.py": F(1, 2), "b.py": {}}, _graph(["a.py"], [], languages=(), failed_languages=["python"]))
    assert "extraction failed" in usages_report(ev, repo, "f")


def test_unsupported_language_falls_back(tmp_path: Path):
    repo = _git_repo(tmp_path, {"a.lua": "function f() end\n", "b.lua": "f()\n"})
    ev = _ev_g({"a.lua": F(1, 1), "b.lua": {}}, _graph(["a.lua"], []))
    text = usages_report(ev, repo, "f")
    assert "no call-graph support for this language" in text and "b.lua:1: f()" in text


def test_resolved_only_hides_the_remainder(tmp_path: Path):
    repo, ev = _homonym_repo(tmp_path)
    text = usages_report(ev, repo, "f", resolved_only=True)
    assert "Resolved calls (1)" in text and "not attributed" not in text and "Textual matches" not in text


def test_recursion_is_not_a_usage(tmp_path: Path):
    repo = _git_repo(tmp_path, {"a.py": "def fact(n):\n    return n * fact(n - 1)\n"})
    graph = _graph(["a.py"], [[0, "fact", 2, 0, "fact", 1, 0]])
    ev = _ev_g({"a.py": {"functions": [{"name": "fact", "start_line": 1, "end_line": 2}]}}, graph)
    data = usages_data(ev, repo, "fact")
    assert data["groups"][0]["resolved"] == [] and data["remainder"]["hits"] == []


def test_json_keeps_old_keys_and_adds_new_ones(tmp_path: Path):
    repo, ev = _homonym_repo(tmp_path)
    data = json.loads(json.dumps(usages_data(ev, repo, "f")))
    assert {"symbol", "definitions", "usages", "total", "left_out", "truncated", "search", "coverage", "groups", "remainder"} <= set(data)


def test_exclude_applies_to_resolved_and_remainder(tmp_path: Path):
    repo, ev = _homonym_repo(tmp_path)
    data = usages_data(ev, repo, "f", exclude=["c.py"])
    assert all(s["path"] != "c.py" for g in data["groups"] for s in g["resolved"])
    assert all(h["path"] != "c.py" for h in data["remainder"]["hits"])


# ---- selectors (Task 3) ----
import pytest

from aletheore.usages import UsagesError, parse_selector


def test_parse_selector_forms():
    assert parse_selector("f") == (None, None, "f")
    assert parse_selector("a/b.py:f") == ("a/b.py", None, "f")
    assert parse_selector("a/b.py:Cls.m") == ("a/b.py", "Cls", "m")
    assert parse_selector("Cls.m") == (None, "Cls", "m")
    assert parse_selector("ns::f") == (None, None, "ns::f")
    assert parse_selector("C:\\x\\a.py:f") == ("C:\\x\\a.py", None, "f")


def _method_repo(tmp_path):
    repo = _git_repo(tmp_path, {"m.py": "class A:\n    def get(self):\n        return 1\n\ndef get(k):\n    return k\n\ndef run():\n    return get(1)\n"})
    graph = _graph(["m.py"], [[0, "run", 9, 0, "get", 5, 0]])
    ev = _ev_g({"m.py": {"functions": [{"name": "get", "start_line": 2, "end_line": 3}, {"name": "get", "start_line": 5, "end_line": 6}],
                         "classes": [{"name": "A", "start_line": 1, "end_line": 3}]}}, graph)
    return repo, ev


def test_file_selector_picks_one_definition(tmp_path: Path):
    repo, ev = _homonym_repo(tmp_path)
    data = usages_data(ev, repo, "a.py:f")
    assert [g["definition"]["path"] for g in data["groups"]] == ["a.py"]
    assert data["definitions"] == [{"path": "a.py", "line": 1, "kind": "function"}]
    # the name still has two definitions in the repo, so its textual matches are not attributed to this one
    assert data["remainder"]["attributed_to"] is None


def test_class_method_selector(tmp_path: Path):
    repo, ev = _method_repo(tmp_path)
    data = usages_data(ev, repo, "A.get")
    assert [g["definition"]["line"] for g in data["groups"]] == [2]
    assert usages_data(ev, repo, "m.py:A.get")["groups"][0]["definition"]["line"] == 2


def test_selector_with_a_file_that_is_not_in_the_scan_errors(tmp_path: Path):
    repo, ev = _homonym_repo(tmp_path)
    with pytest.raises(UsagesError, match="zzz.py"):
        usages_data(ev, repo, "zzz.py:f")


def test_selector_with_a_file_that_does_not_define_the_symbol_names_where_it_is_defined(tmp_path: Path):
    repo, ev = _homonym_repo(tmp_path)
    with pytest.raises(UsagesError, match="a.py"):
        usages_data(ev, repo, "c.py:f")


def test_class_method_matching_nothing_errors(tmp_path: Path):
    repo, ev = _method_repo(tmp_path)
    with pytest.raises(UsagesError, match="B.get"):
        usages_data(ev, repo, "B.get")


def test_cli_resolved_only_flag_and_selector(tmp_path: Path):
    from unittest.mock import patch

    from typer.testing import CliRunner

    from aletheore.cli import app

    repo, ev = _homonym_repo(tmp_path)
    with patch("aletheore.cli.load_evidence", return_value=ev):
        res = CliRunner().invoke(app, ["usages", "f", str(repo), "--resolved-only"])
        sel = CliRunner().invoke(app, ["usages", "a.py:f", str(repo), "--json"])
    assert res.exit_code == 0 and "Resolved calls (1)" in res.output and "Textual matches" not in res.output
    assert sel.exit_code == 0 and len(json.loads(sel.output)["groups"]) == 1


def test_selector_remainder_excludes_lines_resolved_to_a_sibling_definition(tmp_path: Path):
    repo, ev = _homonym_repo(tmp_path)
    data = usages_data(ev, repo, "a.py:f")
    lines = {(h["path"], h["line"]) for h in data["remainder"]["hits"]}
    assert ("d.py", 4) not in lines  # resolved to pkg/b.py:f, so not an unattributed match for a.py:f
    assert ("c.py", 1) in lines and ("d.py", 1) in lines


def test_go_receiver_method_selector_uses_the_qualified_callee_name(tmp_path: Path):
    repo = _git_repo(tmp_path, {"r.go": "package p\nfunc (r *R) Get() {}\nfunc (q *Q) Get() {}\nfunc run() { r.Get() }\n"})
    graph = _graph(["r.go"], [[0, "run", 4, 0, "R.Get", 2, 0], [0, "run", 5, 0, "Q.Get", 3, 0]], languages=("go",))
    graph["stats"] = {"by_language": {"go": {"call_sites": 2, "edges": 2, "external": 0, "unresolved": 0}}}
    fn = lambda s, n: {"name": "Get", "start_line": s, "end_line": s}
    ev = _ev_g({"r.go": {"functions": [fn(2, 2), fn(3, 3)]}}, graph)
    data = usages_data(ev, repo, "R.Get")
    assert [g["definition"]["line"] for g in data["groups"]] == [2]
    assert [x["line"] for x in data["groups"][0]["resolved"]] == [4]


def test_python_class_group_lists_constructor_calls(tmp_path: Path):
    repo = _git_repo(tmp_path, {"c.py": "class Cache:\n    def __init__(self):\n        pass\n", "u.py": "from c import Cache\n\ndef go():\n    return Cache()\n"})
    graph = _graph(["c.py", "u.py"], [[1, "go", 4, 0, "Cache.__init__", 2, 0]])
    ev = _ev_g({"c.py": {"classes": [{"name": "Cache", "start_line": 1, "end_line": 3}]}, "u.py": {}}, graph)
    data = usages_data(ev, repo, "Cache")
    assert [(x["path"], x["line"]) for x in data["groups"][0]["resolved"]] == [("u.py", 4)]


def test_zero_edge_language_falls_back_with_a_reason(tmp_path: Path):
    repo = _git_repo(tmp_path, {"a.rs": "fn f() {}\n", "b.rs": "fn g() { f(); }\n"})
    graph = _graph(["a.rs"], [], languages=("rust",))
    graph["stats"] = {"by_language": {"rust": {"call_sites": 0, "edges": 0, "external": 0, "unresolved": 0}}}
    ev = _ev_g({"a.rs": F(1, 1), "b.rs": {}}, graph)
    text = usages_report(ev, repo, "f")
    assert "the scan found no call edges for this language" in text and "b.rs:1:" in text


def test_left_out_counts_are_per_block(tmp_path: Path):
    repo, ev = _homonym_repo(tmp_path)
    data = usages_data(ev, repo, "f", exclude=["c.py"])
    by_def = {g["definition"]["path"]: g for g in data["groups"]}
    assert by_def["a.py"]["resolved_left_out"] == 1 and by_def["pkg/b.py"]["resolved_left_out"] == 0
    assert data["remainder"]["left_out"] == 1  # c.py:1 (the import); c.py:4 is counted by the group it was resolved to
    text = usages_report(ev, repo, "f", exclude=["c.py"])
    assert text.count("more left out by --exclude/--under") == 2  # one group + the remainder, each its own number


def test_footer_keeps_the_same_name_caveat(tmp_path: Path):
    repo, ev = _homonym_repo(tmp_path)
    assert "any unrelated symbol that happens to share this exact name in another scope" in usages_report(ev, repo, "f")


def test_a_resolved_line_without_a_text_hit_reads_its_file_once(tmp_path: Path, monkeypatch):
    repo = _git_repo(tmp_path, {"a.py": "def f():\n    pass\n", "b.py": "from a import f as g\ng()\ng()\ng()\n"})
    ev = _ev_g({"a.py": F(1, 2), "b.py": {}}, _graph(["a.py", "b.py"], [[1, "-", 2, 0, "f", 1, 0], [1, "-", 3, 0, "f", 1, 0], [1, "-", 4, 0, "f", 1, 0]]))
    reads = []
    real = Path.read_text

    def counting(self, *a, **k):
        reads.append(self.name)
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", counting)
    data = usages_data(ev, repo, "f")
    assert [x["text"] for x in data["groups"][0]["resolved"]] == ["g()", "g()", "g()"]
    assert reads.count("b.py") == 1


def test_resolved_only_still_shows_text_matches_for_a_definition_the_graph_cannot_answer(tmp_path: Path):
    # A name defined in Python (graph ok) and in Lua (no call-graph support): hiding the textual block would leave the
    # Lua definition with no usages at all, so --resolved-only must not hide it there.
    repo = _git_repo(tmp_path, {"a.py": "def f():\n    pass\n", "b.py": "from a import f\n\ndef g():\n    f()\n",
                                "x.lua": "function f() end\n", "y.lua": "f()\n"})
    graph = _graph(["a.py", "b.py"], [[1, "g", 4, 0, "f", 1, 0]])
    ev = _ev_g({"a.py": F(1, 2), "b.py": {}, "x.lua": F(1, 1), "y.lua": {}}, graph)
    text = usages_report(ev, repo, "f", resolved_only=True)
    assert "y.lua:1: f()" in text
    assert "shown despite --resolved-only" in text and "hidden by --resolved-only" not in text


def test_resolved_only_hides_the_remainder_when_every_definition_is_answered(tmp_path: Path):
    repo, ev = _homonym_repo(tmp_path)
    text = usages_report(ev, repo, "f", resolved_only=True)
    assert "hidden by --resolved-only" in text and "not attributed" not in text
