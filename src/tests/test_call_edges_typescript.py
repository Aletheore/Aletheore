from pathlib import Path

from aletheore.call_edges import build_call_graph


def _graph(tmp_path: Path, files: dict[str, str]):
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return build_call_graph(tmp_path, ["typescript"])


def _pairs(graph):
    return {(e.caller, e.callee_file, e.callee) for e in graph.edges}


def test_imported_functions_and_namespace_calls_resolve(tmp_path):
    g = _graph(tmp_path, {
        "util.ts": "export function helper() { return 1 }\nexport function other() { return 2 }\n",
        "main.ts": "import { helper } from './util'\nimport * as u from './util'\nexport function run() { helper(); u.other() }\n",
    })
    assert ("run", "util.ts", "helper") in _pairs(g)
    assert ("run", "util.ts", "other") in _pairs(g)


def test_reexports_through_an_index_file_resolve(tmp_path):
    g = _graph(tmp_path, {
        "lib/core.ts": "export function api() {}\n",
        "lib/index.ts": "export * from './core'\n",
        "app.ts": "import { api } from './lib'\nexport function run() { api() }\n",
    })
    assert ("run", "lib/core.ts", "api") in _pairs(g)


def test_this_inherited_and_typed_receiver_calls_resolve(tmp_path):
    g = _graph(tmp_path, {
        "m.ts": (
            "class Base { ping() {} }\n"
            "class Svc extends Base { go() { this.ping() } }\n"
            "export function use(s: Svc) { s.go() }\n"
            "export function make() { const x = new Svc(); x.go() }\n"
        ),
    })
    pairs = _pairs(g)
    assert ("Svc.go", "m.ts", "Base.ping") in pairs
    assert ("use", "m.ts", "Svc.go") in pairs
    assert ("make", "m.ts", "Svc.go") in pairs


def test_shadowing_blocks_resolution_and_untyped_receivers_stay_unresolved(tmp_path):
    g = _graph(tmp_path, {
        "m.ts": (
            "function helper() {}\n"
            "export function run(helper: () => void, thing: any) {\n"
            "  helper()\n"
            "  thing.go()\n"
            "}\n"
        ),
    })
    assert not g.edges


def test_local_functions_and_new_expressions_resolve(tmp_path):
    g = _graph(tmp_path, {
        "m.ts": (
            "class A { constructor() {} }\n"
            "export function run() {\n"
            "  const inner = () => 1\n"
            "  inner()\n"
            "  return new A()\n"
            "}\n"
        ),
    })
    pairs = _pairs(g)
    assert ("run", "m.ts", "inner") in pairs
    assert ("run", "m.ts", "A.constructor") in pairs
