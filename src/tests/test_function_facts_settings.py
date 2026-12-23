"""Settings: `client.timeout = 30`, `Client(timeout=30)` and `{timeout: 30}` are the same fact, and cut text still shows a change."""
import sqlite3

import pytest

from aletheore.function_facts import store
from aletheore.function_facts.engine import extract_file
from aletheore.function_facts.model import FileFacts, Setting, file_from_dict, file_to_dict
from aletheore.function_facts.redact import redact_facts
from aletheore.function_facts.spec import spec_for

WRAP = {
    "a.py": "def f():\n    {}\n", "a.js": "function f() {{ {} }}", "a.ts": "function f() {{ {} }}", "A.java": "class A {{ void f() {{ {} }} }}",
    "a.kt": "fun f() {{\n  {}\n}}\n", "a.cs": "class A {{ void F() {{ {} }} }}", "a.go": "package a\nfunc f() {{\n\t{}\n}}\n", "a.rs": "fn f() {{ {} }}",
    "a.php": "<?php function f() {{ {} }}", "a.rb": "def f\n  {}\nend\n", "a.swift": "func f() {{\n  {}\n}}\n", "a.c": "void f(void) {{ {} }}", "a.cpp": "void f() {{ {} }}",
}


def _fn(path: str, code: str):
    return redact_facts(extract_file(path, WRAP[path].format(code).encode(), spec_for(path))).functions[0]


def _settings(path: str, code: str) -> list[Setting]:
    return list(_fn(path, code).settings)


@pytest.mark.parametrize("path,assign,option,target", [
    ("a.py", "client.timeout = 30", "x = Client(timeout=30)", "Client"),
    ("a.js", "client.timeout = 30;", "make({ timeout: 30 });", "make"),
    ("a.ts", "client.timeout = 30;", "make({ timeout: 30 });", "make"),
    ("a.kt", "client.timeout = 30", "Client(timeout = 30)", "Client"),
    ("a.cs", "client.timeout = 30;", "var x = new Client { timeout = 30 };", "Client"),
    ("a.go", "client.timeout = 30", "x := Client{timeout: 30}", "Client"),
    ("a.rs", "client.timeout = 30;", "let x = Client { timeout: 30 };", "Client"),
    ("a.php", "$client->timeout = 30;", "make(['timeout' => 30]);", "make"),
    ("a.rb", "client.timeout = 30", "make(timeout: 30)", "make"),
    ("a.swift", "client.timeout = 30", "make(timeout: 30)", "make"),
    ("a.c", "client->timeout = 30;", "struct Client x = { .timeout = 30 };", "struct Client"),
    ("a.cpp", "client.timeout = 30;", "Client x{.timeout = 30};", "Client"),
])
def test_assignment_and_option_give_the_same_key_and_value(path, assign, option, target):
    (a,) = _settings(path, assign)
    (o,) = [s for s in _settings(path, option) if s.form == "option"]
    assert (a.key, a.value, a.form, a.target.lstrip("$")) == ("timeout", "30", "assign", "client")
    assert (o.key, o.value, o.target) == ("timeout", "30", target)


def test_a_java_field_assignment_is_a_setting():
    assert _settings("A.java", "client.timeout = 30;") == [Setting(1, "client", "timeout", "30", "assign")]


@pytest.mark.parametrize("path,code", [("a.cs", "Make(timeout: 30);"), ("a.php", "make(timeout: 30);"), ("a.swift", 'let x = ["timeout": 30]'), ("a.kt", 'val x = mapOf("timeout" to 30)')])
def test_other_spellings_of_an_option(path, code):
    assert [(s.key, s.value) for s in _settings(path, code) if s.form == "option"] == [("timeout", "30")]


def test_nested_options_have_dotted_keys_up_to_three_levels():
    got = {s.key: s.value for s in _settings("a.js", "make({ a: { b: { c: 1, d: { e: 2 } } } });")}
    assert got["a.b.c"] == "1" and got["a.b.d"] == "{ e: 2 }" and "a.b.d.e" not in got


def test_an_inner_call_owns_its_own_options():
    assert {(s.target, s.key) for s in _settings("a.py", "outer(a=inner(b=1))")} == {("outer", "a"), ("inner", "b")}


def test_plain_locals_are_kept_and_calls_and_functions_are_not():
    got = _settings("a.js", "const n = 5; const m = a + 1; const c = make(); const g = () => 1; let u;")
    assert [(s.target, s.key, s.value, s.form) for s in got] == [("", "n", "5", "local"), ("", "m", "a + 1", "local")]


@pytest.mark.parametrize("path,code,expected", [
    ("a.go", "a, b := 1, 2", [("a", "1"), ("b", "2")]),
    ("a.py", "total += n", [("total", "+= n")]),
    ("a.js", "conf['x'] = 1;", [("x", "1")]),
])
def test_several_updates_and_keyed_assignments(path, code, expected):
    assert [(s.key, s.value) for s in _settings(path, code)] == expected


def test_a_change_past_the_cut_changes_the_hash_only():
    a, b = (_fn("a.py", f'f("{"x" * 300}{end}")').calls[0] for end in "ab")
    assert a.args_text == b.args_text and a.sha != b.sha and len(a.sha) == 16
    assert _fn("a.py", 'f("short")').calls[0].sha == ""


@pytest.mark.parametrize("code", ["x = '{}'", "return g('{}')", "if a == '{}':\n        return 1"])
def test_every_kind_of_cut_text_keeps_a_hash(code):
    fns = [_fn("a.py", code.format("x" * 500 + end)) for end in "ab"]
    shas = [[r.sha for r in (*f.settings, *f.returns, *f.guards)] for f in fns]
    assert shas[0] != shas[1]


@pytest.mark.parametrize("code", ['client.api_key = "{}"', 'client.api_key = "{}" + "' + "x" * 300 + '"', 'g(password="{}")', 'o = {{"token": "{}"}}'])
def test_a_credential_is_neither_stored_nor_hashed(code):
    one, two = (repr(_fn("a.py", code.format(v))) for v in ("live-aaaa1111", "live-bbbb2222"))
    assert "live-" not in one and one == two


def test_a_very_long_credential_is_redacted_before_it_is_cut():
    assert "s3cr3t" not in repr(_fn("a.py", 'client.password = "' + "s3cr3t" * 100 + '"'))


def test_a_long_list_of_settings_is_bounded_and_counted():
    fn = _fn("a.py", "\n    ".join(f"c.k{i} = {i}" for i in range(400)))
    assert len(fn.settings) == 160 and dict(fn.omitted)["settings"] == 240 and "truncated" in fn.flags


def test_settings_survive_the_store():
    f = extract_file("a.py", b"def f():\n    c.t = 1\n", spec_for("a.py"))
    assert file_from_dict(file_to_dict(f)) == f and f.functions[0].settings


def test_an_index_from_before_the_upgrade_loads(tmp_path):
    f = extract_file("a.py", b"def f():\n    c.t = 1\n    g(1)\n", spec_for("a.py"))
    store.save(tmp_path, [f])
    old = file_to_dict(f)
    for fn in old["functions"]:
        del fn["settings"]
        for row in (*fn["calls"], *fn["guards"], *fn["returns"]):
            row.pop("sha", None)
    import json

    from aletheore.code_graph.store import default_code_graph_path

    with sqlite3.connect(default_code_graph_path(tmp_path)) as conn:
        conn.execute("UPDATE function_facts SET data = ?", (json.dumps(old),))
    (loaded,) = store.load(tmp_path)
    assert isinstance(loaded, FileFacts) and loaded.functions[0].settings == () and loaded.functions[0].calls[0].sha == ""


@pytest.mark.parametrize("path,code", [
    ("a.cpp", 'minio::creds::StaticProvider provider("AKEY-111", "BSEC-222");'),
    ("a.cpp", 'Credentials c{"AKEY-111", "BSEC-222"};'),
    ("a.py", 'x = StaticCredentials("AKEY-111", "BSEC-222")'),
    ("a.py", 'return Creds("BSEC-222")'),
    ("A.java", 'var c = new BasicAWSCredentials("AKEY-111", "BSEC-222");'),
    ("a.go", 'c := credentials.NewStaticCredentialsProvider("AKEY-111", "BSEC-222", "")'),
    ("a.cs", 'var c = new NetworkCredential("AKEY-111", "BSEC-222");'),
])
def test_values_handed_to_a_credentials_constructor_are_not_stored(path, code):
    stored = repr(_fn(path, code))
    assert "BSEC-222" not in stored and "AKEY-111" not in stored


@pytest.mark.parametrize("path,code,kept", [
    ("a.py", 'x = get_credentials("billing-db")', "billing-db"),
    ("a.py", 'x = credentials.get("billing-db")', "billing-db"),
    ("a.cpp", 'auto x = Credentials::ParseXML(body, "billing-db");', "billing-db"),
    ("a.py", 'Credential.objects.create(name="billing-db")', "billing-db"),
    ("a.kt", 'x.toDigestCredential("billing-db")', "billing-db"),
    ("a.js", "fetch(url, { credentials: 'include' });", "include"),
])
def test_a_credential_lookup_or_mode_is_kept(path, code, kept):
    assert kept in repr(_fn(path, code))


def test_one_value_in_brackets_is_the_same_as_an_assigned_value():
    assert _settings("a.cpp", "int limit(5);")[0].value == _settings("a.cpp", "int limit = 5;")[0].value == "5"


@pytest.mark.parametrize("end", ["-----END PRIVATE KEY-----", ""])
def test_the_whole_private_key_is_hidden_not_only_its_first_line(end):
    key = "-----BEGIN PRIVATE KEY-----\\nMIIEvQIBADANBgkq\\nNALhI/0Ose5RHRWAKLq\\n" + end
    stored = repr(_fn("a.py", f'g("{key}")'))
    assert "MIIEvQ" not in stored and "NALhI" not in stored
