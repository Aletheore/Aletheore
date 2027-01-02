"""Two versions of a fact compare equal exactly when their code is the same: formatting never shows, and nothing that was cut is lost."""
import pytest

from aletheore.function_facts.engine import extract_file
from aletheore.function_facts.model import compared, file_from_dict, file_to_dict
from aletheore.function_facts.redact import redact_facts
from aletheore.function_facts.spec import spec_for
from tests.test_function_facts_settings import _fn


def _compared(path: str, code: str) -> list:
    return [compared(fn) for fn in redact_facts(extract_file(path, code.encode(), spec_for(path))).functions]


def _parts(path: str, code: str) -> dict:
    return compared(_fn(path, code))


SAME = [
    # what a formatter does to Python
    ("a.py", "def f(a, b=1): return g(a, b)", "def f(\n    a,\n    b=1,\n):\n    return g(\n        a,\n        b,\n    )"),
    ("a.py", "def f():\n    x = 'a' + g['k']\n    del d['k']", 'def f():\n    x = "a" + g["k"]\n    del d["k"]'),
    ("a.py", "def f():\n    g('it\\'s', 'say \"x\"')", 'def f():\n    g("it\'s", "say \\"x\\"")'),
    ("a.py", "def f():\n    g(b'a', F'{x}', u'c')", 'def f():\n    g(b"a", f"{x}", "c")'),
    ("a.py", "def f():\n    raise E('a' 'b')", 'def f():\n    raise E(\n        "a"\n        "b"\n    )'),
    ("a.py", "def f():\n    g('a' 'b')", 'def f():\n    g("ab")'),
    ("a.py", "def f():\n    g(f'a {x} b', f'c')", 'def f():\n    g(\n        f"a {x}"\n        " b",\n        "c",\n    )'),
    ("a.py", "def f():\n    g(f'{x} \"y\"' ' {')", 'def f():\n    g(f"{x} \\"y\\" {{")'),
    ("a.py", "def f():\n    with a.lock as x: g()", "def f():\n    with (\n        a.lock  # why\n    ) as x:\n        g()"),
    ("a.js", "function f() { return `a ${g('b', 1)} c` }", 'function f() { return `a ${g(\n  "b",\n  1,\n)} c`; }'),
    ("a.ts", "function f<T extends A>(a: T, b: X | Y) { g(b) }", "function f<\n  T extends A,\n>(\n  a: T,\n  b:\n    | X\n    | Y,\n) { g(b); }"),
    ("a.py", "def f():\n    return f'a {g(1,2)} b' f'{c:>4}'", 'def f():\n    return (\n        f"a {g(1, 2)} b"\n        f"{c:>4}"\n    )'),
    ("a.js", "function f(x) { switch (x) { case 'd':\n ;(a).b = 1\n break } }", 'function f(x) { switch (x) { case "d":\n a.b = 1; break; } }'),
    ("a.js", "function f() { q.a('" + "x" * 90 + "', () => { h('y') }).b({ k: 1 }) }", 'function f() {\n  q\n    .a("' + "x" * 90 + '", () => {\n      h("y");\n    })\n    .b({ k: 1 });\n}'),
    ("a.py", "def f():\n    return a and not (b or c == d)", "def f():\n    return (\n        a\n        and not (b or (c == d))\n    )"),
    ("a.js", "function f() { return a === 'b' && c === 'd' }", 'function f() {\n  return (\n    a === "b" &&\n    c === "d"\n  );\n}'),
    ("A.java", "class A { void f(Function<A, B> g) { g.apply(1); } }", "class A { void f(Function<\n A,\n B> g) { g\n .apply(1); } }"),
    ("a.py", "def f():\n    return a and b", "def f():\n    return (\n        a\n        and b\n    )"),
    ("a.py", "def f():\n    if a and (b): g()\n    if x in (y): g()", "def f():\n    if a and b:\n        g()\n    if x in y:\n        g()"),
    ("a.py", "def f():\n    for (k, v) in x: g()\n    return (a, b)", "def f():\n    for k, v in x:\n        g()\n    return a, b"),
    ("a.py", "def f():\n    a = b.c(1).d(2)", "def f():\n    a = (\n        b\n        .c(1)  # why\n        .d(2)\n    )"),
    ("a.py", "@d(1,2)\ndef f(): pass", "@d(\n    1,\n    2,\n)\ndef f():\n    pass"),
    ("a.py", "def f():\n    try: g()\n    except (A,B): raise C(1)", "def f():\n    try:\n        g()\n    except (\n        A,\n        B,\n    ):\n        raise C(\n            1,\n        )"),
    ("a.py", "def f():\n    c.t = 0XFF; self.a  .b(1E5)", "def f():\n    c.t = 0xFF\n    self.a.b(1e5)"),
    ("a.py", "def f():\n    x = g(lambda q: q, *(a or b))", "def f():\n    x = g(\n        (lambda q: q),\n        *(a or b),\n    )"),
    # and to the others
    ("a.js", "app.get('/x', (a) => { h({ 'k': 1, b: 2 }) })", 'app.get(\n  "/x",\n  a => {\n    h({\n      k: 1,\n      b: 2,\n    });\n  },\n);'),
    ("a.js", "function f() { return a && b || c }", "function f() {\n  return (\n    (a && b) ||\n    c\n  );\n}"),
    ("a.js", "function f() { if (a) return b.c().d()\n throw new E('x') }", 'function f() {\n  if (a) return b\n    .c()\n    .d();\n  throw new E("x");\n}'),
    ("a.ts", "function f(a: X, b = 1): Y { x.y = (a as Z) }", "function f(\n  a: X,\n  b = 1,\n): Y {\n  x.y = a as Z;\n}"),
    ("A.java", "class A { @X(a=1) int f(int a,int b) throws E { if (a>1&&b>2) { return g(a,b); } return 1; } }",
     "class A {\n  @X(a = 1)\n  int f(\n      int a, int b)\n      throws E {\n    if (a > 1\n        && b > 2) {\n      return g(\n          a, b);\n    }\n    return 1;\n  }\n}"),
    ("a.kt", "fun f(a: Int, b: Int) { x.a(1).b(2); c.t = g(a, b) }", "fun f(\n    a: Int,\n    b: Int,\n) {\n    x\n        .a(1)\n        .b(2)\n    c.t = g(\n        a,\n        b,\n    )\n}"),
    ("a.cs", "class A { int F(int a) { return x.Where(q => q > 1).Count(); } }", "class A\n{\n    int F(\n        int a)\n    {\n        return x\n            .Where(q => q > 1)\n            .Count();\n    }\n}"),
    ("a.go", "package a\nfunc f(a int) error { return g(a, b) }", "package a\n\nfunc f(\n\ta int,\n) error {\n\treturn g(\n\t\ta,\n\t\tb,\n\t)\n}"),
    ("a.rs", "fn f(a: i32) -> X { let c = C { a: 1, b: 2 }; g(a)?; a.b().c() }", "fn f(\n    a: i32,\n) -> X {\n    let c = C {\n        a: 1,\n        b: 2,\n    };\n    g(\n        a,\n    )?;\n    a\n        .b()\n        .c()\n}"),
    ("a.php", "<?php function f($a) { $x->t = ['a' => 1]; return g($a, 'b'); }", "<?php\nfunction f(\n    $a,\n) {\n    $x->t = [\n        \"a\" => 1,\n    ];\n    return g(\n        $a,\n        \"b\",\n    );\n}"),
    ("a.rb", "def f(a)\n  g(a, 'b')\n  raise E, 'x' if a\nend", "def f(a)\n  g(\n    a,\n    \"b\"\n  )\n  raise E, \"x\" if a\nend"),
    ("a.swift", "func f(a: Int, b: Int) { x.a(1).b(2); guard a > 1 else { return } }", "func f(\n  a: Int,\n  b: Int\n) {\n  x\n    .a(1)\n    .b(2)\n  guard\n    a > 1\n  else {\n    return\n  }\n}"),
    ("a.c", "int f(int a,char *b) { if (a==1||b) return -EINVAL; g(a,b); }", "int\nf(int a,\n  char *b)\n{\n  if (a == 1 ||\n      b)\n    return -EINVAL;\n  g(a,\n    b);\n}"),
    ("a.cpp", "void f(int a) { x.t = std::max(a,1); throw E(\"x\"); }", "void\nf(\n    int a) {\n  x.t =\n      std::max(\n          a, 1);\n  throw E(\n      \"x\");\n}"),
]


@pytest.mark.parametrize("path,one,two", SAME)
def test_formatting_changes_no_fact(path, one, two):
    assert _compared(path, one) == _compared(path, two)


DIFFERENT = [
    ("a.js", "`${g(1)}`", "`${g(2)}`"), ("a.js", "h(`a ${b}`)", "h(`a${b}`)"), ("a.js", "h(`a  ${b}`)", "h(`a ${b}`)"),
    ("a.py", "h(f'{x: >4}')", "h(f'{x:>4}')"), ("a.py", "h(f'{g(1)}')", "h(f'{g(2)}')"), ("a.py", "h(f'{x}')", "h('{x}')"),
    ("a.kt", 'h("${g(1)}")', 'h("${g(2)}")'), ("a.swift", 'h("\\(g(1))")', 'h("\\(g(2))")'), ("a.rb", 'h("#{g(1)}")', 'h("#{g(2)}")'),
    ("a.py", "g((1, 2))", "g(1, 2)"), ("a.py", "x = (1,)", "x = (1)"), ("a.py", "x = (a or b) and c", "x = a or b and c"), ("a.py", "x = a - (b - c)", "x = a - b - c"),
    ("a.py", "x = (a + b).c", "x = a + b.c"), ("a.py", "g(not (a or b))", "g(not a or b)"), ("a.py", "g('a b')", "g('ab')"), ("a.py", "g('a', 'b')", "g('a' 'b')"),
    ("a.py", "g(r'\\n')", "g('\\n')"), ("a.py", "g(b'a')", "g('a')"), ("a.py", "g('{x}')", "g(f'{x}')"), ("a.py", "x.y(1)", "x.z(1)"), ("a.py", "a.b['k'] = 1", "a.c['k'] = 1"),
    ("a.js", "g((a, b));", "g(a, b);"), ("a.js", "x = a && (b || c);", "x = a && b || c;"), ("a.js", "g({'a-b': 1});", "g({a_b: 1});"), ("a.js", "x = (a?.b).c;", "x = a?.b.c;"),
    ("a.js", "x = new (g())();", "x = new g()();"), ("a.js", "g(`a`);", "g('a');"), ("a.js", "g([1,,2]);", "g([1,2]);"),
    ("a.rs", "let x = (1,);", "let x = (1);"), ("a.rs", "g({ h(); });", "g({ h() });"), ("a.php", "g('$a');", 'g("$a");'), ("a.rb", "g('#{a}')", 'g("#{a}")'), ("a.c", "g('a');", 'g("a");'),
    ("a.go", 'g("a\\n")', "g(`a\\n`)"), ("a.go", "x.y = a &^ b", "x.y = a & b"), ("a.swift", "g((1, 2))", "g(1, 2)"),
]


@pytest.mark.parametrize("path,one,two", DIFFERENT)
def test_different_code_compares_different(path, one, two):
    assert _parts(path, one) != _parts(path, two)


X = "x" * 400
PAST_THE_CUT = {
    "signature": "def f({0}a, b{1}): pass", "decorator": "@d('{0}{1}')\ndef f(): pass", "raise": "def f():\n    raise {0}.E{1}",
    "message": "def f():\n    raise E('{0}{1}')", "catch": "def f():\n    try: g()\n    except ({0}, E{1}): h()", "to": "def f():\n    try: g()\n    except E: raise {0}.E{1}",
    "delete": "def f():\n    del d['{0}{1}']", "key": "def f():\n    g(d['{0}{1}'])", "callee": "def f():\n    {0}.g{1}()", "target": "def f():\n    {0}.a{1}.b = 1",
    "name": "def f():\n    a.{0}{1} = 1", "field": "def f(self):\n    g(self.{0}.a{1})", "context": "def f():\n    with lock('{0}{1}'): g()",
    "action": "def f():\n    if a:\n        g('{0}{1}')\n        return 1",
}


@pytest.mark.parametrize("what", PAST_THE_CUT)
def test_a_change_past_any_cut_shows(what):
    one, two = (_compared("a.py", PAST_THE_CUT[what].format(X, n)) for n in "12")
    assert one != two


def test_a_long_case_label_and_its_action_keep_a_hash():
    for code in ("switch (v) { case '{0}{1}': return 1; }", "switch (v) { case 1: g('{0}{1}'); break; }"):
        one, two = (_fn("a.js", code.replace("{0}", X).replace("{1}", n).replace("{", "{{").replace("}", "}}")).guards for n in "12")
        assert [g.sha for g in one] != [g.sha for g in two]


def test_a_long_swift_signature_still_says_it_is_async():
    code = f"func f({', '.join(f'a{i}: Int' for i in range(60))}) async {{}}"
    (fn,) = extract_file("a.swift", code.encode(), spec_for("a.swift")).functions
    assert fn.is_async and len(fn.signature) <= 200


@pytest.mark.parametrize("path,code", [
    ("a.py", "@login('admin', password='{}')\ndef f(a, password='{}'):\n    if password == '{}': g()\n    d['password'] = '{}'\n    return g(token='{}')\n"),
    ("a.js", "function f(password = '{}') { if (token === '{}') { g({ password: '{}' }) } client.setPassword('{}') }"),
])
def test_no_hash_depends_on_a_credential(path, code):
    one, two = (_compared(path, code.replace("{}", v)) for v in ("live-aaaa1111", "live-bbbb2222"))
    assert one == two


def test_a_line_that_moved_is_not_a_change():
    assert _compared("a.py", "def f():\n    g(1)") == _compared("a.py", "\n\n\ndef f():\n\n    g(1)")


def test_what_is_compared_survives_storage():
    facts = redact_facts(extract_file("a.py", b"@d\ndef f(a):\n    if a:\n        return g(a)\n", spec_for("a.py")))
    assert file_from_dict(file_to_dict(facts)) == facts
    (fn,) = facts.functions
    assert fn.signature_sha and fn.decorators_sha and fn.guards[0].sha and fn.returns[0].sha and fn.calls[0].context[0].sha


@pytest.mark.parametrize("path,one,two", [
    ("a.js", "function f() { return `${g(1)}` }", "function f() { return `${g(2)}` }"), ("a.py", "def f():\n    return f'{g(1)}'", "def f():\n    return f'{g(2)}'"),
    ("a.rb", 'def f\n  "#{g(1)}"\nend\n', 'def f\n  "#{g(2)}"\nend\n'), ("a.kt", 'fun f() { h("${g(1)}") }', 'fun f() { h("${g(2)}") }'),
    ("a.swift", 'func f() { h("\\(g(1))") }', 'func f() { h("\\(g(2))") }'), ("a.cs", 'class A { void F() { H($"{g(1)}"); } }', 'class A { void F() { H($"{g(2)}"); } }'),
])
def test_a_call_inside_a_string_has_a_hash_of_its_own_arguments(path, one, two):
    def sha(code):
        return next(c.sha for fn in extract_file(path, code.encode(), spec_for(path)).functions for c in fn.calls if c.callee_text == "g")
    assert sha(one) != sha(two)


def test_a_hash_does_not_depend_on_what_is_around_the_code():
    def call(code):
        return next(c.sha for fn in extract_file("a.js", code.encode(), spec_for("a.js")).functions for c in fn.calls if c.callee_text == "b")
    assert call("function f() { b(1) }") == call("function f() { return b(1) && c || d }") == call("function f() { return (() => b(1)).x }") == call("function f() { return a && b(1) || d }")


BODY = {"a.py": "def f():\n    %s\n", "a.rb": "def f\n  %s\nend\n", "a.php": "<?php function f() { %s; }", "a.kt": "fun f() { %s }", "a.swift": "func f() { %s }", "a.go": "package a\nfunc f() { %s }",
        "A.cs": "class A { void f() { %s; } }", "a.js": "function f() { %s; }", "a.c": "void f() { %s; }", "a.cpp": "void f() { %s; }"}


@pytest.mark.parametrize("path,one,two", [
    *[(path, 'd["a b"] = 1', 'd["ab"] = 1') for path in ("a.py", "a.rb", "a.kt", "a.go", "A.cs", "a.js", "a.cpp")], ("a.php", '$d["a b"] = 1', '$d["ab"] = 1'),
    ("a.py", 'd["a b"]["c"] = 1', 'd["ab"]["c"] = 1'), ("a.js", 'x = { "a b": 1 }', 'x = { "ab": 1 }'),
    ("a.c", "g(sizeof(a) + b)", "g(sizeof(a + b))"), ("a.cpp", "g((co_await a).b)", "g(co_await a.b)"), ("a.php", "g((clone $a)->b)", "g(clone $a->b)"),
    ("a.kt", "g((-a).abs())", "g(-a.abs())"), ("a.kt", "g((!a).b())", "g(!a.b())"), ("a.js", "for (;a;) { g(); }", "for (;;a) { g(); }"),
])
def test_code_that_means_something_else_does_not_compare_equal(path, one, two):
    assert _compared(path, BODY[path] % one) != _compared(path, BODY[path] % two)
