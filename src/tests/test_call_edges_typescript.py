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


def test_commonjs_require_forms_resolve_calls(tmp_path):
    g = _graph(tmp_path, {
        "lib/route.js": "function buildRouting(o) { return o }\nfunction other() {}\nmodule.exports = { buildRouting, other }\n",
        "lib/one.js": "function one(o) { return o }\nmodule.exports = one\n",
        "lib/props.js": "module.exports.build = function build(o) { return o }\nexports.arrow = (x) => x\n",
        "lib/hooks.js": "class Hooks {\n  run() {}\n}\nmodule.exports = Hooks\n",
        "main.js": (
            "const { buildRouting } = require('./lib/route')\nconst route = require('./lib/route')\nconst one = require('./lib/one')\n"
            "const { build, arrow } = require('./lib/props')\nconst Hooks = require('./lib/hooks')\n"
            "function f(o) {\n  buildRouting(o)\n  route.other()\n  one(o)\n  build(o)\n  arrow(1)\n  new Hooks().run()\n}\n"
        ),
    })
    callees = {(e.callee, e.callee_file) for e in g.edges if e.caller == "f"}
    assert {c for c, _ in callees} >= {"buildRouting", "other", "one", "build", "arrow", "Hooks.run"}


def test_a_local_variable_does_not_shadow_a_required_name(tmp_path):
    g = _graph(tmp_path, {
        "lib/a.js": "function helper() {}\nmodule.exports = { helper }\n",
        "main.js": "const { helper } = require('./lib/a')\nfunction f() {\n  helper()\n}\nfunction g(helper) {\n  helper()\n}\n",
    })
    assert {e.caller for e in g.edges if e.callee == "helper"} == {"f"}


def test_jsdoc_param_and_return_types_in_plain_javascript_type_receivers(tmp_path):
    g = _graph(tmp_path, {
        "lib/option.js": "class Option {\n  /** @returns {this} */\n  default(v) { return this }\n  /** @return {Option} */\n  argParser(f) { return this }\n  name() { return 1 }\n}\nmodule.exports = { Option }\n",
        "lib/cmd.js": "const { Option } = require('./option.js')\n/**\n * @param {Option} option\n * @param {Option|undefined} [other]\n */\nfunction add(option, other) {\n  option.default(1).argParser(2).name()\n  other.name()\n}\nmodule.exports = { add }\n",
    })
    callees = sorted(e.callee for e in g.edges if e.caller == "add")
    assert callees == ["Option.argParser", "Option.default", "Option.name", "Option.name"]


def test_arrays_of_a_class_type_the_loop_variable_and_the_callback_parameter(tmp_path):
    g = _graph(tmp_path, {
        "opt.ts": "export class Opt {\n  go() {}\n}\n",
        "h.ts": (
            "import { Opt } from './opt'\nexport class H {\n  opts: Opt[] = []\n  items: Array<Opt> = []\n"
            "  a() { this.opts.forEach(o => o.go()) }\n  b() { for (const o of this.items) { o.go() } }\n"
            "  c(xs: Opt[]) { xs.filter(x => true).map(function (x) { return x.go() }) }\n"
            "  d(xs: Opt[]) { xs[0].go(); xs.find(x => true)!.go() }\n}\n"
        ),
    })
    assert sorted(e.caller for e in g.edges if e.callee == "Opt.go") == ["H.a", "H.b", "H.c", "H.d", "H.d"]


def test_a_jsdoc_typed_field_array_types_its_elements(tmp_path):
    g = _graph(tmp_path, {
        "opt.js": "class Opt {\n  go() {}\n}\nmodule.exports = { Opt }\n",
        "h.js": "const { Opt } = require('./opt')\nclass H {\n  constructor() {\n    /** @type {Opt[]} */\n    this.opts = []\n  }\n  a() { this.opts.forEach((o) => o.go()) }\n}\nmodule.exports = { H }\n",
    })
    assert [e.caller for e in g.edges if e.callee == "Opt.go"] == ["H.a"]


def test_namespace_members_are_called_like_statics(tmp_path):
    g = _graph(tmp_path, {
        "e.ts": "export namespace errorUtil {\n  export const errToObj = (m?: string) => ({ m });\n  export function toStr(): string { return '' }\n}\n",
        "t.ts": "import { errorUtil } from './e'\nexport function f() { errorUtil.errToObj('a'); return errorUtil.toStr(); }\n",
    })
    assert sorted(e.callee for e in g.edges) == ["errorUtil.errToObj", "errorUtil.toStr"]


def test_an_object_spreading_namespace_imports_resolves_through_them(tmp_path):
    g = _graph(tmp_path, {
        "a.ts": "export function never() {}\n", "b.ts": "export function min() {}\n", "i.ts": "export function now() {}\n",
        "u.ts": "import * as _a from './a'\nimport * as _b from './b'\nimport * as _i from './i'\nconst z = { ..._a, ..._b, iso: _i }\nexport function f() { z.never(); z.min(); z.iso.now(); }\n",
    })
    assert sorted((e.callee, e.callee_file) for e in g.edges) == [("min", "b.ts"), ("never", "a.ts"), ("now", "i.ts")]


def test_init_on_a_factory_made_const_links_to_the_factory(tmp_path):
    g = _graph(tmp_path, {
        "core/core.ts": "export function $constructor<T>(name: string, init: any): any { return class {} }\n",
        "core/schemas.ts": "import * as core from './core'\nexport interface $A {}\nexport const $A: any = core.$constructor<$A>('A', (inst: any) => {})\n",
        "core/index.ts": "export * from './core'\nexport * from './schemas'\n",
        "s.ts": "import * as core from './core/index'\nexport const B: any = core.$constructor<any>('B', (inst: any, def: any) => { core.$A.init(inst, def); })\n",
    })
    assert sum(1 for e in g.edges if e.caller_file == "s.ts" and e.callee == "$constructor") == 2
