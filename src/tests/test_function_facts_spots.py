"""Places where a credential is told by its position or by what is around it, not by an assignment to a name. Two files that differ only in
the credential must give the same facts, hashes included, and text that only looks like one must stay readable."""
import pytest

from aletheore.function_facts.build import extract_repo

ONE, TWO = "hunter2Zq9", "xylophone7"

PY, JS, JAVA = "def f(x, password):\n    {}\n", "function f(x, password) {{ {} }}", "class A {{ int f(String password) {{ {} return 0; }} }}"
LEAKS = [
    *[("a.py", PY.format(line)) for line in (
        "client.login('admin', '§')", "psycopg2.connect('db', 'user', '§')", "connect('host=db user=a password=§')", "get('https://x/?api_key=§')", "get('https://x/?a=1&token=§&b=2')",
        "user_pin = '§'", "salt = '§'", "pw = '§'", "passcode = '§'", "hmac.new(b'§', x)", "hmac.new(b'§', x, 'sha256')", "jwt.encode(x, '§', algorithm='HS256')", "jwt.decode(x, '§')",
        "return jwt.encode(x, '§')", "c.update([('password', '§')])", "os.environ.setdefault('DB_PASSWORD', '§')", "run(['mysql', '-p§'])", "run(['mysql', '--password', '§'])",
        "run('mysql --password=§')", "run('mysql --password § db')", "sh(f'curl -u {x}:§ https://x')", "sh('curl --user bob:§ https://x')", "ex(\"CREATE USER a IDENTIFIED BY '§'\")",
        "ex(\"ALTER ROLE a WITH PASSWORD '§'\")", "c = 'Server=h;Uid=a;Pwd=§;'", "hmac.compare_digest(password, '§')",
    )],
    *[("a.py", PY.format(f"if {c}:\n        return 1")) for c in ("'§' == password", "password in ('§',)", "password in ['§', '§']", "'§' != self.password")],
    ("a.py", "def f():\n    \"\"\"Log in with password §.\"\"\"\n"), ("a.py", "def f():\n    \"\"\"Use password=§ here.\"\"\"\n"), ("a.py", "@basic_auth('admin', '§')\ndef f():\n    pass\n"),
    ("a.py", "def get_password():\n    return '§'\n"), ("a.py", "class A:\n    def api_key(self):\n        return '§'\n"), ("a.rb", "def password\n  '§'\nend\n"),
    ("a.go", 'package a\nfunc apiKey() string { return "§" }'), ("a.kt", 'fun apiKey() = "§"'), ("a.js", "const getToken = () => '§'"),
    *[("a.js", JS.format(line)) for line in (
        "c.set('password', '§')", "localStorage.setItem('token', '§')", "return jwt.verify(x, '§')", "jwt.sign(x, '§')", "crypto.createHmac('sha256', '§')", "switch (password) { case '§': return 1 }",
        "if (['§'].includes(password)) g()", "x.password.localeCompare('§')",
    )],
    *[("A.java", JAVA.format(line)) for line in (
        'if ("§".equals(password)) return 1;', 'if (password.equals("§")) return 1;', 'props.put("password", "§");', 'props.setProperty("db.password", "§");',
        'get("jdbc:sqlserver://h;user=a;password=§;");', 'DriverManager.getConnection(u, "a", "§");', 'switch (password) { case "§": return 1; }',
    )],
    ("a.c", 'int f(char *password) { if (strcmp(password, "§") == 0) return 1; return 0; }'), ("a.c", 'int f(char *password) { return strncmp("§", password, 4); }'),
    ("a.php", "<?php function f() { define('DB_PASSWORD', '§'); }"), ("a.php", "<?php function f() { new mysqli('h', 'root', '§', 'db'); }"),
    ("a.php", "<?php function f() { return new PDO('mysql:host=h', 'root', '§'); }"), ("a.kt", 'fun f() { mapOf("password" to "§") }'), ("a.kt", 'fun f() { when (password) { "§" -> g() } }'),
]
LEAKS += [
    *[("a.py", PY.format(line)) for line in (
        "assert x.check_password('§')", "h = make_password('§')", "h = bcrypt.hashpw('§', x)", "PASSWORDS = ['§']", "raise E('bad password: §')", "x.password('§')",
    )],
    *[("a.js", JS.format(line)) for line in ("expect(password).toBe('§')", "expect(x.password).toEqual('§')", "bcrypt.hash('§', 10)")],
    ("a.go", 'package a\nfunc f() { r.SetBasicAuth("u", "§") }'), ("A.java", JAVA.format('assertEquals("§", x.getPassword());')),
    ("a.php", "<?php function f() { password_verify('§', $h); }"),
]
BASIC = ("a.js", "function f() { g({ headers: { Authorization: 'Basic §' } }) }")


def _facts(tmp_path, path, source):
    (tmp_path / path).write_text(source)
    return repr(extract_repo(tmp_path))


@pytest.mark.parametrize("path,source", LEAKS)
def test_a_credential_told_by_its_place_is_hidden(tmp_path, path, source):
    first, second = (_facts(tmp_path, path, source.replace("§", secret)) for secret in (ONE, TWO))
    assert "FunctionFacts(" in first and "failed" not in first          # a file that could not be read holds no credential either
    assert ONE not in first and TWO not in second and first == second


def test_basic_authorization_is_hidden(tmp_path):
    first, second = (_facts(tmp_path, BASIC[0], BASIC[1].replace("§", v)) for v in ("Ym9iOmh1bnRlcjI=", "YW5uOnh5bG9waG9u"))
    assert "Ym9i" not in first and first == second
    assert "Y29ycmVjdGhvcnNl" not in _facts(tmp_path, BASIC[0], BASIC[1].replace("§", "Y29ycmVjdGhvcnNl"))


@pytest.mark.parametrize("path,source,kept", [
    *[("a.py", PY.format(line), kept) for line, kept in (
        ("x.only('password', 'email')", "'password', 'email'"), ("form.add_error('password', 'Password is too short')", "Password is too short"), ("x.add_argument('--password', '-p')", "-p"),
        ("FIELDS = [('password', 'email')]", "'email'"), ("ex('SELECT * FROM t WHERE token=t2.token')", "token=t2.token"), ("ex('UPDATE u SET password=%s')", "password=%s"),
        ("get(f'https://x/?api_key={x}')", "api_key={x}"), ("get('https://x/?token=' + x)", "?token="), ("login('admin', x)", "'admin', x"), ("s.connect('127.0.0.1', 80)", "127.0.0.1"),
        ("login('admin')", "'admin'"), ("hmac.new(x, y, 'sha256')", "sha256"), ("jwt.encode(x, k, algorithm='HS256')", "HS256"), ("jwt.decode(x, settings['KEY'], algorithms=['HS256'])", "HS256"),
        ("log('Basic Authentication is on')", "Basic Authentication is on"), ("run(['cp', '-preserve', x])", "-preserve"), ("sh('sudo -u postgres:postgres ls')", "ls"), ("pin = 'left'", "left"),
        ("load('A.B, C, Culture=neutral, PublicKeyToken=b03f5f7f11d50a3a')", "b03f5f7f11d50a3a"), ("service.login(x, 'saml2')", "'saml2'"),
        ("print('columns identified by \"colUsed\"')", "colUsed"), ("raise E('Wrong password given')", "Wrong password given"), ("click.option('--token', 'token_name')", "token_name"), ("print('password reset2factor')", "reset2factor"),
    )],
    ("a.py", "def f(token):\n    if token in ('if', 'else'):\n        return 1\n", "'if', 'else'"), ("a.py", "def f(token):\n    if '(' == token:\n        return 1\n", "'(' == token"),
    ("a.js", "function f(token) { switch (token) { case 'if': return 1 } }", "case 'if'"), ("a.js", "function f(k) { switch (k) { case 'abc123xyz9': return 1 } }", "abc123xyz9"),
    ("a.py", "def validate_password(x):\n    return 'too short'\n", "too short"), ("a.py", "def reset_password(x):\n    return '/login'\n", "/login"), ("a.py", "def token(x):\n    return 'word'\n", "word"),
    ("a.py", "def f():\n    \"\"\"Check the password against sha256 hashes.\"\"\"\n", "password against sha256 hashes"), ("A.java", JAVA.format('if (kind.equals("ab12cd34")) return 1;'), "ab12cd34"),
])
def test_harmless_text_stays(tmp_path, path, source, kept):
    assert kept in _facts(tmp_path, path, source).replace("\\'", "'").replace("\\\\", "\\")


def test_a_body_shown_as_written_holds_no_credential(tmp_path):
    from aletheore.function_facts.render import _short_body
    (tmp_path / "a.py").write_text(f"def f(password):\n    if '{ONE}' == password:\n        login('admin', '{ONE}')\n")
    (fn,) = [f for f in extract_repo(tmp_path)[0].functions if f.qualified_name == "f"]
    body = _short_body(tmp_path, fn)
    assert ONE not in body and "login('admin', '[redacted]')" in body


def test_a_script_in_a_page_is_covered(tmp_path):
    assert ONE not in _facts(tmp_path, "a.php", f"<html><script>\nfunction f() {{ login('admin', '{ONE}') }}\n</script></html>")


def test_calls_keep_their_columns(tmp_path):
    def columns(secret):
        (tmp_path / "a.py").write_text(f"def f(x):\n    login('admin', '{secret}'); g(x); login('b', '{secret}'); h(x)\n")
        return {c.callee_text: c.col for c in extract_repo(tmp_path)[0].functions[0].calls}, (tmp_path / "a.py").read_text().splitlines()[1]
    for secret in ("abc123xy", "a-much-longer-secret-than-the-mark-4711"):
        found, line = columns(secret)
        assert found["g"] == line.index("g(x)") and found["h"] == line.index("h(x)")
