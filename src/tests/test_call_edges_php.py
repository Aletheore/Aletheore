from pathlib import Path

from aletheore.call_edges import build_call_graph


def _graph(tmp_path: Path, files: dict[str, str]):
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return build_call_graph(tmp_path, ["php"])


def _pairs(graph):
    return {(e.caller, e.callee_file, e.callee) for e in graph.edges}


def test_imports_this_typed_property_and_new_resolve(tmp_path):
    g = _graph(tmp_path, {
        "Util/Helper.php": "<?php\nnamespace App\\Util;\nclass Helper {\n    public static function stat() {}\n    public function go() {}\n}\n",
        "Svc/A.php": (
            "<?php\nnamespace App\\Svc;\nuse App\\Util\\Helper as H;\n"
            "class Base { public function inherited() {} }\n"
            "class A extends Base {\n    private H $h;\n    public function __construct(H $h) { $this->h = $h; }\n"
            "    public function run() {\n        H::stat();\n        $this->h->go();\n        $this->inherited();\n        $x = new H();\n        $x->go();\n    }\n}\n"
        ),
    })
    p = _pairs(g)
    assert ("A.run", "Util/Helper.php", "stat") in p
    assert ("A.run", "Util/Helper.php", "go") in p
    assert ("A.run", "Svc/A.php", "inherited") in p


def test_namespaced_function_and_unknown_receiver(tmp_path):
    g = _graph(tmp_path, {"a.php": "<?php\nnamespace N;\nfunction helper() {}\nfunction main($x) {\n    helper();\n    $x->go();\n    strlen('a');\n}\n"})
    assert ("main", "a.php", "helper") in _pairs(g)
    assert len(g.edges) == 1
    assert g.unresolved == 1 and g.external == 1


def test_names_are_matched_case_insensitively(tmp_path):
    g = _graph(tmp_path, {"a.php": (
        "<?php\nnamespace App;\nclass Foo { public function bar() {} public function baz() { $this->BAR(); } }\n"
        "function helper() {}\nfunction go() {\n    HELPER();\n    $f = new foo();\n    $f->BAR();\n}\n"
    )})
    p = _pairs(g)
    assert ("Foo.baz", "a.php", "bar") in p
    assert ("go", "a.php", "helper") in p
    assert ("go", "a.php", "bar") in p
    assert len(g.edges) == 3


def test_use_function_and_group_use(tmp_path):
    g = _graph(tmp_path, {
        "lib.php": "<?php\nnamespace Lib;\nfunction helper() {}\nfunction other() {}\nclass X { public function go() {} }\nclass Y { public function go() {} }\n",
        "a.php": (
            "<?php\nnamespace App;\nuse function Lib\\helper;\nuse function Lib\\{other as o2};\nuse Lib\\{X, Y as Z};\n"
            "function helper() {}\nfunction run() {\n    helper();\n    o2();\n    (new Z())->go();\n    (new X())->go();\n}\n"
        ),
    })
    p = _pairs(g)
    # `use function` binds the bare name to Lib\helper, not to App\helper and not to a class
    assert ("run", "lib.php", "helper") in p
    assert ("run", "a.php", "helper") not in p
    assert ("run", "lib.php", "other") in p
    assert len([e for e in g.edges if e.callee == "go"]) == 2


def test_module_level_calls_resolve_to_repository_functions(tmp_path):
    g = _graph(tmp_path, {
        "composer.json": '{"bin":["bin/console"]}',
        "bin/console": "<?php\nnamespace App;\nfunction start() {}\nif (true) { start(); }\n",
    })

    assert ("<module>", "bin/console", "start") in _pairs(g)


def test_module_level_call_scan_does_not_enter_nested_functions(tmp_path):
    g = _graph(tmp_path, {
        "app.php": "<?php\nfunction outer() { function inner() { target(); } }\nfunction target() {}\n",
    })

    assert not any(edge.caller == "<module>" and edge.callee == "target" for edge in g.edges)


def test_assignments_do_not_leak_across_position_or_scope(tmp_path):
    g = _graph(tmp_path, {"a.php": (
        "<?php\nclass A { public function go() {} }\nclass B { public function go() {} }\n"
        "function f($x) {\n    $x->go();\n    $x = new A();\n    $x->go();\n    $x = foo();\n    $x->go();\n"
        "    $g = function () { $x = new B(); };\n}\n"
    )})
    lines = sorted((e.line, e.callee_file, e.callee) for e in g.edges if e.callee == "go")
    assert [l for l, _, _ in lines] == [7]
    assert len([e for e in g.edges if e.line == 7]) == 1


def test_nullsafe_property_chain_is_typed(tmp_path):
    g = _graph(tmp_path, {"a.php": (
        "<?php\nclass H { public function go() {} }\nclass A {\n    private H $h;\n"
        "    public function run() { $this?->h->go(); $this?->h?->go(); }\n}\n"
    )})
    assert len([e for e in g.edges if e.callee == "go"]) == 2


def test_closure_and_arrow_function_do_not_inherit_shadowed_outer_variable_types(tmp_path):
    g = _graph(tmp_path, {"a.php": (
        "<?php\n"
        "class A { public function go() {} }\n"
        "class B { public function go() {} }\n"
        "function f(A $x) {\n"
        "    $g = function (B $x) { $x->go(); };\n"
        "    $h = function () { $x = new B(); $x->go(); };\n"
        "    $a = fn (B $x) => $x->go();\n"
        "    $u = function () use ($x) { $x->go(); };\n"
        "}\n"
    )})
    by_line = {e.line: e.callee_line for e in g.edges if e.callee == "go"}
    assert by_line == {5: 3, 6: 3, 7: 3, 8: 2}
