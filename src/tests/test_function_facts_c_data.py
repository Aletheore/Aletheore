"""C and C++: enums with their values, #define constants and constant tables."""
from __future__ import annotations

from aletheore.function_facts import datamodel
from aletheore.function_facts.spec import spec_for

SRC = """#define JQ_MAX 10
#define NAME "jq"
#define lower_case 5
enum { JQ_OK = 0, JQ_OK_NULL_KIND = -1, JQ_ERROR_SYSTEM = 2 };
typedef enum { RED, GREEN = 5 } color_t;
static const char *names[] = { "a", "b" };
struct opt { const char *name; int v; } opts[] = { {"x", 1}, {"y", 2} };
int f(void) { int local[2] = {1, 2}; return local[0]; }
"""


def _types(rel: str, source: str):
    return datamodel.extract_types(rel, source.encode(), spec_for(rel))


def test_c_enums_defines_and_tables():
    got = {t.name: t for t in _types("src/main.c", SRC)}
    anon = next(t for t in got.values() if t.kind == "enum" and t.name.startswith("enum@"))
    assert {f.name: f.default for f in anon.fields} == {"JQ_OK": "0", "JQ_OK_NULL_KIND": "-1", "JQ_ERROR_SYSTEM": "2"}
    assert {f.name: f.default for f in got["color_t"].fields} == {"RED": None, "GREEN": "5"}
    assert {f.name: f.default for f in got["#define constants"].fields} == {"JQ_MAX": "10", "NAME": '"jq"'}
    assert {f.name: f.default for f in got["names"].fields} == {"names[0]": '"a"', "names[1]": '"b"'}
    assert got["opts"].fields[0].default == '{"x", 1}'
    assert "local" not in got                       # a table inside a function body is not file-scope data


def test_cpp_enum_inside_a_namespace_and_a_conditional_block():
    src = "namespace fmt {\n#ifdef X\nenum class Align { left, right = 3 };\n#endif\n}\n"
    (t,) = _types("include/fmt/base.hpp", src)
    assert t.name == "Align" and {f.name: f.default for f in t.fields} == {"left": None, "right": "3"}
