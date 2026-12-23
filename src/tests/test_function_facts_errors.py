"""How errors are raised, returned, swallowed and changed, and what a function returns without saying `return`."""
import pytest

from aletheore.call_edges import build_call_graph
from aletheore.function_facts import scan, store
from aletheore.function_facts.engine import extract_file
from aletheore.function_facts.model import file_from_dict, file_to_dict
from aletheore.function_facts.spec import spec_for
from tests.test_function_facts_settings import _fn


def _errors(path: str, code: str) -> list[tuple[str, str, str]]:
    return [(e.type, e.how, e.to) for e in _fn(path, code).errors]


def _returns(path: str, code: str) -> dict[str, list[str]]:
    return {f.qualified_name: [r.text for r in f.returns] for f in extract_file(path, code.encode(), spec_for(path)).functions}


# (try, catch with a type, body) in each language that throws
CATCH = {
    "a.py": "try:\n        g()\n    except KeyError as e:\n        {}",
    "A.java": "try {{ g(); }} catch (KeyError e) {{ {} }}",
    "a.kt": "try {{ g() }} catch (e: KeyError) {{ {} }}",
    "a.cs": "try {{ G(); }} catch (KeyError e) {{ {} }}",
    "a.php": "try {{ g(); }} catch (KeyError $e) {{ {} }}",
    "a.rb": "begin\n    g\n  rescue KeyError => e\n    {}\n  end",
    "a.swift": "do {{ try g() }} catch let e as KeyError {{ {} }}",
    "a.cpp": "try {{ g(); }} catch (const KeyError &e) {{ {} }}",
    "a.js": "try {{ g(); }} catch (e) {{ {} }}",
    "a.ts": "try {{ g(); }} catch (e) {{ {} }}",
}
BODIES = {
    #         swallowed  handled      translated                             rethrown
    "a.py": ("pass", "log(e)", "raise ApiError(1) from e", "raise"),
    "A.java": ("", "log(e);", "throw new ApiError(e);", "throw e;"),
    "a.kt": ("", "log(e)", "throw ApiError(e)", "throw e"),
    "a.cs": ("", "Log(e);", "throw new ApiError(e);", "throw;"),
    "a.php": ("", "log($e);", "throw new ApiError($e);", "throw $e;"),
    "a.rb": ("", "log(e)", 'raise ApiError, "x"', "raise"),
    "a.swift": ("", "log(e)", "throw ApiError(e)", "throw e"),
    "a.cpp": ("", "log(e);", "throw ApiError(e);", "throw;"),
    "a.js": ("", "log(e);", "throw new ApiError(e);", "throw e;"),
    "a.ts": ("// ignored\n", "log(e);", "throw new ApiError(e);", "throw e;"),
}


@pytest.mark.parametrize("path", list(CATCH))
@pytest.mark.parametrize("which,how,to", [(0, "swallowed", ""), (1, "handled", ""), (2, "translated", "ApiError"), (3, "rethrown", "")])
def test_what_a_catch_does(path, which, how, to):
    kind = "" if path in ("a.js", "a.ts") else "KeyError"
    assert _errors(path, CATCH[path].format(BODIES[path][which])) == [(kind, how, to)]


RETRY = {
    "a.py": "for i in range(3):\n        try:\n            return g()\n        except KeyError:\n            time.sleep(1)",
    "A.java": "while (true) { try { return g(); } catch (KeyError e) { Thread.sleep(1); } }",
    "a.kt": "while (true) { try { return g() } catch (e: KeyError) { delay(1) } }",
    "a.cs": "while (true) { try { return G(); } catch (KeyError e) { Wait(1); } }",
    "a.php": "while (true) { try { return g(); } catch (KeyError $e) { sleep(1); } }",
    "a.rb": "begin\n    g\n  rescue KeyError\n    retry if (n += 1) < 3\n  end",
    "a.swift": "while true { do { return try g() } catch let e as KeyError { sleep(1) } }",
    "a.cpp": "while (true) { try { return g(); } catch (const KeyError &e) { sleep(1); } }",
}


@pytest.mark.parametrize("path", list(RETRY))
def test_a_retry_loop_is_retried(path):
    assert _errors(path, RETRY[path]) == [("KeyError", "retried", "")]


@pytest.mark.parametrize("code,how", [
    ("for x in xs:\n        try:\n            g(x)\n        except KeyError:\n            continue", "swallowed"),
    ("for x in xs:\n        try:\n            g(x)\n        except KeyError:\n            log(x)", "handled"),
    ("for x in xs:\n        try:\n            return g(x)\n        except KeyError:\n            if x == 2:\n                raise\n            log(x)", "retried"),
    ("try:\n        g()\n    except KeyError:\n        return", "swallowed"), ("try:\n        g()\n    except KeyError:\n        return None", "swallowed"),
    ("try:\n        g()\n    except KeyError:\n        return []", "handled"), ("try:\n        g()\n    except KeyError:\n        ...", "swallowed"),
])
def test_handlers_that_look_alike(code, how):
    assert [h for _, h, _ in _errors("a.py", code)] == [how]


@pytest.mark.parametrize("path,code,want", [
    ("a.py", "try:\n        g()\n    except (A, b.B):\n        pass", ("A, b.B", "swallowed", "")), ("a.py", "try:\n        g()\n    except:\n        pass", ("", "swallowed", "")),
    ("A.java", "try { g(); } catch (A | B e) { }", ("A | B", "swallowed", "")), ("a.cs", "try { G(); } catch { }", ("", "swallowed", "")),
    ("a.php", "try { g(); } catch (A | B $e) { }", ("A | B", "swallowed", "")), ("a.rb", "begin\n    g\n  rescue A, B\n  end", ("A, B", "swallowed", "")),
    ("a.swift", "do { try g() } catch { }", ("", "swallowed", "")), ("a.swift", "do { try g() } catch is A { }", ("A", "swallowed", "")),
    ("a.swift", "do { try g() } catch A.b { }", ("A.b", "swallowed", "")), ("a.cpp", "try { g(); } catch (...) { }", ("...", "swallowed", "")),
    ("a.py", "with suppress(KeyError):\n        g()", ("KeyError", "swallowed", "")), ("a.rb", "x = g rescue nil", ("", "swallowed", "")), ("a.rb", "x = g rescue 1", ("", "handled", "")),
    ("a.swift", "let x = try? g()", ("", "swallowed", "")), ("a.php", "@g();", ("", "swallowed", "")), ("a.js", "g().catch(() => {});", ("", "swallowed", "")),
    ("a.js", "g().catch(e => log(e));", ("", "handled", "")), ("a.js", "g().catch(e => { throw new X(e); });", ("", "translated", "X")), ("a.js", "g().catch(onError);", ("", "handled", "")),
])
def test_other_ways_to_catch(path, code, want):
    assert _errors(path, code) == [want]


@pytest.mark.parametrize("path,code,want", [
    ("a.py", 'raise KeyError("x")', "KeyError"), ("a.js", "throw new KeyError(1);", "KeyError"), ("A.java", "throw new KeyError(1);", "KeyError"), ("a.kt", "throw KeyError(1)", "KeyError"),
    ("a.cs", "throw new KeyError(1);", "KeyError"), ("a.php", "throw new KeyError(1);", "KeyError"), ("a.rb", "raise KeyError", "KeyError"), ("a.swift", "throw KeyError.x", "KeyError.x"),
    ("a.cpp", "throw KeyError(1);", "KeyError"),
])
def test_a_raise(path, code, want):
    assert _errors(path, code) == [(want, "raised", "")]


@pytest.mark.parametrize("path,code,want", [
    ("a.go", 'if err != nil { return fmt.Errorf("load: %w", err) }', [("fmt.Errorf", "returned", "")]), ("a.go", 'return nil, errors.New("x")', [("errors.New", "returned", "")]),
    ("a.go", "return ErrGone", [("ErrGone", "returned", "")]), ("a.go", "return 0, store.ErrGone", [("store.ErrGone", "returned", "")]),
    ("a.go", "if err != nil { return nil, err }", [("err", "returned", "")]), ("a.go", "return nil, err", []), ("a.go", "return &NotFoundError{ID: 1}", [("NotFoundError", "returned", "")]),
    ("a.go", "return nil", []),
    ("a.rs", "return Err(MyErr::Bad);", [("MyErr::Bad", "returned", "")]), ("a.rs", "Err(MyErr::Bad(1))", [("MyErr::Bad", "returned", "")]), ("a.rs", 'Err(anyhow!("x"))', [("anyhow!", "returned", "")]),
    ("a.rs", "g()?;", [("", "returned", "")]), ("a.rs", "g().ok();", [("", "swallowed", "")]), ("a.rs", "let _ = g();", [("", "swallowed", "")]), ("a.rs", "let _ = x;", []),
    ("a.rs", 'bail!("x");', [("bail!", "returned", "")]), ("a.rs", "match g() { Err(_) => {}, Ok(v) => h(v) }", [("", "swallowed", "")]),
    ("a.c", "return -EINVAL;", [("EINVAL", "returned", "")]), ("a.c", "return ok ? 0 : -EIO;", [("EIO", "returned", "")]), ("a.c", "errno = EPERM;", [("EPERM", "returned", "")]),
    ("a.c", "return -1;", []), ("a.c", "return -EXTRA_width;", []),
])
def test_errors_as_values(path, code, want):
    assert _errors(path, code) == want


def test_go_errors_that_are_dropped_are_found_only_when_the_function_returns_one(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    repo = tmp_path / "r"
    repo.mkdir()
    (repo / "go.mod").write_text("module x\n")
    (repo / "a.go").write_text(
        "package a\n\nfunc save() error { return nil }\n\nfunc load() (int, error) { return 0, nil }\n\nfunc count() int { return 0 }\n\n"
        "func f() {\n\t_ = save()\n\tv, _ := load()\n\tsave()\n\t_ = count()\n\tcount()\n\t_ = other()\n\tuse(v)\n}\n")
    assert scan.refresh(repo, build_call_graph(repo)) is not None
    (fn,) = [f for x in store.load(repo) for f in x.functions if f.qualified_name == "f"]
    assert [(e.line, e.how, e.to) for e in fn.errors] == [(10, "swallowed", ""), (11, "swallowed", ""), (12, "swallowed", "")]


def test_errors_survive_storage():
    facts = extract_file("a.py", b"def f():\n    try:\n        g()\n    except KeyError:\n        pass\n", spec_for("a.py"))
    assert facts.functions[0].errors and file_from_dict(file_to_dict(facts)) == facts


@pytest.mark.parametrize("path,code,name,want", [
    ("a.rb", 'def f\n  { a: "x" }\nend', "f", ['{ a: "x" }']), ("a.rb", "def f\n  g\n  a + 1\nend", "f", ["a + 1"]), ("a.rb", "def f\n  return 1\nend", "f", ["1"]),
    ("a.rb", "def f\n  if a\n    1\n  elsif b\n    2\n  else\n    3\n  end\nend", "f", ["1", "2", "3"]), ("a.rb", "def f\n  case a\n  when 1 then 2\n  else 3\n  end\nend", "f", ["2", "3"]),
    ("a.rb", "def f = 1 + a", "f", ["1 + a"]), ("a.rb", "def f\n  @a = 1\nend", "f", []), ("a.rb", 'def f\n  raise "x"\nend', "f", []), ("a.rb", "def initialize\n  g\nend", "initialize", []),
    ("a.rb", "def f\n  g(1)\nrescue A\n  2\nend", "f", ["g(1)", "2"]),
    ("a.js", "const f = a => a + 1;", "f", ["a + 1"]), ("a.ts", "const f = () => ({ a: 1 });", "f", ["({ a: 1 })"]), ("a.js", "const f = () => { g(); };", "f", []),
    ("a.kt", "fun f(a: Int) = a + 1", "f", ["a + 1"]), ("a.kt", "fun f() { g() }", "f", []), ("a.kt", 'fun f() = throw X("x")', "f", []),
    ("a.cs", "class A { int F() => 1 + a; int P => 2; }", "A.F", ["1 + a"]), ("a.cs", "class A { int P => 2; }", "A.P.get", ["2"]),
    ("a.swift", "func f() -> Int { a + 1 }", "f", ["a + 1"]), ("a.swift", "func f() { g() }", "f", []), ("a.swift", "func f() -> Int { let x = 1; return x }", "f", ["x"]),
    ("a.swift", "struct A { var p: Int { a + 1 } }", "A.p.get", ["a + 1"]),
])
def test_an_implicit_return(path, code, name, want):
    assert _returns(path, code)[name] == want


def test_ruby_raise_names_the_error_and_its_message():
    def raised(code: str) -> list[tuple[str, str | None]]:
        return [(r.exc_type, r.message) for r in _fn("a.rb", code).raises]
    assert raised('raise ApiError, "gone"') == [("ApiError", "gone")]
    assert raised('raise "gone"') == [("RuntimeError", "gone")]          # what Ruby raises for a bare message
    assert raised('raise ApiError.new("gone")') == [("ApiError", "gone")]


def test_the_error_a_rust_closure_builds_is_named():
    assert _errors("a.rs", "g().map_err(|e| { log(e); MyErr::Bad(e) });") == [("", "translated", "MyErr::Bad")]


def test_go_calls_that_may_drop_an_error_do_not_push_out_the_ones_known():
    fn = _fn("a.go", "\n\t".join(["g()"] * 200 + ["return ErrGone"]))
    assert ("ErrGone", "returned", "") in [(e.type, e.how, e.to) for e in fn.errors] and "errors" not in dict(fn.omitted)


def test_a_file_whose_only_fact_is_an_error_keeps_it():
    from aletheore.function_facts.engine import extract_file
    from aletheore.function_facts.spec import spec_for
    facts = extract_file("a.rb", b"LIMIT rescue nil\n", spec_for("a.rb"))
    assert [e.how for f in facts.functions for e in f.errors] == ["swallowed"]
