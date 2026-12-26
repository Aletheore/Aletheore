from pathlib import Path

from aletheore.call_edges import build_call_graph


def _graph(tmp_path: Path, files: dict[str, str]):
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return build_call_graph(tmp_path, ["swift"])


def _pairs(g):
    return {(e.caller, e.callee) for e in g.edges}


def test_methods_free_functions_and_typed_receivers_resolve(tmp_path):
    g = _graph(tmp_path, {
        "A.swift": (
            "func helper(_ x: Int) -> Int {\n    return x\n}\n\nstruct Other {\n    func go() {}\n}\n\n"
            "struct Svc {\n    var other: Other\n    func inner() {}\n    func run(_ o: Other) {\n        helper(1)\n        inner()\n        o.go()\n        other.go()\n    }\n}\n"
        ),
    })
    pairs = _pairs(g)
    assert ("Svc.run", "helper") in pairs and ("Svc.run", "Svc.inner") in pairs and ("Svc.run", "Other.go") in pairs


def test_argument_labels_pick_the_overload_and_ambiguity_is_left_out(tmp_path):
    g = _graph(tmp_path, {
        "A.swift": "struct S {\n    func put(a: Int) {}\n    func put(b: Int) {}\n    func run() {\n        put(a: 1)\n        put(b: 2)\n        put(c: 3)\n    }\n}\n",
    })
    assert {e.callee_line for e in g.edges if e.callee == "S.put"} == {2, 3}


def test_constructor_calls_point_at_the_type_and_extension_members_are_found(tmp_path):
    g = _graph(tmp_path, {
        "A.swift": "struct K {\n    var a: Int\n}\n\nextension K {\n    func extra() {}\n}\n\nfunc make() {\n    let k = K(a: 1)\n    k.extra()\n}\n",
    })
    pairs = _pairs(g)
    assert ("make", "K.init") in pairs and ("make", "K.extra") in pairs
    assert {e.callee_line for e in g.edges if e.callee == "K.init"} == {1}


def test_subscripts_and_local_closures_are_not_calls(tmp_path):
    g = _graph(tmp_path, {
        "A.swift": "struct S {\n    var attributes: [String: Int] = [:]\n    func attributes() -> Int { 1 }\n    func run(go: () -> Void) {\n        _ = attributes[\"a\"]\n        go()\n    }\n}\n",
    })
    assert not any(e.caller == "S.run" for e in g.edges)


def test_a_call_that_leaves_out_defaulted_parameters_resolves(tmp_path):
    g = _graph(tmp_path, {
        "A.swift": "struct S {\n    func a(x: Int = 1, y: Int) {}\n    func b() { a(y: 2) }\n}\n\nfunc use(_ s: S) {\n    s.a(y: 1)\n}\n",
    })
    assert {e.caller for e in g.edges if e.callee == "S.a"} == {"S.b", "use"}


def test_a_static_function_from_a_protocol_extension_with_a_defaulted_parameter_resolves(tmp_path):
    g = _graph(tmp_path, {
        "A.swift": "protocol P {}\n\nextension P {\n    static func make(_ a: [String]? = nil) -> Self { fatalError() }\n}\n\nstruct S: P {}\n\nfunc use() {\n    _ = S.make()\n}\n",
    })
    assert ("use", "P.make") in {(e.caller, e.callee) for e in g.edges}


def test_an_enum_case_with_a_payload_is_called_like_a_static_function(tmp_path):
    g = _graph(tmp_path, {
        "A.swift": "enum E: Error {\n    case bad(String? = nil)\n    case plain\n    case coded(code: Int, msg: String = \"\")\n}\n\nfunc use() throws {\n    _ = E.coded(code: 1)\n    throw E.bad(\"x\")\n}\n",
    })
    assert {(e.callee, e.callee_line) for e in g.edges if e.caller == "use"} == {("E.bad", 2), ("E.coded", 4)}


def test_a_trailing_closure_fills_the_next_parameter(tmp_path):
    g = _graph(tmp_path, {
        "A.swift": "struct R {\n    func append(_ closure: @escaping () -> Void) {}\n    func run(label: String = \"\", work: () -> Void) {}\n    func go() {\n        append { }\n        run { }\n        run(label: \"a\") { }\n    }\n}\n",
    })
    assert {(e.callee, e.callee_line) for e in g.edges if e.caller == "R.go"} == {("R.append", 2), ("R.run", 3)}


_SWIFT_HOLDER = """struct Opt {
    func go() {}
}

struct Bar {
    func b() {}
}

struct H {
    var opts: [Opt]
%s
}
"""


def _swift_callers(tmp_path, body: str, callee: str) -> list[str]:
    g = _graph(tmp_path, {"A.swift": _SWIFT_HOLDER % body})
    return sorted(e.caller for e in g.edges if e.callee == callee)


def test_a_closure_over_a_collection_types_its_element(tmp_path):
    body = (
        "    func a() { opts.forEach { $0.go() } }\n"
        "    func b(xs: Set<Opt>) { xs.filter { _ in true }.map { x in x.go() } }\n"
        "    func c(xs: [Opt]) { xs.map { (x: Opt) in x.go() } }"
    )
    assert _swift_callers(tmp_path, body, "Opt.go") == ["H.a", "H.b", "H.c"]


def test_a_for_in_variable_takes_the_element_type(tmp_path):
    assert _swift_callers(tmp_path, "    func a() { for o in opts { o.go() } }", "Opt.go") == ["H.a"]


def test_casts_and_switch_patterns_type_their_receiver(tmp_path):
    body = (
        "    func a(v: Any) { if let x = v as? Bar { x.b() } }\n"
        "    func b(v: Any) { (v as! Bar).b() }\n"
        "    func c(v: Any) {\n        switch v {\n        case let z as Bar: z.b()\n        default: break\n        }\n    }"
    )
    assert _swift_callers(tmp_path, body, "Bar.b") == ["H.a", "H.b", "H.c"]


def test_subscript_accessors_super_calls_and_overloads(tmp_path):
    g = _graph(tmp_path, {"A.swift": (
        "class Base {\n    init(id: Int) {}\n    func cancel() {}\n}\n"
        "final class K: Base {\n"
        "    func set(_ v: String, key: String) {}\n"
        "    func set(_ v: Data, key: String) {}\n"
        "    func info(_ m: String, metadata: [String: String]? = nil) {}\n"
        "    func info(_ m: String, metadata: Int? = nil) {}\n"
        "    override init(id: Int) {\n        super.init(id: id)\n    }\n"
        "    override func cancel() {\n        super.cancel()\n        info(\"x\")\n    }\n"
        "    subscript(data key: String) -> Data? {\n"
        "        set {\n            if let value = newValue {\n                set(value, key: key)\n            }\n        }\n    }\n"
        "}\n"
    )})
    got = sorted((e.caller, e.callee, e.callee_line, e.confidence) for e in g.edges)
    assert ("K.init", "Base.init", 2, "resolved") in got
    assert ("K.cancel", "Base.cancel", 3, "resolved") in got
    assert ("K.cancel", "K.info", 8, "inferred") in got
    assert ("K.subscript", "K.set", 7, "resolved") in got


def test_method_declared_only_in_a_library_type_extension_links_for_untyped_receivers(tmp_path):
    g = _graph(tmp_path, {
        "E.swift": "extension String {\n    func hangingIndent(by n: Int) -> String { self }\n}\n",
        "U.swift": "func f(_ x: Int) {\n    let s = String(x)\n    let t = [s].joined().hangingIndent(by: 2)\n}\n",
    })
    assert [(e.callee, e.confidence) for e in g.edges] == [("String.hangingIndent", "inferred")]


def test_existential_and_parenthesised_optional_types_resolve(tmp_path):
    g = _graph(tmp_path, {"A.swift": (
        "protocol Mon {\n    func ev(_ r: Int)\n}\n"
        "class R {\n    let m: (any Mon)?\n    let n: any Mon\n    init(a: any Mon) {\n        m = a\n        n = a\n    }\n"
        "    func go(_ p: any Mon) {\n        m?.ev(1)\n        n.ev(1)\n        p.ev(1)\n    }\n}\n"
    )})
    assert sorted(e.line for e in g.edges if e.callee == "Mon.ev") == [12, 13, 14]


def test_closure_parameters_take_the_types_of_the_declared_function_type(tmp_path):
    g = _graph(tmp_path, {"A.swift": (
        "protocol EM {\n    func request(_ r: Int)\n}\nstruct PV {\n    func set(_ x: Int) {}\n}\n"
        "final class Req {\n    func perform(_ f: (any EM) -> Void) {}\n    func iterate(initial: (Int, PV) -> Void) {}\n"
        "    func a() {\n        perform { $0.request(1) }\n        iterate(initial: { o, values in values.set(1) })\n    }\n}\n"
    )})
    got = {(e.callee, e.line) for e in g.edges}
    assert ("EM.request", 11) in got and ("PV.set", 12) in got


def test_library_types_the_repo_extends_resolve_inits_and_typed_receivers(tmp_path):
    g = _graph(tmp_path, {
        "E.swift": "extension URLRequest {\n    init(path: String) {\n        self.init(url: path)\n    }\n    var tag: Tag { Tag() }\n}\nstruct Tag {\n    func value() {}\n}\n",
        "U.swift": "func f(_ r: URLRequest) {\n    let a = URLRequest(path: \"x\")\n    r.tag.value()\n}\n",
    })
    got = {(e.caller, e.callee, e.callee_file) for e in g.edges}
    assert ("f", "URLRequest.init", "E.swift") in got
    assert ("f", "Tag.value", "E.swift") in got


def test_a_value_bound_with_try_keeps_its_type_for_later_member_calls(tmp_path):
    g = _graph(tmp_path, {
        "S/A.swift": "struct Foo {\n    init(arguments: [String]) throws {}\n    func run() throws {}\n}\nfunc use() throws {\n    let a = try Foo(arguments: [\"x\"])\n    try a.run()\n    let b = try? Foo(arguments: [])\n    try b?.run()\n}\n",
    })
    assert sorted((e.line, e.callee) for e in g.edges if e.callee == "Foo.run") == [(7, "Foo.run"), (9, "Foo.run")]


def _swift_edges(tmp_path, source: str) -> list[tuple[int, str]]:
    (tmp_path / "a.swift").write_text(source)
    g = build_call_graph(tmp_path, ["swift"])
    return sorted((e.line, e.callee) for e in g.edges)


_PROTO = "protocol P {\n  func go()\n}\n"


def test_a_type_generic_parameter_with_a_bound_types_its_receiver(tmp_path):
    src = _PROTO + "struct H<V: P> {\n  let v: V\n  func f() {\n    v.go()\n  }\n}\n"
    assert (7, "P.go") in _swift_edges(tmp_path, src)


def test_where_clauses_bound_generic_parameters(tmp_path):
    src = (_PROTO + "struct H<V> where V: P {\n  let v: V\n  func f() {\n    v.go()\n  }\n}\n"
           "func g<W>(w: W) where W: P {\n  w.go()\n}\n")
    edges = _swift_edges(tmp_path, src)
    assert (7, "P.go") in edges and (11, "P.go") in edges


def test_a_where_bound_wins_over_a_repository_type_with_the_parameter_name(tmp_path):
    src = _PROTO + "struct W {\n  func go() {}\n}\nfunc g<W>(w: W) where W: P {\n  w.go()\n}\n"
    assert _swift_edges(tmp_path, src) == [(8, "P.go")]


def test_a_method_named_each_can_be_called(tmp_path):
    src = "struct S {\n  func each() {}\n  func go() {}\n  func f() {\n    each()\n    go()\n  }\n}\n"
    assert _swift_edges(tmp_path, src) == [(5, "S.each"), (6, "S.go")]


_BOX = ("struct T {\n  func go() {}\n}\nstruct Box<A, B> {\n  let first: A\n  let second: B\n"
        "  func get() -> B { return second }\n}\n")


def test_a_member_of_a_generic_type_takes_the_declared_type_argument(tmp_path):
    src = (_BOX + "struct H {\n  let h: Box<Int, T>\n  func f(p: Box<Int, T>) {\n    let l: Box<Int, T> = p\n"
           "    p.second.go()\n    l.second.go()\n    h.get().go()\n    p.first.go()\n  }\n}\n")
    assert [e for e in _swift_edges(tmp_path, src) if e[1] == "T.go"] == [(13, "T.go"), (14, "T.go"), (15, "T.go")]


def test_a_shadowing_local_drops_the_outer_type_argument(tmp_path):
    src = (_BOX + "func make() -> Box<Int, Int> { fatalError() }\n"
           "func f(p: Box<Int, T>) {\n  if true {\n    let p = make()\n    p.second.go()\n  }\n}\n")
    assert [e for e in _swift_edges(tmp_path, src) if e[1] == "T.go"] == []
