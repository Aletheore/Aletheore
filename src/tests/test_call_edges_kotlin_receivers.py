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
    return {e.callee for e in build_call_graph(tmp_path, ["kotlin"]).edges}


@pytest.mark.parametrize("name", list(CASES))
def test_the_call_is_linked(tmp_path, name):
    body, callee = CASES[name]
    assert callee in _callees(tmp_path, body)


def test_an_unbounded_type_parameter_is_not_linked(tmp_path):
    assert _callees(tmp_path, "fun <T> f(t: T) {\n t.go()\n}") == set()


def test_an_infix_call_on_an_unknown_value_is_not_linked(tmp_path):
    assert _callees(tmp_path, "fun f(a: Int) {\n a join a\n}") == set()
