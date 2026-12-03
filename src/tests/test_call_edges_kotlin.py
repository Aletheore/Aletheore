from pathlib import Path

from aletheore.call_edges import build_call_graph


def _graph(tmp_path: Path, files: dict[str, str]):
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return build_call_graph(tmp_path, ["kotlin"])


def _pairs(g):
    return {(e.caller, e.callee) for e in g.edges}


def test_top_level_member_and_receiver_calls_resolve(tmp_path):
    g = _graph(tmp_path, {
        "a/Util.kt": "package a\n\nfun helper(x: Int): Int {\n    return x\n}\n",
        "a/Svc.kt": "package a\n\nclass Other {\n    fun go() {}\n}\n\nclass Svc(val other: Other) {\n    fun inner() {}\n\n    fun run(o: Other) {\n        helper(1)\n        inner()\n        o.go()\n        other.go()\n    }\n}\n",
    })
    pairs = _pairs(g)
    assert ("Svc.run", "helper") in pairs and ("Svc.run", "Svc.inner") in pairs and ("Svc.run", "Other.go") in pairs


def test_constructors_pick_the_secondary_constructor_by_arity(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "class K(val a: Int) {\n    constructor(a: Int, b: Int) : this(a)\n}\n\nfun make() {\n    K(1)\n    K(1, 2)\n}\n",
    })
    assert {e.callee_line for e in g.edges if e.callee == "K.<init>"} == {1, 2}


def test_lambda_with_receiver_resolves_unqualified_calls(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "class Dsl {\n    fun item() {}\n}\n\nfun build(block: Dsl.() -> Unit) {\n}\n\nfun use() {\n    build {\n        item()\n    }\n}\n",
    })
    assert ("use", "Dsl.item") in _pairs(g)


def test_a_function_shadowing_a_class_name_and_a_local_variable_are_not_linked(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "class Text(val s: String)\n\nfun Text(s: String, w: Int): Text {\n    return Text(s)\n}\n\nfun run(go: () -> Unit) {\n    go()\n}\n",
    })
    assert not any(e.caller == "run" for e in g.edges)
