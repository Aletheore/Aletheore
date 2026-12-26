from pathlib import Path

from aletheore.call_edges import build_call_graph


def _graph(tmp_path: Path, lang: str, files: dict[str, str]):
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return build_call_graph(tmp_path, [lang])


def _pairs(g):
    return {(e.caller, e.callee, e.callee_file) for e in g.edges}


def test_c_calls_resolve_to_static_then_unique_global_definitions(tmp_path):
    g = _graph(tmp_path, "c", {
        "a.c": "static int helper(int x) { return x; }\nint api(void) { return helper(1); }\n",
        "b.c": "int api(void);\nstatic int helper(int x) { return x + 1; }\nint use(void) { return api() + helper(2); }\n",
    })
    pairs = _pairs(g)
    assert ("api", "helper", "a.c") in pairs
    assert ("use", "api", "a.c") in pairs and ("use", "helper", "b.c") in pairs


def test_c_function_pointers_macros_and_conditional_definitions_are_not_linked(tmp_path):
    g = _graph(tmp_path, "c", {
        "a.c": "#define MAC(x) real(x)\nint real(int x) { return x; }\nint f(int (*real2)(int)) { return real2(1) + MAC(2); }\n"
               "#ifdef X\nstatic int g(void) { return 1; }\n#else\nstatic int g(void) { return 2; }\n#endif\nint h(void) { return g(); }\n",
    })
    # a function-pointer call and a conditionally defined function are not linked; the macro call is, through its body
    assert not any(e.caller == "h" for e in g.edges)
    assert [(e.callee, e.confidence) for e in g.edges if e.caller == "f"] == [("real", "inferred")]


def test_cpp_methods_namespaces_and_declared_receivers(tmp_path):
    g = _graph(tmp_path, "cpp", {
        "a.cpp": (
            "namespace n {\nint helper(int a) { return a; }\nclass Foo {\n public:\n  int bar(int x) const;\n  int inl() { return bar(1) + helper(2); }\n};\n"
            "int Foo::bar(int x) const { return x; }\n}\n"
            "int run(n::Foo& f, n::Foo* p) { return f.bar(1) + p->bar(2) + n::helper(3); }\n"
        ),
    })
    pairs = {(e.caller, e.callee) for e in g.edges}
    assert ("Foo::inl", "Foo::bar") in pairs and ("Foo::inl", "helper") in pairs
    assert ("run", "Foo::bar") in pairs and ("run", "helper") in pairs


def test_cpp_overloads_with_the_same_arity_are_left_unresolved(tmp_path):
    g = _graph(tmp_path, "cpp", {
        "a.cpp": "void put(int a) {}\nvoid put(const char* s) {}\nvoid run() { put(1); }\n",
    })
    assert not g.edges


def test_c_include_cycle_does_not_hide_a_static_helper_from_its_includer(tmp_path):
    """a.h and b.h include each other and b.h also includes c.h, which holds a static helper. 1_user.c enters the
    cycle through b.h first; 2_user.c includes only a.h and must still reach c.h through the cycle, so the call binds
    to c.h's static helper and not to the one non-static definition of the same name elsewhere."""
    g = _graph(tmp_path, "c", {
        "a.h": '#include "b.h"\n',
        "b.h": '#include "a.h"\n#include "c.h"\n',
        "c.h": "static int helper(int x) { return x; }\n",
        "1_user.c": '#include "b.h"\nint first(void) { return helper(0); }\n',
        "2_user.c": '#include "a.h"\nint second(void) { return helper(1); }\n',
        "other.c": "int helper(int x) { return x + 1; }\n",
    })
    pairs = _pairs(g)
    assert ("second", "helper", "c.h") in pairs
    assert ("second", "helper", "other.c") not in pairs


def test_a_macro_the_repository_defines_as_decoration_does_not_hide_a_cpp_definition(tmp_path):
    g = _graph(tmp_path, "cpp", {
        "App.hpp": "#pragma once\n#define APP_INLINE inline\n#define APP_NODISCARD [[nodiscard]]\nclass App {\n public:\n  APP_NODISCARD App *par() noexcept;\n  bool remove_option(int o);\n  void foo();\n};\n",
        "App_inl.hpp": "APP_INLINE void App::foo() {\n  remove_option(1);\n  par();\n}\nAPP_INLINE bool App::remove_option(int o) { return true; }\nAPP_INLINE App *App::par() noexcept { return this; }\n",
    })
    assert {(e.caller, e.callee) for e in g.edges} == {("App::foo", "App::remove_option"), ("App::foo", "App::par")}


def test_a_c_export_macro_defined_two_ways_is_still_decoration(tmp_path):
    g = _graph(tmp_path, "c", {
        "zconf.h": "#ifdef WIN\n#  define ZEXPORT WINAPI\n#else\n#  define ZEXPORT\n#endif\n#define ZEXTERN extern\n",
        "z.h": "ZEXTERN int ZEXPORT helper(int x);\n",
        "z.c": "int ZEXPORT helper(int x) {\n    return x;\n}\n",
        "use.c": "int run(void) {\n    return helper(1);\n}\n",
    })
    assert {(e.caller, e.callee, e.callee_file) for e in g.edges} == {("run", "helper", "z.c")}


def test_a_macro_with_a_real_value_is_not_blanked(tmp_path):
    g = _graph(tmp_path, "c", {
        "a.c": "#define LIMIT 10\nint cap(int x) {\n    return x;\n}\nint run(void) {\n    return cap(LIMIT);\n}\n",
    })
    assert {(e.caller, e.callee) for e in g.edges} == {("run", "cap")}


def test_a_preprocessor_conditional_in_the_middle_of_an_expression_keeps_the_function(tmp_path):
    g = _graph(tmp_path, "c", {
        "a.c": "int helper(int x) {\n    return x;\n}\nint run(int w) {\n    int status =\n#ifdef GZIP\n        w == 2 ? 3 :\n#endif\n        4;\n    return helper(status);\n}\n",
    })
    assert {(e.caller, e.callee) for e in g.edges} == {("run", "helper")}


def test_cpp_function_like_macro_calls_link_to_the_functions_in_the_body(tmp_path):
    g = _graph(tmp_path, "cpp", {"a.cpp": "#define MAC(x) real(x)\nint real(int x) { return x; }\nint f() { return MAC(2); }\n"})
    assert [(e.caller, e.callee, e.confidence) for e in g.edges] == [("f", "real", "inferred")]


def test_cpp_smart_pointer_params_range_for_and_local_lambdas(tmp_path):
    src = (
        "#include <memory>\n#include <vector>\n"
        "struct D { int hash() const { return 1; } };\n"
        "int f(std::shared_ptr<D> d, std::vector<D>& vs) {\n"
        "  auto is_space = [](int x) -> bool { return true; };\n"
        "  if (is_space(3)) {}\n"
        "  d->hash();\n"
        "  for (auto& kv : vs) { kv.hash(); }\n"
        "  return 0;\n}\n"
    )
    g = _graph(tmp_path, "cpp", {"a.cpp": src})
    assert sorted((e.callee, e.line) for e in g.edges) == [("D::hash", 7), ("D::hash", 8), ("is_space", 6)]


def test_cpp_namespace_qualified_static_call_and_out_of_line_defs_in_earlier_file(tmp_path):
    g = _graph(tmp_path, "cpp", {
        "a-inl.h": "#include \"b.h\"\nnamespace sp { namespace d {\nR &R::instance() { static R r; return r; }\nvoid R::sd() {}\n} }\n",
        "b.h": "namespace sp { namespace d {\nclass R { public: static R &instance(); void sd(); };\n} }\n",
        "m.cpp": "#include \"b.h\"\nnamespace sp { void s() { d::R::instance().sd(); } }\n",
    })
    assert sorted((e.callee, e.callee_file, e.callee_line) for e in g.edges) == [("R::instance", "a-inl.h", 3), ("R::sd", "a-inl.h", 4)]


def test_find_calls_matches_cpp_and_rust_scope_qualified_symbols(tmp_path):
    from aletheore.call_edges.query import find_calls

    ev = {
        "repository": {
            "call_graph": {
                "checked": True,
                "truncated": False,
                "files": ["main.cpp", "server.cpp"],
                "edges": [[0, "App::run", 10, 1, "Server::start", 4, 0]],
            }
        }
    }
    res_callee = find_calls(tmp_path, "server.cpp", "start", ev)
    assert res_callee["total_callers"] == 1
    assert res_callee["callers"][0]["callee"] == "Server::start"

    res_caller = find_calls(tmp_path, "main.cpp", "run", ev)
    assert res_caller["total_callees"] == 1
    assert res_caller["callees"][0]["caller"] == "App::run"


def _cpp_edges_at(tmp_path, source: str, line: int) -> list[str]:
    (tmp_path / "a.cpp").write_text(source)
    g = build_call_graph(tmp_path, ["cpp"])
    return [e.callee for e in g.edges if e.line == line]


_NS = "namespace n {\nstruct S {};\nvoid use(const S&) {}\nvoid take(S*) {}\n}\n"


def test_an_unqualified_call_finds_a_function_in_its_argument_namespace(tmp_path):
    src = _NS + "void f(n::S s) {\n  use(s);\n  take(&s);\n}\n"
    assert _cpp_edges_at(tmp_path, src, 7) == ["use"]
    assert _cpp_edges_at(tmp_path, src, 8) == ["take"]


def test_a_function_found_by_ordinary_lookup_is_not_replaced_by_the_argument_namespace(tmp_path):
    src = _NS + "void use(int) {}\nvoid f(n::S s) {\n  use(s);\n}\n"
    assert _cpp_edges_at(tmp_path, src, 8) == ["use"]
    g = build_call_graph(tmp_path, ["cpp"])
    assert [e.callee_line for e in g.edges if e.line == 8] == [6]


def test_argument_namespaces_that_both_offer_the_name_link_to_neither(tmp_path):
    src = ("namespace a {\nstruct A {};\nvoid mix(A, int) {}\n}\nnamespace b {\nstruct B {};\nvoid mix(int, B) {}\n}\n"
           "void f(a::A x, b::B y) {\n  mix(x, y);\n}\n")
    assert _cpp_edges_at(tmp_path, src, 10) == []
