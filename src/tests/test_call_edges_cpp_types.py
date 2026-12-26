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
    graph = build_call_graph(tmp_path, ["cpp"])
    assert not graph.failed_languages
    return {e.callee for e in graph.edges}


@pytest.mark.parametrize("name", list(CASES))
def test_the_call_is_linked(tmp_path, name):
    source, callee = CASES[name]
    assert callee in _callees(tmp_path, source)


def test_a_lambda_parameter_of_another_type_hides_the_outer_variable(tmp_path):
    source = A + "void f(A a){auto l=[](int a){a.go();};}\n"
    assert _callees(tmp_path, source) == set()


TWO = "struct A{void go(){}};\nstruct B{void go(){}};\n"


def test_an_alias_in_one_file_does_not_retarget_another_files(tmp_path):
    (tmp_path / "a.cpp").write_text("struct A{void go(){}};\nusing R=A;\nvoid fa(R r){r.go();}\n")
    (tmp_path / "b.cpp").write_text("struct B{void go(){}};\nusing R=B;\nvoid fb(R r){r.go();}\n")
    edges = {(e.caller, e.callee) for e in build_call_graph(tmp_path, ["cpp"]).edges}
    assert edges == {("fa", "A::go"), ("fb", "B::go")}


def _lines(tmp_path, source):
    (tmp_path / "a.cpp").write_text(source)
    graph = build_call_graph(tmp_path, ["cpp"])
    assert not graph.failed_languages
    return {(e.caller, e.callee, e.callee_line) for e in graph.edges}


HELPERS = ("namespace a{int helper(){return 1;}}\n"
           "namespace outer{namespace a{int helper(){return 2;}}\n")


@pytest.mark.parametrize("source,expected", [
    (HELPERS + "using a::helper;\nint f(){return helper();}}\n", {("f", "helper", 2)}),
    ("namespace a{int helper(){return 1;}}\nnamespace x{int helper(){return 2;}}\n"
     "namespace hidden{namespace x=a;}\nint f(){return x::helper();}\n", {("f", "helper", 2)}),
    ("namespace a{int h(){return 1;}}\nnamespace b{int h(){return 2;}}\nnamespace first{using a::h;}\n"
     "namespace second{using namespace b;\nint f(){return h();}}\n", {("f", "h", 2)}),
    ("namespace a{int helper(int x){return 1;}}\nnamespace b{int helper(double x){return 2;}}\n"
     "using a::helper;\nusing b::helper;\nint f(){return helper(1);}\n", set()),
    ("namespace lib{int helper(){return 1;}}\nnamespace a=lib;\nnamespace b=a;\nint f(){return b::helper();}\n",
     {("f", "helper", 1)}),
    ("namespace lib{int helper(){return 1;}}\nnamespace a=lib;\nnamespace x{namespace lib{int helper(){return 2;}}\n"
     "int f(){return a::helper();}}\n", {("f", "helper", 1)}),
], ids=["relative using", "alias stays in its namespace", "using stays in its namespace",
        "two imported overloads", "chained alias", "alias target resolved where declared"])
def test_namespace_bindings(tmp_path, source, expected):
    assert _lines(tmp_path, source) == expected


@pytest.mark.parametrize("source", [
    TWO + "namespace custom{struct vector_base{};template<class T> struct vector{B& operator[](int){static B b;return b;}};}\n"
          "void f(custom::vector<A>& v){v[0].go();}\n",
    "#include <vector>\n" + TWO + "struct Buffer{B& operator[](int){static B b;return b;}};\n"
    "void f(std::vector<A>& v, Buffer& b){{Buffer& v = b; v[0].go();}}\n",
], ids=["custom vector", "shadowed by a local"])
def test_a_subscript_does_not_borrow_an_element_class(tmp_path, source):
    assert "A::go" not in _callees(tmp_path, source)


def test_a_repository_make_shared_keeps_its_own_return_type(tmp_path):
    source = TWO + "namespace app{template<class T> B make_shared(){return B();}}\n" \
                   "void f(){auto b = app::make_shared<A>(); b.go();}\n"
    assert "A::go" not in _callees(tmp_path, source)


def test_a_parenthesised_name_skips_the_macro_of_that_name(tmp_path):
    source = "int helper(int x);\n#define helper(x) ((x)+1)\nint helper(int x){return x;}\nint f(){return (helper)(1);}\n"
    assert "helper" in _callees(tmp_path, source)


def test_an_alias_of_a_nested_template_class_keeps_the_nested_name(tmp_path):
    source = ("template<class T> struct Outer{void go(){}\n struct Inner{void go(){}};\n};\n"
              "using R = Outer<int>::Inner;\nvoid f(R r){r.go();}\n")
    assert ("f", "A::go", 0) not in _lines(tmp_path, source)
    assert {line for _, _, line in _lines(tmp_path, source)} <= {2}


def test_an_alias_in_an_inner_namespace_hides_an_outer_class(tmp_path):
    source = TWO + "namespace ns{using A = B;\nvoid f(){A a; a.go();}}\n"
    assert _callees(tmp_path, source) == {"B::go"}


def test_an_alias_of_a_file_that_is_not_included_is_not_used(tmp_path):
    (tmp_path / "b.cpp").write_text("struct B{void go(){}};\nusing R=B;\n")
    assert _callees(tmp_path, "void f(){R r; r.go();}\n") == set()


def test_an_alias_from_an_included_header_is_used(tmp_path):
    (tmp_path / "b.h").write_text("struct B{void go(){}};\nusing R=B;\n")
    assert _callees(tmp_path, '#include "b.h"\nvoid f(){R r; r.go();}\n') == {"B::go"}


def test_a_long_chain_of_subscripts_is_typed_quickly(tmp_path):
    import time

    chain = "a" + ".next[0]" * 40
    source = "#include <vector>\nstruct A{std::vector<A> next; void go(){}};\nvoid f(A a){" + chain + ".go();}\n"
    start = time.monotonic()
    _callees(tmp_path, source)
    assert time.monotonic() - start < 10


@pytest.mark.parametrize("source", [
    "void f(std::vector<A>* v){v[0].clear();}\n",
    "struct H{std::vector<A>* v; void f(){v[0].clear();}};\n",
    "void f(){std::vector<A>* v = nullptr; v[0].clear();}\n",
], ids=["parameter", "field", "local"])
def test_indexing_a_pointer_to_a_vector_gives_a_vector(tmp_path, source):
    assert "A::clear" not in _callees(tmp_path, "#include <vector>\nstruct A{void clear(){}};\n" + source)


def test_a_lambda_capture_is_read_before_its_parameters_shadow_it(tmp_path):
    assert _callees(tmp_path, TWO + "void f(A a){auto l=[x=a.go()](B a){};}\n") == {"A::go"}


def test_an_imported_factory_is_not_the_standard_one(tmp_path):
    source = ("#include <memory>\n" + TWO + "namespace mylib{template<class T> B make_shared(){return B();}}\n"
              "using mylib::make_shared;\nvoid f(){auto b=make_shared<A>(); b.go();}\n")
    assert "A::go" not in _callees(tmp_path, source)


def test_a_cast_to_a_local_type_name_is_not_a_call(tmp_path):
    assert _callees(tmp_path, "int helper(int x){return x;}\nvoid f(){using helper=int; (helper)(1);}\n") == set()
