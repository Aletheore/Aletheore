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
