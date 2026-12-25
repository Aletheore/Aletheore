import pytest

from aletheore.call_edges import build_call_graph

A = "package p\nclass A {\n fun go() {}\n infix fun join(o: A) {}\n}\n"

CASES = {
    "not null": ("fun f(a: A?) {\n a!!.go()\n}", "A.go"),
    "index": ("fun f(l: List<A>) {\n l[0].go()\n}", "A.go"),
    "first": ("fun f(l: List<A>) {\n l.first().go()\n}", "A.go"),
    "with": ("fun f(a: A) {\n with(a) {\n go()\n }\n}", "A.go"),
    "type alias": ("typealias B = A\nfun f(b: B) {\n b.go()\n}", "A.go"),
    "generic bound": ("fun <T : A> f(t: T) {\n t.go()\n}", "A.go"),
    "infix": ("fun f(a: A, b: A) {\n a join b\n}", "A.join"),
}


def _callees(tmp_path, body):
    (tmp_path / "a.kt").write_text(A + body + "\n")
    graph = build_call_graph(tmp_path, ["kotlin"])
    assert not graph.failed_languages
    return {e.callee for e in graph.edges}


@pytest.mark.parametrize("name", list(CASES))
def test_the_call_is_linked(tmp_path, name):
    body, callee = CASES[name]
    assert callee in _callees(tmp_path, body)


def test_an_unbounded_type_parameter_is_not_linked(tmp_path):
    assert _callees(tmp_path, "fun <T> f(t: T) {\n t.go()\n}") == set()


def test_an_infix_call_on_an_unknown_value_is_not_linked(tmp_path):
    assert _callees(tmp_path, "fun f(a: Int) {\n a join a\n}") == set()


B = "class B {\n fun go() {}\n}\n"


@pytest.mark.parametrize("body,expected", [
    (B + "typealias T = A\nfun Any?.go() {}\nfun <T> f(t: T) {\n t.go()\n}", None),
    (B + "fun <A : B, T : A> f(t: T) {\n t.go()\n}", "B.go"),
    (B + "class List<T> {\n operator fun get(i: Int): B = B()\n}\nfun f(l: List<A>) {\n l[0].go()\n}", "B.go"),
    (B + "fun List<A>.first(i: Int): B = B()\nfun f(l: List<A>) {\n l.first(0).go()\n}", None),
], ids=["type parameter hides an alias", "bound is another type parameter", "repository get", "repository first"])
def test_the_element_or_parameter_type_is_not_guessed(tmp_path, body, expected):
    callees = _callees(tmp_path, body)
    assert "A.go" not in callees
    if expected:
        assert expected in callees


def test_a_repository_function_called_with_does_not_change_this(tmp_path):
    body = ("typealias Block = () -> Unit\nfun with(a: A, block: Block) {}\n"
            "class Outer {\n fun go() {}\n fun f(a: A) {\n with(a) {\n go()\n }\n }\n}")
    assert "A.go" not in _callees(tmp_path, body)


def test_a_private_infix_extension_of_another_file_is_not_the_target(tmp_path):
    (tmp_path / "b.kt").write_text("package p\nprivate infix fun A.to(o: A) {}\n")
    assert "to" not in _callees(tmp_path, "fun f(a: A, b: A) {\n a to b\n}")


B = "class B {\n fun go() {}\n}\n"


def test_a_function_type_parameter_does_not_outlive_the_function(tmp_path):
    callees = _callees(tmp_path, B + "fun <A : B> f() {}\nval x = A().go()")
    assert "A.go" in callees and "B.go" not in callees


def test_a_lambda_hint_stays_in_its_own_file(tmp_path):
    from aletheore.call_edges import build_call_graph

    head = "package p\nclass A { fun go() {} }\n"
    (tmp_path / "a.kt").write_text(head + "fun f(a: A) { with(a) { go() } }\n")
    offset = len(head + "fun f(a: A) { with(a) ")
    lead = "package q\nfun go() {}\nfun g() { val w = "
    (tmp_path / "b.kt").write_text("/*" + " " * (offset - len(lead) - 4) + "*/" + lead + "{ go() } }\n")
    edges = {(e.caller, e.callee) for e in build_call_graph(tmp_path, ["kotlin"]).edges}
    assert ("g", "A.go") not in edges


@pytest.mark.parametrize("body,wrong", [
    (B + "class Bag {\n operator fun get(i: Int): A = A()\n operator fun get(i: Int, j: Int): B = B()\n}\n"
     "fun f(bag: Bag) {\n bag[0, 0].go()\n}", "A.go"),
    ("class T {\n fun go() {}\n}\nclass Box<T>(val value: T) {\n operator fun get(i: Int): T = value\n}\n"
     "fun f(box: Box<Int>) {\n box[0].go()\n}", "T.go"),
    (B + "fun List<A>.sorted(i: Int): List<B> = listOf(B())\nfun f(l: List<A>) {\n l.sorted(0).first().go()\n}", "A.go"),
], ids=["two indices", "generic get", "replaced sorted"])
def test_an_uncertain_receiver_is_not_linked_to_the_wrong_class(tmp_path, body, wrong):
    assert wrong not in _callees(tmp_path, body)


@pytest.mark.parametrize("main,other,wrong", [
    ("fun f(l: List<A>) {\n l[0].x()\n}", "package p\nprivate fun A.x() {}\n", "x"),
    ("fun f(a: A, b: A) {\n a link b\n}", "package p.ext\nimport p.A\ninfix fun A.link(o: A) {}\n", "link"),
], ids=["private elsewhere", "not imported"])
def test_an_extension_the_file_cannot_name_is_not_called(tmp_path, main, other, wrong):
    (tmp_path / "b.kt").write_text(other)
    assert not any(c.endswith(wrong) for c in _callees(tmp_path, main))
