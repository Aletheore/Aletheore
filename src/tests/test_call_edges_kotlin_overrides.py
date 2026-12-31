from pathlib import Path

from aletheore.call_edges import build_call_graph


def _graph(tmp_path: Path, files: dict[str, str]):
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return build_call_graph(tmp_path, ["kotlin"])


def _rows(g, caller=None):
    return sorted((e.caller, e.line, e.callee, e.confidence) for e in g.edges if caller is None or e.caller == caller)


def test_an_open_method_call_links_the_declaration_and_its_in_repo_override(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "open class Base {\n    open fun go() {}\n}\n"
                "class Impl : Base() {\n    override fun go() {}\n}\n"
                "fun use(b: Base) {\n    b.go()\n}\n",
    })
    assert _rows(g, "use") == [
        ("use", 8, "Base.go", "resolved"),
        ("use", 8, "Impl.go", "inferred"),
    ]


def test_an_abstract_interface_method_links_each_implementation(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "interface Runner {\n    fun go()\n    fun stop() {}\n}\n"
                "class One : Runner {\n    override fun go() {}\n    override fun stop() {}\n}\n"
                "class Two : Runner {\n    override fun go() {}\n}\n"
                "fun use(r: Runner) {\n    r.go()\n    r.stop()\n}\n",
    })
    assert _rows(g, "use") == [
        ("use", 13, "One.go", "inferred"),
        ("use", 13, "Runner.go", "resolved"),
        ("use", 13, "Two.go", "inferred"),
        ("use", 14, "One.stop", "inferred"),
        ("use", 14, "Runner.stop", "resolved"),
    ]


def test_a_subclass_typed_receiver_resolves_its_override_and_links_deeper_ones(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "open class Base {\n    open fun go() {}\n}\n"
                "open class Mid : Base() {\n    override fun go() {}\n}\n"
                "class Leaf : Mid() {\n    override fun go() {}\n}\n"
                "fun use(m: Mid) {\n    m.go()\n}\n",
    })
    assert _rows(g, "use") == [
        ("use", 11, "Leaf.go", "inferred"),
        ("use", 11, "Mid.go", "resolved"),
    ]


def test_a_subclass_typed_receiver_does_not_link_a_sibling_override(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "open class Base {\n    open fun go() {}\n}\n"
                "class Left : Base()\n"
                "class Right : Base() {\n    override fun go() {}\n}\n"
                "fun use(l: Left, b: Base) {\n    l.go()\n    b.go()\n}\n",
    })
    assert _rows(g, "use") == [
        ("use", 9, "Base.go", "resolved"),
        ("use", 10, "Base.go", "resolved"),
        ("use", 10, "Right.go", "inferred"),
    ]


def test_an_unqualified_call_inside_the_base_links_repository_overrides(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "open class Base {\n    open fun go() {}\n    fun relay() {\n        go()\n    }\n}\n"
                "class One : Base() {\n    override fun go() {}\n}\n"
                "class Two : Base() {\n    override fun go() {}\n}\n",
    })
    assert _rows(g, "Base.relay") == [
        ("Base.relay", 4, "Base.go", "resolved"),
        ("Base.relay", 4, "One.go", "inferred"),
        ("Base.relay", 4, "Two.go", "inferred"),
    ]


def test_final_override_is_a_target_but_a_final_method_adds_no_dispatch(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "open class Base {\n    open fun go() {}\n    fun closed() {}\n}\n"
                "class FinalImpl : Base() {\n    final override fun go() {}\n}\n"
                "class Other : Base() {\n    override fun go() {}\n}\n"
                "fun useBase(b: Base) {\n    b.go()\n    b.closed()\n}\n"
                "fun useFinal(f: FinalImpl) {\n    f.go()\n}\n",
    })
    assert _rows(g, "useBase") == [
        ("useBase", 12, "Base.go", "resolved"),
        ("useBase", 12, "FinalImpl.go", "inferred"),
        ("useBase", 12, "Other.go", "inferred"),
        ("useBase", 13, "Base.closed", "resolved"),
    ]
    assert _rows(g, "useFinal") == [("useFinal", 16, "FinalImpl.go", "resolved")]


def test_super_static_and_extension_calls_add_no_override_edges(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "open class Base {\n    open fun go() {}\n    companion object {\n        fun make(): Base = Base()\n    }\n}\n"
                "class Impl : Base() {\n    override fun go() {\n        super.go()\n    }\n}\n"
                "fun Base.extra() {}\n"
                "fun use(i: Impl, b: Base) {\n    i.go()\n    Base.make()\n    b.extra()\n}\n",
    })
    assert _rows(g, "Impl.go") == [("Impl.go", 9, "Base.go", "resolved")]
    assert _rows(g, "use") == [
        ("use", 14, "Impl.go", "resolved"),
        ("use", 15, "Base.make", "resolved"),
        ("use", 16, "extra", "resolved"),
    ]


def test_an_infix_override_links_the_subclass_override(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "open class A {\n    open infix fun join(o: A) {}\n}\n"
                "class B : A() {\n    override infix fun join(o: A) {}\n}\n"
                "fun use(x: A, y: A) {\n    x join y\n}\n",
    })
    assert _rows(g, "use") == [
        ("use", 8, "A.join", "resolved"),
        ("use", 8, "B.join", "inferred"),
    ]


def test_annotation_string_content_does_not_make_a_function_private(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "package p\n@Tag(\"private\")\nfun helper() {}\n",
        "B.kt": "package p\nfun use() {\n    helper()\n}\n",
    })
    assert _rows(g, "use") == [("use", 3, "helper", "resolved")]


def test_a_subclass_override_inherits_a_default_argument_from_its_base(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "open class Base {\n    open fun go(x: Int = 0) {}\n}\n"
                "class Impl : Base() {\n    override fun go(x: Int) {}\n}\n"
                "fun useImpl(i: Impl) {\n    i.go()\n}\n"
                "fun useBase(b: Base) {\n    b.go()\n}\n",
    })
    assert _rows(g, "useImpl") == [("useImpl", 8, "Impl.go", "resolved")]
    assert _rows(g, "useBase") == [
        ("useBase", 11, "Base.go", "resolved"),
        ("useBase", 11, "Impl.go", "inferred"),
    ]


def test_an_unoverridden_overload_keeps_the_call_ambiguous(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "open class Base {\n    open fun go(x: Int) {}\n    open fun go(x: String) {}\n}\n"
                "class Impl : Base() {\n    override fun go(x: String) {}\n}\n"
                "fun use(i: Impl) {\n    i.go(1)\n}\n",
    })
    assert _rows(g, "use") == []


def test_dispatch_follows_only_the_selected_overload_signature(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "interface I {\n    fun go(x: Int)\n}\n"
                "interface J {\n    fun go(x: String)\n}\n"
                "open class Mid : I, J {\n    override fun go(x: Int) {}\n    override fun go(x: String) {}\n}\n"
                "class Leaf : Mid() {\n    override fun go(x: String) {}\n}\n"
                "fun use(i: I) {\n    i.go(1)\n}\n",
    })
    assert _rows(g, "use") == [
        ("use", 15, "I.go", "resolved"),
        ("use", 15, "Mid.go", "inferred"),
    ]
