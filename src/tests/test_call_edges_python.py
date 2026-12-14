from pathlib import Path

from aletheore.call_edges import build_call_graph


def _graph(tmp_path: Path, files: dict[str, str]):
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return build_call_graph(tmp_path)


def _pairs(graph):
    return {(e.caller, e.callee_file, e.callee, e.confidence) for e in graph.edges}


def test_local_function_import_and_module_attribute_calls_resolve(tmp_path):
    g = _graph(tmp_path, {
        "pkg/__init__.py": "",
        "pkg/util.py": "def helper():\n    return 1\n\n\ndef other():\n    return 2\n",
        "pkg/main.py": "from pkg.util import helper\nfrom pkg import util\n\n\ndef run():\n    helper()\n    util.other()\n",
    })
    assert ("run", "pkg/util.py", "helper", "resolved") in _pairs(g)
    assert ("run", "pkg/util.py", "other", "resolved") in _pairs(g)


def test_a_local_name_that_shadows_an_import_is_not_linked(tmp_path):
    g = _graph(tmp_path, {
        "a.py": "def helper():\n    return 1\n",
        "b.py": "from a import helper\n\n\ndef run(helper):\n    helper()\n",
    })
    assert not g.edges


def test_self_and_inherited_methods_resolve(tmp_path):
    g = _graph(tmp_path, {
        "m.py": "class Base:\n    def ping(self):\n        pass\n\n\nclass Child(Base):\n    def go(self):\n        self.ping()\n        super().ping()\n",
    })
    assert ("Child.go", "m.py", "Base.ping", "resolved") in _pairs(g)


def test_a_name_defined_conditionally_is_left_unresolved(tmp_path):
    g = _graph(tmp_path, {
        "w.py": "def fallback():\n    pass\n",
        "m.py": "import sys\nif sys.platform == 'win32':\n    from w import fallback\nelse:\n    def fallback():\n        pass\n\n\ndef run():\n    fallback()\n",
    })
    assert not any(e.callee == "fallback" for e in g.edges)


def test_typed_receivers_are_inferred_and_marked(tmp_path):
    g = _graph(tmp_path, {
        "m.py": "class Client:\n    def get(self):\n        pass\n\n\ndef run(c: Client):\n    c.get()\n\n\ndef make():\n    x = Client()\n    x.get()\n",
    })
    assert ("run", "m.py", "Client.get", "inferred") in _pairs(g)
    assert ("make", "m.py", "Client.get", "inferred") in _pairs(g)


def test_a_reassigned_variable_is_not_typed(tmp_path):
    g = _graph(tmp_path, {
        "m.py": "class A:\n    def go(self):\n        pass\n\n\nclass B:\n    def go(self):\n        pass\n\n\ndef run(flag):\n    x = A()\n    if flag:\n        x = B()\n    x.go()\n",
    })
    assert not any(e.callee.endswith(".go") for e in g.edges)


def test_star_import_and_package_submodule_calls_resolve(tmp_path):
    g = _graph(tmp_path, {
        "lib/__init__.py": "from ._core import *\n",
        "lib/_core.py": "def api():\n    pass\n",
        "app.py": "import lib\n\n\ndef run():\n    lib.api()\n",
    })
    assert ("run", "lib/_core.py", "api", "resolved") in _pairs(g)


def test_instantiation_points_at_own_init_or_the_class(tmp_path):
    g = _graph(tmp_path, {
        "m.py": "class WithInit:\n    def __init__(self):\n        pass\n\n\nclass Plain(WithInit):\n    pass\n\n\ndef run():\n    WithInit()\n    Plain()\n",
    })
    assert ("run", "m.py", "WithInit.__init__", "resolved") in _pairs(g)
    assert ("run", "m.py", "Plain", "resolved") in _pairs(g)


def test_command_line_lists_callers_and_the_default_covers_every_language(tmp_path):
    import json
    import subprocess
    import sys

    (tmp_path / "a.py").write_text("def f():\n    return 1\n\n\ndef g():\n    return f()\n")
    (tmp_path / "b.go").write_text("package b\n\nfunc F() {}\n\nfunc G() { F() }\n")
    out = subprocess.run([sys.executable, "-m", "aletheore.call_edges", str(tmp_path), "--json"], capture_output=True, text=True, check=True,
                         env={**__import__("os").environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])})
    edges = json.loads(out.stdout)["edges"]
    assert {(e["caller"], e["callee"]) for e in edges} == {("g", "f"), ("G", "F")}


def test_query_calls_lists_callers_and_callees_without_a_scan(tmp_path):
    from aletheore.call_edges.query import find_calls

    (tmp_path / "a.py").write_text("def f():\n    return 1\n\n\ndef g():\n    return f()\n\n\ndef h():\n    return g()\n")
    result = find_calls(tmp_path, "a.py:g")
    assert [r["caller"] for r in result["callers"]] == ["h"]
    assert [r["callee"] for r in result["callees"]] == ["f"]
    assert find_calls(tmp_path, "a.py", "f")["total_callers"] == 1


def test_scan_stores_call_edges_in_the_evidence_and_query_calls_reads_them(tmp_path):
    from aletheore.call_edges.query import find_calls
    from aletheore.call_edges.store import map_call_graph, stored_edges

    (tmp_path / "a.py").write_text("def f():\n    return 1\n\n\ndef g():\n    return f()\n")
    (tmp_path / "b.go").write_text("package b\n\nfunc F() {}\n\nfunc G() { F() }\n")
    section = map_call_graph(tmp_path)
    assert section["checked"] and section["languages"] == ["go", "python"] and not section["truncated"]
    assert {(e["caller"], e["callee"]) for e in stored_edges(section)} == {("g", "f"), ("G", "F")}
    assert section["stats"]["edges"] == 2
    evidence = {"repository": {"call_graph": section}}
    result = find_calls(tmp_path, "a.py:f", None, evidence)
    assert result["source"] == "scan" and [r["caller"] for r in result["callers"]] == ["g"]


def test_ignored_paths_and_the_opt_out_variable_are_respected(tmp_path, monkeypatch):
    from aletheore.call_edges.store import map_call_graph

    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor" / "x.py").write_text("def f():\n    return 1\n\n\ndef g():\n    return f()\n")
    (tmp_path / "a.py").write_text("def f():\n    return 1\n\n\ndef g():\n    return f()\n")
    assert map_call_graph(tmp_path, ["vendor"])["stats"]["edges"] == 1
    monkeypatch.setenv("ALETHEORE_NO_CALL_GRAPH", "1")
    assert map_call_graph(tmp_path)["checked"] is False


def test_ignored_paths_are_scoped_to_one_build_and_restored_afterwards(tmp_path):
    from aletheore.call_edges import build_call_graph, model

    (tmp_path / "keep.py").write_text("def a():\n    pass\n\ndef b():\n    a()\n")
    (tmp_path / "skip").mkdir()
    (tmp_path / "skip" / "x.py").write_text("def c():\n    pass\n\ndef d():\n    c()\n")
    graph = build_call_graph(tmp_path, ["python"], ignored_paths=["skip/"])
    assert {e.caller_file for e in graph.edges} == {"keep.py"}
    assert model.IGNORED_PATHS.get() is None


def test_calls_in_parameter_defaults_and_annotations_are_edges(tmp_path):
    import pathlib
    from aletheore.call_edges import build_call_graph
    for k, v in {
        "typer/__init__.py": "from .params import Argument as Argument\n",
        "typer/params.py": "def Argument(*a, **k): pass\n",
        "docs/t.py": "import typer\nfrom typing import Annotated\n\ndef main(name: Annotated[str, typer.Argument()] = typer.Argument('x'), k=typer.Argument(1)):\n    pass\n",
    }.items():
        p = pathlib.Path(tmp_path) / k
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(v)
    g = build_call_graph(tmp_path, ["python"])
    assert [(e.caller, e.callee) for e in g.edges] == [("main", "Argument")] * 3


def test_calling_a_constructor_given_callable_attribute_links_to_its_assignment(tmp_path):
    from aletheore.call_edges import build_call_graph
    (tmp_path / "i.py").write_text("class Impl:\n    def __init__(self, function, n):\n        self.function = function\n        self.n = n\n")
    (tmp_path / "m.py").write_text("from i import Impl\n\ndef run(hook_impl: Impl, x):\n    return hook_impl.function(x)\n")
    g = build_call_graph(tmp_path, ["python"])
    assert [(e.callee, e.callee_line) for e in g.edges] == [("Impl.function", 3)]


def test_loop_variables_take_the_element_class_of_an_annotated_iterable(tmp_path):
    from aletheore.call_edges import build_call_graph
    (tmp_path / "c.py").write_text(
        "class Impl:\n    def run(self):\n        pass\n\n\nclass Mgr:\n    items: list[Impl]\n\n    def impls(self) -> list[Impl]:\n        return []\n"
    )
    (tmp_path / "m.py").write_text(
        "from typing import Sequence\nfrom c import Impl, Mgr\n\n\ndef a(xs: Sequence[Impl]):\n    for i in reversed(xs):\n        i.run()\n\n\n"
        "def b(m: Mgr):\n    hs = m.impls()\n    for h in hs:\n        h.run()\n    for j in m.items:\n        j.run()\n"
    )
    g = build_call_graph(tmp_path, ["python"])
    assert sorted(e.line for e in g.edges if e.callee == "Impl.run") == [7, 13, 15]
