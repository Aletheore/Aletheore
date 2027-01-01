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
    graph = build_call_graph(tmp_path, ["swift"])
    assert not graph.failed_languages
    return {e.callee for e in graph.edges}


@pytest.mark.parametrize("name", list(CASES))
def test_the_call_is_linked(tmp_path, name):
    assert "A.go" in _callees(tmp_path, CASES[name])


def test_an_unbounded_generic_is_not_linked(tmp_path):
    assert "A.go" not in _callees(tmp_path, "func f<T>(t: T) {\n t.go()\n}")


def test_a_ternary_of_two_types_is_not_linked(tmp_path):
    body = "class C {\n func go() {}\n}\nfunc f(x: Bool) {\n let a = x ? A() : C()\n a.go()\n}"
    assert not _callees(tmp_path, body) & {"A.go", "C.go"}


C = "class C {\n func go() {}\n}\n"


@pytest.mark.parametrize("body", [
    "func f(c: Bool) {\n let x = c ? A() : makeSomething()\n x.go()\n}",
    "func f() {\n let x = makeSomething() ?? A()\n x.go()\n}",
    C + "func f(d: [String: A]) {\n if true {\n let d: [C] = [C()]\n d[0].go()\n }\n}",
], ids=["ternary with an unknown branch", "coalescing an unknown value", "shadowed collection"])
def test_a_type_that_is_not_certain_is_not_linked(tmp_path, body):
    assert "A.go" not in _callees(tmp_path, body)


def test_each_guard_binding_takes_its_own_value(tmp_path):
    body = C + "func f(a: A?, c: C?) {\n guard let b = a, let d = c else { return }\n b.go()\n}"
    callees = _callees(tmp_path, body)
    assert "A.go" in callees and "C.go" not in callees


def test_a_guard_else_block_keeps_its_names_to_itself(tmp_path):
    body = C + "func f(a: A, o: Int?) {\n guard let n = o else {\n let a = C()\n return\n }\n a.go()\n}"
    callees = _callees(tmp_path, body)
    assert "A.go" in callees and "C.go" not in callees


def test_two_files_aliases_that_disagree_are_not_followed(tmp_path):
    (tmp_path / "b.swift").write_text(C + "private typealias R = C\n")
    assert "A.go" not in _callees(tmp_path, "private typealias R = A\nfunc f(r: R) {\n r.go()\n}")


def test_an_alias_target_is_read_at_the_top_level(tmp_path):
    body = ("typealias B = A\nclass Outer {\n class A {\n func go() {}\n }\n"
            " func f(b: B) {\n b.go()\n }\n}")
    assert "A.go" in _callees(tmp_path, body)
    edges = build_call_graph(tmp_path, ["swift"]).edges
    assert [e.callee_line for e in edges if e.callee == "A.go"] == [2]   # the top-level A, not Outer.A


def test_a_nested_alias_hides_the_top_level_one(tmp_path):
    body = C + "typealias R = A\nclass Outer {\n typealias R = C\n func f(r: R) {\n r.go()\n }\n}"
    assert "A.go" not in _callees(tmp_path, body)


def test_an_implicit_property_is_not_read_as_a_type(tmp_path):
    body = C + "struct Holder {\n var A: [Int]\n func f() {\n A.shared.go()\n }\n}"
    assert "A.go" not in _callees(tmp_path, body)


def test_a_slice_is_not_one_element(tmp_path):
    body = "extension ArraySlice {\n func go() {}\n}\nfunc f(l: [A]) {\n l[0..<1].go()\n}"
    assert "A.go" not in _callees(tmp_path, body)
