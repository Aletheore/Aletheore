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


def test_a_call_that_leaves_out_defaulted_function_parameters_resolves(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "fun greet(name: String, loud: Boolean = false, times: Int = 1) {}\n\nfun use() {\n    greet(\"a\")\n    greet(\"a\", true)\n}\n",
    })
    assert len([e for e in g.edges if e.callee == "greet"]) == 2


def test_a_bare_call_to_an_extension_function_on_the_implicit_receiver_resolves(tmp_path):
    g = _graph(tmp_path, {
        "Base.kt": "open class Base\n\nclass Child : Base() {\n    fun go() {\n        shout()\n    }\n    init {\n        shout()\n    }\n}\n\nfun Base.shout(force: Boolean = false) {}\n\nfun Base.relay() {\n    shout(true)\n}\n",
    })
    callers = {e.caller for e in g.edges if e.callee == "shout"}
    assert callers == {"Child.go", "Child.<init>", "relay"}


def test_a_member_function_beats_an_extension_function_of_the_same_name(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "class C {\n    fun same() {}\n    fun run() {\n        same()\n    }\n}\n\nfun C.same() {}\n",
    })
    assert {(e.callee, e.callee_line) for e in g.edges if e.caller == "C.run"} == {("C.same", 2)}


def test_several_constructors_of_one_class_that_fit_give_an_inferred_edge_to_the_class(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "class N {\n    constructor(a: String, vararg rest: String)\n    constructor(a: String, rest: List<String>)\n}\n\nfun make() {\n    N(\"a\", \"b\")\n}\n",
    })
    [edge] = [e for e in g.edges if e.callee == "N.<init>"]
    assert (edge.confidence, edge.callee_line) == ("inferred", 1)


def test_a_private_top_level_function_in_another_file_is_not_a_candidate(tmp_path):
    g = _graph(tmp_path, {
        "a/Pub.kt": "package a\n\nfun split(name: String): String = name\n",
        "a/Hidden.kt": "package a\n\nprivate fun split(name: String): String = name\n",
        "a/Use.kt": "package a\n\nfun use() {\n    split(\"x\")\n}\n",
    })
    assert {e.callee_file for e in g.edges if e.callee == "split"} == {"a/Pub.kt"}


def test_a_constructor_on_the_line_after_the_class_name_keeps_the_class_body_together(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "class Spec\nprivate constructor(val a: Int) {\n    fun helper() {}\n    fun run() {\n        helper()\n    }\n}\n",
    })
    assert ("Spec.run", "Spec.helper") in _pairs(g)


_HOLDER = """class Opt {
    fun go() {}
}

class Holder(val opts: List<Opt>) {
%s
}
"""


def _holder_callers(tmp_path, body: str, callee: str) -> list[str]:
    g = _graph(tmp_path, {"A.kt": _HOLDER % body})
    return sorted(e.caller for e in g.edges if e.callee == callee)


def test_a_lambda_over_a_collection_property_types_its_element(tmp_path):
    body = "  fun a() { opts.forEach { it.go() } }\n  fun b(xs: Set<Opt>) { xs.filter { true }.map { x -> x.go() } }\n  fun c() { opts.forEachIndexed { i, o -> o.go() } }"
    assert _holder_callers(tmp_path, body, "Opt.go") == ["Holder.a", "Holder.b", "Holder.c"]


def test_a_for_loop_variable_takes_the_element_type_of_the_collection(tmp_path):
    assert _holder_callers(tmp_path, "  fun a() { for (o in opts) { o.go() } }", "Opt.go") == ["Holder.a"]


def test_smart_casts_casts_and_catch_variables_type_their_receiver(tmp_path):
    body = (
        "  fun a(v: Any) { if (v is Opt) { v.go() } }\n"
        "  fun b(v: Any) { when (v) { is Opt -> v.go(); else -> {} } }\n"
        "  fun c(v: Any) { (v as Opt).go(); val z = v as? Opt; z?.go() }\n"
        "  fun d() { try { } catch (e: Opt) { e.go() } }\n"
        "  fun e(o: Opt?) { o?.let { it.go() }; o.apply { go() } }"
    )
    assert _holder_callers(tmp_path, body, "Opt.go") == ["Holder.a", "Holder.b", "Holder.c", "Holder.c", "Holder.d", "Holder.e", "Holder.e"]


def test_a_smart_cast_does_not_leak_out_of_its_branch(tmp_path):
    body = "  fun a(v: Any) { if (v is Opt) { } else { v.go() } }\n  fun b(v: Any) { if (v is Opt) { }\n    v.go() }"
    assert _holder_callers(tmp_path, body, "Opt.go") == []


def test_trailing_lambda_after_arguments_and_extension_function_receivers(tmp_path):
    from aletheore.call_edges import build_call_graph
    (tmp_path / "a.kt").write_text(
        "object P {\n    fun main(command: Core, f: () -> Unit) { }\n}\n"
        "class Loc {\n    fun meta(): String = \"I\"\n}\n"
        "class Ctx {\n    val localization: Loc = Loc()\n}\n"
        "class Core {\n    fun run() {\n        P.main(this) { helper() }\n    }\n    fun helper() { }\n}\n"
        "fun Ctx.ext() = localization.meta()\n"
    )
    g = build_call_graph(tmp_path, ["kotlin"])
    got = {(e.caller, e.callee) for e in g.edges}
    assert ("Core.run", "P.main") in got and ("Core.run", "Core.helper") in got
    assert ("ext", "Loc.meta") in got


def test_calls_in_property_setters_getters_and_delegates_are_edges(tmp_path):
    from aletheore.call_edges import build_call_graph
    (tmp_path / "a.kt").write_text(
        "fun check(n: String) {\n}\nobject Cfg {\n    var level: Int = 1\n        set(value) {\n            field = value\n            check(\"a\")\n        }\n"
        "    val z: Int by lazy { helper() }\n    fun helper(): Int = 1\n}\n"
    )
    g = build_call_graph(tmp_path, ["kotlin"])
    assert {(e.callee, e.line) for e in g.edges} >= {("check", 7), ("Cfg.helper", 9)}


def test_super_calls_supertype_constructors_and_negated_receivers(tmp_path):
    from aletheore.call_edges import build_call_graph
    (tmp_path / "a.kt").write_text(
        "class TagMap(val m: Map<String, String>)\n"
        "abstract class TypeName(val nullable: Boolean, val tags: TagMap) {\n    override fun hashCode(): Int {\n        return 1\n    }\n    fun same(o: TypeName?): Boolean {\n        return true\n    }\n}\n"
        "class ClassName(val n: String, tags: Map<String, String>) : TypeName(false, TagMap(tags)) {\n"
        "    override fun hashCode(): Int {\n        return super.hashCode()\n    }\n"
        "    fun eq(o: TypeName) {\n        if (!o.same(this)) return\n    }\n}\n"
    )
    g = build_call_graph(tmp_path, ["kotlin"])
    got = {(e.caller, e.callee) for e in g.edges}
    assert ("ClassName.<init>", "TypeName.<init>") in got and ("ClassName.<init>", "TagMap.<init>") in got
    assert ("ClassName.hashCode", "TypeName.hashCode") in got and ("ClassName.eq", "TypeName.same") in got


def test_negated_super_call_and_library_receiver_extension_fallback(tmp_path):
    from aletheore.call_edges import build_call_graph
    (tmp_path / "a.kt").write_text(
        "abstract class T {\n    open fun eqg(o: Any?): Boolean {\n        return true\n    }\n}\n"
        "fun List<T>.deepEq(o: List<T>?): Boolean {\n    return true\n}\n"
        "class W : T() {\n    var xs: List<T> = listOf()\n    override fun eqg(o: Any?): Boolean {\n"
        "        if (!super.eqg(o)) return false\n        if (!xs.deepEq(null)) return false\n        return true\n    }\n}\n"
    )
    g = build_call_graph(tmp_path, ["kotlin"])
    got = {(e.callee, e.confidence) for e in g.edges}
    assert ("T.eqg", "resolved") in got and ("deepEq", "inferred") in got


def test_a_return_type_written_right_after_the_parameter_list_types_a_chained_call(tmp_path):
    g = _graph(tmp_path, {
        "p/Spec.kt": "package p\n\nclass Spec {\n  class Builder {\n    fun build(): Spec = Spec()\n  }\n  fun inst(): Builder = Builder()\n}\n",
        "p/Use.kt": "package p\n\nfun use(sp: Spec) {\n  sp.inst().build()\n}\n",
    })
    assert ("use", "Builder.build") in {(e.caller, e.callee) for e in g.edges}


def test_a_primary_constructor_on_its_own_line_is_named_at_that_line(tmp_path):
    g = _graph(tmp_path, {
        "p/Name.kt": "package p\n\nclass Name\nprivate constructor(\n  val a: String,\n)\n",
        "p/Use.kt": "package p\n\nfun use() {\n  Name(\"a\")\n}\n",
    })
    assert [(e.callee, e.callee_line) for e in g.edges if e.caller == "use"] == [("Name.<init>", 4)]


_GO = "class T {\n  fun go() {}\n}\n"


def _go_lines(tmp_path, body: str) -> list[int]:
    g = _graph(tmp_path, {"A.kt": _GO + body})
    return sorted(e.line for e in g.edges if e.callee.endswith(".go"))


def test_a_class_type_parameter_with_a_bound_types_its_receiver(tmp_path):
    body = "class H<V : T>(val v: V) {\n  fun f() {\n    v.go()\n  }\n}\n"
    assert _go_lines(tmp_path, body) == [6]


def test_a_class_type_parameter_without_a_bound_is_not_a_class_of_the_same_name(tmp_path):
    body = "class H<T>(val v: T) {\n  fun f() {\n    v.go()\n  }\n}\n"
    assert _go_lines(tmp_path, body) == []


def test_a_lazy_property_takes_the_type_its_lambda_returns(tmp_path):
    body = ("fun make(): T = T()\n"
            "class H {\n  val a by lazy { T() }\n  val b by lazy<T> { TODO() }\n  val c by lazy {\n    println()\n    make()\n  }\n"
            "  fun f() {\n    a.go()\n    b.go()\n    c.go()\n  }\n}\n")
    assert _go_lines(tmp_path, body) == [13, 14, 15]


def test_a_repository_function_named_lazy_does_not_type_the_property(tmp_path):
    body = "class U\nfun lazy(f: () -> T): Lazy<U> = TODO()\nclass H {\n  val a by lazy { T() }\n  fun f() {\n    a.go()\n  }\n}\n"
    assert _go_lines(tmp_path, body) == []


def test_members_of_a_delegated_interface_are_found_on_the_delegating_class(tmp_path):
    src = ("interface I {\n  fun go()\n}\nclass D(r: I) : I by r\nfun f(d: D) {\n  d.go()\n}\n")
    g = _graph(tmp_path, {"A.kt": src})
    assert [(e.line, e.callee) for e in g.edges if e.line == 6] == [(6, "I.go")]


_BOX = "class Box<A, B>(val first: A, val second: B) {\n  val kept: B = second\n  fun get(): B = second\n}\n"


def test_a_member_of_a_generic_class_takes_the_declared_type_argument(tmp_path):
    body = (_BOX + "class H(val h: Box<Int, T>) {\n  fun f(p: Box<Int, T>) {\n    val l: Box<Int, T> = p\n"
            "    p.second.go()\n    l.kept.go()\n    h.get().go()\n    p.first.go()\n  }\n}\n")
    assert _go_lines(tmp_path, body) == [11, 12, 13]


def test_a_shadowing_local_drops_the_outer_type_argument(tmp_path):
    body = _BOX + "fun make(): Box<Int, Int> = TODO()\nfun f(p: Box<Int, T>) {\n  run {\n    val p = make()\n    p.second.go()\n  }\n}\n"
    assert _go_lines(tmp_path, body) == []
