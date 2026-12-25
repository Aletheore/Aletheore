import pytest

from aletheore.call_edges import build_call_graph

A = "struct A{void go(){}};\n"
LIB = "namespace lib{int helper(){return 1;}}\n"

CASES = {
    "parenthesised name": ("int helper(){return 1;}\nint f(){return (helper)();}\n", "helper"),
    "namespace alias": (LIB + "namespace l = lib;\nint f(){return l::helper();}\n", "helper"),
    "using declaration": (LIB + "using lib::helper;\nint f(){return helper();}\n", "helper"),
    "make_shared": ("#include <memory>\n" + A + "void f(){auto p = std::make_shared<A>(); p->go();}\n", "A::go"),
    "make_unique": ("#include <memory>\n" + A + "void f(){auto p = std::make_unique<A>(); p->go();}\n", "A::go"),
    "static_cast": (A + "void f(void* p){static_cast<A*>(p)->go();}\n", "A::go"),
    "vector index": ("#include <vector>\n" + A + "void f(std::vector<A>& v){v[0].go();}\n", "A::go"),
    "lambda parameter": (A + "void f(){auto l=[](A a){a.go();};}\n", "A::go"),
    "type alias": (A + "using B = A;\nvoid f(B b){b.go();}\n", "A::go"),
    "typedef": (A + "typedef A B;\nvoid f(B b){b.go();}\n", "A::go"),
}


def _callees(tmp_path, source):
    (tmp_path / "a.cpp").write_text(source)
    return {e.callee for e in build_call_graph(tmp_path, ["cpp"]).edges}


@pytest.mark.parametrize("name", list(CASES))
def test_the_call_is_linked(tmp_path, name):
    source, callee = CASES[name]
    assert callee in _callees(tmp_path, source)


def test_a_lambda_parameter_of_another_type_hides_the_outer_variable(tmp_path):
    source = A + "void f(A a){auto l=[](int a){a.go();};}\n"
    assert _callees(tmp_path, source) == set()
