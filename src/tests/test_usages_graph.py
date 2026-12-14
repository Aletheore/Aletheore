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
    ev = _ev_g({"a.py": F(1, 2), "n.py": {}}, _graph(["a.py", "n.py"], []))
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


def test_truncated_graph_falls_back_with_the_reason(tmp_path: Path):
    repo = _git_repo(tmp_path, {"a.py": "def f():\n    pass\n", "b.py": "from a import f\nf()\n"})
    ev = _ev_g({"a.py": F(1, 2), "b.py": {}}, _graph(["a.py", "b.py"], [], truncated=True))
    text = usages_report(ev, repo, "f")
    assert "truncated" in text and "b.py:2: f()" in text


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
