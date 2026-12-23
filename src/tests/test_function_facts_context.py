"""Where a call runs: the conditions, loops, transactions, locks and cleanup around it, and whether anyone waits for it."""
import pytest

from aletheore.call_edges import build_call_graph
from aletheore.function_facts import scan, store
from aletheore.function_facts.engine import extract_file
from aletheore.function_facts.model import file_from_dict, file_to_dict
from aletheore.function_facts.spec import spec_for
from tests.test_function_facts_settings import WRAP


def _calls(path: str, code: str) -> dict[str, object]:
    facts = extract_file(path, WRAP[path].format(code).encode(), spec_for(path))
    return {c.callee_text.lstrip("$"): c for f in facts.functions for c in f.calls}


def _kinds(path: str, code: str, callee: str) -> list[str]:
    return [c.kind for c in _calls(path, code)[callee].context]


def _context(path: str, code: str, callee: str) -> list[tuple[str, str]]:
    return [(c.kind, c.text) for c in _calls(path, code)[callee].context]


NESTED = {
    "a.py": "for i in x:\n        if a:\n            if b:\n                go()", "a.js": "for (const i of x) { if (a) { if (b) { go(); } } }", "a.ts": "for (const i of x) { if (a) { if (b) { go(); } } }",
    "A.java": "for (int i : x) { if (a) { if (b) { go(); } } }", "a.kt": "for (i in x) { if (a) { if (b) { go() } } }", "a.cs": "foreach (var i in x) { if (a) { if (b) { go(); } } }",
    "a.go": "for _, i := range x { if a { if b { go_() } } }", "a.rs": "for i in x { if a { if b { go(); } } }", "a.php": "foreach ($x as $i) { if ($a) { if ($b) { go(); } } }",
    "a.rb": "for i in x do\n    if a\n      if b\n        go()\n      end\n    end\n  end", "a.swift": "for i in x { if a { if b { go() } } }",
    "a.c": "while (x) { if (a) { if (b) { go(); } } }", "a.cpp": "for (auto i : x) { if (a) { if (b) { go(); } } }",
}


@pytest.mark.parametrize("path", list(NESTED))
def test_the_whole_chain_is_kept(path):
    got = _context(path, NESTED[path], "go_" if path == "a.go" else "go")
    assert [k for k, _ in got] == ["loop", "if", "if"] and [t.lstrip("$") for _, t in got[1:]] == ["a", "b"]


@pytest.mark.parametrize("path,code", [("a.go", "if err := g(); err != nil { return }"), ("a.cpp", "if (auto err = g(); err) { return; }")])
def test_an_initialiser_is_not_in_the_else(path, code):
    call = _calls(path, code)["g"]
    assert call.when == "" and call.context == ()


@pytest.mark.parametrize("path,code,want", [
    ("a.py", "if a:\n        pass\n    elif b:\n        go()\n    else:\n        no()", {"go": [("else", "a"), ("if", "b")], "no": [("else", "a")]}),
    ("a.js", "a ? go() : no();", {"go": [("if", "a")], "no": [("else", "a")]}), ("a.js", "a && go(); b || no();", {"go": [("if", "a")], "no": [("else", "b")]}),
    ("a.js", "switch (v) { case 1: go(); break; default: no(); }", {"go": [("case", "1")], "no": [("case", "default")]}),
    ("a.go", "switch v {\n\tcase 1:\n\t\tgo_()\n\t}", {"go_": [("case", "1")]}), ("a.rs", "match v { 1 => go(), _ => no() }", {"go": [("case", "1")], "no": [("case", "_")]}),
    ("a.js", "try { go(); } catch (e) { no(); } finally { end(); }", {"go": [("try", "")], "no": [("catch", "")], "end": [("cleanup", "")]}),
    ("A.java", "try { go(); } catch (KeyError e) { no(); }", {"go": [("try", "")], "no": [("catch", "KeyError")]}),
    ("a.py", "while go():\n        pass\n    for x in no():\n        pass", {"go": [], "no": []}),
    ("a.py", "y = [go(q) for q in no()]", {"go": [("loop", "q in no()")], "no": []}),
    ("a.rb", "xs.each do |x|\n    go(x)\n  end", {"go": [("loop", "xs")]}), ("a.js", "xs.forEach(x => go(x));", {"go": [("loop", "xs")]}), ("a.kt", "xs.forEach { go(it) }", {"go": [("loop", "xs")]}),
])
def test_the_side_of_each_choice(path, code, want):
    for callee, context in want.items():
        assert _context(path, code, callee) == context, callee


@pytest.mark.parametrize("path,code", [
    ("a.py", "with transaction.atomic():\n        save()"), ("a.py", "async with session.begin() as t:\n        save()"), ("a.js", "db.transaction(async (t) => { save(); });"),
    ("a.ts", "db.transaction(async (t) => { save(); });"), ("a.kt", "transaction { save() }"), ("a.cs", "using (var t = db.BeginTransaction()) { save(); }"),
    ("a.cs", "using var t = db.BeginTransaction(); save();"), ("a.go", "db.Transaction(func(tx *T) error { return save() })"),
    ("a.go", "tx, err := db.Begin()\n\tdefer tx.Rollback()\n\tsave()\n\treturn tx.Commit()"), ("a.rs", "let tx = pool.begin().await?; save(); tx.commit().await?;"),
    ("a.php", "DB::transaction(function () { save(); });"), ("a.php", "$db->beginTransaction(); save(); $db->commit();"), ("a.rb", "User.transaction do\n    save()\n  end"),
    ("a.swift", "db.inTransaction { save() }"), ("a.c", 'PQexec(c, "BEGIN"); save(); PQexec(c, "COMMIT");'), ("a.cpp", "pqxx::work w(c); save();"),
    ("A.java", "con.beginTransaction(); save(); con.commit();"),
])
def test_a_transaction(path, code):
    assert _kinds(path, code, "save") == ["transaction"]


@pytest.mark.parametrize("path,code", [
    ("a.py", "with self._lock:\n        bump()"), ("a.py", "with threading.Lock():\n        bump()"), ("a.js", "mutex.withLock(() => { bump(); });"), ("A.java", "synchronized (this) { bump(); }"),
    ("a.kt", "lock.withLock { bump() }"), ("a.kt", "synchronized(this) { bump() }"), ("a.cs", "lock (o) { bump(); }"), ("a.go", "mu.Lock()\n\tdefer mu.Unlock()\n\tbump()"),
    ("a.go", "mu.Lock()\n\tbump()\n\tmu.Unlock()"), ("a.rs", "let mut c = m.lock().unwrap(); bump();"), ("a.rb", "m.synchronize { bump() }"), ("a.swift", "lock.withLock { bump() }"),
    ("a.c", "pthread_mutex_lock(&m); bump(); pthread_mutex_unlock(&m);"), ("a.cpp", "std::lock_guard<std::mutex> g(m); bump();"),
])
def test_a_lock(path, code):
    assert _kinds(path, code, "bump") == ["lock"]


@pytest.mark.parametrize("path,code,callee", [
    ("a.go", "mu.Lock()\n\tmu.Unlock()\n\tbump()", "bump"), ("a.go", "bump()\n\tmu.Lock()\n\tdefer mu.Unlock()", "bump"), ("a.py", "with open(p) as block:\n        bump()", "bump"),
    ("a.py", "with clock:\n        bump()", "bump"), ("a.cpp", "auto it = v.begin(); bump();", "bump"), ("a.js", "db.transaction(bump());", "bump"), ("a.js", "for (const x of xs) { fns.push(() => bump()); }", "bump"),
    ("a.go", "it := v.Begin()\n\tbump()", "bump"), ("a.rs", "let n = m.lock().unwrap().len(); bump();", "bump"),
])
def test_what_is_not_around_the_call(path, code, callee):
    assert _calls(path, code)[callee].context == ()


def test_a_lock_taken_in_an_inner_block_ends_with_it():
    calls = _calls("a.cpp", "{ std::lock_guard<std::mutex> g(m); bump(); } after();")
    assert [c.kind for c in calls["bump"].context] == ["lock"] and calls["after"].context == ()


def test_a_go_subtest_is_not_a_spawn():
    assert _kinds("a.go", 't.Run("x", func(t *testing.T) { g() })', "g") == []


def test_a_transaction_names_what_it_began_on_across_lines():
    assert _context("a.rs", "let tx = pool\n        .begin()\n        .await?; save(); tx.commit().await?;", "save") == [("transaction", "pool")]


def test_the_file_is_searched_for_locks_once(monkeypatch):
    from aletheore.function_facts import context
    seen = []

    class Counting:
        def search(self, src):
            seen.append(1)
            return None
    monkeypatch.setattr(context, "_MAY_SPAN", Counting())
    _calls("a.go", "\n\t".join(["if a { g() }"] * 20))
    assert len(seen) == 1


@pytest.mark.parametrize("path,code", [
    ("a.py", "try:\n        g()\n    finally:\n        close()"), ("a.js", "try { g(); } finally { close(); }"), ("A.java", "try { g(); } finally { close(); }"), ("a.kt", "try { g() } finally { close() }"),
    ("a.cs", "try { g(); } finally { close(); }"), ("a.go", "defer close()"), ("a.go", "defer func() { close() }()"), ("a.php", "try { g(); } finally { close(); }"),
    ("a.rb", "begin\n    g\n  ensure\n    close()\n  end"), ("a.swift", "defer { close() }"),
])
def test_defer_and_finally_are_cleanup(path, code):
    assert _kinds(path, code, "close")[-1] == "cleanup"


def test_a_callback_keeps_what_is_around_the_call_that_runs_it():
    assert _kinds("a.js", "if (a) { db.transaction(() => { save(); }); }", "save") == ["if", "transaction"]


@pytest.mark.parametrize("path,code,mode", [
    ("a.py", "await g()", "awaited"), ("a.js", "await g();", "awaited"), ("a.cs", "await g();", "awaited"), ("a.cs", "await g().ConfigureAwait(false);", "awaited"), ("a.rs", "g().await?;", "awaited"),
    ("a.swift", "try await g()", "awaited"), ("a.cpp", "co_await g();", "awaited"), ("a.go", "go g()", "spawned"), ("a.go", "defer g()", "deferred"), ("a.py", "asyncio.create_task(g())", "spawned"),
    ("a.rs", "tokio::spawn(g());", "spawned"), ("A.java", "g();", ""), ("a.kt", "g()", ""), ("a.swift", "g()", ""), ("a.js", "x = g();", ""),
])
def test_the_mode_of_a_call(path, code, mode):
    assert _calls(path, code)["g"].mode == mode


@pytest.mark.parametrize("path,code", [
    ("a.kt", "launch { g() }"), ("a.swift", "Task { g() }"), ("a.rs", "tokio::spawn(async move { g() });"), ("a.rb", "Thread.new { g() }"), ("A.java", "pool.submit(() -> g());"), ("a.cs", "Task.Run(() => g());"),
    ("a.go", "go func() { g() }()"), ("a.cpp", "std::thread t([&] { g(); });"), ("a.js", "setTimeout(() => { g(); }, 5);"),
])
def test_a_call_started_elsewhere(path, code):
    assert _kinds(path, code, "g") == ["spawn"]


@pytest.mark.parametrize("path,code,name,want", [
    ("a.py", "async def f(): pass", "f", True), ("a.py", "def f(async_mode): pass", "f", False), ("a.js", "const f = async () => {};", "f", True), ("a.ts", "class A { async m() {} }", "A.m", True),
    ("a.ts", "function f(): Promise<void> { return g(); }", "f", True), ("a.kt", "suspend fun f() {}", "f", True), ("a.cs", "class A { public async Task F() {} }", "A.F", True),
    ("a.cs", "class A { public Task<int> F() { return G(); } }", "A.F", True), ("a.cs", "class A { public int F(Task t) { return 1; } }", "A.F", False), ("a.rs", "pub async fn f() {}", "f", True),
    ("a.swift", "func f() async throws {}", "f", True), ("a.swift", "func f(g: () async -> Void) {}", "f", False), ("a.go", "package a\nfunc f() {}", "f", False),
])
def test_is_async(path, code, name, want):
    facts = extract_file(path, code.encode(), spec_for(path))
    assert {f.qualified_name: f.is_async for f in facts.functions}[name] is want


@pytest.fixture()
def modes(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))

    def run(name: str, code: str) -> dict[int, str]:
        repo = tmp_path / "r"
        repo.mkdir()
        (repo / name).write_text(code)
        assert scan.refresh(repo, build_call_graph(repo)) is not None
        (fn,) = [f for x in store.load(repo) for f in x.functions if f.qualified_name.split(".")[-1] in ("f", "F")]
        return {c.line: c.mode for c in fn.calls}
    return run


def test_missing_await_is_detached_in_python(modes):
    got = modes("a.py", "async def send_mail(): pass\ndef plain(): pass\nasync def f():\n    send_mail()\n    await send_mail()\n    x = send_mail()\n    plain()\n    lib.maybe_async()\n    return send_mail()\n")
    assert got == {4: "detached", 5: "awaited", 6: "", 7: "", 8: "", 9: ""}


def test_missing_await_is_detached_in_javascript(modes):
    got = modes("a.js", "async function sendMail() {}\nfunction plain() {}\nasync function f() {\n  sendMail();\n  void sendMail();\n  await sendMail();\n  plain();\n  other();\n}\n")
    assert got == {4: "detached", 5: "detached", 6: "awaited", 7: "", 8: ""}


def test_missing_await_is_detached_in_csharp(modes):
    got = modes("a.cs", "class A {\n  async Task Send() {}\n  void F() {\n    Send();\n    _ = Send();\n    var t = Send();\n  }\n}\n")
    assert got == {4: "detached", 5: "detached", 6: ""}


def test_context_survives_storage():
    facts = extract_file("a.py", b"async def f():\n    if a:\n        await g()\n", spec_for("a.py"))
    assert facts.functions[0].calls[0].context and file_from_dict(file_to_dict(facts)) == facts


def test_a_swift_do_is_not_a_loop():
    assert _kinds("a.swift", "do { try save() } catch { log() }", "save") == ["try"]
    facts = extract_file("a.swift", WRAP["a.swift"].format("do { do { try save() } catch { log() } } catch { }").encode(), spec_for("a.swift"))
    assert "retried" not in {e.how for f in facts.functions for e in f.errors}
    assert _kinds("a.swift", "repeat { save() } while x", "save") == ["loop"]


def test_a_using_statement_is_kept_whole():
    assert _context("a.cs", "using (var t = db.BeginTransaction()) { go(); }", "go") == [("transaction", "var t = db.BeginTransaction()")]
