"""What was not read is said: cut lists, syntax errors, dynamic code and skipped files."""
from pathlib import Path

import pytest
from typer.testing import CliRunner

from aletheore.call_edges import build_call_graph
from aletheore.cli import app
from aletheore.function_facts import build, scan, store
from aletheore.function_facts.engine import extract_file
from aletheore.function_facts.model import file_from_dict, file_to_dict, gaps
from aletheore.function_facts.spec import spec_for
from tests.test_function_facts_settings import WRAP


def _facts(source: str, path: str = "a.py"):
    return extract_file(path, source.encode(), spec_for(path))


def _dynamic(path: str, code: str) -> bool:
    return any("dynamic" in gaps(fn) for fn in _facts(WRAP[path].format(code), path).functions)


def test_a_long_function_is_bounded_and_says_so():
    fn = _facts("def f():\n" + "    g(1)\n" * 5000).functions[0]
    assert len(fn.calls) == 160 and dict(fn.omitted)["calls"] == 4840 and gaps(fn) == ("truncated",)


def test_a_complete_function_has_no_gaps():
    assert gaps(_facts("def f():\n    g(1)\n").functions[0]) == ()


def test_a_syntax_error_keeps_the_other_functions():
    f = _facts("def a():\n    x()\n\ndef b(:\n    y()\n\ndef c():\n    z()\n")
    assert {"a", "c"} <= {fn.qualified_name for fn in f.functions} and f.partial


@pytest.mark.parametrize("path,code", [
    ("a.py", "getattr(o, n)()"), ("a.py", "eval(s)"), ("a.py", "exec(s)"), ("a.py", "h[k](1)"), ("a.py", "importlib.import_module(n)"), ("a.py", 'getattr(o, f"on_{n}")()'),
    ("a.js", "o[n](1);"), ("a.js", "eval(s);"), ("a.js", "new Function(s);"), ("a.js", "require(n);"), ("a.js", "Reflect.apply(g, o, a);"), ("a.ts", "o[n](1);"), ("a.ts", "import(n);"),
    ("A.java", "m.invoke(o, a);"), ("A.java", "Class.forName(n);"), ("a.kt", "m.invoke(o)"), ("a.kt", "h[k](1)"), ("a.cs", "mi.Invoke(o, a);"), ("a.cs", "Activator.CreateInstance(t);"), ("a.cs", "h[k](1);"),
    ("a.go", "h[k+1](1)"), ("a.go", "reflect.ValueOf(o).MethodByName(n).Call(nil)"), ("a.rs", "h[k](1);"), ("a.rs", "(t.f)(2);"),
    ("a.php", "call_user_func($n, 1);"), ("a.php", "$n(1);"), ("a.php", "$o->$n(1);"), ("a.php", "$c::$n();"), ("a.php", "new $c();"), ("a.php", "eval($s);"), ("a.php", "$h[$k](1);"),
    ("a.rb", "o.send(n, 1)"), ("a.rb", 'o.public_send("a_#{{n}}")'), ("a.rb", "eval(s)"), ("a.rb", "Object.const_get(n)"), ("a.rb", "h[k].call(1)"),
    ("a.swift", "h[k](1)"), ("a.swift", "o.perform(NSSelectorFromString(n))"), ("a.c", "h[k](1);"), ("a.c", "(*p)(2);"), ("a.c", "s->cb(3);"), ("a.cpp", "h[k](1);"), ("a.cpp", "(o.*p)(2);"),
])
def test_a_dynamic_call_marks_the_function(path, code):
    assert _dynamic(path, code.replace("{{", "{").replace("}}", "}"))


@pytest.mark.parametrize("path,code", [
    ("a.py", 'getattr(o, "x")()'), ("a.py", 'h["x"](1)'), ("a.py", "model.eval()"), ("a.py", "cursor.execute(s)"), ("a.js", 'o["x"]();'), ("a.js", 'require("fs");'), ("a.js", "g(o[n]);"),
    ("A.java", 'Class.forName("a.B");'), ("a.cs", "Activator.CreateInstance(typeof(B));"), ("a.go", "Map[int, string](a, b)"), ("a.go", 'h["x"](1)'), ("a.rb", "o.send(:x)"), ("a.rb", 'o.public_send("x", n)'),
    ("a.rb", "c.instance_eval { g }"), ("a.swift", "let a = [Int]()"), ("a.php", "$o->run($n);"), ("a.php", "new C($n);"), ("a.cpp", "s->cb(3);"), ("a.rs", "o.f(2);"), ("a.kt", "o.f(2)"),
    ("a.php", "$h[$k]->run(1);"), ("a.php", "$h[0]->save();"), ("a.swift", "let a = h[k, default: [:]][j]"), ("a.kt", "h[k].f(2)"), ("a.js", "o[n].f(1);"), ("A.java", "h[k].f(1);"),
])
def test_a_plain_call_does_not(path, code):
    assert not _dynamic(path, code)


BIG = "# padding keeps source readable\n" * 40_000 + "def after_limit():\n    target()\n"
MINIFIED = "a=1;" * 10_000
OK = "def f():\n    g()\n"


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    r = tmp_path / "r"
    r.mkdir()
    (r / "ok.py").write_text(OK)
    return r


def _scan(repo: Path) -> dict:
    assert scan.refresh(repo, build_call_graph(repo)) is not None
    return {f.file: f for f in store.load(repo)}


def _break(monkeypatch, reason: str) -> None:
    """Make bad.py unreadable, or make extraction raise on it."""
    if reason == "unreadable":
        read = Path.read_bytes

        def fails(self):
            if self.name == "bad.py":
                raise OSError("no access")
            return read(self)
        monkeypatch.setattr(Path, "read_bytes", fails)
    elif reason == "failed":
        def raises(rel, *args):
            if rel == "bad.py":
                raise ValueError("boom")
            return extract_file(rel, *args)
        monkeypatch.setattr(build, "extract_file", raises)


CASES = [(MINIFIED, "minified"), (OK, "unreadable"), (OK, "failed")]


@pytest.mark.parametrize("content,reason", CASES, ids=[r for _, r in CASES])
def test_a_skipped_file_is_listed_with_its_reason(repo, monkeypatch, content, reason):
    (repo / "bad.py").write_text(content)
    graph = build_call_graph(repo)
    _break(monkeypatch, reason)
    assert scan.refresh(repo, graph) is not None
    got = {f.file: f for f in store.load(repo)}
    assert (got["bad.py"].skipped, got["bad.py"].language, got["bad.py"].functions) == (reason, "python", ())
    assert got["ok.py"].skipped == "" and got["ok.py"].functions
    assert {f.file: f.skipped for f in build.extract_repo(repo)} == {"bad.py": reason, "ok.py": ""}


def test_source_over_one_megabyte_is_indexed_through_its_final_function(repo):
    path = repo / "large.py"
    path.write_text(BIG)
    assert path.stat().st_size > 1_000_000

    facts = {item.file: item for item in build.extract_repo(repo)}["large.py"]

    assert facts.skipped == ""
    assert [fn.qualified_name for fn in facts.functions] == ["after_limit"]
    assert [call.callee_text for call in facts.functions[0].calls] == ["target"]


def test_a_file_that_failed_is_tried_again(repo, monkeypatch):
    (repo / "bad.py").write_text(OK)
    with monkeypatch.context() as m:
        _break(m, "failed")
        assert _scan(repo)["bad.py"].skipped == "failed"
    got = _scan(repo)["bad.py"]
    assert got.skipped == "" and got.functions


def test_skipped_survives_storage():
    from aletheore.function_facts.model import FileFacts

    f = FileFacts("a.py", "python", (), skipped="minified")
    assert file_from_dict(file_to_dict(f)) == f


def test_the_facts_command_says_why_a_file_has_none(repo):
    (repo / "bad.py").write_text(MINIFIED)
    _scan(repo)
    result = CliRunner().invoke(app, ["facts", "bad.py", str(repo)])
    assert result.exit_code == 1 and "minified" in result.output


def test_a_change_far_inside_a_long_argument_shows(tmp_path):
    def sha(word):
        (tmp_path / "a.py").write_text("def f():\n    g([" + "'value',\n" * 5000 + f"'{word}'])\n")
        [facts] = build.extract_repo(tmp_path)
        return next(c.sha for fn in facts.functions for c in fn.calls)
    assert sha("one") != sha("two")
