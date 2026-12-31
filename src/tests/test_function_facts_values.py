"""Top-level configuration values, nested Go struct tags, and case-insensitive type-name ranking."""
from __future__ import annotations

from pathlib import Path

import pytest

from aletheore.function_facts import datamodel, retrieve
from aletheore.function_facts.spec import spec_for


def _types(rel: str, source: str):
    return datamodel.extract_types(rel, source.encode(), spec_for(rel))


def _fields(t):
    return {f.name: f.default for f in t.fields}


def test_kotlin_top_level_value_keeps_named_literals():
    src = 'val local = AppConfig(\n  db = DbConfig(url = "jdbc:h2:mem", driver = "org.h2.Driver"),\n  jwtConfig = JwtConfig(secret = "Top Secret", expirationMillis = 36_000_000),\n  port = 9000\n)\n'
    (t,) = [x for x in _types("config/local.kt", src) if x.kind == "value"]
    assert t.name == "local" and t.bases == ("AppConfig",)
    got = _fields(t)
    assert got["jwtConfig.secret"] == '"Top Secret"'
    assert got["db.url"] == '"jdbc:h2:mem"'
    assert got["port"] == "9000"
    assert got["jwtConfig.expirationMillis"] == "36_000_000"


def test_python_call_and_dict_values():
    src = 'DEFAULTS = Settings(secret="a", db=Db(url="u"), port=9000)\nCFG = {"a": 1, "b": {"c": "x"}}\nNOPE = compute()\n'
    got = {t.name: _fields(t) for t in _types("settings.py", src) if t.kind == "value"}
    assert got["DEFAULTS"] == {"secret": '"a"', "db.url": '"u"', "port": "9000"}
    assert got["CFG"] == {"a": "1", "b.c": '"x"'}
    assert "NOPE" not in got


def test_typescript_object_and_call_with_object_argument():
    src = 'export const config = { port: 9000, jwt: { secret: "s" } };\nconst c2 = createConfig({ port: 1 });\n'
    got = {t.name: _fields(t) for t in _types("config.ts", src) if t.kind == "value"}
    assert got["config"] == {"port": "9000", "jwt.secret": '"s"'}
    assert got["c2"] == {"port": "1"}


def test_go_composite_literal_and_rust_struct_and_swift_call():
    go = 'package x\nvar cfg = Config{Port: 9000, JWT: JWT{Secret: "s"}}\n'
    (g,) = [t for t in _types("cfg.go", go) if t.kind == "value"]
    assert _fields(g) == {"Port": "9000", "JWT.Secret": '"s"'}
    rust = 'pub const CFG: Config = Config { port: 9000, jwt: Jwt { secret: "s" } };\n'
    (r,) = [t for t in _types("cfg.rs", rust) if t.kind == "value"]
    assert _fields(r) == {"port": "9000", "jwt.secret": '"s"'}
    swift = 'let cfg = Config(port: 9000, jwt: Jwt(secret: "s"))\n'
    (s,) = [t for t in _types("cfg.swift", swift) if t.kind == "value"]
    assert _fields(s) == {"port": "9000", "jwt.secret": '"s"'}


def test_a_declaration_without_any_literal_is_not_recorded():
    assert not [t for t in _types("a.kt", "val x = build(helper(), other)\n") if t.kind == "value"]


def test_go_anonymous_struct_fields_keep_their_tags():
    src = 'package x\ntype V struct {\n\tUser struct {\n\t\tName string `binding:"required,min=4"`\n\t\tBio string `binding:"max=10"`\n\t} `json:"user"`\n}\n'
    (t,) = _types("v.go", src)
    by = {f.name: f.constraints for f in t.fields}
    assert by["User.Name"] == ('binding:"required,min=4"',)
    assert by["User.Bio"] == ('binding:"max=10"',)


def test_type_name_matches_the_question_whatever_the_case(tmp_path: Path, monkeypatch):
    from aletheore.function_facts.model import FieldFacts, TypeFacts

    users = TypeFacts("tables.kt", "Users", "object", 1, (FieldFacts("email", "", (), 'varchar("email", 254)', 2),), (), (), (), 9, 0)
    router = TypeFacts("Router.kt", "Router", "class", 1, tuple(FieldFacts(f"getArticle{i}", "H", (), None, i) for i in range(5)), (), (), (), 9, 0)
    monkeypatch.setattr(retrieve, "load_types", lambda repo: [router, users])
    ranked = retrieve.rank_types("Which constraints do the users and articles tables declare?", tmp_path, k=2)
    assert ranked[0].name == "Users"


def test_generated_files_contribute_no_values():
    assert not _types("src/parser.c", "/* A Bison parser, made by GNU Bison 3.8. */\n#define YYFINAL 31\nenum { A = 1 };\n")
    assert [t for t in _types("src/real.c", "#define LIMIT 31\nenum { A = 1 };\n") if t.kind == "enum"]


def _value_repo(monkeypatch, tmp_path):
    from aletheore.function_facts.model import FieldFacts, TypeFacts

    def value(file, name, fields, kind="value"):
        return TypeFacts(file, name, kind, 1, tuple(FieldFacts(n, "", (), d, i + 1) for i, (n, d) in enumerate(fields)), (), (), (), 9, 0)

    types = [
        value("config/initializers/devise.rb", "Devise.setup", [("config.password_length", "6..128"), ("config.mailer_sender", "'a@b.c'"), ("config.case_insensitive_keys", "[:email]")]),
        value("src/main.c", "enum@10", [("JQ_OK", "0"), ("JQ_ERROR_SYSTEM", "2")], kind="enum"),
        value("vendor/lib/x.c", "#define constants", [("PASSWORD_LENGTH_SCALE", "9")]),
        value("src/other.kt", "local", [("jwtConfig.secret", '"Top Secret"'), ("port", "9000")]),
    ]
    monkeypatch.setattr(retrieve, "load_types", lambda repo: types)
    retrieve._VALUE_CACHE.clear()
    return tmp_path


def test_value_lines_answer_a_config_question_line_by_line(tmp_path: Path, monkeypatch):
    repo = _value_repo(monkeypatch, tmp_path)
    got = retrieve.rank_value_lines("What password length is configured?", repo)
    assert got and got[0][1].name == "config.password_length"
    assert not [1 for t, f in got if t.file.startswith("vendor/") and got.index((t, f)) == 0]      # the vendored copy never leads
    secret = retrieve.rank_value_lines("What is the JWT secret in the local configuration?", repo)
    assert secret and secret[0][1].name == "jwtConfig.secret"
    assert retrieve.rank_value_lines("zzz unrelated words", repo) == []


def test_a_word_that_is_the_function_name_with_a_prefix_finds_it(tmp_path: Path, monkeypatch):
    from aletheore.function_facts.model import FunctionFacts

    def fn(name, file):
        return FunctionFacts(file=file, qualified_name=name, start_line=1, end_line=2, signature=f"int {name}()")

    fns = [fn("umain", "src/main.c"), fn("helper", "src/util.c"), fn("main", "vendor/example1.c")]
    monkeypatch.setattr(retrieve, "load_functions", lambda repo: fns)
    ranked = retrieve.rank("which attributes does main set", tmp_path, k=3)
    assert ranked[0].function.qualified_name == "umain"                       # not the vendored example's own `main`


def test_php_config_array_define_and_class_constants():
    cfg = "<?php\nreturn [\n  'name' => env('APP_NAME', 'Laravel'),\n  'debug' => false,\n  'jwt' => ['ttl' => 60, 'alg' => 'HS256'],\n];\ndefine('MAX_TRIES', 5);\n"
    got = {t.name: _fields(t) for t in _types("config/app.php", cfg) if t.kind == "value"}
    assert got["app.php"] == {"name": "env('APP_NAME', 'Laravel')", "debug": "false", "jwt.ttl": "60", "jwt.alg": "'HS256'"}
    assert got["define constants"] == {"MAX_TRIES": "5"}
    cls = "<?php\nclass A {\n  const LIMIT = 10;\n  public const NAME = 'a';\n  public $x = 3;\n}\n"
    (t,) = [x for x in _types("A.php", cls) if x.kind == "class"]
    by = {f.name: (f.constraints, f.default) for f in t.fields}
    assert by["LIMIT"] == (("const",), "10") and by["NAME"] == (("const", "public"), "'a'") and by["$x"][1] == "3"


def test_java_and_csharp_static_final_constants_are_already_fields():
    java = 'class C { static final int MAX = 5; private String name = "x"; }\n'
    (j,) = _types("C.java", java)
    assert {f.name: f.default for f in j.fields} == {"MAX": "5", "name": '"x"'} and "static" in j.fields[0].constraints
    cs = 'class C { public const int Max = 5; public static readonly string Name = "x"; }\n'
    (c,) = _types("C.cs", cs)
    assert {f.name: f.default for f in c.fields} == {"Max": "5", "Name": '"x"'}


def test_the_value_cache_never_serves_one_repository_the_lines_of_another(tmp_path: Path, monkeypatch):
    from aletheore.function_facts.model import FieldFacts, TypeFacts

    def types_with(name: str):
        return [TypeFacts("a.py", "config", "value", 1, (FieldFacts(f"config.{name}", "", (), "1", 1),))]

    per_repo = {"a": types_with("alpha"), "b": types_with("beta")}
    current = {"repo": "a"}
    monkeypatch.setattr(retrieve, "load_types", lambda repo: list(per_repo[current["repo"]]))
    retrieve._VALUE_CACHE.clear()
    # Force the collision a freed list's reused id() would cause: every list reports the same id.
    monkeypatch.setattr(retrieve, "id", lambda obj: 1, raising=False)

    def names(repo_key: str) -> set[str]:
        current["repo"] = repo_key
        return {f.name for _, f, _ in retrieve._value_lines(tmp_path / repo_key)}

    # load_types hands back a fresh list on every call here, so a cache keyed by id() could match a stale entry.
    assert names("a") == {"config.alpha"}
    assert names("b") == {"config.beta"}
    assert names("a") == {"config.alpha"}
