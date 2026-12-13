from aletheore.scanner.py_calls import resolve_calls

MODULES = {"app/util.py": {"path": "app/util.py"}, "app/web/views.py": {"path": "app/web/views.py"},
           "app/models.py": {"path": "app/models.py"}, "app/__init__.py": {"path": "app/__init__.py"}}


def calls(source, path="app/web/views.py", modules=MODULES, sources=None):
    return resolve_calls(path, source, modules, sources or {})


def by_line(result):
    return {c["line"]: c for c in result}


def test_resolves_direct_call_to_imported_function():
    src = "from app.util import clean\n\n\ndef index(x):\n    return clean(x)\n"
    util = {"app/util.py": "def clean(v):\n    return v\n"}
    (call,) = calls(src, sources=util)
    assert call["caller"] == "index" and call["callee"] == "app/util.py::clean" and call["resolved"] is True and call["line"] == 5


def test_resolves_relative_import_and_module_attribute_call():
    src = "from .. import util\nfrom ..models import Thing\n\n\ndef a():\n    util.clean(1)\n    Thing()\n"
    sources = {"app/util.py": "def clean(v):\n    pass\n", "app/models.py": "class Thing:\n    def __init__(self):\n        pass\n"}
    got = {c["line"]: c["callee"] for c in calls(src, sources=sources)}
    assert got == {6: "app/util.py::clean", 7: "app/models.py::Thing.__init__"}


def test_method_call_on_self_resolved_within_class():
    src = "class V:\n    def a(self):\n        return self.b()\n\n    def b(self):\n        return 1\n"
    (call,) = calls(src)
    assert call["caller"] == "V.a" and call["callee"] == "app/web/views.py::V.b" and call["resolved"]


def test_unresolvable_call_listed_as_unresolved_not_dropped():
    src = "def a(obj, cb):\n    obj.run()\n    cb()\n    mystery()\n"
    result = calls(src)
    assert len(result) == 3 and not any(c["resolved"] for c in result)
    assert {c["reason"] for c in result} >= {"receiver type unknown", "name not defined in this file or imported"}


def test_builtins_and_syntax_errors_are_quiet():
    assert calls("def a(x):\n    return len(x) + int(x)\n") == []
    assert calls("def broken(:\n") == []


def test_local_function_and_module_level_caller():
    src = "def helper():\n    pass\n\nhelper()\n\n\ndef run():\n    helper()\n"
    got = {(c["caller"], c["callee"]) for c in calls(src)}
    assert got == {("<module>", "app/web/views.py::helper"), ("run", "app/web/views.py::helper")}


def test_inherited_method_found_through_same_file_and_imported_base():
    sources = {"app/models.py": "class Base:\n    def save(self):\n        pass\n\n    def clean(self):\n        pass\n"}
    src = ("from app.models import Base\n\n\nclass Mid(Base):\n    def clean(self):\n        pass\n\n\n"
           "class Leaf(Mid):\n    def go(self):\n        self.save()\n        self.clean()\n        self.missing()\n")
    got = {c["line"]: (c["callee"], c["reason"]) for c in calls(src, sources=sources)}
    assert got[11][0] == "app/models.py::Base.save"
    assert got[12][0] == "app/web/views.py::Mid.clean"
    assert got[13][0] is None


def test_inheritance_cycle_does_not_hang():
    src = "class A(B):\n    def f(self):\n        self.g()\n\n\nclass B(A):\n    pass\n"
    assert calls(src)[0]["callee"] is None


def test_import_resolves_through_a_src_layout_source_root():
    mods = {"src/app/util.py": {"path": "src/app/util.py"}, "src/app/web/views.py": {"path": "src/app/web/views.py"}}
    src = "from app.util import clean\n\n\ndef index(x):\n    return clean(x)\n"
    (call,) = resolve_calls("src/app/web/views.py", src, mods, {"src/app/util.py": "def clean(v):\n    return v\n"})
    assert call["callee"] == "src/app/util.py::clean"


def test_suffix_match_that_is_ambiguous_is_not_guessed():
    mods = {"a/pkg/util.py": {}, "b/pkg/util.py": {}, "main.py": {}}
    (call,) = resolve_calls("main.py", "from pkg.util import clean\n\n\ndef f():\n    clean()\n", mods,
                            {"a/pkg/util.py": "def clean():\n    pass\n", "b/pkg/util.py": "def clean():\n    pass\n"})
    assert call["callee"] is None
