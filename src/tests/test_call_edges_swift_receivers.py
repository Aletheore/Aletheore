import pytest

from aletheore.call_edges import build_call_graph

A = "class A {\n  func go() {}\n  static let shared = A()\n}\n"

CASES = {
    "if let shorthand": "func f(a: A?) {\n if let a {\n a.go()\n }\n}",
    "guard let": "func f(a: A?) {\n guard let b = a else { return }\n b.go()\n}",
    "static property": "func f() {\n A.shared.go()\n}",
    "array subscript": "func f(l: [A]) {\n l[0].go()\n}",
    "first": "func f(l: [A]) {\n l.first?.go()\n}",
    "dictionary value": "func f(d: [String: A]) {\n d[\"a\"]?.go()\n}",
    "type alias": "typealias B = A\nfunc f(b: B) {\n b.go()\n}",
    "generic bound": "func f<T: A>(t: T) {\n t.go()\n}",
    "ternary": "func f(c: Bool) {\n let a = c ? A() : A()\n a.go()\n}",
    "nil coalescing": "func f(a: A?) {\n let x = a ?? A()\n x.go()\n}",
}


def _callees(tmp_path, body):
    (tmp_path / "a.swift").write_text(A + body + "\n")
    return {e.callee for e in build_call_graph(tmp_path, ["swift"]).edges}


@pytest.mark.parametrize("name", list(CASES))
def test_the_call_is_linked(tmp_path, name):
    assert "A.go" in _callees(tmp_path, CASES[name])


def test_an_unbounded_generic_is_not_linked(tmp_path):
    assert "A.go" not in _callees(tmp_path, "func f<T>(t: T) {\n t.go()\n}")


def test_a_ternary_of_two_types_is_not_linked(tmp_path):
    body = "class C {\n func go() {}\n}\nfunc f(x: Bool) {\n let a = x ? A() : C()\n a.go()\n}"
    assert not _callees(tmp_path, body) & {"A.go", "C.go"}
