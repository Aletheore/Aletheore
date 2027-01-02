"""A call inside a branch says which branch, so a reader does not take a guarded call for an unconditional one."""
from aletheore.function_facts.engine import extract_file
from aletheore.function_facts.spec import spec_for


def _calls(path: str, src: str) -> dict[str, str]:
    fn = extract_file(path, src.encode(), spec_for(path)).functions[0]
    return {c.callee_text: c.when for c in fn.calls}


def test_csharp_call_under_a_null_check_is_marked():
    got = _calls("a.cs", "class A { void H() { var f = Get(); if (f != null) { Remove(f); } else { Log(); } Save(); } }")
    assert got["Remove"] == "if f != null"
    assert got["Log"] == "else of if f != null"
    assert got["Save"] == ""
    assert got["Get"] == ""


def test_go_call_under_a_condition_is_marked():
    got = _calls("a.go", "package a\nfunc H(x *T) {\n\tif x != nil {\n\t\tx.Close()\n\t}\n\tdone()\n}\n")
    assert got["x.Close"] == "if x != nil"
    assert got["done"] == ""


def test_a_call_in_the_condition_itself_is_not_marked():
    got = _calls("a.py", "def h(x):\n    if check(x):\n        run(x)\n")
    assert got["check"] == ""
    assert got["run"] == "if check(x)"
