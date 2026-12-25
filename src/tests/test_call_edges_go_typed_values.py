import pytest

from aletheore.call_edges import build_call_graph

TYPES = "package p\ntype A struct{}\nfunc (a *A) Go() {}\n"

CASES = {
    "channel receive": "func f(c chan *A) {\n x := <-c\n x.Go()\n}",
    "type switch": "func f(v any) {\n switch x := v.(type) {\n case *A:\n  x.Go()\n }\n}",
    "defined slice": "type L []*A\nfunc f(l L) {\n for _, x := range l {\n  x.Go()\n }\n}",
    "func field result": "type B struct{ mk func() *A }\nfunc f(b B) {\n b.mk().Go()\n}",
}


def _callees(tmp_path, body):
    (tmp_path / "go.mod").write_text("module m\n")
    (tmp_path / "types.go").write_text(TYPES)
    (tmp_path / "a.go").write_text("package p\n" + body + "\n")
    return {e.callee for e in build_call_graph(tmp_path, ["go"]).edges}


@pytest.mark.parametrize("name", list(CASES))
def test_the_call_is_linked(tmp_path, name):
    assert any(c.endswith("Go") for c in _callees(tmp_path, CASES[name]))


def test_a_type_switch_case_with_two_types_is_not_linked(tmp_path):
    body = "type C struct{}\nfunc f(v any) {\n switch x := v.(type) {\n case *A, *C:\n  x.Go()\n }\n}"
    assert not any(c.endswith("Go") for c in _callees(tmp_path, body))


B = "type B struct{}\nfunc (b *B) Go() {}\n"


def test_a_collection_type_declared_twice_is_not_followed(tmp_path):
    (tmp_path / "one.go").write_text("package p\ntype L []*A\n")
    body = B + "type L []*B\nfunc f(l L) {\n for _, x := range l {\n  x.Go()\n }\n}"
    assert not any(c.endswith("Go") for c in _callees(tmp_path, body))


def test_an_inner_variable_hides_the_outer_channels_element(tmp_path):
    body = B + "func g() chan *B { return nil }\nfunc f(c chan *A) {\n {\n  c := g()\n  x := <-c\n  x.Go()\n }\n}"
    assert "A.Go" not in _callees(tmp_path, body)


def test_an_inner_type_switch_does_not_rebind_the_outer_name(tmp_path):
    body = B + ("func f(v any, w any) {\n switch x := v.(type) {\n case *B:\n  switch w.(type) {\n  case *A:\n"
                "   x.Go()\n  }\n }\n}")
    assert _callees(tmp_path, body) == {"B.Go"}
