"""No form of a hard-coded credential may reach the stored facts, in text or through a hash: two files that differ only in the
secret must give the same facts."""
import pytest

from aletheore.function_facts.build import extract_repo

ONE, TWO = "hunter2Zq9", "xylophone7"

JAVA, SWIFT, KOTLIN, RUST = "class A {{ void f() {{ {} }} }}", "func f() {{ {} }}", "fun f() {{ {} }}", "fn f() {{ {} }}"
CASES = [
    ("a.js", "function f() { this.password ??= 'S' }"), ("a.js", "function f() { this.password ||= 'S' }"),
    ("a.js", "function f() { client.password = process.env.P || 'S' }"), ("a.js", "function f() { client.password = ok ? 'S' : other }"),
    ("a.js", "function f() { go({password: x || 'S'}) }"), ("a.js", "function f() { go({auth: {user: 'a', pass: 'S'}}) }"),
    ("a.js", "function f() { c.apiKey = Buffer.from('S') }"), ("a.js", "function f() { const o = {password: process.env['P'] ?? 'S'}; }"),
    ("a.js", "function f() { c.password = `S` + x }"), ("a.ts", "function f() { const password: string = env('P') || 'S'; }"),
    ("a.cs", "class A { void F() { this.password ??= \"S\"; } }"), ("a.cs", "class A { void F() { var d = new D { [\"password\"] = \"S\" }; } }"),
    ("a.php", "<?php function f() { $this->password ??= 'S'; }"), ("a.php", "<?php function f() { $this->password = env('X') ?: 'S'; }"),
    ("a.rb", "def f\n  @password ||= 'S'\nend\n"), ("a.rb", "def f\n  @password = ENV.fetch('X') { 'S' }\nend\n"), ("a.rb", "def f\n  @password = %q(S)\nend\n"),
    ("a.rb", "def f\n  @password = <<~KEY\n    S\n  KEY\nend\n"),
    ("a.py", "def f(self):\n    self.password += 'S'\n"), ("a.py", "def f(self):\n    self.password = os.getenv('X') or 'S'\n"),
    ("a.py", "def f(self):\n    self.password = ('S')\n"), ("a.py", "def f(self):\n    self.password = '''S'''\n"), ("a.py", "def f():\n    password = SecretStr('S')\n"),
    ("a.py", "def f():\n    return Client(api_key=x or 'S')\n"), ("a.py", "def f():\n    requests.get(u, auth=('admin', 'S'))\n"), ("a.py", "def f():\n    password = 'S'.strip()\n"),
    ("a.py", "def f():\n    c.password = '" + "S" + "' + '" + "x" * 200 + "'\n"), ("a.py", "def f():\n    c.token = make(a, 'S', b)\n"),
    ("a.go", "package a\nfunc f() { jwtKey := []byte(\"S\"); g(jwtKey) }"), ("a.go", "package a\nfunc f() { g(Conf{SigningKey: []byte(\"S\")}) }"),
    ("a.rs", RUST.format('let password = String::from("S");')), ("a.rs", RUST.format('let password = "S".to_string();')), ("a.rs", RUST.format('let c = C { password: String::from("S") };')),
    ("a.java", JAVA.format('this.password = new String("S");')), ("a.java", JAVA.format('String password = "S".trim();')),
    ("a.kt", KOTLIN.format('c.password = x ?: "S"')), ("a.swift", SWIFT.format('c.password = x ?? "S"')),
    ("a.cpp", 'void f() { std::string password{"S"}; std::string token("S"); }'),
    ("a.py", "def f(a, password):\n    if " + "a" * 60 + " and password == 'S" + "q" * 40 + "':\n        g()\n"),
    ("a.js", "function f() { go({password: {value: 'S'}}) }"), ("a.js", "function f() { token = cond ? 'S' : 'other' }"), ("a.rb", "def f\n  g(password: <<~KEY)\n    S\n  KEY\nend\n"),
    ("a.js", "function f() { go({password: ['S']}) }"),
    ("a.go", "package a\nfunc f() { if " + "a" * 60 + " && password == \"S" + "q" * 40 + "\" { g(); return } }"),
]


def _facts(tmp_path, path, source):
    (tmp_path / path).write_text(source)
    return repr(extract_repo(tmp_path))


@pytest.mark.parametrize("path,source", CASES)
def test_facts_do_not_depend_on_the_secret(tmp_path, path, source):
    first, second = (_facts(tmp_path, path, source.replace("S", s) if source.count("S") == 1 else source.replace("'S", "'" + s).replace('"S', '"' + s).replace("`S", "`" + s)) for s in (ONE, TWO))
    assert ONE not in first and first == second


@pytest.mark.parametrize("path,source,kept", [
    ("a.py", "def f(self):\n    self.password = os.environ['DB_PASSWORD']\n", "DB_PASSWORD"),
    ("a.py", "def f(self):\n    self.password = os.getenv('DB_PASSWORD', 'x1y2z3')\n", "DB_PASSWORD"),
    ("a.py", "def f():\n    token = requests.post('https://a.example/oauth', timeout=3)\n", "https://a.example/oauth"),
    ("a.py", "def f():\n    g(password=p)\n    h('kept')\n", "kept"),
    ("a.js", "function f() { const token = $('input[name=csrfmiddlewaretoken]').val() }", "$('input[name=csrfmiddlewaretoken]').val"),
    ("a.js", "function f() { const o = {accessToken: t('ntfyLabel')}; g({shareToken: {websiteId: 'site-1', type: 'board'}}) }", "{shareToken: {websiteId: 'site-1', type: 'board'}}"),
    ("a.php", "<?php function f($r) { $r->validate(['password' => ['required', Password::default()]]); }", "['required', Password::default()]"),
    ("a.php", "<?php function f() { $token = Token::query()->where('user_id', '=', $u)->first(); }", "where('user_id', '=', $u)"),
    ("a.py", "def f():\n    if x:\n        credentials = {'username': auth['username'], 'password': auth['password']}\n        return credentials\n", "{'username': auth['username'], 'password': auth['password']}"),
    ("a.py", "def f():\n    token = ''.join(chr(i) for i in range(1, 128))\n", "chr(i) for i in range(1, 128)"),
    ("a.js", "function f(e) { console.error('Failed to validate token:', e); h(url + '?access_token=' + x, y) }", "url + '?access_token=' + x, y"),
    ("a.py", "def f(r):\n    if bad:\n        r.session['changed_password'] = True\n        return redirect('hc-profile')\n", "redirect('hc-profile')"),
    ("a.js", "function f() { const csrfToken = $('#csrfToken').val() }", "$('#csrfToken').val"),
    ("a.rb", "def f\n  if allowed(\"InferenceApiKey:create\") && size < 10\n    go\n  end\nend\n", 'allowed("InferenceApiKey:create") && size < 10'),
    ("a.rb", "def f\n  if allowed(\"ApiKey:create\") && kind == \"team\"\n    go\n  end\nend\n", 'allowed("ApiKey:create") && kind == "team"'),
    ("a.py", "def f():\n    g(bypass='kept', compass='kept')\n", "kept"),
])
def test_what_is_not_the_secret_stays(tmp_path, path, source, kept):
    assert kept in _facts(tmp_path, path, source)


def test_the_text_of_a_heredoc_belongs_to_the_call(tmp_path):
    ruby = "def f\n  db.execute(<<~SQL, <<~B)\n    delete from users where id = 1\n  SQL\n    other\n  B\n  g\nend\n"
    facts = _facts(tmp_path, "a.rb", ruby)
    assert "delete from users where id = 1" in facts and "other" in facts and facts != _facts(tmp_path, "a.rb", ruby.replace("= 1", "= 2"))
    assert "delete from" in _facts(tmp_path, "a.rb", "def f\n  db.execute <<~SQL\n    delete from users\n  SQL\nend\n")
