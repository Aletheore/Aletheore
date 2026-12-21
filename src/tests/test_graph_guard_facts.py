"""Path-sensitive guard facts across every graph-taint language.

Each language gets the same scenarios, built from small syntax pieces:

* an early-exit check that dominates the sink            -> proven
* a check inside an unrelated branch                      -> unguarded (check does not dominate)
* the value rewritten after the check                     -> unguarded (overwrite)
* the check made on an alias of the sink's value          -> proven (alias linked)
* no check at all                                         -> unguarded
* the sink inside the passing branch / failing else       -> proven
* a weak (unanchored) regex                               -> unknown
* a check inside a loop body, sink after the loop         -> unguarded
"""

from __future__ import annotations

import pytest

from tests.guard_harness import guard

# per language: skeleton(body) -> source; every piece is a statement/expression string for ``x``
PIECES = {
    "python": {
        "wrap": lambda body: "import re\ndef f(x, c):\n" + "".join(f"    {line}\n" for line in body.splitlines()) + "\ndef run(v):\n    pass\n",
        "neg": 'not re.fullmatch(r"[0-9]+", x)', "pos": 're.fullmatch(r"[0-9]+", x)',
        "weak": 'not re.search(r"[0-9]+", x)',
        "if": lambda cond, body, other=None: f"if {cond}:\n    {body}\n".replace("\n    \n", "\n") + (f"else:\n    {other}\n" if other else ""),
        "exit": "return", "sink": "run(x)", "over": 'x = x + "a"', "alias": lambda y, x: f"{y} = {x}", "neg_alias": 'not re.fullmatch(r"[0-9]+", y)',
        "loop": lambda body: f"for i in range(3):\n    {body}\n",
    },
    "javascript": {
        "wrap": lambda body: "function f(x, c) {\n" + body + "\n}\nfunction run(v) {}\n",
        "neg": "!/^[0-9]+$/.test(x)", "pos": "/^[0-9]+$/.test(x)", "weak": "!/[0-9]+/.test(x)",
        "if": lambda cond, body, other=None: f"if ({cond}) {{ {body} }}" + (f" else {{ {other} }}" if other else ""),
        "exit": "return;", "sink": "run(x);", "over": 'x = x + "a";', "alias": lambda y, x: f"const {y} = {x};",
        "neg_alias": "!/^[0-9]+$/.test(y)",
        "loop": lambda body: f"for (let i = 0; i < 3; i++) {{ {body} }}",
    },
    "java": {
        "wrap": lambda body: "class A {\n static void f(String x, boolean c) {\n" + body + "\n }\n static void run(String v) {}\n}\n",
        "neg": '!x.matches("[0-9]+")', "pos": 'x.matches("[0-9]+")', "weak": '!x.startsWith("/base")',
        "if": lambda cond, body, other=None: f"if ({cond}) {{ {body} }}" + (f" else {{ {other} }}" if other else ""),
        "exit": "return;", "sink": "run(x);", "over": 'x = x + "a";', "alias": lambda y, x: f"String {y} = {x};",
        "neg_alias": '!y.matches("[0-9]+")',
        "loop": lambda body: f"for (int i = 0; i < 3; i++) {{ {body} }}",
    },
    "csharp": {
        "wrap": lambda body: "using System.Text.RegularExpressions;\nclass A {\n static void f(string x, bool c) {\n" + body + "\n }\n static void run(string v) {}\n}\n",
        "neg": '!Regex.IsMatch(x, @"^[0-9]+$")', "pos": 'Regex.IsMatch(x, @"^[0-9]+$")', "weak": '!Regex.IsMatch(x, @"[0-9]+")',
        "if": lambda cond, body, other=None: f"if ({cond}) {{ {body} }}" + (f" else {{ {other} }}" if other else ""),
        "exit": "return;", "sink": "run(x);", "over": 'x = x + "a";', "alias": lambda y, x: f"var {y} = {x};",
        "neg_alias": '!Regex.IsMatch(y, @"^[0-9]+$")',
        "loop": lambda body: f"for (int i = 0; i < 3; i++) {{ {body} }}",
    },
    "go": {
        "wrap": lambda body: 'package a\nimport "regexp"\nfunc f(x string, c bool) {\n' + body + "\n}\nfunc run(v string) {}\n",
        "neg": '!regexp.MustCompile("^[0-9]+$").MatchString(x)', "pos": 'regexp.MustCompile("^[0-9]+$").MatchString(x)',
        "weak": '!regexp.MustCompile("[0-9]+").MatchString(x)',
        "if": lambda cond, body, other=None: f"if {cond} {{ {body} }}" + (f" else {{ {other} }}" if other else ""),
        "exit": "return", "sink": "run(x)", "over": 'x = x + "a"', "alias": lambda y, x: f"{y} := {x}",
        "neg_alias": '!regexp.MustCompile("^[0-9]+$").MatchString(y)',
        "loop": lambda body: f"for i := 0; i < 3; i++ {{ {body} }}",
    },
    "php": {
        "wrap": lambda body: "<?php\nfunction f($x, $c) {\n" + body + "\n}\nfunction run($v) {}\n",
        "neg": "!preg_match('/\\A[0-9]+\\z/', $x)", "pos": "preg_match('/\\A[0-9]+\\z/', $x)", "weak": "!preg_match('/[0-9]+/', $x)",
        "if": lambda cond, body, other=None: f"if ({cond}) {{ {body} }}" + (f" else {{ {other} }}" if other else ""),
        "exit": "return;", "sink": "run($x);", "over": '$x = $x . "a";', "alias": lambda y, x: f"${y} = ${x};",
        "neg_alias": "!preg_match('/\\A[0-9]+\\z/', $y)",
        "loop": lambda body: f"for ($i = 0; $i < 3; $i++) {{ {body} }}",
        "var": lambda name: f"${name}",
    },
    "ruby": {
        "wrap": lambda body: "def f(x, c)\n" + "".join(f"  {line}\n" for line in body.splitlines()) + "end\ndef run(v)\nend\n",
        "neg": "!x.match?(/\\A[0-9]+\\z/)", "pos": "x.match?(/\\A[0-9]+\\z/)", "weak": "!x.match?(/[0-9]+/)",
        "if": lambda cond, body, other=None: f"if {cond}\n  {body}\n" + (f"else\n  {other}\n" if other else "") + "end",
        "exit": "return", "sink": "run(x)", "over": 'x = x + "a"', "alias": lambda y, x: f"{y} = {x}",
        "neg_alias": "!y.match?(/\\A[0-9]+\\z/)",
        "loop": lambda body: f"3.times do |i|\n  {body}\nend",
    },
    "rust": {
        "wrap": lambda body: "use regex::Regex;\nfn f(mut x: String, c: bool) {\n" + body + "\n}\nfn run(v: &String) {}\n",
        "neg": '!Regex::new("^[0-9]+$").unwrap().is_match(&x)', "pos": 'Regex::new("^[0-9]+$").unwrap().is_match(&x)',
        "weak": '!Regex::new("[0-9]+").unwrap().is_match(&x)',
        "if": lambda cond, body, other=None: f"if {cond} {{ {body} }}" + (f" else {{ {other} }}" if other else ""),
        "exit": "return;", "sink": "run(&x);", "over": 'x = format!("{}a", x);', "alias": lambda y, x: f"let {y} = &{x};",
        "neg_alias": '!Regex::new("^[0-9]+$").unwrap().is_match(y)',
        "loop": lambda body: f"for i in 0..3 {{ {body} }}",
    },
    "kotlin": {
        "wrap": lambda body: "fun f(x: String, c: Boolean) {\n" + body + "\n}\nfun run(v: String) {}\n",
        "neg": '!x.matches(Regex("[0-9]+"))', "pos": 'x.matches(Regex("[0-9]+"))', "weak": '!x.startsWith("/base")',
        "if": lambda cond, body, other=None: f"if ({cond}) {{ {body} }}" + (f" else {{ {other} }}" if other else ""),
        "exit": "return", "sink": "run(x)", "over": 'x = x + "a"', "alias": lambda y, x: f"val {y} = {x}",
        "neg_alias": '!y.matches(Regex("[0-9]+"))',
        "loop": lambda body: f"for (i in 0..3) {{ {body} }}",
        "param": "var x",
    },
    "swift": {
        "wrap": lambda body: "func f(x: String, c: Bool) {\n    var x = x\n" + body + "\n}\nfunc run(_ v: String) {}\n",
        "neg": 'x.range(of: "^[0-9]+$", options: .regularExpression) == nil',
        "pos": 'x.range(of: "^[0-9]+$", options: .regularExpression) != nil',
        "weak": 'x.range(of: "[0-9]+", options: .regularExpression) == nil',
        "if": lambda cond, body, other=None: f"if {cond} {{ {body} }}" + (f" else {{ {other} }}" if other else ""),
        "exit": "return", "sink": "run(x)", "over": 'x = x + "a"', "alias": lambda y, x: f"let {y} = {x}",
        "neg_alias": 'y.range(of: "^[0-9]+$", options: .regularExpression) == nil',
        "loop": lambda body: f"for i in 0..<3 {{ {body} }}",
    },
    "c_cpp": {
        "wrap": lambda body: "#include <regex>\n#include <string>\nvoid run(std::string v) {}\nvoid f(std::string x, bool c) {\n" + body + "\n}\n",
        "neg": '!std::regex_match(x, std::regex("[0-9]+"))', "pos": 'std::regex_match(x, std::regex("[0-9]+"))',
        "weak": '!std::regex_search(x, std::regex("[0-9]+"))',
        "if": lambda cond, body, other=None: f"if ({cond}) {{ {body} }}" + (f" else {{ {other} }}" if other else ""),
        "exit": "return;", "sink": "run(x);", "over": 'x = x + "a";', "alias": lambda y, x: f"std::string {y} = {x};",
        "neg_alias": '!std::regex_match(y, std::regex("[0-9]+"))',
        "loop": lambda body: f"for (int i = 0; i < 3; i++) {{ {body} }}",
    },
}

LANGUAGES = sorted(PIECES)


def _scenario(language: str, name: str) -> str:
    p = PIECES[language]
    cond_c = p.get("var", lambda n: n)("c")
    cond_c = "c" if language not in {"php"} else "$c"
    guard_exit = p["if"](p["neg"], p["exit"])
    sink = p["sink"]
    if name == "dominates":
        return p["wrap"](f"{guard_exit}\n{sink}")
    if name == "other-branch":
        inner = guard_exit if language not in {"python", "ruby"} else guard_exit.rstrip("\n").replace("\n", "\n    " if language == "python" else "\n  ")
        return p["wrap"](f"{p['if'](cond_c, inner)}\n{sink}")
    if name == "overwritten":
        return p["wrap"](f"{guard_exit}\n{p['over']}\n{sink}")
    if name == "alias":
        y = "y"
        alias = p["alias"](y if language != "php" else "y", "x" if language != "php" else "x")
        return p["wrap"](f"{alias}\n{p['if'](p['neg_alias'], p['exit'])}\n{sink}")
    if name == "none":
        return p["wrap"](sink)
    if name == "positive-branch":
        return p["wrap"](p["if"](p["pos"], sink))
    if name == "else-branch":
        return p["wrap"](p["if"](p["neg"], p["exit"], sink))
    if name == "weak":
        return p["wrap"](f"{p['if'](p['weak'], p['exit'])}\n{sink}")
    if name == "loop":
        return p["wrap"](f"{p['loop'](p['if'](p['neg'], p['exit']))}\n{sink}")
    raise KeyError(name)


def _run(language: str, name: str):
    return guard(language, _scenario(language, name), "f", "run", {"x"})


@pytest.mark.parametrize("language", LANGUAGES)
def test_early_exit_check_dominates_the_sink(language):
    fact = _run(language, "dominates")
    assert fact.status == "proven", fact.to_dict()
    assert [check.dominates for check in fact.checks] == ["yes"]


@pytest.mark.parametrize("language", LANGUAGES)
def test_check_in_an_unrelated_branch_does_not_dominate(language):
    fact = _run(language, "other-branch")
    assert fact.status == "unguarded", fact.to_dict()
    assert all(check.dominates == "no" for check in fact.checks), fact.to_dict()


@pytest.mark.parametrize("language", LANGUAGES)
def test_overwrite_after_the_check_voids_it(language):
    fact = _run(language, "overwritten")
    assert fact.status == "unguarded", fact.to_dict()
    assert fact.checks and fact.checks[0].dominates == "no"
    assert "rewritten" in fact.checks[0].reason


@pytest.mark.parametrize("language", LANGUAGES)
def test_check_on_an_alias_validates_the_shared_value(language):
    fact = _run(language, "alias")
    assert fact.status == "proven", fact.to_dict()
    check = fact.checks[0]
    assert check.validates.lstrip("$") == "y" and check.dominates == "yes"
    assert any(alias.lstrip("$") == "x" for alias in check.aliases)


@pytest.mark.parametrize("language", LANGUAGES)
def test_no_check_is_unguarded(language):
    fact = _run(language, "none")
    assert fact.status == "unguarded" and fact.checks == []


@pytest.mark.parametrize("language", LANGUAGES)
def test_sink_inside_the_passing_branch_is_guarded(language):
    assert _run(language, "positive-branch").status == "proven"


@pytest.mark.parametrize("language", LANGUAGES)
def test_sink_in_the_else_of_a_failing_check_is_guarded(language):
    assert _run(language, "else-branch").status == "proven"


@pytest.mark.parametrize("language", LANGUAGES)
def test_weak_check_is_unknown_not_proven(language):
    fact = _run(language, "weak")
    assert fact.status == "unknown", fact.to_dict()


@pytest.mark.parametrize("language", LANGUAGES)
def test_check_inside_a_loop_body_does_not_guard_the_code_after_the_loop(language):
    fact = _run(language, "loop")
    assert fact.status == "unguarded", fact.to_dict()
