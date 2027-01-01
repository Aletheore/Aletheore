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

from aletheore.static_analysis.graph_guard_facts import _javascript_regex_literal
from aletheore.static_analysis.graph_guard_models import regex_guarantee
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
        "neg": '!Regex.IsMatch(x, @"^[0-9]+\\z")', "pos": 'Regex.IsMatch(x, @"^[0-9]+\\z")', "weak": '!Regex.IsMatch(x, @"[0-9]+")',
        "if": lambda cond, body, other=None: f"if ({cond}) {{ {body} }}" + (f" else {{ {other} }}" if other else ""),
        "exit": "return;", "sink": "run(x);", "over": 'x = x + "a";', "alias": lambda y, x: f"var {y} = {x};",
        "neg_alias": '!Regex.IsMatch(y, @"^[0-9]+\\z")',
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
        "neg": 'x.range(of: "^[0-9]+\\\\z", options: .regularExpression) == nil',
        "pos": 'x.range(of: "^[0-9]+\\\\z", options: .regularExpression) != nil',
        "weak": 'x.range(of: "[0-9]+", options: .regularExpression) == nil',
        "if": lambda cond, body, other=None: f"if {cond} {{ {body} }}" + (f" else {{ {other} }}" if other else ""),
        "exit": "return", "sink": "run(x)", "over": 'x = x + "a"', "alias": lambda y, x: f"let {y} = {x}",
        "neg_alias": 'y.range(of: "^[0-9]+\\\\z", options: .regularExpression) == nil',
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


# ---------------------------------------------------------------------------- boolean logic

def _wrap(language: str, body: str) -> str:
    return PIECES[language]["wrap"](body)


@pytest.mark.parametrize("language", LANGUAGES)
def test_or_of_failing_checks_still_dominates_when_every_operand_exits(language):
    p = PIECES[language]
    other = {"python": "c", "php": "$c", "ruby": "c"}.get(language, "c")
    # `if (!valid(x) || c) return;` -- the rest of the function only runs when valid(x) held
    cond = p["neg"] + {"python": " or ", "ruby": " || "}.get(language, " || ") + other
    fact = guard(language, _wrap(language, f"{p['if'](cond, p['exit'])}\n{p['sink']}"), "f", "run", {"x"})
    assert fact.status == "proven", fact.to_dict()


@pytest.mark.parametrize("language", LANGUAGES)
def test_and_with_another_condition_does_not_prove_the_negative_branch(language):
    p = PIECES[language]
    # `if (!valid(x) && c) return;` -- when c is false execution continues with x unchecked
    joiner = {"python": " and "}.get(language, " && ")
    cond = p["neg"] + joiner + "c"
    fact = guard(language, _wrap(language, f"{p['if'](cond, p['exit'])}\n{p['sink']}"), "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


@pytest.mark.parametrize("language", LANGUAGES)
def test_check_before_a_branch_survives_a_join_but_an_overwrite_in_one_arm_does_not(language):
    p = PIECES[language]
    guard_exit = p["if"](p["neg"], p["exit"])
    # a branch arm that rewrites x makes the value at the join unvalidated
    rewrite = p["if"]("c", p["over"])
    fact = guard(language, _wrap(language, f"{guard_exit}\n{rewrite}\n{p['sink']}"), "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()
    assert fact.checks and fact.checks[0].dominates == "no"
    safe = guard(language, _wrap(language, f"{guard_exit}\n{p['if']('c', p['sink'])}\n{p['sink']}"), "f", "run", {"x"})
    assert safe.status == "proven", safe.to_dict()


# ---------------------------------------------------------------------------- native predicates

NATIVE = {
    "python": ("def f(x):\n    if not x.isdigit():\n        return\n    run(x)\ndef run(v):\n    pass\n", {}),
    "javascript": ("function f(x) { if (!validator.isInt(x)) { return; } run(x); }\nfunction run(v) {}\n", {}),
    "java": ("class A { static void f(String x) { if (!StringUtils.isNumeric(x)) { return; } run(x); } static void run(String v) {} }\n", {}),
    "csharp": ("class A { static void f(string x) { if (!int.TryParse(x, out var n)) { return; } run(x); } static void run(string v) {} }\n", {}),
    "php": ("<?php\nfunction f($x) { if (!ctype_digit($x)) { return; } run($x); }\nfunction run($v) {}\n", {}),
    "go": ("package a\nimport \"slices\"\nfunc f(x string) { if !slices.Contains([]string{\"1\", \"2\"}, x) { return }; run(x) }\nfunc run(v string) {}\n", {}),
    "ruby": ("def f(x)\n  return unless [\"1\", \"2\"].include?(x)\n  run(x)\nend\ndef run(v)\nend\n", {}),
    "rust": ("const ALLOWED: [&str; 2] = [\"1\", \"2\"];\nfn f(x: String) { if !ALLOWED.contains(&x.as_str()) { return; } run(&x); }\nfn run(v: &String) {}\n", {}),
    "kotlin": ("val ALLOWED = setOf(\"1\", \"2\")\nfun f(x: String) { if (x !in ALLOWED) { return }; run(x) }\nfun run(v: String) {}\n", {}),
    "swift": ("let ALLOWED = [\"1\", \"2\"]\nfunc f(x: String) { if !ALLOWED.contains(x) { return }; run(x) }\nfunc run(_ v: String) {}\n", {}),
    "c_cpp": ("#include <string>\nvoid run(std::string v) {}\nvoid f(std::string x) { if (x != \"1\") { return; } run(x); }\n", {}),
}


@pytest.mark.parametrize("language", sorted(NATIVE))
def test_native_predicate_forms_prove_the_sink(language):
    code, _ = NATIVE[language]
    fact = guard(language, code, "f", "run", {"x"})
    assert fact.status == "proven", fact.to_dict()
    assert fact.checks and fact.checks[0].dominates == "yes"


def test_allowlist_membership_against_a_non_constant_container_is_weak():
    code = "def f(x, items):\n    if x not in items:\n        return\n    run(x)\ndef run(v):\n    pass\n"
    fact = guard("python", code, "f", "run", {"x"})
    assert fact.status == "unknown" and fact.checks[0].assurance == "weak"


def test_python_membership_against_a_constant_set_is_an_allowlist():
    code = "def f(x):\n    if x not in {'a', 'b'}:\n        return\n    run(x)\ndef run(v):\n    pass\n"
    fact = guard("python", code, "f", "run", {"x"})
    assert fact.status == "proven" and fact.checks[0].kind == "allowlist"


def test_names_do_not_prove_a_runtime_populated_allowlist():
    code = "def f(x, values):\n    note = \"OPTIONS = frozenset({'safe'})\"\n    OPTIONS = values\n    if x not in OPTIONS:\n        return\n    run(x)\ndef run(v):\n    pass\n"
    fact = guard("python", code, "f", "run", {"x"})
    assert fact.status == "unknown" and fact.checks[0].assurance == "weak"


@pytest.mark.parametrize("language,code", [
    ("python", "def f(x, supplied):\n    OPTIONS = frozenset(supplied)\n    if x not in OPTIONS: return\n    run(x)\ndef run(v): pass\n"),
    ("javascript", "function f(x, supplied) { const OPTIONS = Object.freeze(supplied); if (!OPTIONS.includes(x)) return; run(x); } function run(v) {}\n"),
    ("java", "import java.util.Set; class A { void f(String x, String supplied) { Set<String> OPTIONS = Set.of(supplied); if (!OPTIONS.contains(x)) return; run(x); } void run(String v) {} }\n"),
    ("kotlin", "fun f(x: String, supplied: String) { val OPTIONS = setOf(supplied); if (x !in OPTIONS) return; run(x) }\nfun run(v: String) {}\n"),
    ("swift", "func f(x: String, supplied: String) { let OPTIONS = [supplied]; if !OPTIONS.contains(x) { return }; run(x) }\nfunc run(_ v: String) {}\n"),
])
def test_immutable_container_constructor_with_computed_values_is_not_proven(language, code):
    fact = guard(language, code, "f", "run", {"x"})
    assert fact.status != "proven", fact.to_dict()


def test_dictionary_allowlist_requires_literal_keys_and_values():
    code = "def f(x, supplied):\n    if x not in {'safe': supplied}:\n        return\n    run(x)\ndef run(v):\n    pass\n"
    fact = guard("python", code, "f", "run", {"x"})
    assert fact.status == "unknown" and fact.checks[0].assurance == "weak"


def test_comments_cannot_turn_a_dynamic_allowlist_declaration_into_literal_proof():
    code = ('ALLOWED = load_from_db()\n# ALLOWED = frozenset(["safe"])\n'
            'def f(x):\n    if x not in ALLOWED: return\n    run(x)\ndef run(v): pass\n')
    fact = guard("python", code, "f", "run", {"x"})
    assert fact.status == "unknown" and fact.checks[0].assurance == "weak", fact.to_dict()


def test_rust_const_allowlist_proof_does_not_cross_into_a_later_declaration():
    code = ('const ALLOWED: X = get();\nconst LATER: Y = &["safe"];\n'
            'fn f(x: String) { if !ALLOWED.contains(&x) { return; } run(&x); }\n'
            'fn run(v: &String) {}\n')
    fact = guard("rust", code, "f", "run", {"x"})
    assert fact.status == "unknown" and fact.checks[0].assurance == "weak", fact.to_dict()


def test_rust_const_literal_allowlist_remains_proven():
    code = "const ALLOWED: [&str; 2] = [\"a\", \"b\"];\nfn f(x: String) { if !ALLOWED.contains(&x.as_str()) { return; } run(&x); }\nfn run(v: &String) {}\n"
    fact = guard("rust", code, "f", "run", {"x"})
    assert fact.status == "proven" and fact.checks[0].kind == "allowlist"


def test_path_containment_protects_only_path_sinks():
    code = "def f(p, base):\n    if not p.is_relative_to(base):\n        return\n    run(p)\ndef run(v):\n    pass\n"
    path = guard("python", code, "f", "run", {"p"}, "path")
    assert path.status == "unknown" and path.checks[0].assurance == "weak", path.to_dict()
    other = guard("python", code, "f", "run", {"p"}, "sql")
    assert other.status != "proven", other.to_dict()  # contains the value, does not stop injection


def test_untrusted_root_and_unresolved_path_cannot_prove_path_containment():
    code = ("def f(p, root):\n    if not p.resolve().is_relative_to(root.resolve()):\n"
            "        return\n    run(p)\ndef run(v):\n    pass\n")
    fact = guard("python", code, "f", "run", {"p"}, "path")
    assert fact.status != "proven", fact.to_dict()


def test_resolved_candidate_and_trusted_root_prove_relative_to_containment():
    code = ("from pathlib import Path\ndef f(name):\n    root = Path('/srv/items').resolve()\n"
            "    candidate = (root / name).resolve()\n    if not candidate.is_relative_to(root):\n"
            "        return\n    run(candidate)\ndef run(v):\n    pass\n")
    fact = guard("python", code, "f", "run", {"candidate"}, "path")
    assert fact.status == "proven", fact.to_dict()
    assert any(check.kind == "path-containment" and check.assurance == "strong" for check in fact.checks)


def test_resolved_commonpath_proves_containment_of_the_exact_sink_value():
    code = ("import os\nfrom pathlib import Path\ndef f(name):\n    root = Path('/srv/items').resolve()\n"
            "    candidate = (root / name).resolve()\n    if os.path.commonpath([root, candidate]) != root:\n"
            "        return\n    run(candidate)\ndef run(v):\n    pass\n")
    fact = guard("python", code, "f", "run", {"candidate"}, "path")
    assert fact.status == "proven", fact.to_dict()
    assert any(check.kind == "path-containment" and check.assurance == "strong" for check in fact.checks)


def test_isnan_negation_semantics():
    code = "function f(x) { if (isNaN(x)) { return; } run(x); }\nfunction run(v) {}\n"
    assert guard("javascript", code, "f", "run", {"x"}).status == "proven"
    wrong = "function f(x) { if (!isNaN(x)) { return; } run(x); }\nfunction run(v) {}\n"
    assert guard("javascript", wrong, "f", "run", {"x"}).status == "unguarded"


def test_number_isnan_does_not_prove_numeric_input():
    code = "function f(x) { if (Number.isNaN(x)) { return; } run(x); }\nfunction run(v) {}\n"
    assert guard("javascript", code, "f", "run", {"x"}).status == "unguarded"


def test_shadowed_global_isnan_does_not_prove_numeric_input():
    cases = [
        "function isNaN(value) { return false; }\n",
        "const {isNaN} = {isNaN: () => false};\n",
        "globalThis.isNaN = () => false;\n",
        "const check = function isNaN(value) { return isNaN(value); };\n",
        "function helper() { try {} catch (isNaN) { isNaN(1); } }\n",
    ]
    for declaration in cases:
        code = declaration + "function f(x) { if (isNaN(x)) return; run(x); }\nfunction run(v) {}\n"
        assert guard("javascript", code, "f", "run", {"x"}).status == "unguarded", declaration


@pytest.mark.parametrize("check", [
    "if (!Number.isInteger(x)) return;",
    "if (!validator.isAlphanumeric(x)) return;",
])
def test_numeric_and_charset_guards_do_not_prove_ssrf_safe(check):
    code = f"function f(x) {{ {check} run(x); }}\nfunction run(v) {{}}\n"
    assert guard("javascript", code, "f", "run", {"x"}, "ssrf").status == "unguarded"


def test_validators_do_not_prove_unknown_generic_sink_safe():
    code = "function f(x) { if (!Number.isInteger(x)) return; run(x); }\nfunction run(v) {}\n"
    assert guard("javascript", code, "f", "run", {"x"}, "generic").status == "unguarded"


# ---------------------------------------------------------------------------- conversions, try, switch

def test_python_try_conversion_with_exiting_handler_validates_the_value():
    code = "def f(x):\n    try:\n        int(x)\n    except ValueError:\n        return\n    run(x)\ndef run(v):\n    pass\n"
    assert guard("python", code, "f", "run", {"x"}).status == "proven"


def test_python_try_conversion_with_falling_through_handler_does_not():
    code = "def f(x):\n    try:\n        int(x)\n    except ValueError:\n        pass\n    run(x)\ndef run(v):\n    pass\n"
    assert guard("python", code, "f", "run", {"x"}).status == "unguarded"


def test_java_parse_int_before_the_sink_validates_the_string():
    code = "class A { static void f(String x) { Integer.parseInt(x); run(x); } static void run(String v) {} }\n"
    assert guard("java", code, "f", "run", {"x"}).status == "proven"


def test_go_error_variable_from_atoi_links_the_check_to_the_string():
    code = ("package a\nimport \"strconv\"\nfunc f(x string) { n, err := strconv.Atoi(x); _ = n\n"
            "\tif err != nil { return }\n\trun(x) }\nfunc run(v string) {}\n")
    fact = guard("go", code, "f", "run", {"x"})
    assert fact.status == "proven", fact.to_dict()
    unchecked = code.replace("\tif err != nil { return }\n", "")
    assert guard("go", unchecked, "f", "run", {"x"}).status == "unguarded"


def test_switch_with_a_default_that_exits_guards_the_code_after_it():
    code = ("def f(x, c):\n    match c:\n        case 1:\n            pass\n        case _:\n            return\n    run(x)\ndef run(v):\n    pass\n")
    fact = guard("python", code, "f", "run", {"x"})
    assert fact.status == "unguarded"  # no check on x anywhere: still reached, still unguarded
    checked = ("import re\ndef f(x, c):\n    match c:\n        case 1:\n            if not re.fullmatch(r'[0-9]+', x):\n                return\n"
               "        case _:\n            if not re.fullmatch(r'[0-9]+', x):\n                return\n    run(x)\ndef run(v):\n    pass\n")
    assert guard("python", checked, "f", "run", {"x"}).status == "proven"
    one_arm = checked.replace("        case _:\n            if not re.fullmatch(r'[0-9]+', x):\n                return\n", "        case _:\n            pass\n")
    assert guard("python", one_arm, "f", "run", {"x"}).status == "unguarded"


def test_check_inside_try_whose_handler_falls_through_is_not_a_guard():
    code = ("import re\ndef f(x):\n    try:\n        if not re.fullmatch(r'[0-9]+', x):\n            raise ValueError()\n"
            "    except ValueError:\n        pass\n    run(x)\ndef run(v):\n    pass\n")
    assert guard("python", code, "f", "run", {"x"}).status == "unguarded"


@pytest.mark.parametrize("stop", ["res.sendStatus(400);", "next();", "res.next();"])
def test_javascript_response_and_middleware_calls_do_not_stop_the_current_function(stop):
    code = ("function f(x) { if (!/^[0-9]+$/.test(x)) { " + stop + " } run(x); }\n"
            "function run(v) {}\n")
    fact = guard("javascript", code, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


@pytest.mark.parametrize("stop", ["ctx.next();", "middleware.next();", "iterator.next();", "this.next();"])
def test_arbitrary_javascript_next_methods_do_not_stop_the_current_function(stop):
    """Only language-level control flow can end a path; `.next()` is an ordinary call."""
    code = ("function f(x) { if (!/^[0-9]+$/.test(x)) { " + stop + " } run(x); }\n"
            "function run(v) {}\n")
    fact = guard("javascript", code, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


@pytest.mark.parametrize("stop", ["res.sendStatus(400);", "next();", "res.next();", "ctx.next();"])
def test_javascript_nonterminating_calls_cannot_complete_multiline_regex_guard(stop):
    # A multiline anchor accepts a digit prefix followed by a newline. Since
    # none of these calls ends JavaScript execution, the sink remains reachable
    # with that invalid value.
    code = ("function f(x) { if (!/^[0-9]+$/m.test(x)) { " + stop + " } run(x); }\n"
            "function run(v) {}\n")
    fact = guard("javascript", code, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_javascript_return_next_still_stops_the_current_path():
    code = ("function f(x) { if (!/^[0-9]+$/.test(x)) { return next(); } run(x); }\n"
            "function run(v) {}\n")
    fact = guard("javascript", code, "f", "run", {"x"})
    assert fact.status == "proven", fact.to_dict()


def test_javascript_global_process_exit_stops_the_current_path():
    code = ("function f(x) { if (!/^[0-9]+$/.test(x)) { process.exit(1); } run(x); }\n"
            "function run(v) {}\n")
    fact = guard("javascript", code, "f", "run", {"x"})
    assert fact.status == "proven", fact.to_dict()


@pytest.mark.parametrize("shadow", [
    "function f(x, process) { if (!/^[0-9]+$/.test(x)) { process.exit(1); } run(x); }",
    "function f(x) { const process = { exit() {} }; if (!/^[0-9]+$/.test(x)) { process.exit(1); } run(x); }",
])
def test_javascript_shadowed_process_exit_does_not_stop_the_current_path(shadow):
    fact = guard("javascript", shadow + "\nfunction run(v) {}\n", "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_go_builtin_panic_stops_the_current_path():
    code = ('package a\nimport "regexp"\nfunc f(x string) { if !regexp.MustCompile("^[0-9]+$").MatchString(x) { panic("invalid") }; run(x) }\n'
            "func run(v string) {}\n")
    fact = guard("go", code, "f", "run", {"x"})
    assert fact.status == "proven", fact.to_dict()


@pytest.mark.parametrize("shadow", [
    'func f(x string, panic func(any)) { if !regexp.MustCompile("^[0-9]+$").MatchString(x) { panic("invalid") }; run(x) }',
    'func f(x string, unused, panic func(any)) { if !regexp.MustCompile("^[0-9]+$").MatchString(x) { panic("invalid") }; run(x) }',
    'func f(x string) { panic := func(any) {}; if !regexp.MustCompile("^[0-9]+$").MatchString(x) { panic("invalid") }; run(x) }',
    'func panic(string) {}\nfunc f(x string) { if !regexp.MustCompile("^[0-9]+$").MatchString(x) { panic("invalid") }; run(x) }',
])
def test_shadowed_go_panic_does_not_stop_the_current_path(shadow):
    code = 'package a\nimport "regexp"\n' + shadow + "\nfunc run(v string) {}\n"
    fact = guard("go", code, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_unknown_external_import_disables_go_panic_builtin_proof():
    code = ('package a\nimport "regexp"\nimport "internal/uncertain-package"\n'
            'func f(x string) { if !regexp.MustCompile("^[0-9]+$").MatchString(x) { panic("invalid") }; run(x) }\n'
            "func run(v string) {}\n")
    fact = guard("go", code, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_go_package_scope_shadowing_from_sibling_file_does_not_prove_guard():
    from tests.guard_harness import guard_repo

    fact = guard_repo("go", {
        "main.go": ('package a\nimport "regexp"\nfunc f(x string) { if !regexp.MustCompile("^[0-9]+$").MatchString(x) { panic("invalid") }; run(x) }\n'
                    "func run(v string) {}\n"),
        "shadow.go": 'package a\nfunc panic(string) {}\n',
    }, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


@pytest.mark.parametrize("declaration", [
    'type panic string\n',
    'var unused, panic = 0, func(string) {}\n',
])
def test_go_sibling_type_and_multi_name_declarations_shadow_builtin_panic(declaration):
    from tests.guard_harness import guard_repo

    fact = guard_repo("go", {
        "main.go": ('package a\nimport "regexp"\nfunc f(x string) { if !regexp.MustCompile("^[0-9]+$").MatchString(x) { panic("invalid") }; run(x) }\n'
                    "func run(v string) {}\n"),
        "shadow.go": "package a\n" + declaration,
    }, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_go_local_type_conversion_named_panic_does_not_end_the_path():
    code = ('package a\nfunc f(x string) { type panic string; if x == "" { panic(x) }; run(x) }\n'
            'func run(v string) {}\n')
    fact = guard("go", code, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_go_skipped_file_disables_panic_builtin_proof():
    from tests.guard_harness import guard_repo

    fact = guard_repo("go", {
        "main.go": ('package a\nimport "regexp"\nfunc f(x string) { if !regexp.MustCompile("^[0-9]+$").MatchString(x) { panic("invalid") }; run(x) }\n'
                    "func run(v string) {}\n"),
        "unparsed.go": "package a\nfunc broken( {\n",
    }, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_java_system_exit_with_shadowing_class_does_not_prove_guard():
    code = ('class A { static class System { static void exit(int value) {} } '
            'static void f(String x) { if (!x.matches("[0-9]+")) { System.exit(1); } run(x); } '
            'static void run(String value) {} }')
    fact = guard("java", code, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_java_system_exit_with_shadowing_parameter_does_not_prove_guard():
    code = ('class A { static class FakeSystem { void exit(int value) {} } '
            'static void f(String x, FakeSystem System) { if (!x.matches("[0-9]+")) { System.exit(1); } run(x); } '
            'static void run(String value) {} }')
    fact = guard("java", code, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_java_imported_system_type_does_not_prove_guard():
    code = ('import fake.System; class A { static void f(String x) { if (!x.matches("[0-9]+")) '
            '{ System.exit(1); } run(x); } static void run(String value) {} }')
    fact = guard("java", code, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_real_java_system_exit_still_stops_the_current_path():
    code = ('class A { static void f(String x) { if (!x.matches("[0-9]+")) { System.exit(1); } run(x); } '
            'static void run(String value) {} }')
    fact = guard("java", code, "f", "run", {"x"})
    assert fact.status == "proven", fact.to_dict()


def test_csharp_environment_exit_with_shadowing_class_does_not_prove_guard():
    code = ('using System.Text.RegularExpressions; class A { static class Environment { public static void Exit(int value) {} } '
            'static void f(string x) { if (!Regex.IsMatch(x, @"^[0-9]+\\z")) { Environment.Exit(1); } run(x); } '
            'static void run(string value) {} }')
    fact = guard("csharp", code, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_csharp_environment_exit_with_shadowing_parameter_does_not_prove_guard():
    code = ('using System.Text.RegularExpressions; class A { class FakeEnvironment { public void Exit(int value) {} } '
            'static void f(string x, FakeEnvironment Environment) { if (!Regex.IsMatch(x, @"^[0-9]+\\z")) '
            '{ Environment.Exit(1); } run(x); } static void run(string value) {} }')
    fact = guard("csharp", code, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_csharp_environment_alias_does_not_prove_guard():
    code = ('using System.Text.RegularExpressions; using Environment = Fake.Environment; class A { '
            'static void f(string x) { if (!Regex.IsMatch(x, @"^[0-9]+$")) { Environment.Exit(1); } run(x); } '
            'static void run(string value) {} }')
    fact = guard("csharp", code, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_real_csharp_environment_exit_still_stops_the_current_path():
    code = ('using System.Text.RegularExpressions; class A { static void f(string x) { if (!Regex.IsMatch(x, @"^[0-9]+\\z")) '
            '{ Environment.Exit(1); } run(x); } static void run(string value) {} }')
    fact = guard("csharp", code, "f", "run", {"x"})
    assert fact.status == "proven", fact.to_dict()


def test_python_sys_exit_still_stops_the_current_path():
    code = ('import re\nimport sys\ndef f(x):\n    if not re.fullmatch(r"[0-9]+", x): sys.exit(1)\n    run(x)\n'
            "def run(value): pass\n")
    fact = guard("python", code, "f", "run", {"x"})
    assert fact.status == "proven", fact.to_dict()


@pytest.mark.parametrize(("imports", "exit_call", "expected"), [
    ('from sys import exit', 'exit(1)', "proven"),
    ('from os import abort', 'abort()', "proven"),
    ('from os import abort as stop', 'stop()', "proven"),
    ('from fake import exit', 'exit(1)', "unguarded"),
    ('from fake import abort', 'abort()', "unguarded"),
    ('import fake as sys', 'sys.exit(1)', "unguarded"),
])
def test_python_exit_import_resolution_is_conservative(imports, exit_call, expected):
    code = (f"import re\n{imports}\ndef f(x):\n    if not re.fullmatch(r'[0-9]+', x): {exit_call}\n    run(x)\n"
            "def run(value): pass\n")
    fact = guard("python", code, "f", "run", {"x"})
    assert fact.status == expected, fact.to_dict()


@pytest.mark.parametrize(("imports", "exit_call"), [
    ("from . import sys", "sys.exit(1)"),
    ("from .utils import exit", "exit(1)"),
])
def test_python_relative_imports_do_not_crash_guard_analysis(imports, exit_call):
    code = (f"import re\n{imports}\ndef f(x):\n    if not re.fullmatch(r'[0-9]+', x): {exit_call}\n    run(x)\n"
            "def run(value): pass\n")
    fact = guard("python", code, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


@pytest.mark.parametrize("shadow", [
    'def f(x, sys):\n    if not re.fullmatch(r"[0-9]+", x): sys.exit(1)\n    run(x)',
    'def f(x):\n    sys = Fake()\n    if not re.fullmatch(r"[0-9]+", x): sys.exit(1)\n    run(x)',
])
def test_shadowed_python_sys_exit_does_not_prove_guard(shadow):
    code = "import re\n" + shadow + "\ndef run(value): pass\n"
    fact = guard("python", code, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_python_exit_builtin_still_stops_the_current_path():
    code = ('import re\ndef f(x):\n    if not re.fullmatch(r"[0-9]+", x): exit(1)\n    run(x)\n'
            "def run(value): pass\n")
    fact = guard("python", code, "f", "run", {"x"})
    assert fact.status == "proven", fact.to_dict()


def test_shadowed_python_exit_parameter_does_not_prove_guard():
    code = ('import re\ndef f(x, exit):\n    if not re.fullmatch(r"[0-9]+", x): exit(1)\n    run(x)\n'
            "def run(value): pass\n")
    fact = guard("python", code, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_python_os_abort_still_stops_the_current_path():
    code = ('import os\nimport re\ndef f(x):\n    if not re.fullmatch(r"[0-9]+", x): os.abort()\n    run(x)\n'
            "def run(value): pass\n")
    fact = guard("python", code, "f", "run", {"x"})
    assert fact.status == "proven", fact.to_dict()


def test_shadowed_python_os_abort_does_not_prove_guard():
    code = ('import re\ndef f(x, os):\n    if not re.fullmatch(r"[0-9]+", x): os.abort()\n    run(x)\n'
            "def run(value): pass\n")
    fact = guard("python", code, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_python_sys_exit_is_not_hidden_by_unrelated_exit_parameter():
    code = ('import re\nimport sys\ndef f(x, exit):\n    if not re.fullmatch(r"[0-9]+", x): sys.exit(1)\n    run(x)\n'
            "def run(value): pass\n")
    assert guard("python", code, "f", "run", {"x"}).status == "proven"


def test_python_exit_default_and_attribute_name_do_not_shadow_builtin():
    code = ('import re\ndef f(x=exit):\n    obj.exit = 1\n    if not re.fullmatch(r"[0-9]+", x): exit(1)\n    run(x)\n'
            "def run(value): pass\n")
    assert guard("python", code, "f", "run", {"x"}).status == "proven"


def test_unqualified_python_abort_is_not_assumed_to_terminate():
    code = ('import re\ndef f(x):\n    if not re.fullmatch(r"[0-9]+", x): abort()\n    run(x)\n'
            "def run(value): pass\n")
    fact = guard("python", code, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_python_relative_os_import_is_not_a_stdlib_exit_alias():
    code = ('import re\ndef f(x):\n    from .os import abort\n'
            "    if not re.fullmatch(r'[0-9]+', x):\n        abort()\n    run(x)\ndef run(v):\n    pass\n")
    fact = guard("python", code, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_python_local_exit_import_does_not_leak_to_another_function():
    code = ('import re\nfrom helpers import abort\ndef f():\n    from os import abort\n'
            "def g(x):\n    if not re.fullmatch(r'[0-9]+', x):\n        abort()\n    run(x)\ndef run(v):\n    pass\n")
    fact = guard("python", code, "g", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_ruby_kernel_exit_still_stops_the_current_path():
    code = ('class A\n def f(x)\n  if !x.match?(/\\A[0-9]+\\z/)\n   exit(1)\n  end\n  run(x)\n end\n'
            " def run(value); end\nend\n")
    fact = guard("ruby", code, "f", "run", {"x"})
    assert fact.status == "proven", fact.to_dict()


def test_ruby_explicit_kernel_include_keeps_exit_nonreturning():
    code = ('class A\n include Kernel\n def f(x)\n  if !x.match?(/\\A[0-9]+\\z/)\n   exit(1)\n  end\n  run(x)\n end\n'
            " def run(value); end\nend\n")
    fact = guard("ruby", code, "f", "run", {"x"})
    assert fact.status == "proven", fact.to_dict()


@pytest.mark.parametrize("method_name", ["exit", "abort", "raise", "fail"])
def test_ruby_overridden_kernel_terminator_does_not_prove_guard(method_name):
    definition = f"def {method_name}(value); end"
    code = (f"class A\n {definition}\n def f(x)\n  if !x.match?(/\\A[0-9]+\\z/)\n   {method_name}(1)\n  end\n  run(x)\n end\n"
            " def run(value); end\nend\n")
    fact = guard("ruby", code, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_ruby_self_exit_respects_a_same_class_override():
    code = ("class A\n def exit(value); end\n def f(x)\n"
            "  if !x.match?(/\\A[0-9]+\\z/)\n   self.exit(1)\n  end\n  run(x)\n end\n"
            " def run(value); end\nend\n")
    assert guard("ruby", code, "f", "run", {"x"}).status == "unguarded"


def test_ruby_define_method_exit_does_not_prove_guard():
    code = ("class A\n define_method(:exit) { |value| }\n def f(x)\n  if !x.match?(/\\A[0-9]+\\z/)\n"
            "   exit(1)\n  end\n  run(x)\n end\n def run(value); end\nend\n")
    fact = guard("ruby", code, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_ruby_alias_method_exit_does_not_prove_guard():
    code = ("class A\n def replacement(value); end\n alias_method :exit, :replacement\n"
            " def f(x)\n  if !x.match?(/\\A[0-9]+\\z/)\n   exit(1)\n  end\n  run(x)\n end\n"
            " def run(value); end\nend\n")
    fact = guard("ruby", code, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_ruby_alias_keyword_exit_does_not_prove_guard():
    code = ("class A\n def replacement(value); end\n alias exit replacement\n"
            " def f(x)\n  if !x.match?(/\\A[0-9]+\\z/)\n   exit(1)\n  end\n  run(x)\n end\n"
            " def run(value); end\nend\n")
    fact = guard("ruby", code, "f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_ruby_reopened_class_in_sibling_file_disables_kernel_exit_proof():
    from tests.guard_harness import guard_repo

    fact = guard_repo("ruby", {
        "app.rb": ('class A\n def f(x)\n  if !x.match?(/\\A[0-9]+\\z/)\n   exit(1)\n  end\n  run(x)\n end\n'
                    " def run(value); end\nend\n"),
        "reopen.rb": "class A\n def exit(value); end\nend\n",
    }, "A.f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


@pytest.mark.parametrize("files", [
    {
        "app.rb": ('class A\n include ExternalExitHooks\n def f(x)\n  if !x.match?(/\\A[0-9]+\\z/)\n'
                   "   exit(1)\n  end\n  run(x)\n end\n def run(value); end\nend\n"),
    },
    {
        "app.rb": ('module ExitHooks\n def exit(value); end\nend\nclass A\n include ExitHooks\n'
                   ' def f(x)\n  if !x.match?(/\\A[0-9]+\\z/)\n   exit(1)\n  end\n  run(x)\n end\n'
                   " def run(value); end\nend\n"),
    },
])
def test_ruby_included_module_exit_override_does_not_prove_guard(files):
    from tests.guard_harness import guard_repo

    fact = guard_repo("ruby", files, "A.f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_ruby_second_included_module_exit_override_is_respected_across_files():
    from tests.guard_harness import guard_repo

    fact = guard_repo("ruby", {
        "app.rb": ("module Innocuous; end\nclass A\n include Innocuous, EvilHooks\n"
                   " def f(x)\n  if !x.match?(/\\A[0-9]+\\z/)\n   exit(1)\n  end\n  run(x)\n end\n"
                   " def run(value); end\nend\n"),
        "evil.rb": "module EvilHooks\n def exit(value); end\nend\n",
    }, "A.f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_ruby_nested_reopened_class_exit_override_uses_full_owner_path():
    from tests.guard_harness import guard_repo

    fact = guard_repo("ruby", {
        "app.rb": ("module A\n class B\n def f(x)\n  if !x.match?(/\\A[0-9]+\\z/)\n"
                   "   exit(1)\n  end\n  run(x)\n end\n def run(value); end\n end\nend\n"),
        "reopen.rb": "class A::B\n def exit(value); end\nend\n",
    }, "A.B.f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_ruby_superclass_exit_override_is_inherited_across_files():
    from tests.guard_harness import guard_repo

    fact = guard_repo("ruby", {
        "app.rb": ("class Base\n def exit(value); end\nend\nclass Child < Base\n"
                   " def f(x)\n  if !x.match?(/\\A[0-9]+\\z/)\n   exit(1)\n  end\n  run(x)\n end\n"
                   " def run(value); end\nend\n"),
    }, "Child.f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_ruby_ambiguous_short_superclass_name_does_not_match_nested_local_class():
    code = ("module A; class B; end; end\nclass Foo < B\n def f(x)\n"
            "  if !x.match?(/\\A[0-9]+\\z/)\n   exit(1)\n  end\n  run(x)\n end\n"
            " def run(value); end\nend\n")
    fact = guard("ruby", code, "Foo.f", "run", {"x"})
    assert fact.status == "unguarded", fact.to_dict()


def test_ruby_locally_resolved_superclass_without_override_keeps_builtin_exit():
    code = ("class Base; end\nclass Child < Base\n def f(x)\n"
            "  if !x.match?(/\\A[0-9]+\\z/)\n   exit(1)\n  end\n  run(x)\n end\n"
            " def run(value); end\nend\n")
    assert guard("ruby", code, "Child.f", "run", {"x"}).status == "proven"


@pytest.mark.parametrize("flags", ["m", "gm", "my"])
def test_javascript_multiline_or_stateful_regex_flags_are_not_strong_guards(flags):
    code = (f"function f(x) {{ if (!/^[0-9]+$/{flags}.test(x)) {{ return; }} run(x); }}\n"
            "function run(v) {}\n")
    fact = guard("javascript", code, "f", "run", {"x"})
    assert fact.status != "proven", fact.to_dict()


@pytest.mark.parametrize("flags", ["m", "g", "y", "v"])
def test_javascript_regexp_constructor_flags_are_not_strong_guards(flags):
    code = (f'function f(x) {{ if (!new RegExp("^[0-9]+$", "{flags}").test(x)) {{ return; }} run(x); }}\n'
            "function run(v) {}\n")
    fact = guard("javascript", code, "f", "run", {"x"})
    assert fact.status != "proven", fact.to_dict()


@pytest.mark.parametrize("regexp", [
    "/^[a-z]+$/iu.test(x)",
    'new RegExp("^[a-z]+$", "iu").test(x)',
])
def test_javascript_unicode_case_folding_does_not_prove_ascii_charset(regexp):
    # With both flags, Unicode simple case folding lets characters such as U+212A
    # KELVIN SIGN match the ASCII [a-z] range. The checker proves only ASCII.
    code = ("function f(x) { if (!" + regexp + ") { return; } run(x); }\n"
            "function run(v) {}\n")
    fact = guard("javascript", code, "f", "run", {"x"})
    assert fact.status != "proven", fact.to_dict()


def test_javascript_case_insensitive_ascii_digit_guard_remains_proven():
    code = ("function f(x) { if (!/^[0-9]+$/i.test(x)) { return; } run(x); }\n"
            "function run(v) {}\n")
    assert guard("javascript", code, "f", "run", {"x"}).status == "proven"


@pytest.mark.parametrize("regexp", [
    "/^[0-9]+$/.test(x)",
    'new RegExp("^[0-9]+$").test(x)',
])
def test_javascript_dollar_anchor_without_multiline_proves_ascii_digits(regexp):
    code = ("function f(x) { if (!" + regexp + ") { return; } run(x); }\n"
            "function run(v) {}\n")
    assert guard("javascript", code, "f", "run", {"x"}).status == "proven"


def test_javascript_regex_literal_preserves_flags_after_slash_in_character_class():
    assert _javascript_regex_literal("/[/]/g") == ("[/]", "g")
    assert _javascript_regex_literal("/[[]/") == ("[[]", "")
    assert _javascript_regex_literal("/[[a]/") == ("[[a]", "")
    assert _javascript_regex_literal(r"/^[0-9]+[\/]?$/gy") == (r"^[0-9]+[\/]?$", "gy")


@pytest.mark.parametrize("anchor", [r"\z", r"\Z"])
def test_javascript_identity_escape_is_not_mistaken_for_an_end_anchor(anchor):
    code = (f"function f(x) {{ if (!/^[0-9]+{anchor}/.test(x)) {{ return; }} run(x); }}\n"
            "function run(v) {}\n")
    fact = guard("javascript", code, "f", "run", {"x"})
    assert fact.status != "proven", fact.to_dict()


@pytest.mark.parametrize("anchor", ["$", r"\Z"])
def test_csharp_regex_end_anchor_before_final_newline_is_not_a_strong_guard(anchor):
    code = ("using System.Text.RegularExpressions; class A {\n"
            f" static void f(string x) {{ if (!Regex.IsMatch(x, @\"^[0-9]+{anchor}\")) return; run(x); }}\n"
            " static void run(string v) {}\n}\n")
    fact = guard("csharp", code, "f", "run", {"x"})
    assert fact.status != "proven", fact.to_dict()


def test_csharp_absolute_end_anchor_still_proves_ascii_digits():
    code = ("using System.Text.RegularExpressions; class A {\n"
            " static void f(string x) { if (!Regex.IsMatch(x, @\"^[0-9]+\\z\")) return; run(x); }\n"
            " static void run(string v) {}\n}\n")
    assert guard("csharp", code, "f", "run", {"x"}).status == "proven"


def test_python_absolute_uppercase_z_anchor_remains_strict():
    code = ("import re\ndef f(x):\n    if not re.match(r'^[0-9]+\\Z', x):\n"
            "        return\n    run(x)\ndef run(v):\n    pass\n")
    assert guard("python", code, "f", "run", {"x"}).status == "proven"


@pytest.mark.parametrize(
    ("language", "code"),
    [
        ("php", "<?php function f($x) { if (!preg_match('/^[0-9]+\\\\Z/', $x)) return; run($x); } function run($v) {}"),
        ("ruby", "def f(x)\n return unless /^[0-9]+\\\\Z/.match?(x)\n run(x)\nend\ndef run(v); end\n"),
    ],
)
def test_perl_compatible_uppercase_z_is_not_assumed_strict(language, code):
    fact = guard(language, code, "f", "run", {"x"})
    assert fact.status != "proven", fact.to_dict()


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("javascript", "numeric"),
        ("go", "numeric"),
        ("rust", "numeric"),
        ("csharp", None),
        ("java", None),
        ("kotlin", None),
        ("php", None),
        ("python", None),
        ("ruby", None),
        ("swift", None),
    ],
)
def test_dollar_end_anchor_guarantee_matches_each_regex_engine(language, expected):
    assert regex_guarantee("^[0-9]+$", language, full_match=False) == expected


@pytest.mark.parametrize(
    ("language", "anchor", "expected"),
    [
        ("csharp", r"\z", "numeric"),
        ("go", r"\z", "numeric"),
        ("java", r"\z", "numeric"),
        ("kotlin", r"\z", "numeric"),
        ("php", r"\z", "numeric"),
        ("ruby", r"\z", "numeric"),
        ("rust", r"\z", "numeric"),
        ("swift", r"\z", "numeric"),
        ("python", r"\Z", "numeric"),
        ("javascript", r"\z", None),
        ("javascript", r"\Z", None),
        ("python", r"\z", None),
    ],
)
def test_absolute_end_anchor_is_only_recognized_by_supported_engines(language, anchor, expected):
    assert regex_guarantee(f"^[0-9]+{anchor}", language, full_match=False) == expected


def test_regex_classifier_rejects_long_unsupported_character_class():
    # Repository regex literals are untrusted scanner input. Repeated
    # overlapping class tokens used to drive the safe-token regex into
    # catastrophic backtracking before it rejected the unsupported `!`.
    pattern = "^[" + "0-0" * 2048 + "!]+$"

    assert regex_guarantee(pattern, "javascript", full_match=False) is None


def test_csharp_raw_regex_string_keeps_backslashes_as_pattern_data():
    code = ('using System.Text.RegularExpressions; class A { '
            'void f(string x) { if (!Regex.IsMatch(x, """^[0-9]+\\\\z""")) return; run(x); } '
            'void run(string value) {} }')
    fact = guard("csharp", code, "f", "run", {"x"})

    assert fact.status != "proven", fact.to_dict()


# ---------------------------------------------------------------------------- unknown states

def test_value_captured_and_rewritten_by_a_closure_is_unknown():
    code = ("import re\ndef f(x):\n    if not re.fullmatch(r'[0-9]+', x):\n        return\n"
            "    def later():\n        nonlocal x\n        x = 'a; drop'\n    later()\n    run(x)\ndef run(v):\n    pass\n")
    fact = guard("python", code, "f", "run", {"x"})
    assert fact.status == "unknown", fact.to_dict()


def test_rust_mutable_borrow_after_the_check_is_unknown():
    code = ("use regex::Regex;\nfn f(mut x: String) { if !Regex::new(\"^[0-9]+$\").unwrap().is_match(&x) { return; }\n"
            "    mutate(&mut x);\n    run(&x); }\nfn run(v: &String) {}\nfn mutate(v: &mut String) {}\n")
    fact = guard("rust", code, "f", "run", {"x"})
    assert fact.status in {"unknown", "unguarded"} and fact.status != "proven", fact.to_dict()


def test_csharp_ref_argument_after_the_check_voids_it():
    code = ("using System.Text.RegularExpressions;\nclass A { static void f(string x) { if (!Regex.IsMatch(x, @\"^[0-9]+$\")) { return; }\n"
            "    Mutate(ref x); run(x); } static void Mutate(ref string v) {} static void run(string v) {} }\n")
    assert guard("csharp", code, "f", "run", {"x"}).status != "proven"


def test_sink_inside_a_loop_after_an_in_loop_rewrite_is_not_guarded():
    code = ("import re\ndef f(x, items):\n    if not re.fullmatch(r'[0-9]+', x):\n        return\n"
            "    for i in items:\n        run(x)\n        x = x + i\ndef run(v):\n    pass\n")
    fact = guard("python", code, "f", "run", {"x"})
    assert fact.status != "proven", fact.to_dict()


def test_a_sink_that_references_no_tainted_value_is_unknown():
    fact = guard("python", "def f(x):\n    run('constant')\ndef run(v):\n    pass\n", "f", "run", {"x"})
    assert fact.status == "unknown"


@pytest.mark.parametrize("macro", ["panic", "unreachable"])
def test_rust_local_exit_macro_definition_cannot_prove_a_guard(macro):
    code = (f"macro_rules! {macro} {{ () => {{ () }} }}\n"
            "fn f(x: String) { if !x.is_ascii_digit() { " + macro + "!(); } run(&x); }\n"
            "fn run(v: &String) {}\n")
    fact = guard("rust", code, "f", "run", {"x"})
    assert fact.status != "proven", fact.to_dict()


def test_rust_custom_qualified_panic_macro_cannot_prove_a_guard():
    code = ("fn f(x: String) { if !x.is_ascii_digit() { custom::panic!(); } run(&x); }\n"
            "fn run(v: &String) {}\n")
    fact = guard("rust", code, "f", "run", {"x"})
    assert fact.status != "proven", fact.to_dict()


def test_rust_macro_use_import_cannot_prove_builtin_panic_terminates():
    code = ("#[macro_use]\nextern crate custom_macros;\n"
            "fn f(x: String) { if !x.is_ascii_digit() { panic!(); } run(&x); }\n"
            "fn run(v: &String) {}\n")
    fact = guard("rust", code, "f", "run", {"x"})
    assert fact.status != "proven", fact.to_dict()


def test_rust_grouped_exit_macro_import_cannot_prove_builtin_panic_terminates():
    code = ("use custom_macros::{panic};\n"
            "fn f(x: String) { if !x.is_ascii_digit() { panic!(); } run(&x); }\n"
            "fn run(v: &String) {}\n")
    fact = guard("rust", code, "f", "run", {"x"})
    assert fact.status != "proven", fact.to_dict()


def test_rust_sibling_module_macro_use_cannot_prove_builtin_panic_terminates():
    from tests.guard_harness import guard_repo

    fact = guard_repo("rust", {
        "main.rs": "#[macro_use]\nmod macros;\nmod handler;\n",
        "macros.rs": "macro_rules! panic { () => {{ () }} }\n",
        "handler.rs": ("fn f(x: String) { if !x.is_ascii_digit() { panic!(); } run(&x); }\n"
                       "fn run(v: &String) {}\n"),
    }, "f", "run", {"x"})
    assert fact.status != "proven", fact.to_dict()


def test_rust_exit_macro_uncertainty_stays_within_nearest_cargo_package(tmp_path):
    from aletheore.static_analysis.graph_taint_rust import _rust_functions

    shadowed = tmp_path / "shadowed"
    clean = tmp_path / "clean"
    shadowed.mkdir()
    clean.mkdir()
    (shadowed / "Cargo.toml").write_text('[package]\nname = "shadowed"\nversion = "0.1.0"\n')
    (clean / "Cargo.toml").write_text('[package]\nname = "clean"\nversion = "0.1.0"\n')
    (shadowed / "lib.rs").write_text("macro_rules! panic { () => {{ () }} }\nfn f() {}\n")
    (clean / "lib.rs").write_text("fn f() {}\n")

    indexed, skipped = _rust_functions(tmp_path)
    assert not skipped
    assert indexed[("shadowed/lib.rs", "f")][0].rust_exit_macro_scope_uncertain
    assert not indexed[("clean/lib.rs", "f")][0].rust_exit_macro_scope_uncertain


def test_rust_skipped_sibling_disables_exit_macro_proof_in_its_package(tmp_path):
    from aletheore.static_analysis.graph_taint_rust import _rust_functions

    (tmp_path / "Cargo.toml").write_text('[package]\nname = "sample"\nversion = "0.1.0"\n')
    (tmp_path / "handler.rs").write_text("fn f() {}\n")
    (tmp_path / "broken.rs").write_text("fn broken( {\n")

    indexed, skipped = _rust_functions(tmp_path)
    assert skipped
    assert indexed[("handler.rs", "f")][0].rust_exit_macro_scope_uncertain


def test_rust_builtin_exit_macro_still_proves_a_guard_without_shadowing():
    code = ("fn f(x: String) { if !x.is_ascii_digit() { panic!(); } run(&x); }\n"
            "fn run(v: &String) {}\n")
    assert guard("rust", code, "f", "run", {"x"}).status == "proven"


def test_both_branches_validating_the_same_value_guard_the_join():
    code = ("import re\ndef f(x, c):\n    if c:\n        if not re.fullmatch(r'[0-9]+', x):\n            return\n"
            "    else:\n        if not re.fullmatch(r'[0-9]+', x):\n            return\n    run(x)\ndef run(v):\n    pass\n")
    fact = guard("python", code, "f", "run", {"x"})
    assert fact.status == "proven", fact.to_dict()
    assert {check.dominates for check in fact.checks} == {"yes"}


# ---------------------------------------------------------------------------- scanner integration

def _python_flow(tmp_path, check: str):
    from pathlib import Path
    from aletheore.call_edges import build_call_graph
    from aletheore.static_analysis.graph_taint import find_python_graph_sql_candidates
    from tests.test_graph_taint_return_flow import _write
    files = {
        "app.py": "from db import run_query\ndef handler(request):\n    v = request.args['id']\n" + check + "    run_query(v)\n",
        "db.py": 'def run_query(value):\n    cursor.execute("SELECT * FROM items WHERE id=" + value)\n',
    }
    repo = _write(Path(tmp_path), files)
    findings, _ = find_python_graph_sql_candidates(repo, build_call_graph(repo), [{"file": "app.py", "handler": "handler", "path": "/i"}])
    return findings


def test_findings_carry_a_guard_fact_that_follows_the_check_across_files(tmp_path):
    from aletheore.static_analysis.graph_guard_facts import SCHEMA, split_by_guard
    guarded = _python_flow(tmp_path / "a", "    if not v.isdigit():\n        return\n")
    assert guarded[0]["guard"]["schema"] == SCHEMA and guarded[0]["guard"]["status"] == "proven"
    assert guarded[0]["column"] > 0
    check = guarded[0]["guard"]["checks"][0]
    assert check["file"] == "app.py" and check["dominates_sink"] == "yes"
    bare = _python_flow(tmp_path / "b", "")
    assert bare[0]["guard"]["status"] == "unguarded"
    proven, candidates = split_by_guard(guarded + bare)
    assert len(proven) == 1 and len(candidates) == 1


def test_native_sql_guard_filters_matching_semgrep_flow_but_keeps_unguarded_site(tmp_path):
    from aletheore.static_analysis.graph_guard_facts import split_by_guard

    safe_repo = tmp_path / "safe"
    safe = _python_flow(safe_repo, "    if not v.isdigit():\n        return\n")
    safe_semgrep = {
        "tool": "semgrep", "check_id": "local.sql-injection-python-hint",
        "path": str(safe_repo / "db.py"),
        "start": {"line": safe[0]["line"], "col": safe[0]["column"]},
    }
    proven, actionable = split_by_guard([*safe, safe_semgrep], safe_repo)
    assert len(proven) == 1 and proven[0]["tool"] == "aletheore_graph"
    assert actionable == []

    unsafe_repo = tmp_path / "unsafe"
    unsafe = _python_flow(unsafe_repo, "")
    unsafe_semgrep = {
        "tool": "semgrep", "check_id": "local.sql-injection-python-hint",
        "path": str(unsafe_repo / "db.py"),
        "start": {"line": unsafe[0]["line"], "col": unsafe[0]["column"]},
    }
    proven, actionable = split_by_guard([*unsafe, unsafe_semgrep], unsafe_repo)
    assert proven == []
    assert actionable == [*unsafe, unsafe_semgrep]


def test_a_check_overwritten_before_the_call_is_not_carried_to_the_callee(tmp_path):
    findings = _python_flow(tmp_path, "    if not v.isdigit():\n        return\n    v = v + request.args['x']\n")
    assert findings[0]["guard"]["status"] != "proven"


def test_split_by_guard_keeps_unknown_and_unannotated_as_candidates():
    from aletheore.static_analysis.graph_guard_facts import split_by_guard
    items = [{"guard": {"status": "unknown"}}, {}, {"guard": {"status": "proven"}}]
    proven, candidates = split_by_guard(items)
    assert len(proven) == 1 and len(candidates) == 2


def test_native_proven_sql_guard_suppresses_only_same_site_semgrep_alert(tmp_path):
    from aletheore.static_analysis.graph_guard_facts import split_by_guard

    source_file = tmp_path / "db.py"
    source_file.write_text("# SQL checks live here\n", encoding="utf-8")
    native = {
        "tool": "aletheore_graph", "rule_id": "python-graph-cross-file-sql-injection",
        "evidence_type": "internal_graph_taint_candidate", "request_input_flow": True,
        "path": "db.py", "line": 12, "column": 9, "cwe": ["CWE-89"],
        "guard": {"status": "proven", "sink_class": "sql", "sink_line": 12},
    }
    same_site = {
        "tool": "semgrep", "check_id": "local.sql-injection-python-hint",
        "path": str(source_file), "start": {"line": 12, "col": 9}, "extra": {"metadata": {"cwe": "CWE-89"}},
    }
    different_line = {
        "tool": "semgrep", "check_id": "local.sql-injection-python-hint",
        "path": str(source_file), "start": {"line": 13, "col": 9},
    }
    same_line_other_sink = {
        "tool": "semgrep", "check_id": "local.sql-injection-python-hint",
        "path": str(source_file), "start": {"line": 12, "col": 35},
    }
    missing_column = {
        "tool": "semgrep", "check_id": "local.sql-injection-python-hint",
        "path": str(source_file), "start": {"line": 12},
    }
    other_rule = {
        "tool": "semgrep", "check_id": "local.path-traversal-python-hint",
        "path": str(source_file), "start": {"line": 12},
    }

    proven, candidates = split_by_guard(
        [native, same_site, different_line, same_line_other_sink, missing_column, other_rule], tmp_path,
    )

    assert proven == [native]
    assert candidates == [different_line, same_line_other_sink, missing_column, other_rule]


def test_unproven_native_sql_guard_does_not_suppress_semgrep_alert(tmp_path):
    from aletheore.static_analysis.graph_guard_facts import split_by_guard

    native = {
        "tool": "aletheore_graph", "rule_id": "python-graph-cross-file-sql-injection",
        "evidence_type": "internal_graph_taint_candidate", "path": "db.py", "line": 12, "column": 9,
        "guard": {"status": "unknown", "sink_class": "sql", "sink_line": 12},
    }
    semgrep = {
        "tool": "semgrep", "check_id": "local.sql-injection-python-hint",
        "path": "db.py", "start": {"line": 12, "col": 9},
    }

    proven, candidates = split_by_guard([native, semgrep], tmp_path)

    assert proven == []
    assert candidates == [native, semgrep]
