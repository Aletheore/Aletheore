"""Every condition is a fact, whatever the branch does, and formatting alone never changes one. Keyed reads and deletes are facts too."""
import pytest

from aletheore.function_facts.conditions import normal_form
from aletheore.function_facts.engine import extract_file, parse
from aletheore.function_facts.model import FileFacts, file_from_dict, file_to_dict
from aletheore.function_facts.redact import redact_facts
from aletheore.function_facts.spec import spec_for
from tests.test_function_facts_settings import WRAP, _fn

LANGUAGES = list(WRAP)


def _normal(code: str, path: str = "a.py") -> str:
    source = code.encode()
    node = parse(path, source, spec_for(path)).named_children[0]
    return normal_form(node, source)


def _conditions(path: str, code: str) -> list[tuple[str, str]]:
    return [(c.form, c.text) for c in _fn(path, code).conditions]


def _accesses(path: str, code: str) -> list[tuple[str, str]]:
    return [(a.mode, a.target) for a in _fn(path, code).accesses]


@pytest.mark.parametrize("a,b", [
    ("err!=None", "err  !=  None"), ("(x)", "x"), ("((x))", "x"), ("'a' == b", '"a" == b'), ("f(a, b,)", "f(a, b)"), ("f(\n  a,\n  b,\n)", "f(a, b)"),
    ("(a and  # why\n b)", "a and b"), ("x not  in y", "x not in y"),
])
def test_formatting_does_not_change_the_normal_form(a, b):
    assert _normal(a) == _normal(b)


@pytest.mark.parametrize("a,b", [
    ("x > 1", "x >= 1"), ("a and b", "a or b"), ("not x", "x"), ('"a b"', '"ab"'), ('"a  b"', '"a b"'), ("a - b", "b - a"), ("x in (1,)", "x in (1)"),
    ("(a) or (b)", "a) or (b"), ('"# x"', '""'),
])
def test_a_different_condition_stays_different(a, b):
    assert _normal(a) != _normal(b)


def test_quotes_are_kept_where_they_change_the_value():
    assert _normal("'$x';", "a.php") != _normal('"$x";', "a.php")
    assert _normal("a == b", "a.js") != _normal("a === b", "a.js")


# (an `if` that leaves, one that does not, a loop)
IFS = {
    "a.py": ("if a > 1:\n        return\n    if b > 2:\n        g()", "while c > 3:\n        g()"),
    "a.js": ("if (a > 1) { return; } if (b > 2) { g(); }", "while (c > 3) { g(); }"),
    "a.ts": ("if (a > 1) { return; } if (b > 2) { g(); }", "while (c > 3) { g(); }"),
    "A.java": ("if (a > 1) { return; } if (b > 2) { g(); }", "while (c > 3) { g(); }"),
    "a.kt": ("if (a > 1) { return }\n  if (b > 2) { g() }", "while (c > 3) { g() }"),
    "a.cs": ("if (a > 1) { return; } if (b > 2) { G(); }", "while (c > 3) { G(); }"),
    "a.go": ("if a > 1 { return }\n\tif b > 2 { g() }", "for c > 3 { g() }"),
    "a.rs": ("if a > 1 { return; } if b > 2 { g(); }", "while c > 3 { g(); }"),
    "a.php": ("if ($a > 1) { return; } if ($b > 2) { g(); }", "while ($c > 3) { g(); }"),
    "a.rb": ("return if a > 1\n  if b > 2\n    g()\n  end", "while c > 3\n    g()\n  end"),
    "a.swift": ("if a > 1 { return }\n  if b > 2 { g() }", "while c > 3 { g() }"),
    "a.c": ("if (a > 1) { return; } if (b > 2) { g(); }", "while (c > 3) { g(); }"),
    "a.cpp": ("if (a > 1) { return; } if (b > 2) { g(); }", "while (c > 3) { g(); }"),
}


@pytest.mark.parametrize("path", LANGUAGES)
def test_every_if_is_recorded_and_the_ones_that_leave_are_marked(path):
    fn = _fn(path, IFS[path][0])
    assert [(c.form, c.text.replace("$", ""), c.exits) for c in fn.conditions] == [("if", "a > 1", True), ("if", "b > 2", False)]
    assert [g.condition.replace("$", "") for g in fn.guards] == ["a > 1"]


@pytest.mark.parametrize("path", LANGUAGES)
def test_a_loop_condition_is_recorded(path):
    assert [(f, t.replace("$", "")) for f, t in _conditions(path, IFS[path][1])] == [("loop", "c > 3")]


@pytest.mark.parametrize("path,code,want", [
    ("a.py", "for i in xs: pass", "i in xs"), ("a.js", "for (const q of xs) {}", "const q of xs"), ("A.java", "for (int q : xs) {}", "int q : xs"),
    ("a.kt", "for (q in xs) {}", "q in xs"), ("a.cs", "foreach (var q in xs) {}", "var q in xs"), ("a.go", "for _, q := range xs { }", "_, q := range xs"),
    ("a.rs", "for q in xs {}", "q in xs"), ("a.php", "foreach ($xs as $q) {}", "$xs as $q"), ("a.rb", "for q in xs do g() end", "q in xs"),
    ("a.swift", "for q in xs where q > 1 { g() }", "q in xs where q > 1"), ("a.cpp", "for (auto &q : xs) {}", "auto &q : xs"),
    ("a.c", "for (int i = 0; i < 3; i++) {}", "i < 3"), ("a.js", "for (let i = 0; i < 3; i++) {}", "i < 3"), ("a.go", "for i := 0; i < 3; i++ { }", "i < 3"),
    ("a.cs", "do {} while (c);", "c"), ("a.swift", "repeat { g() } while c", "c"), ("a.kt", "do { g() } while (c)", "c"),
])
def test_other_loops(path, code, want):
    assert _conditions(path, code) == [("loop", want)]


@pytest.mark.parametrize("path,code", [("a.go", "for { g() }"), ("a.js", "for (;;) {}"), ("a.c", "for (;;) {}"), ("a.rs", "loop { g(); }")])
def test_an_endless_loop_has_no_condition(path, code):
    assert _conditions(path, code) == []


@pytest.mark.parametrize("path,code,want", [
    ("a.py", "x = 1 if c > 1 else 2", "c > 1"), ("a.js", "x = c > 1 ? 1 : 2;", "c > 1"), ("A.java", "x = c > 1 ? 1 : 2;", "c > 1"), ("a.cs", "x = c > 1 ? 1 : 2;", "c > 1"),
    ("a.php", "$x = $c > 1 ? 1 : 2;", "$c > 1"), ("a.rb", "x = c > 1 ? 1 : 2", "c > 1"), ("a.swift", "x = c > 1 ? 1 : 2", "c > 1"), ("a.c", "x = c > 1 ? 1 : 2;", "c > 1"),
])
def test_a_ternary(path, code, want):
    assert _conditions(path, code) == [("ternary", want)]


@pytest.mark.parametrize("path,code,want", [
    ("a.py", "match v:\n        case 1 if z:\n            g()\n        case _:\n            h()", ["v", "1 if z", "_"]),
    ("a.js", "switch (v) { case 1: g(); break; default: h(); }", ["v", "1", "default"]),
    ("A.java", "switch (v) { case 1: g(); break; default: h(); }", ["v", "1", "default"]),
    ("A.java", "int s = switch (v) { case 1 -> 2; default -> 3; };", ["v", "1", "default"]),
    ("a.kt", "when (v) {\n    1 -> g()\n    else -> h()\n  }", ["v", "1", "else"]),
    ("a.kt", "when {\n    a > 1 -> g()\n  }", ["a > 1"]),
    ("a.cs", "switch (v) { case 1: G(); break; default: H(); break; }", ["v", "1", "default"]),
    ("a.cs", "var s = v switch { 1 => 2, _ => 3 };", ["v", "1", "_"]),
    ("a.go", "switch v {\n\tcase 1:\n\t\tg()\n\tdefault:\n\t\th()\n\t}", ["v", "1", "default"]),
    ("a.go", "switch {\n\tcase a > 1:\n\t\tg()\n\t}", ["a > 1"]),
    ("a.go", "select {\n\tcase <-ch:\n\t\tg()\n\t}", ["<-ch"]),
    ("a.rs", "match v { 1 if z => g(), _ => h() }", ["v", "1 if z", "_"]),
    ("a.php", "switch ($v) { case 1: g(); break; default: h(); }", ["$v", "1", "default"]),
    ("a.php", "$s = match($v) { 1 => 2, default => 3 };", ["$v", "1", "default"]),
    ("a.rb", "case v\n  when 1 then g()\n  else h()\n  end", ["v", "1"]),
    ("a.swift", "switch v {\n  case 1: g()\n  default: h()\n  }", ["v", "1", "default"]),
    ("a.c", "switch (v) { case 1: g(); break; default: h(); }", ["v", "1", "default"]),
])
def test_a_switch_gives_its_subject_and_each_case(path, code, want):
    got = _conditions(path, code)
    assert [t for _, t in got] == want and {f for f, _ in got} <= {"switch", "case"}


@pytest.mark.parametrize("path,code,want", [
    ("a.rb", "g() unless a", ("if", "not (a)")), ("a.rb", "until a\n    g()\n  end", ("loop", "not (a)")), ("a.swift", "guard a else { return }", ("if", "not (a)")),
    ("a.swift", "if let q = o, q > 1 { g() }", ("if", "let q = o, q > 1")), ("a.rs", "if let Some(v) = o { g(); }", ("if", "let Some(v) = o")),
    ("a.rs", "let Some(v) = o else { return; };", ("if", "not (Some(v) = o)")), ("a.cpp", "if (auto v = g(); v > 1) {}", ("if", "auto v = g(); v > 1")),
    ("a.py", "y = [q for q in xs if q > 1]", ("if", "q > 1")), ("a.js", "a > 1 && g();", ("if", "a > 1")), ("a.js", "a || g();", ("if", "not (a)")),
    ("a.cs", "try { G(); } catch (E e) when (e.X) { H(); }", ("if", "e.X")),
])
def test_other_ways_to_write_a_condition(path, code, want):
    assert want in _conditions(path, code)


def test_a_long_condition_keeps_a_hash_so_a_change_past_the_cut_shows():
    long = " or ".join(f"name_{i} > {i}" for i in range(40))
    (a,), (b,) = (_fn("a.py", f"if {c}:\n        g()").conditions for c in (long, long[:-1] + "7"))
    assert a.sha and a.sha != b.sha and a.text == b.text and len(a.text) <= 160 and len(a.normal) <= 160


def test_a_condition_never_holds_a_credential():
    for path, code in (("a.py", 'if password == "hunter2hunter2":\n        g()'), ("a.js", 'if (h === "AKIAIOSFODNN7EXAMPLQ" ' + "&& aaaaaaaa " * 20 + ") { g(); }")):
        stored = repr(_fn(path, code).conditions)
        assert "hunter2" not in stored and "AKIAIOSFO" not in stored


@pytest.mark.parametrize("path,code,target", [
    ("a.py", 'g(d["k"])', 'd["k"]'), ("a.js", 'g(d["k"]);', 'd["k"]'), ("a.ts", 'g(d?.["k"]);', 'd?.["k"]'), ("A.java", "g(d[k]);", "d[k]"), ("a.kt", 'g(d["k"])', 'd["k"]'),
    ("a.cs", 'G(d["k"]);', 'd["k"]'), ("a.go", 'g(d["k"])', 'd["k"]'), ("a.rs", 'g(d["k"]);', 'd["k"]'), ("a.php", 'g($d["k"]);', '$d["k"]'), ("a.rb", 'g(d["k"])', 'd["k"]'),
    ("a.swift", 'g(d["k"])', 'd["k"]'), ("a.c", "g(d[k]);", "d[k]"), ("a.cpp", 'g(d["k"]);', 'd["k"]'), ("a.py", 'g(d["k"][0])', 'd["k"][0]'),
])
def test_a_keyed_read(path, code, target):
    assert _accesses(path, code) == [("key_read", target)]


@pytest.mark.parametrize("path,code", [
    ("a.py", 'd["k"] = 1'), ("a.js", 'd["k"] = 1;'), ("a.ts", 'd["k"] = 1;'), ("A.java", "d[k] = 1;"), ("a.kt", 'd["k"] = 1'), ("a.cs", 'd["k"] = 1;'), ("a.go", 'd["k"] = 1'),
    ("a.rs", 'd["k"] = 1;'), ("a.php", '$d["k"] = 1;'), ("a.rb", 'd["k"] = 1'), ("a.swift", 'd["k"] = 1'), ("a.c", "d[k] = 1;"), ("a.cpp", 'd["k"] = 1;'),
])
def test_a_keyed_write_is_a_setting_not_a_read(path, code):
    fn = _fn(path, code)
    assert not fn.accesses and [s.key for s in fn.settings] in (["k"], ['k'])


@pytest.mark.parametrize("path,code,want", [
    ("a.py", 'del d["k"], x.y', [("delete", 'd["k"]'), ("delete", "x.y")]), ("a.js", 'delete d["k"];', [("delete", 'd["k"]')]), ("a.ts", "delete x.y;", [("delete", "x.y")]),
    ("a.php", 'unset($d["k"], $x->y);', [("delete", '$d["k"]'), ("delete", "$x->y")]), ("a.cpp", "delete p;", [("delete", "p")]), ("a.py", "del x", []),
])
def test_a_delete(path, code, want):
    assert _accesses(path, code) == want


def test_conditions_and_accesses_survive_storage():
    facts = redact_facts(extract_file("a.py", b'def f():\n    if a:\n        g(d["k"])\n', spec_for("a.py")))
    assert isinstance(facts, FileFacts) and facts.functions[0].conditions and facts.functions[0].accesses
    assert file_from_dict(file_to_dict(facts)) == facts


def test_what_the_caps_drop_is_counted():
    fn = _fn("a.py", "\n    ".join(f"if a{i}: g(d[{i}])" for i in range(130)))
    assert len(fn.conditions) == 120 and dict(fn.omitted)["conditions"] == 10 and dict(fn.omitted)["accesses"] == 10


@pytest.mark.parametrize("code,want", [
    ("foreach ($xs as $x): go($x); endforeach;", "$xs as $x"), ("while ($a): go(); endwhile;", "$a"), ("for ($i = 0; $i < 3; $i++): go(); endfor;", "$i < 3"), ("if ($a): go(); endif;", "$a"),
    ("foreach ($xs as $x) go($x);", "$xs as $x"),
])
def test_php_loops_without_braces_have_conditions_too(code, want):
    facts = extract_file("a.php", f"<?php function f() {{ {code} }}".encode(), spec_for("a.php"))
    assert [c.text for fn in facts.functions for c in fn.conditions] == [want]
    assert [c.context[0].kind for fn in facts.functions for c in fn.calls if c.callee_text == "go"] == ["if" if code.startswith("if") else "loop"]


def test_a_line_continuation_is_formatting():
    def normal(source):
        [fn] = [f for f in extract_file("a.py", source.encode(), spec_for("a.py")).functions if f.qualified_name == "f"]
        return [c.normal for c in fn.conditions if c.form == "if"]
    assert normal("def f():\n    if a and \\\n        b:\n        g()\n") == normal("def f():\n    if (a and\n        b):\n        g()\n") == ["a and b"]


def test_a_php_namespace_separator_is_not_a_line_continuation():
    facts = extract_file("a.php", b"<?php function f($r) { foreach (\\App\\Rule::all() as $r) { g(); } }", spec_for("a.php"))
    assert [c.text for fn in facts.functions for c in fn.conditions] == ["\\App\\Rule::all() as $r"]
