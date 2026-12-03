"""A single deeply nested file must cost only that file, never the call graph of every language or the whole scan.

Found in the backward review of PRs 1000-1330: a 4,000-call method chain raised RecursionError in the Go and Kotlin graph
stages (aborting the scan) and a 600-call chain did the same in the Python/TypeScript call-edge walkers (dropping every
language's call graph).
"""
from __future__ import annotations

import pytest

from aletheore.call_edges import build_call_graph
from aletheore.call_edges.store import map_call_graph
from aletheore.scanner.graph import build_module_graph

CHAIN = ".b()" * 4000


def _write(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def test_go_deep_chain_does_not_abort_the_graph(tmp_path):
    _write(tmp_path, {"ok.go": "package a\nfunc Ok() {}\n", "bad.go": "package a\nfunc B() { x := a" + CHAIN + "\n}\n"})
    modules, _graph, _unparseable = build_module_graph(tmp_path)
    assert {m["path"] for m in modules} >= {"ok.go"}


def test_kotlin_deep_chain_does_not_abort_the_graph(tmp_path):
    _write(tmp_path, {"ok.kt": "fun ok() = 1\n", "bad.kt": "val x = a" + CHAIN + "\n"})
    modules, _graph, _unparseable = build_module_graph(tmp_path)
    assert {m["path"] for m in modules} >= {"ok.kt"}


@pytest.mark.parametrize("name", ["bad.py", "bad.ts"])
def test_deep_chain_keeps_the_edges_of_other_files(tmp_path, name):
    _write(tmp_path, {
        "good.py": "def helper():\n    return 1\n\ndef main():\n    return helper()\n",
        name: "x = a" + CHAIN + "\n",
    })
    graph = build_call_graph(tmp_path)
    assert any(e.caller_file == "good.py" and e.callee == "helper" for e in graph.edges)
    assert graph.failed_languages == []


def test_a_failing_language_is_reported_and_the_others_survive(tmp_path, monkeypatch):
    _write(tmp_path, {"good.py": "def helper():\n    return 1\n\ndef main():\n    return helper()\n", "a.go": "package a\nfunc A() {}\n"})
    import aletheore.call_edges.go as go_module

    def boom(repo, graph):
        raise RuntimeError("parser bug")

    monkeypatch.setattr(go_module, "extract_go", boom)
    section = map_call_graph(tmp_path)
    assert section["checked"] is True
    assert section["failed_languages"] == ["go"]
    assert section["edges"], "the Python edges must survive the Go failure"
