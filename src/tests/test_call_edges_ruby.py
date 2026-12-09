from pathlib import Path

from aletheore.call_edges import build_call_graph


def _graph(tmp_path: Path, files: dict[str, str]):
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return build_call_graph(tmp_path, ["ruby"])


def _pairs(graph):
    return {(e.caller, e.callee_file, e.callee) for e in graph.edges}


def test_implicit_self_inherited_and_constant_receivers_resolve(tmp_path):
    g = _graph(tmp_path, {
        "base.rb": "class Base\n  def helper; end\nend\n",
        "app.rb": (
            "class Tool\n  def self.build; new; end\n  def initialize; end\nend\n\n"
            "class App < Base\n  attr_reader :tool\n  def run\n    helper\n    Tool.build\n    t = Tool.new\n    self.go\n  end\n  def go; end\nend\n"
        ),
    })
    p = _pairs(g)
    assert ("App.run", "base.rb", "helper") in p
    assert ("App.run", "app.rb", "build") in p
    assert ("App.run", "app.rb", "initialize") in p
    assert ("App.run", "app.rb", "go") in p


def test_unknown_receiver_is_not_an_edge(tmp_path):
    g = _graph(tmp_path, {"a.rb": "class A\n  def run(x)\n    x.go\n    Missing.thing\n  end\n  def go; end\nend\n"})
    assert not g.edges
    assert g.external == 1 and g.unresolved == 1
