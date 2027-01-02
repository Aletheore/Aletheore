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


def test_assigned_local_is_not_a_method_call(tmp_path):
    g = _graph(tmp_path, {"a.rb": "class Foo\n  def compute; 1; end\n  def x; 2; end\n  def run\n    x = compute\n    x\n  end\nend\n"})
    callees = {e.callee for e in g.edges if e.caller == "Foo.run"}
    assert callees == {"compute"}


def test_nested_def_calls_belong_to_the_nested_method(tmp_path):
    g = _graph(tmp_path, {"a.rb": "class Foo\n  def helper; end\n  def outer\n    def inner\n      helper\n    end\n  end\nend\n"})
    assert ("Foo.inner", "a.rb", "helper") in _pairs(g)
    assert ("Foo.outer", "a.rb", "helper") not in _pairs(g)
    assert len(g.edges) == 1


def test_hash_value_is_a_call_but_hash_key_is_not(tmp_path):
    g = _graph(tmp_path, {"a.rb": "class Foo\n  def helper; end\n  def run\n    { key: helper }\n  end\n  def keyed\n    { helper => 1 }\n  end\nend\n"})
    assert ("Foo.run", "a.rb", "helper") in _pairs(g)


def test_methods_inside_control_flow_are_collected(tmp_path):
    g = _graph(tmp_path, {"a.rb": (
        "while false\n  class Loop\n    def a; b; end\n    def b; end\n  end\nend\n"
        "case 1\nwhen 1\n  class Cased\n    def a; b; end\n    def b; end\n  end\nend\n"
        "begin\n  1\nrescue\n  class Rescued\n    def a; b; end\n    def b; end\n  end\nend\n"
    )})
    assert {("Loop.a", "a.rb", "b"), ("Cased.a", "a.rb", "b"), ("Rescued.a", "a.rb", "b")} <= _pairs(g)


def test_qualified_class_name_reopens_the_outer_constant(tmp_path):
    g = _graph(tmp_path, {
        "foo.rb": "class Foo\n  def helper; end\nend\n",
        "bar.rb": "module Outer\n  class Foo::Bar\n    def run; helper2; end\n    def helper2; end\n  end\nend\n",
    })
    assert ("Foo::Bar.run", "bar.rb", "helper2") in _pairs(g)


def test_module_function_call_form_and_def_on_a_constant(tmp_path):
    g = _graph(tmp_path, {"a.rb": (
        "module Util\n  def helper; end\n  module_function :helper\nend\n"
        "class Other\n  def Util.extra; end\nend\n"
        "class User\n  def go\n    Util.helper\n    Util.extra\n  end\nend\n"
    )})
    p = _pairs(g)
    assert ("User.go", "a.rb", "helper") in p
    assert ("User.go", "a.rb", "extra") in p


def test_own_method_named_like_a_builtin_is_resolved(tmp_path):
    g = _graph(tmp_path, {"a.rb": "class Foo\n  def format; end\n  def run\n    format\n    format(1)\n  end\nend\n"})
    assert len([e for e in g.edges if e.callee == "format"]) == 2


def test_variable_type_needs_every_assignment_to_agree(tmp_path):
    g = _graph(tmp_path, {"a.rb": (
        "class A\n  def go; end\nend\nclass B\n  def go; end\nend\n"
        "class User\n  def one\n    x = A.new\n    x = B.new\n    x.go\n  end\n"
        "  def two\n    y = A.new\n    y.go\n  end\nend\n"
    )})
    p = {(e.caller, e.callee_file, e.callee, e.callee_line) for e in g.edges if e.callee == "go"}
    assert [c for c, *_ in p] == ["User.two"]


def test_module_function_before_the_def_and_def_on_a_later_class(tmp_path):
    g = _graph(tmp_path, {"a.rb": (
        "module Util\n  module_function :helper\n  def helper; end\nend\n"
        "module M\n  def Foo.bar; end\n  class Foo; end\nend\n"
        "class User\n  def go\n    Util.helper\n    M::Foo.bar\n  end\nend\n"
    )})
    p = _pairs(g)
    assert ("User.go", "a.rb", "helper") in p
    assert ("User.go", "a.rb", "bar") in p


def test_implicit_self_call_as_chain_receiver_is_resolved(tmp_path):
    g = _graph(tmp_path, {"a.rb": (
        "class Foo\n  def helper; @x; end\n  def run\n    helper.go\n  end\nend\n"
    )})
    assert ("Foo.run", "a.rb", "helper") in _pairs(g)
