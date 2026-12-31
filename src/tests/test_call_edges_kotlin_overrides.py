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


def test_parameter_identities_resolve_across_packages_and_imports(tmp_path):
    g = _graph(tmp_path, {
        "p/Value.kt": "package p\nclass Value {}\n",
        "p/Base.kt": "package p\nopen class Base {\n    open fun go(v: p.Value) {}\n}\n",
        "q/Impl.kt": "package q\nimport p.Base\nimport p.Value\n"
                     "class Impl : Base() {\n    override fun go(v: Value) {}\n}\n",
        "q/Use.kt": "package q\nimport p.Base\nimport p.Value\n"
                    "fun useBase(b: Base, v: Value) {\n    b.go(v)\n}\n"
                    "fun useImpl(i: Impl, v: Value) {\n    i.go(v)\n}\n",
    })
    assert _rows(g, "useBase") == [
        ("useBase", 5, "Base.go", "resolved"),
        ("useBase", 5, "Impl.go", "inferred"),
    ]
    assert _rows(g, "useImpl") == [("useImpl", 8, "Impl.go", "resolved")]


def test_an_ambiguous_descendant_adds_no_override_edge(tmp_path):
    g = _graph(tmp_path, {
        "Base.kt": "package p\nopen class Base {\n    open fun go() {}\n}\n"
                   "fun use(b: Base) {\n    b.go()\n}\n",
        "android/Impl.kt": "package p\nclass Impl : Base() {\n    override fun go() {}\n}\n",
        "ios/Impl.kt": "package p\nclass Impl : Base() {\n    override fun go() {}\n}\n",
    })
    assert _rows(g, "use") == [("use", 6, "Base.go", "resolved")]


def test_generic_supertype_arguments_substitute_in_override_dispatch(tmp_path):
    g = _graph(tmp_path, {
        "Repo.kt": "package p\nclass User {}\ninterface Repo<T> {\n    fun save(x: T)\n}\n"
                   "class UserRepo : Repo<User>() {\n    override fun save(x: User) {}\n}\n"
                   "fun viaBase(r: Repo<User>, u: User) {\n    r.save(u)\n}\n"
                   "fun viaImpl(r: UserRepo, u: User) {\n    r.save(u)\n}\n",
    })
    assert _rows(g, "viaBase") == [
        ("viaBase", 10, "Repo.save", "resolved"),
        ("viaBase", 10, "UserRepo.save", "inferred"),
    ]
    assert _rows(g, "viaImpl") == [("viaImpl", 13, "UserRepo.save", "resolved")]


def test_generic_type_arguments_carry_through_an_intermediate_supertype(tmp_path):
    g = _graph(tmp_path, {
        "Repo.kt": "package p\nclass User {}\ninterface Repo<T> {\n    fun save(x: T)\n}\n"
                   "open class Mid<U> : Repo<U> {\n    override fun save(x: U) {}\n}\n"
                   "class UserRepo : Mid<User>() {\n    override fun save(x: User) {}\n}\n"
                   "fun viaBase(r: Repo<User>, u: User) {\n    r.save(u)\n}\n"
                   "fun viaMid(r: Mid<User>, u: User) {\n    r.save(u)\n}\n",
    })
    assert _rows(g, "viaBase") == [
        ("viaBase", 13, "Mid.save", "inferred"),
        ("viaBase", 13, "Repo.save", "resolved"),
        ("viaBase", 13, "UserRepo.save", "inferred"),
    ]
    assert _rows(g, "viaMid") == [
        ("viaMid", 16, "Mid.save", "resolved"),
        ("viaMid", 16, "UserRepo.save", "inferred"),
    ]


def test_a_method_type_parameter_shadows_a_class_type_parameter(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "package p\nclass Value {}\ninterface Base<T> {\n    fun <T> go(x: T)\n}\n"
                "class Impl : Base<Value>() {\n    override fun <T> go(x: T) {}\n}\n"
                "fun useBase(b: Base<Value>, v: Int) {\n    b.go(v)\n}\n"
                "fun useImpl(i: Impl, v: Int) {\n    i.go(v)\n}\n",
    })
    assert _rows(g, "useBase") == [
        ("useBase", 10, "Base.go", "resolved"),
        ("useBase", 10, "Impl.go", "inferred"),
    ]
    assert _rows(g, "useImpl") == [("useImpl", 13, "Impl.go", "resolved")]


def test_override_targets_are_filtered_by_receiver_type_arguments(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "package p\nclass User {}\nclass Order {}\ninterface Repo<T> {\n    fun save(x: T)\n}\n"
                "class UserRepo : Repo<User>() {\n    override fun save(x: User) {}\n}\n"
                "class OrderRepo : Repo<Order>() {\n    override fun save(x: Order) {}\n}\n"
                "fun use(r: Repo<User>, u: User) {\n    r.save(u)\n}\n"
                "fun useOrder(r: Repo<Order>, o: Order) {\n    r.save(o)\n}\n",
    })
    assert _rows(g, "use") == [
        ("use", 14, "Repo.save", "resolved"),
        ("use", 14, "UserRepo.save", "inferred"),
    ]
    assert _rows(g, "useOrder") == [
        ("useOrder", 17, "OrderRepo.save", "inferred"),
        ("useOrder", 17, "Repo.save", "resolved"),
    ]


def test_generic_type_alias_receiver_arguments_are_expanded(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "package p\nclass User {}\nclass Order {}\ninterface Repo<A, B> {\n    fun go()\n}\n"
                "typealias Swapped<X, Y> = Repo<Y, X>\n"
                "class Good : Repo<Order, User> {\n    override fun go() {}\n}\n"
                "class Bad : Repo<User, Order> {\n    override fun go() {}\n}\n"
                "fun use(r: Swapped<User, Order>) {\n    r.go()\n}\n",
    })
    assert _rows(g, "use") == [
        ("use", 15, "Good.go", "inferred"),
        ("use", 15, "Repo.go", "resolved"),
    ]


def test_declaration_variance_allows_compatible_specializations(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "package p\nopen class Animal {}\nclass Dog : Animal()\nclass Toy {}\n"
                "interface Producer<out T> {\n    fun go()\n}\n"
                "class DogRepo : Producer<Dog> {\n    override fun go() {}\n}\n"
                "class ToyRepo : Producer<Toy> {\n    override fun go() {}\n}\n"
                "fun useOut(r: Producer<Animal>) {\n    r.go()\n}\n"
                "open class Base {}\nopen class Mid : Base()\nclass Leaf : Mid()\n"
                "interface Consumer<in T> {\n    fun put(x: T)\n}\n"
                "class BaseSink : Consumer<Base> {\n    override fun put(x: Base) {}\n}\n"
                "class LeafSink : Consumer<Leaf> {\n    override fun put(x: Leaf) {}\n}\n"
                "fun useIn(s: Consumer<Mid>, m: Mid) {\n    s.put(m)\n}\n",
    })
    assert _rows(g, "useOut") == [
        ("useOut", 15, "DogRepo.go", "inferred"),
        ("useOut", 15, "Producer.go", "resolved"),
    ]
    assert _rows(g, "useIn") == [
        ("useIn", 30, "BaseSink.put", "inferred"),
        ("useIn", 30, "Consumer.put", "resolved"),
    ]


def test_use_site_out_projection_allows_subtype_specializations(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "package p\nopen class User {}\nclass Dog : User()\nclass Order {}\n"
                "interface Repo<T> {\n    fun go()\n}\n"
                "class DogRepo : Repo<Dog> {\n    override fun go() {}\n}\n"
                "class OrderRepo : Repo<Order> {\n    override fun go() {}\n}\n"
                "fun use(r: Repo<out User>) {\n    r.go()\n}\n",
    })
    assert _rows(g, "use") == [
        ("use", 15, "DogRepo.go", "inferred"),
        ("use", 15, "Repo.go", "resolved"),
    ]


def test_generic_argument_split_keeps_function_arrow_out_of_angle_depth(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "package p\nclass User {}\nclass Order {}\ninterface Repo<A, B> {\n    fun go()\n}\n"
                "class Good : Repo<() -> User, Order> {\n    override fun go() {}\n}\n"
                "class Bad : Repo<() -> Order, User> {\n    override fun go() {}\n}\n"
                "fun use(r: Repo<() -> User, Order>) {\n    r.go()\n}\n",
    })
    assert _rows(g, "use") == [
        ("use", 14, "Good.go", "inferred"),
        ("use", 14, "Repo.go", "resolved"),
    ]


def test_recursive_type_alias_does_not_abort_kotlin_extraction(tmp_path):
    g = _graph(tmp_path, {
        "Loop.kt": "package p\ntypealias Loop = Loop\nopen class Base {\n    open fun go(x: Loop) {}\n}\n"
                   "class Impl : Base() {\n    override fun go(x: Loop) {}\n}\n"
                   "fun use(b: Base, l: Loop) {\n    b.go(l)\n}\n",
        "Unrelated.kt": "package p\nfun helper() {}\nfun unrelated() {\n    helper()\n}\n",
    })
    assert g.failed_languages == []
    rows = _rows(g)
    assert ("use", 10, "Base.go", "resolved") in rows
    assert ("use", 10, "Impl.go", "inferred") in rows
    assert ("unrelated", 4, "helper", "resolved") in rows


def test_class_type_parameter_takes_precedence_over_a_same_named_alias(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "package p\nclass Value {}\nclass Other {}\ntypealias T = Value\n"
                "open class Base<T> {\n    open fun go(x: T) {}\n}\n"
                "class Impl : Base<Other>() {\n    override fun go(x: Other) {}\n}\n"
                "fun useBase(b: Base<Other>, o: Other) {\n    b.go(o)\n}\n"
                "fun useImpl(i: Impl, o: Other) {\n    i.go(o)\n}\n",
    })
    assert _rows(g, "useBase") == [
        ("useBase", 12, "Base.go", "resolved"),
        ("useBase", 12, "Impl.go", "inferred"),
    ]
    assert _rows(g, "useImpl") == [("useImpl", 15, "Impl.go", "resolved")]


def test_alias_parameter_takes_precedence_over_a_same_named_alias(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "package p\nclass Value {}\nclass Other {}\ntypealias X = Value\n"
                "interface Repo<A> {\n    fun send(x: A)\n}\n"
                "typealias Wrap<X> = Repo<X>\n"
                "class WrapImpl : Wrap<Other> {\n    override fun send(x: Other) {}\n}\n"
                "fun useWrap(r: Wrap<Other>, o: Other) {\n    r.send(o)\n}\n",
    })
    assert _rows(g, "useWrap") == [
        ("useWrap", 13, "Repo.send", "resolved"),
        ("useWrap", 13, "WrapImpl.send", "inferred"),
    ]


def test_inheritance_aliases_are_expanded_before_specialization_compare(tmp_path):
    g = _graph(tmp_path, {
        "A.kt": "package p\nclass User {}\nclass Order {}\ntypealias Swapped<X, Y> = Repo<Y, X>\n"
                "interface Repo<A, B> {\n    fun go()\n}\n"
                "class Good : Swapped<User, Order> {\n    override fun go() {}\n}\n"
                "class Bad : Swapped<Order, User> {\n    override fun go() {}\n}\n"
                "fun use(r: Swapped<User, Order>) {\n    r.go()\n}\n",
    })
    assert _rows(g, "use") == [
        ("use", 15, "Good.go", "inferred"),
        ("use", 15, "Repo.go", "resolved"),
    ]
