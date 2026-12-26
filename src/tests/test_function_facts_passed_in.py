"""A call to a function that was passed in, picked at run time or made by a call: the source does not say what runs, so the function that
makes it must not read as complete."""
from types import SimpleNamespace

import pytest

from aletheore.function_facts.engine import extract_file
from aletheore.function_facts.model import gaps
from aletheore.function_facts.resolve import attach_callees
from aletheore.function_facts.spec import spec_for


def _gaps(path, code, name="f"):
    (file,) = attach_callees([extract_file(path, code.encode(), spec_for(path))], _no_edges())
    return next(gaps(fn) for fn in file.functions if fn.qualified_name.split(".")[-1] == name)


def _no_edges():
    return SimpleNamespace(edges=())


DYNAMIC = [
    ("a.py", "def f(cb):\n    cb(1)\n"), ("a.py", "def f(*, cb=None):\n    cb(1)\n"), ("a.py", "def f(cb: Callable[[int], None] = g):\n    cb(1)\n"),
    ("a.py", "def f(fns):\n    for fn in fns:\n        fn()\n"), ("a.py", "def f(a):\n    h = T[a]\n    h()\n"), ("a.py", "def f(a):\n    h = x if a else y\n    h()\n"),
    ("a.py", "def f(a):\n    h = a\n    h()\n"), ("a.py", "def g(cb):\n    def f():\n        cb(1)\n    return f\n"), ("a.py", "def f(model):\n    return model(name='x')\n"),
    ("a.js", "function f(cb) { cb(1) }"), ("a.js", "function f({ onClose }) { onClose() }"), ("a.js", "function f({ a: b = 1 }) { b() }"), ("a.js", "function f(cb) { cb.call(this, 1) }"),
    ("a.js", "function f(cb) { cb?.(1) }"), ("a.js", "function f(props) { const { onClose } = props; onClose() }"), ("a.ts", "function f(cb: (x: number) => void) { cb(1) }"),
    ("a.js", "const f = cb => cb(1)"), ("a.js", "function f(a) { const h = T[a]; h() }"), ("a.js", "function f(Cls) { return new Cls(1) }"), ("a.js", "function f(req, res, next) { next() }"),
    ("a.go", "package a\nfunc f(cb func(int)) { cb(1) }"), ("a.go", "package a\nfunc f(a, cb func(int)) { cb(1) }"), ("a.go", "package a\nfunc f(cbs []func()) { for _, cb := range cbs { cb() } }"),
    ("A.java", "class A { void f(Runnable r) { r.run(); } }"), ("A.java", "class A { void f(java.util.function.Consumer<String> c) { c.accept(\"x\"); } }"),
    ("A.java", "class A { <T> T f(Supplier<T> s) { return s.get(); } }"), ("a.kt", "fun f(cb: (Int) -> Unit) { cb(1) }"), ("a.kt", "fun f(cbs: List<() -> Unit>) { for (cb in cbs) { cb() } }"),
    ("a.swift", "func f(_ cb: (Int) -> Void) { cb(1) }"), ("a.swift", "func f(on cb: (Int) -> Void) { cb(1) }"), ("a.rs", "fn f(cb: impl Fn(i32)) { cb(1); }"),
    ("a.c", "void f(void (*cb)(int)) { cb(1); }"), ("a.c", "void f(handler_t cb) { cb(1); }"), ("a.c", "void f(int i) { int (*fp)(int) = table[i]; fp(1); }"),
    ("A.cs", "class A { void f(Action<int> cb) { cb(1); } }"), ("a.cpp", "void f(std::function<void(int)> cb) { cb(1); }"), ("a.cpp", "void f(const std::function<void(int)>& cb) { cb(1); }"),
    ("a.rb", "def f(cb)\n  cb.call(1)\nend\n"), ("a.rb", "def f(&cb)\n  cb.(1)\nend\n"), ("a.php", "<?php function f(callable $cb) { $cb(1); }"),
]
COMPLETE = [
    ("a.swift", "func f(xs: [Int]) { print(xs[1]) }"), ("A.cs", "class A { object f(int a) { return new D { Text = a > 1 ? null : Text(a) }; } }"),
    ("a.swift", "func f(x: Int) { let size = size(x) }"),
    ("a.py", "def f(x):\n    print(x)\n"), ("a.py", "def f(x):\n    x.run()\n"), ("a.py", "def f(cls):\n    return cls()\n"), ("a.py", "def f():\n    h = os.path.join\n    h()\n"),
    ("a.py", "def f():\n    h = lambda: 1\n    h()\n"), ("a.py", "def f(join):\n    os.path.join(1)\n"), ("a.py", "def f(a=len):\n    len(1)\n"), ("a.py", "def f(a: Thing):\n    Thing()\n"),
    ("a.js", "function f() { const [a, setA] = useState(0); setA(1) }"), ("a.js", "function f() { const t = useTranslations(); t('x') }"),
    ("a.js", "function f() { return new Promise((resolve, reject) => { resolve(1) }) }"), ("a.js", "function f() { const h = require('h'); h(1) }"),
    ("a.js", "function f(res) { res.json(1) }"), ("a.ts", "function f(a: number) { number(1) }"), ("a.go", "package a\nfunc f(w io.Writer) { w.Write(nil); string(b) }"),
    ("A.java", "class A { void f(Repo r) { r.get(1); r.run(); } }"), ("a.kt", "fun f(x: Int) { println(x) }"), ("a.swift", "func f(x: Int) { print(x) }"), ("a.rs", "fn f(x: i32) { drop(x); }"),
    ("a.c", "void f(int x) { free(x); }"), ("A.cs", "class A { void f(int x) { nameof(x); } }"), ("a.rb", "def f(x)\n  puts(x)\nend\n"),
]


@pytest.mark.parametrize("path,code", DYNAMIC)
def test_a_call_to_a_passed_in_function_is_dynamic(path, code):
    assert "dynamic" in _gaps(path, code)


@pytest.mark.parametrize("path,code", COMPLETE)
def test_a_known_call_is_not_dynamic(path, code):
    assert _gaps(path, code) == ()


@pytest.mark.parametrize("path,code", [
    ("a.py", "def make():\n    return g\ndef f():\n    h = make()\n    h()\n"), ("a.js", "function make() { return g }\nfunction f() { const h = make(); h() }"),
    ("a.js", "function useX() { return g }\nfunction f() { const { h } = useX(); h() }"), ("a.go", "package a\nfunc mk() func() { return g }\nfunc f() { h := mk(); h() }"),
    ("a.py", "class A:\n    def __init__(self, cb):\n        self.cb = cb\n    def f(self):\n        self.cb(1)\n"), ("a.js", "class A { constructor(cb) { this.cb = cb }\n f() { this.cb(1) } }"),
])
def test_a_function_that_our_own_code_made_or_kept_is_unresolved(path, code):
    assert "unresolved_calls" in _gaps(path, code)


def test_reassignment_in_source_order_keeps_later_binding():
    def h_made_by(code: str) -> str:
        fn = extract_file("a.py", code.encode(), spec_for("a.py")).functions[0]
        return next(c.made_by for c in fn.calls if c.callee_text == "h")

    assert h_made_by("def f():\n    h = make()\n    h = lambda: 1\n    h()\n") == ""
    assert h_made_by("def f():\n    h = lambda: 1\n    h = make()\n    h()\n") == "make"
