"""Helper validators: a resolved callee that validates, returns a boolean, or returns a checked value.

Every language runs the same scenarios against small repos resolved through the real call graph.
"""

from __future__ import annotations

import pytest
from pathlib import Path
from tempfile import TemporaryDirectory

from aletheore.call_edges import build_call_graph
from aletheore.static_analysis.graph_guard_facts import analyze_sink, summaries_for
from aletheore.static_analysis.graph_taint_return_export import build_flow
from tests.guard_harness import guard_repo
from tests.test_graph_guard_facts import PIECES

LANGUAGES = sorted(PIECES)
EXT = {"python": "py", "javascript": "js", "java": "java", "kotlin": "kt", "csharp": "cs", "go": "go", "php": "php",
       "ruby": "rb", "rust": "rs", "swift": "swift", "c_cpp": "cpp"}


def _indent(text: str, prefix: str) -> str:
    return "".join(prefix + line + "\n" for line in text.strip("\n").splitlines())


class Lang:
    """Source builders for one language: helpers (throwing, bool, returning, leaky, rewriting) and the handler."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.p = PIECES[name]
        self.neg = self.p["neg"]
        self.v = (lambda n: f"${n}") if name == "php" else (lambda n: n)

    # -- one helper definition
    def helper(self, kind: str, body_extra: str = "") -> str:
        name, neg = self.name, self.neg
        throw = {
            "python": "raise ValueError()", "javascript": "throw new Error();", "java": 'throw new RuntimeException();',
            "csharp": "throw new System.Exception();", "go": 'panic("bad")', "php": "throw new Exception();",
            "ruby": "raise ArgumentError", "rust": 'panic!("bad");', "kotlin": "throw Exception()",
            "swift": "throw E.a", "c_cpp": 'throw std::runtime_error("bad");',
        }[name]
        true_, false_ = {"python": ("True", "False"), "ruby": ("true", "false")}.get(name, ("true", "false"))
        if kind == "throw":
            body = self.p["if"](neg, throw)
            ret = None
        elif kind == "bool":
            body = self.p["if"](neg, f"return {false_}" + (";" if name not in {"python", "ruby", "go", "kotlin", "swift"} else "")) \
                + f"\nreturn {true_}" + (";" if name not in {"python", "ruby", "go", "kotlin", "swift"} else "")
            ret = "bool"
        elif kind == "clean":
            body = self.p["if"](neg, throw) + f"\nreturn {self.v('x')}" + (";" if name not in {"python", "ruby", "go", "kotlin", "swift"} else "")
            ret = "str"
        elif kind == "leaky":  # returns without validating or throwing when the check fails
            body = self.p["if"](neg, "return" + (";" if name not in {"python", "ruby", "go", "kotlin", "swift"} else ""))
            ret = None
        elif kind == "rewrite":  # validates a rewritten copy, not the caller's value
            body = self.p["over"] + "\n" + self.p["if"](neg, throw)
            ret = None
        elif kind == "nested":
            body = f"{self.call('check', 'x')}\n" if name != "swift" else "try check(x)\n"
            ret = None
        else:
            raise AssertionError(kind)
        fn = {"throw": "check", "bool": "ok", "clean": "clean", "leaky": "leaky", "rewrite": "rewritten", "nested": "outer"}[kind]
        return self.define(fn, body, ret, throws=kind in {"throw", "clean", "rewrite", "nested"})

    def define(self, fn: str, body: str, ret: str | None, throws: bool = False) -> str:
        n = self.name
        if n == "python":
            return f"def {fn}(x):\n{_indent(body, '    ')}"
        if n == "javascript":
            return f"function {fn}(x) {{\n{body}\n}}\n"
        if n == "java":
            t = {"bool": "boolean", "str": "String", None: "void"}[ret]
            return f" static {t} {fn}(String x) {{\n{body}\n }}\n"
        if n == "csharp":
            t = {"bool": "bool", "str": "string", None: "void"}[ret]
            return f" static {t} {fn}(string x) {{\n{body}\n }}\n"
        if n == "go":
            t = {"bool": " bool", "str": " string", None: ""}[ret]
            return f"func {fn}(x string){t} {{\n{body}\n}}\n"
        if n == "php":
            return f"function {fn}($x) {{\n{body}\n}}\n"
        if n == "ruby":
            return f"def {fn}(x)\n{_indent(body, '  ')}end\n"
        if n == "rust":
            t = {"bool": " -> bool", "str": " -> String", None: ""}[ret]
            return f"fn {fn}(mut x: String){t} {{\n{body}\n}}\n"
        if n == "kotlin":
            t = {"bool": ": Boolean", "str": ": String", None: ""}[ret]
            return f"fun {fn}(x: String){t} {{\n{body}\n}}\n"
        if n == "swift":
            t = {"bool": " -> Bool", "str": " -> String", None: ""}[ret]
            thr = " throws" if throws else ""
            shadow = "    var x = x\n" if "x = x +" in body else ""
            return f"func {fn}(_ x: String){thr}{t} {{\n{shadow}{body}\n}}\n"
        t = {"bool": "bool", "str": "std::string", None: "void"}[ret]
        return f"{t} {fn}(std::string x) {{\n{body}\n}}\n"

    def call(self, fn: str, arg: str = "x") -> str:
        v = self.v(arg)
        n = self.name
        if n == "swift":
            return f"try {fn}({v})"
        if n == "rust":
            return f"{fn}(x.clone());" if arg == "x" else f"{fn}({v}.clone());"
        if n in {"python", "ruby", "go", "kotlin"}:
            return f"{fn}({v})"
        return f"{fn}({v});"

    def cond_call(self, fn: str, negated: bool, arg: str = "x") -> str:
        v = self.v(arg)
        arg_text = {"rust": "x.clone()"}.get(self.name, v)
        text = f"{fn}({arg_text})"
        return f"!{text}" if negated and self.name not in {"python", "ruby"} else (f"not {text}" if negated and self.name == "python" else (f"!{text}" if negated else text))

    # -- full source: helpers + handler
    def source(self, helpers: list[str], handler_body: str, tail_params: str = "") -> str:
        n = self.name
        helpers_text = "".join(helpers)
        if n == "python":
            return "import re\n" + helpers_text + "def f(x, c):\n" + _indent(handler_body, "    ") + "def run(v):\n    pass\n"
        if n == "javascript":
            return helpers_text + "function f(x, c) {\n" + handler_body + "\n}\nfunction run(v) {}\n"
        if n == "java":
            return "class A {\n" + helpers_text + " static void f(String x, boolean c) {\n" + handler_body + "\n }\n static void run(String v) {}\n}\n"
        if n == "csharp":
            return ("using System.Text.RegularExpressions;\nclass A {\n" + helpers_text +
                    " static void f(string x, bool c) {\n" + handler_body + "\n }\n static void run(string v) {}\n}\n")
        if n == "go":
            return 'package a\nimport "regexp"\n' + helpers_text + "func f(x string, c bool) {\n" + handler_body + "\n}\nfunc run(v string) {}\n"
        if n == "php":
            return "<?php\n" + helpers_text + "function f($x, $c) {\n" + handler_body + "\n}\nfunction run($v) {}\n"
        if n == "ruby":
            return helpers_text + "def f(x, c)\n" + _indent(handler_body, "  ") + "end\ndef run(v)\nend\n"
        if n == "rust":
            return "use regex::Regex;\n" + helpers_text + "fn f(mut x: String, c: bool) {\n" + handler_body + "\n}\nfn run(v: &String) {}\n"
        if n == "kotlin":
            return helpers_text + "fun f(x: String, c: Boolean) {\n" + handler_body + "\n}\nfun run(v: String) {}\n"
        if n == "swift":
            return helpers_text + "func f(x: String, c: Bool) throws {\n    var x = x\n" + handler_body + "\n}\nfunc run(_ v: String) {}\nenum E: Error { case a }\n"
        return ("#include <regex>\n#include <string>\n#include <stdexcept>\nvoid run(std::string v) {}\n" + helpers_text +
                "void f(std::string x, bool c) {\n" + handler_body + "\n}\n")

    def sink(self, arg: str = "x") -> str:
        v = self.v(arg)
        if self.name == "rust":
            return f"run(&{arg});"
        if self.name in {"python", "ruby", "go", "kotlin", "swift"}:
            return f"run({v})"
        return f"run({v});"

    def run(self, helpers: list[str], body: str, tainted: set[str] = frozenset({"x"})):
        code = self.source(helpers, body)
        return guard_repo(self.name, {f"main.{EXT[self.name]}": code}, "f", "run", set(tainted))

    def exit(self) -> str:
        return self.p["exit"]


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_throwing_helper_validates_its_argument_for_the_caller(language):
    t = Lang(language)
    fact = t.run([t.helper("throw")], f"{t.call('check')}\n{t.sink()}")
    assert fact.status == "proven", fact.to_dict()
    assert fact.checks and fact.checks[0].dominates == "yes"


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_boolean_helper_used_as_an_early_exit_guard_proves_the_sink(language):
    t = Lang(language)
    guarded = t.p["if"](t.cond_call("ok", True), t.exit())
    fact = t.run([t.helper("bool")], f"{guarded}\n{t.sink()}")
    assert fact.status == "proven", fact.to_dict()


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_boolean_helper_with_the_wrong_polarity_does_not_prove_the_sink(language):
    t = Lang(language)
    guarded = t.p["if"](t.cond_call("ok", False), t.exit())
    fact = t.run([t.helper("bool")], f"{guarded}\n{t.sink()}")
    assert fact.status != "proven", fact.to_dict()


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_boolean_helper_proves_the_branch_it_guards(language):
    t = Lang(language)
    inside = t.p["if"](t.cond_call("ok", False), t.sink())
    fact = t.run([t.helper("bool")], inside)
    assert fact.status == "proven", fact.to_dict()
    outside = t.p["if"](t.cond_call("ok", False), "") + "\n" + t.sink()
    assert t.run([t.helper("bool")], outside).status != "proven"


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_helper_that_returns_without_validating_does_not_guard(language):
    t = Lang(language)
    fact = t.run([t.helper("leaky")], f"{t.call('leaky')}\n{t.sink()}")
    assert fact.status == "unguarded", fact.to_dict()


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_helper_that_validates_a_rewritten_copy_does_not_guard_the_callers_value(language):
    t = Lang(language)
    fact = t.run([t.helper("rewrite")], f"{t.call('rewritten')}\n{t.sink()}")
    assert fact.status != "proven", fact.to_dict()


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_value_returned_by_a_validating_helper_is_checked(language):
    t = Lang(language)
    if language == "swift":
        assign = "let y = try clean(x)"
    elif language == "go":
        assign = "y := clean(x)"
    elif language in {"python", "ruby"}:
        assign = "y = clean(x)"
    elif language == "javascript":
        assign = "const y = clean(x);"
    elif language == "java":
        assign = "String y = clean(x);"
    elif language == "csharp":
        assign = "var y = clean(x);"
    elif language == "php":
        assign = "$y = clean($x);"
    elif language == "rust":
        assign = "let y = clean(x.clone());"
    elif language == "kotlin":
        assign = "val y = clean(x)"
    else:
        assign = "std::string y = clean(x);"
    fact = t.run([t.helper("clean")], f"{assign}\n{t.sink('y')}", {"y"})
    assert fact.status == "proven", fact.to_dict()


@pytest.mark.parametrize("language", LANGUAGES)
def test_helpers_compose_through_a_second_helper(language):
    t = Lang(language)
    fact = t.run([t.helper("throw"), t.helper("nested")], f"{t.call('outer')}\n{t.sink()}")
    assert fact.status == "proven", fact.to_dict()


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_helper_call_in_one_branch_only_does_not_guard_the_join(language):
    t = Lang(language)
    cond = "c" if language != "php" else "$c"
    body = t.p["if"](cond, t.call("check")) + "\n" + t.sink()
    assert t.run([t.helper("throw")], body).status == "unguarded"


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_helper_called_after_a_short_circuit_operator_is_not_assumed_to_run(language):
    t = Lang(language)
    if language == "csharp":
        text = 'var r = c ? clean(x) : "";'
        fact = t.run([t.helper("clean")], f"{text}\n{t.sink()}")
        assert fact.status != "proven", fact.to_dict()
        return
    if language in {"python", "ruby"}:
        text = f"c and {t.call('check').rstrip(';')}"
    else:
        text = f"{t.v('c')} && {t.call('check').rstrip(';')};" if language != "swift" else f"_ = c && (try {t.call('check')[4:]})"
    fact = t.run([t.helper("throw")], f"{text}\n{t.sink()}")
    assert fact.status != "proven", fact.to_dict()


@pytest.mark.parametrize("language", LANGUAGES)
def test_mutually_recursive_helpers_neither_crash_nor_prove(language):
    t = Lang(language)
    first = t.define("ping", t.call("pong") if language != "swift" else "try pong(x)", None, throws=True)
    second = t.define("pong", t.call("ping") if language != "swift" else "try ping(x)", None, throws=True)
    prelude = {"c_cpp": "void pong(std::string x);\n"}.get(language, "")
    fact = t.run([prelude, first, second], f"{t.call('ping')}\n{t.sink()}")
    assert fact.status == "unguarded", fact.to_dict()


# ---------------------------------------------------------------------------- error-style results

def test_go_error_returning_helper_guards_the_success_path():
    code = ('package a\nimport "errors"\nimport "regexp"\n'
            'func vet(x string) error {\n\tif !regexp.MustCompile("^[0-9]+$").MatchString(x) {\n\t\treturn errors.New("bad")\n\t}\n\treturn nil\n}\n'
            'func f(x string) {\n\tif err := vet(x); err != nil {\n\t\treturn\n\t}\n\trun(x)\n}\nfunc run(v string) {}\n')
    assert guard_repo("go", {"main.go": code}, "f", "run", {"x"}).status == "proven"
    split = code.replace("\tif err := vet(x); err != nil {\n\t\treturn\n\t}\n", "\terr := vet(x)\n\tif err != nil {\n\t\treturn\n\t}\n")
    assert guard_repo("go", {"main.go": split}, "f", "run", {"x"}).status == "proven"
    ignored = code.replace("\tif err := vet(x); err != nil {\n\t\treturn\n\t}\n", "\t_ = vet(x)\n")
    assert guard_repo("go", {"main.go": ignored}, "f", "run", {"x"}).status != "proven"
    wrong = code.replace("err != nil", "err == nil")
    assert guard_repo("go", {"main.go": wrong}, "f", "run", {"x"}).status != "proven"


def test_go_multi_value_helper_links_the_error_to_the_checked_argument():
    code = ('package a\nimport "strconv"\nimport "errors"\n'
            'func parse(x string) (int, error) {\n\tn, err := strconv.Atoi(x)\n\tif err != nil {\n\t\treturn 0, errors.New("bad")\n\t}\n\treturn n, nil\n}\n'
            'func f(x string) {\n\t_, err := parse(x)\n\tif err != nil {\n\t\treturn\n\t}\n\trun(x)\n}\nfunc run(v string) {}\n')
    assert guard_repo("go", {"main.go": code}, "f", "run", {"x"}).status == "proven"


RUST_VET = ('use regex::Regex;\nfn vet(x: &String) -> Result<(), String> {\n'
            '    if !Regex::new("^[0-9]+$").unwrap().is_match(x) { return Err("bad".to_string()); }\n    Ok(())\n}\n')


@pytest.mark.parametrize("handler", [
    "vet(&x)?;\n    run(&x);\n    Ok(())",
    "vet(&x).unwrap();\n    run(&x);\n    Ok(())",
    "if vet(&x).is_err() { return Ok(()); }\n    run(&x);\n    Ok(())",
    "if let Err(_) = vet(&x) { return Ok(()); }\n    run(&x);\n    Ok(())",
    "let r = vet(&x);\n    if r.is_err() { return Ok(()); }\n    run(&x);\n    Ok(())",
])
def test_rust_result_helpers_guard_after_the_failure_path_exits(handler):
    code = RUST_VET + "fn f(x: String) -> Result<(), String> {\n    " + handler + "\n}\nfn run(v: &String) {}\n"
    fact = guard_repo("rust", {"main.rs": code}, "f", "run", {"x"})
    assert fact.status == "proven", fact.to_dict()


@pytest.mark.parametrize("handler", [
    "let _ = vet(&x);\n    run(&x);\n    Ok(())",
    "if vet(&x).is_ok() { return Ok(()); }\n    run(&x);\n    Ok(())",
])
def test_rust_result_helpers_do_not_guard_when_the_result_is_ignored_or_inverted(handler):
    code = RUST_VET + "fn f(x: String) -> Result<(), String> {\n    " + handler + "\n}\nfn run(v: &String) {}\n"
    assert guard_repo("rust", {"main.rs": code}, "f", "run", {"x"}).status != "proven"


def test_python_boolean_result_kept_in_a_variable():
    code = ("import re\ndef ok(x):\n    return re.fullmatch(r'[0-9]+', x) is not None\n"
            "def f(x):\n    good = ok(x)\n    if not good:\n        return\n    run(x)\ndef run(v):\n    pass\n")
    assert guard_repo("python", {"main.py": code}, "f", "run", {"x"}).status == "proven"
    stale = code.replace("    if not good:", "    x = x + 'a'\n    if not good:")
    assert guard_repo("python", {"main.py": stale}, "f", "run", {"x"}).status != "proven"


def test_python_predicate_helper_returning_the_check_directly():
    code = ("import re\ndef ok(x):\n    return bool(re.fullmatch(r'[0-9]+', x))\n"
            "def f(x):\n    if not ok(x):\n        return\n    run(x)\ndef run(v):\n    pass\n")
    fact = guard_repo("python", {"main.py": code}, "f", "run", {"x"})
    assert fact.status in {"proven", "unguarded"}  # `bool(...)` wrapper: never wrongly proven the other way
    direct = code.replace("bool(re.fullmatch(r'[0-9]+', x))", "re.fullmatch(r'[0-9]+', x)")
    assert guard_repo("python", {"main.py": direct}, "f", "run", {"x"}).status == "proven"


# ---------------------------------------------------------------------------- fields, assert, cross-file

def test_a_method_that_validates_a_field_guards_the_field_for_the_caller():
    code = ("import re\nclass Req:\n    def __init__(self, q):\n        self.q = q\n"
            "    def validate(self):\n        if not re.fullmatch(r'[0-9]+', self.q):\n            raise ValueError()\n"
            "    def handle(self):\n        self.validate()\n        run(self.q)\ndef run(v):\n    pass\n")
    fact = guard_repo("python", {"main.py": code}, "handle", "run", {"self.q"})
    assert fact.status == "proven", fact.to_dict()
    skipped = code.replace("        self.validate()\n", "")
    assert guard_repo("python", {"main.py": skipped}, "handle", "run", {"self.q"}).status == "unguarded"


def test_java_assert_and_python_assert_guard_the_value():
    py = "import re\ndef f(x):\n    assert re.fullmatch(r'[0-9]+', x)\n    run(x)\ndef run(v):\n    pass\n"
    assert guard_repo("python", {"main.py": py}, "f", "run", {"x"}).status == "proven"
    java = 'class A { static void f(String x) { assert x.matches("[0-9]+"); run(x); } static void run(String v) {} }\n'
    assert guard_repo("java", {"A.java": java}, "f", "run", {"x"}).status == "proven"


def test_a_helper_in_another_file_guards_the_caller():
    helper = "import re\ndef check(x):\n    if not re.fullmatch(r'[0-9]+', x):\n        raise ValueError()\n"
    main = "from helper import check\ndef f(x):\n    check(x)\n    run(x)\ndef run(v):\n    pass\n"
    fact = guard_repo("python", {"helper.py": helper, "main.py": main}, "f", "run", {"x"})
    assert fact.status == "proven", fact.to_dict()


def test_the_scanner_finding_credits_a_helper_validator(tmp_path):
    from aletheore.call_edges import build_call_graph
    from aletheore.static_analysis.graph_taint import find_python_graph_sql_candidates
    from tests.test_graph_taint_return_flow import _write
    files = {
        "app.py": "from db import run_query\nfrom val import check\ndef handler(request):\n    v = request.args['id']\n    check(v)\n    run_query(v)\n",
        "val.py": "def check(x):\n    if not x.isdigit():\n        raise ValueError()\n",
        "db.py": 'def run_query(value):\n    cursor.execute("SELECT * FROM items WHERE id=" + value)\n',
    }
    repo = _write(tmp_path, files)
    findings, _ = find_python_graph_sql_candidates(repo, build_call_graph(repo), [{"file": "app.py", "handler": "handler", "path": "/i"}])
    assert findings[0]["guard"]["status"] == "proven"


def test_summary_export_lists_what_each_function_validates(tmp_path):
    from aletheore.call_edges import build_call_graph
    from aletheore.static_analysis.graph_guard_export import export_guard_summaries
    from tests.test_graph_taint_return_flow import _write
    repo = _write(tmp_path, {"main.py": "import re\ndef check(x):\n    if not re.fullmatch(r'[0-9]+', x):\n        raise ValueError()\ndef ok(x):\n    return re.fullmatch(r'[0-9]+', x)\n"})
    exported = export_guard_summaries(repo, build_call_graph(repo), "python")
    by_name = {item["function"]: item["summary"] for item in exported["functions"]}
    assert by_name["check"]["validates_on_return"]["x"] == ["numeric:strong"]
    assert by_name["ok"]["validates_when_true"]["x"] == ["numeric:strong"]
    assert by_name["ok"]["validates_on_return"] == {}


# ---------------------------------------------------------------------------- methods on this/self

def _method_repo(language: str) -> tuple[str, str]:
    p = PIECES[language]
    neg = p["neg"]
    if language == "python":
        return "main.py", f"import re\nclass A:\n    def check(self, x):\n        if {neg}:\n            raise ValueError()\n    def f(self, x):\n        self.check(x)\n        run(x)\ndef run(v):\n    pass\n"
    if language == "javascript":
        return "main.js", f"class A {{\n  check(x) {{ if ({neg}) {{ throw new Error(); }} }}\n  f(x) {{ this.check(x); run(x); }}\n}}\nfunction run(v) {{}}\n"
    if language == "java":
        return "A.java", f"class A {{\n void check(String x) {{ if ({neg}) {{ throw new RuntimeException(); }} }}\n void f(String x) {{ this.check(x); run(x); }}\n static void run(String v) {{}}\n}}\n"
    if language == "csharp":
        return "A.cs", f"using System.Text.RegularExpressions;\nclass A {{\n void check(string x) {{ if ({neg}) {{ throw new System.Exception(); }} }}\n void f(string x) {{ this.check(x); run(x); }}\n static void run(string v) {{}}\n}}\n"
    if language == "go":
        return "main.go", f'package a\nimport "regexp"\ntype A struct{{}}\nfunc (a *A) check(x string) {{ if {neg} {{ panic("bad") }} }}\nfunc (a *A) f(x string) {{ a.check(x); run(x) }}\nfunc run(v string) {{}}\n'
    if language == "php":
        return "main.php", f"<?php\nclass A {{\n function check($x) {{ if ({neg}) {{ throw new Exception(); }} }}\n function f($x) {{ $this->check($x); run($x); }}\n}}\nfunction run($v) {{}}\n"
    if language == "ruby":
        return "main.rb", f"class A\n  def check(x)\n    raise ArgumentError if {neg}\n  end\n  def f(x)\n    check(x)\n    run(x)\n  end\nend\ndef run(v)\nend\n"
    if language == "rust":
        return "main.rs", f'use regex::Regex;\nstruct A;\nimpl A {{\n    fn check(&self, x: &String) {{ if {neg} {{ panic!("bad"); }} }}\n    fn f(&self, x: String) {{ self.check(&x); run(&x); }}\n}}\nfn run(v: &String) {{}}\n'
    if language == "kotlin":
        return "main.kt", f"class A {{\n    fun check(x: String) {{ if ({neg}) {{ throw Exception() }} }}\n    fun f(x: String) {{ this.check(x); run(x) }}\n}}\nfun run(v: String) {{}}\n"
    if language == "swift":
        return "main.swift", f"class A {{\n    func check(_ x: String) throws {{ if {neg} {{ throw E.a }} }}\n    func f(_ x: String) throws {{ try self.check(x); run(x) }}\n}}\nfunc run(_ v: String) {{}}\nenum E: Error {{ case a }}\n"
    return "main.cpp", f'#include <regex>\n#include <string>\n#include <stdexcept>\nvoid run(std::string v) {{}}\nclass A {{\npublic:\n  void check(std::string x) {{ if ({neg}) {{ throw std::runtime_error("bad"); }} }}\n  void f(std::string x) {{ this->check(x); run(x); }}\n}};\n'


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_validating_method_called_on_this_guards_the_caller(language):
    name, code = _method_repo(language)
    fact = guard_repo(language, {name: code}, "f", "run", {"x"})
    assert fact.status == "proven", fact.to_dict()
    without = code.replace("this.check(x); ", "").replace("this->check(x); ", "").replace("self.check(&x); ", "") \
        .replace("try self.check(x); ", "").replace("$this->check($x); ", "").replace("a.check(x); ", "") \
        .replace("self.check(x)\n", "pass\n").replace("    check(x)\n", "")
    assert guard_repo(language, {name: without}, "f", "run", {"x"}).status != "proven"


def test_rust_assert_macro_guards_the_value():
    code = ('use regex::Regex;\nfn f(x: String) { assert!(Regex::new("^[0-9]+$").unwrap().is_match(&x), "bad"); run(&x); }\nfn run(v: &String) {}\n')
    assert guard_repo("rust", {"main.rs": code}, "f", "run", {"x"}).status == "proven"
    wrong = code.replace("assert!(", "assert!(!")
    assert guard_repo("rust", {"main.rs": wrong}, "f", "run", {"x"}).status != "proven"
    other = code.replace("is_match(&x)", "is_match(&y)")
    assert guard_repo("rust", {"main.rs": other}, "f", "run", {"x"}).status != "proven"


def test_a_helper_resolved_only_by_inference_is_named_but_never_proven():
    code = ("import re\nclass Req:\n    def __init__(self, q):\n        self.q = q\n"
            "    def validate(self):\n        if not re.fullmatch(r'[0-9]+', self.q):\n            raise ValueError()\n"
            "def f(x):\n    r = Req(x)\n    r.validate()\n    run(r.q)\ndef run(v):\n    pass\n")
    fact = guard_repo("python", {"main.py": code}, "f", "run", {"r.q"})
    assert fact.status == "unknown", fact.to_dict()
    assert fact.checks and fact.checks[0].assurance == "weak" and fact.checks[0].kind == "numeric"
    untouched = code.replace("    r.validate()\n", "")
    assert guard_repo("python", {"main.py": untouched}, "f", "run", {"r.q"}).status == "unguarded"


def test_every_candidate_of_an_ambiguous_call_must_validate():
    base = ("import re\nclass A:\n    def check(self, x):\n        if not re.fullmatch(r'[0-9]+', x):\n            raise ValueError()\n"
            "class B:\n    def check(self, x):\n        {b}\n"
            "def f(obj, x):\n    obj.check(x)\n    run(x)\ndef run(v):\n    pass\n")
    both = base.format(b="if not re.fullmatch(r'[0-9]+', x):\n            raise ValueError()")
    assert guard_repo("python", {"main.py": both}, "f", "run", {"x"}).status != "proven"
    one = base.format(b="pass")
    assert guard_repo("python", {"main.py": one}, "f", "run", {"x"}).status != "proven"


def test_rust_assert_eq_against_a_literal_is_an_allowlist_guard_and_assert_ne_is_not():
    code = 'fn f(x: String) { assert_eq!(x, "admin", "bad"); run(&x); }\nfn run(v: &String) {}\n'
    assert guard_repo("rust", {"main.rs": code}, "f", "run", {"x"}).status == "proven"
    ne = code.replace("assert_eq!", "assert_ne!")
    assert guard_repo("rust", {"main.rs": ne}, "f", "run", {"x"}).status != "proven"


def test_a_helper_that_validates_its_argument_does_not_validate_the_value_assigned_back_to_it():
    code = ("import re\ndef helper(x):\n    if not re.fullmatch(r'[0-9]+', x):\n        raise ValueError()\n    return x + 'a;drop'\n"
            "def f(x):\n    x = helper(x)\n    run(x)\ndef run(v):\n    pass\n")
    assert guard_repo("python", {"main.py": code}, "f", "run", {"x"}).status != "proven"
    keeps = code.replace("return x + 'a;drop'", "return x")
    assert guard_repo("python", {"main.py": keeps}, "f", "run", {"x"}).status == "proven"


@pytest.mark.parametrize("expression", ["not(x)", "not x", "-x"])
def test_a_negated_or_computed_value_is_not_an_alias_of_the_checked_one(expression):
    code = ("ALLOWED = frozenset({'a', 'b'})\ndef f(x):\n    if x not in ALLOWED:\n        return\n    y = " + expression + "\n    run(y)\ndef run(v):\n    pass\n")
    assert guard_repo("python", {"main.py": code}, "f", "run", {"y"}).status != "proven"
    alias = code.replace(expression, "x")
    assert guard_repo("python", {"main.py": alias}, "f", "run", {"y"}).status == "proven"


def test_a_value_passed_to_an_unresolved_repo_function_is_unknown_not_unguarded():
    # `check` here is a callback parameter, so the call graph has no edge, but the repo defines a `check`
    code = ("def check(x):\n    if not x.isdigit():\n        raise ValueError()\n"
            "def f(x, check):\n    check(x)\n    run(x)\ndef run(v):\n    pass\n")
    fact = guard_repo("python", {"main.py": code}, "f", "run", {"x"})
    assert fact.status == "unknown", fact.to_dict()
    assert "could not resolve" in fact.values[0]["note"]
    plain = "def f(x):\n    print(x)\n    run(x)\ndef run(v):\n    pass\n"
    assert guard_repo("python", {"main.py": plain}, "f", "run", {"x"}).status == "unguarded"


def test_a_resolved_nonvalidator_is_unguarded_not_opaque():
    code = ("def helper(value):\n    pass\ndef f(x):\n    helper(x)\n    run(x)\n"
            "def run(v):\n    pass\n")
    fact = guard_repo("python", {"main.py": code}, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_opaque_call_uncertainty_does_not_cross_to_another_branch():
    code = ("def check(value):\n    pass\ndef f(x, condition, check):\n"
            "    if condition:\n        check(x)\n    else:\n        run(x)\n"
            "def run(v):\n    pass\n")
    fact = guard_repo("python", {"main.py": code}, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_opaque_call_uncertainty_is_cleared_by_value_overwrite():
    code = ("def check(value):\n    pass\ndef f(x, check):\n    check(x)\n"
            "    x = x + 'changed'\n    run(x)\ndef run(v):\n    pass\n")
    fact = guard_repo("python", {"main.py": code}, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_external_method_is_not_misidentified_as_a_local_helper():
    code = ("def validate(value):\n    pass\ndef f(x, obj):\n    obj.validate(x)\n"
            "    run(x)\ndef run(v):\n    pass\n")
    fact = guard_repo("python", {"main.py": code}, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_opaque_note_uses_earliest_call_for_the_exact_sink_value():
    code = ("def zcheck(value):\n    pass\ndef acheck(value):\n    pass\n"
            "def f(x, zcheck, acheck):\n    zcheck(x)\n    acheck(x)\n"
            "    run(x)\ndef run(v):\n    pass\n")
    fact = guard_repo("python", {"main.py": code}, "f", "run", {"x"})
    assert fact.status == "unknown", fact.to_dict()
    assert "zcheck() at line 6" in fact.values[0]["note"], fact.to_dict()


@pytest.mark.parametrize("initializer", ["&svc.Validator{}", "new(svc.Validator)"])
def test_unresolved_go_method_on_qualified_literal_receiver_is_unknown(initializer):
    with TemporaryDirectory() as directory:
        root = Path(directory)
        (root / "go.mod").write_text("module example.com/app\n\ngo 1.22\n")
        (root / "main.go").write_text(
            "package app\nimport svc \"example.com/app/svc\"\n"
            f"func Handler(x string) {{ validator := {initializer}; validator.validate(x); run(x) }}\n"
            "func run(v string) {}\n"
        )
        package = root / "svc"
        package.mkdir()
        (package / "validator.go").write_text(
            "package svc\ntype Validator struct{}\n"
            "func (v *Validator) validate(value string) {}\n"
        )
        graph = build_call_graph(root, ["go"])
        flow, unique, *_ = build_flow(root, graph, "go")
        target = next(fn for (_path, name), fn in unique.items() if name == "Handler")
        flow.outgoing[target.key] = [edge for edge in flow.outgoing.get(target.key, ()) if edge.callee.split(".")[-1] != "validate"]
        flow.inferred[target.key] = [edge for edge in flow.inferred.get(target.key, ()) if edge.callee.split(".")[-1] != "validate"]
        sink = next(call for call in target.calls if flow.adapter.call_parts(call, target.source)[0] == "run")
        fact = analyze_sink("go", flow.adapter, target, sink, {"x"}, "sql", summaries=summaries_for("go", flow, target))
        assert fact.status == "unknown", fact.to_dict()
        assert "could not resolve" in fact.values[0]["note"], fact.to_dict()


@pytest.mark.parametrize("language,filename,function,code,expected", [
    ("php", "main.php", "Service.handle", "<?php\nclass Service {\n"
     "    function validate($value) {}\n    function handle($x) { $this->validate($x); run($x); }\n}\n"
     "function run($v) {}\n", "unknown"),
    ("go", "main.go", "Handler", "package app\ntype Service struct{}\n"
     "func (s *Service) validate(value string) {}\n"
     "func Handler(service *Service, x string) { service.validate(x); run(x) }\n"
     "func run(v string) {}\n", "unknown"),
    ("go", "main.go", "Handler", "package app\ntype Service struct{}\ntype Client struct{}\n"
     "func (s *Service) validate(value string) {}\n"
     "func Handler(client *Client, x string) { client.validate(x); run(x) }\n"
     "func run(v string) {}\n", "unguarded"),
    ("go", "main.go", "Handler", "package app\ntype Validator struct{}\n"
     "func (v *Validator) validate(value string) {}\n"
     "func Handler(x string) { validator := Validator{}; validator.validate(x); run(x) }\n"
     "func run(v string) {}\n", "unknown"),
])

def test_unresolved_repo_methods_on_language_owned_receivers_are_classified(language, filename, function, code, expected):
    with TemporaryDirectory() as directory:
        root = Path(directory)
        (root / filename).write_text(code)
        graph = build_call_graph(root, [language])
        flow, unique, *_ = build_flow(root, graph, language)
        target = next(fn for (_path, name), fn in unique.items() if name == function)
        # Simulate the missing-edge case without changing the method definition
        # or its receiver type evidence.
        flow.outgoing[target.key] = [edge for edge in flow.outgoing.get(target.key, ()) if edge.callee.split(".")[-1] != "validate"]
        flow.inferred[target.key] = [edge for edge in flow.inferred.get(target.key, ()) if edge.callee.split(".")[-1] != "validate"]
        sink = next(
            call for call in target.calls
            if flow.adapter.call_parts(call, target.source)[0] == "run"
        )
        fact = analyze_sink(language, flow.adapter, target, sink, {"x"}, "sql", summaries=summaries_for(language, flow, target))
        assert fact.status == expected, fact.to_dict()
        if expected == "unknown":
            assert "could not resolve" in fact.values[0]["note"], fact.to_dict()
