"""The trace comes from older code than the scan: the tool must say so, not name the wrong function."""

import os
import subprocess
import time
from pathlib import Path

import pytest

from aletheore.runtime_resolve import CommitError, resolve_frames, resolve_runtime_error
from aletheore.runtime_trace import parse_stack_trace


def _module(path, functions):
    return {"path": path, "symbols": {"functions": [{"name": n, "start_line": s, "end_line": e} for n, s, e in functions], "classes": []}}


def _frame(file, line, function=None, source=None):
    frame = {"file": file, "line": line, "function": function, "in_app": True}
    if source is not None:
        frame["source"] = source
    return frame


def _evidence(modules, repo=None, scanned_at="2026-12-11T10:00:00+00:00"):
    ev = {"repository": {"modules": modules}, "scanned_at": scanned_at}
    if repo is not None:
        ev["repo_path"] = str(repo)
    return ev


# ---- function-name cross-check ----

def test_matching_function_name_stays_exact():
    ev = _evidence([_module("a.py", [("step", 10, 20)])])

    [res] = resolve_frames(ev, [_frame("/x/a.py", 12, "step")])

    assert (res["symbol"], res["confidence"]) == ("step", "exact")


def test_name_that_moved_is_found_by_name_and_downgraded():
    # the trace was in step() at line 5; today line 5 is in other() and step() starts at line 30
    ev = _evidence([_module("a.py", [("other", 1, 9), ("step", 30, 40)])])

    [res] = resolve_frames(ev, [_frame("/x/a.py", 5, "step")])

    assert res["symbol"] == "step"
    assert res["confidence"] == "inferred"
    assert "other" in res["suggestion"] and "changed" in res["suggestion"]


def test_a_rust_line_in_a_struct_does_not_deny_a_method_from_its_impl(tmp_path):
    (tmp_path / "main.rs").write_text("struct Foo {\n    a: i32,\n}\nimpl Foo {\n    fn run(&self) {}\n}\n")
    module = _module("main.rs", [("run", 5, 5)])
    module["symbols"]["classes"] = [{"name": "Foo", "start_line": 1, "end_line": 3}]

    [res] = resolve_frames(_evidence([module], repo=tmp_path), [_frame("./main.rs", 2, "app::Foo::run")])

    assert res["confidence"] == "inferred"


def test_name_missing_from_a_trusted_language_file_is_weak_not_wrong():
    ev = _evidence([_module("a.py", [("other", 1, 9)])])

    [res] = resolve_frames(ev, [_frame("/x/a.py", 5, "step")])

    assert res["confidence"] == "weak"
    assert res["symbol"] is None
    assert "step" in res["suggestion"]


def test_two_functions_with_the_trace_name_is_weak():
    ev = _evidence([_module("com/x/A.java", [("other", 1, 9), ("run", 20, 25), ("run", 30, 35)])])

    [res] = resolve_frames(ev, [_frame("A.java", 5, "com.x.A.run")])

    assert res["confidence"] == "weak"


@pytest.mark.parametrize("function", ["<module>", "<lambda>", "<listcomp>", "lambda$main$0", "main.main.func1", "Main$1.run",
                                      "<init>", "block in Object#run", "{closure}"])
def test_anonymous_and_synthetic_frame_names_are_not_checked(function):
    ev = _evidence([_module("a.py", [("other", 1, 9)])])

    [res] = resolve_frames(ev, [_frame("/x/a.py", 5, function)])

    assert (res["symbol"], res["confidence"]) == ("other", "exact")


def test_javascript_names_are_not_trusted_enough_to_downgrade():
    ev = _evidence([_module("a.js", [("other", 1, 9)])])

    [res] = resolve_frames(ev, [_frame("/x/a.js", 5, "Timeout._onTimeout")])

    assert (res["symbol"], res["confidence"]) == ("other", "exact")


# ---- the printed source line (Python) ----

def _repo(tmp_path, text):
    (tmp_path / "a.py").write_text(text)
    return tmp_path


def test_unchanged_source_line_keeps_exact(tmp_path):
    repo = _repo(tmp_path, "def f():\n    return 1 / 0\n")
    ev = _evidence([_module("a.py", [("f", 1, 2)])], repo, scanned_at="2999-01-01T00:00:00+00:00")

    [res] = resolve_frames(ev, [_frame("/x/a.py", 2, "f", source="return 1 / 0")])

    assert res["confidence"] == "exact"


def test_source_line_that_moved_is_relocated(tmp_path):
    repo = _repo(tmp_path, "# a\n# b\n# c\ndef f():\n    return 1 / 0\n")
    ev = _evidence([_module("a.py", [("f", 4, 5)])], repo, scanned_at="2999-01-01T00:00:00+00:00")

    [res] = resolve_frames(ev, [_frame("/x/a.py", 2, "f", source="return 1 / 0")])

    assert (res["symbol"], res["line"], res["confidence"]) == ("f", 5, "inferred")
    assert "line 2" in res["suggestion"] and "5" in res["suggestion"]


def test_source_line_that_is_gone_is_weak(tmp_path):
    repo = _repo(tmp_path, "def f():\n    return 2\n")
    ev = _evidence([_module("a.py", [("f", 1, 2)])], repo, scanned_at="2999-01-01T00:00:00+00:00")

    [res] = resolve_frames(ev, [_frame("/x/a.py", 2, "f", source="return 1 / 0")])

    assert res["confidence"] == "weak"
    assert "differs" in res["suggestion"]


def test_a_matching_source_line_keeps_the_answer_but_says_the_name_did_not_match(tmp_path):
    # the scanner may not list a nested function: the unchanged source line keeps the answer (not weak), but it cannot be
    # told apart from a rename, so it is inferred and the note says why
    repo = _repo(tmp_path, "def outer():\n    def wrapper():\n        return fn()\n")
    ev = _evidence([_module("a.py", [("outer", 1, 3)])], repo, scanned_at="2999-01-01T00:00:00+00:00")

    [res] = resolve_frames(ev, [_frame("/x/a.py", 3, "wrapper", source="return fn()")])

    assert (res["symbol"], res["confidence"]) == ("outer", "inferred")
    assert "wrapper" in res["suggestion"] and "nested" in res["suggestion"]


def test_parser_keeps_the_printed_source_line():
    result = parse_stack_trace('Traceback (most recent call last):\n  File "/a.py", line 3, in f\n    return 1 / 0\n           ~~^~~\nZeroDivisionError: x\n')

    assert result["frames"][0]["source"] == "return 1 / 0"


# ---- file modified after the scan ----

def test_a_file_modified_after_the_scan_caps_confidence_and_says_why(tmp_path):
    repo = _repo(tmp_path, "def f():\n    pass\n")
    ev = _evidence([_module("a.py", [("f", 1, 2)])], repo, scanned_at="2000-01-01T00:00:00+00:00")

    [res] = resolve_frames(ev, [_frame("/x/a.py", 2, "f")])

    assert res["confidence"] == "inferred"
    assert "after the scan" in res["suggestion"]


# ---- --commit: the trace's own commit ----

def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.email=a@a", "-c", "user.name=a", *args],
                          capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def git_repo(tmp_path):
    _git(tmp_path, "init", "-q")
    (tmp_path / "a.py").write_text("def f():\n    return 1\n")
    (tmp_path / "b.py").write_text("def g():\n    return 2\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "one")
    return tmp_path


def test_commit_flags_only_files_that_changed_since_it(git_repo):
    sha = _git(git_repo, "rev-parse", "HEAD")
    (git_repo / "a.py").write_text("# new\ndef f():\n    return 1\n")
    _git(git_repo, "commit", "-qam", "two")
    ev = _evidence([_module("a.py", [("f", 2, 3)]), _module("b.py", [("g", 1, 2)])], git_repo, scanned_at="2999-01-01T00:00:00+00:00")
    trace = 'Traceback (most recent call last):\n  File "/srv/a.py", line 2, in f\n  File "/srv/b.py", line 2, in g\nValueError: x\n'

    result = resolve_runtime_error(ev, trace, commit=sha)

    by_file = {e["frame"]["file"]: e["resolution"] for e in result["frames"]}
    assert by_file["/srv/b.py"]["confidence"] == "exact"
    assert by_file["/srv/a.py"]["confidence"] in ("inferred", "weak")
    assert "since" in by_file["/srv/a.py"]["suggestion"]


def test_unknown_commit_is_an_error(git_repo):
    ev = _evidence([_module("a.py", [("f", 1, 2)])], git_repo)

    with pytest.raises(CommitError):
        resolve_runtime_error(ev, 'Traceback (most recent call last):\n  File "/a.py", line 2, in f\nValueError: x\n', commit="deadbeef")


def test_commit_without_a_git_repo_is_an_error(tmp_path):
    ev = _evidence([_module("a.py", [("f", 1, 2)])], tmp_path)

    with pytest.raises(CommitError):
        resolve_runtime_error(ev, 'Traceback (most recent call last):\n  File "/a.py", line 2, in f\nValueError: x\n', commit="HEAD")


# ---- more signals the traces already carry ----

def test_node_preamble_source_line_is_attached_to_the_matching_frame():
    trace = ("/srv/app/src/service.js:4\n  throw new Error('boom ' + n); // CRASH\n  ^\n\nError: boom 1\n"
             "    at two (/srv/app/src/service.js:4:9)\n    at one (/srv/app/src/service.js:2:25)\n")

    frames = parse_stack_trace(trace)["frames"]

    assert frames[-1]["source"] == "throw new Error('boom ' + n); // CRASH"
    assert "source" not in frames[0]


def test_ruby_source_line_under_the_header_is_attached():
    trace = "main.rb:6:in 'Object#step': boom (ArgumentError)\n\n  raise ArgumentError, 'boom' # CRASH\n        ^^^^^^\n\tfrom main.rb:2:in 'Object#run'\n"

    frames = parse_stack_trace(trace)["frames"]

    assert frames[-1]["source"] == "raise ArgumentError, 'boom' # CRASH"
    assert "source" not in frames[0]


def test_pytest_long_form_source_line_is_attached_to_the_frame_that_follows():
    trace = ("    def compute(n):\n>       return 1 / n\nE       ZeroDivisionError: division by zero\n\napp/calc.py:2: ZeroDivisionError\n")

    [frame] = parse_stack_trace(trace)["frames"]

    assert frame["source"] == "return 1 / n"


def test_pytest_short_form_source_line_is_attached():
    trace = "tests/test_calc.py:5: in test_total\n    assert compute(0) == 1\napp/calc.py:2: in compute\n    return 1 / n\nE   ZeroDivisionError: x\n"

    frames = parse_stack_trace(trace)["frames"]

    assert [f["source"] for f in frames] == ["assert compute(0) == 1", "return 1 / n"]


def test_php_innermost_frame_carries_the_called_function_as_an_uncertain_name():
    trace = ("PHP Fatal error:  Uncaught RuntimeException: boom in /srv/a.php:4\nStack trace:\n#0 /srv/a.php(2): step()\n#1 /srv/a.php(6): run()\n#2 {main}\n  thrown in /srv/a.php on line 4\n")

    frames = parse_stack_trace(trace)["frames"]

    assert (frames[-1]["function"], frames[-1].get("name_uncertain")) == ("step", True)
    assert frames[-2].get("name_uncertain") is None


def test_javascript_name_found_elsewhere_in_the_file_relocates_but_never_downgrades_to_weak():
    ev = _evidence([_module("a.js", [("run", 1, 3), ("two", 10, 14)])])

    [moved] = resolve_frames(ev, [_frame("/x/a.js", 2, "two")])
    [unknown] = resolve_frames(ev, [_frame("/x/a.js", 2, "Timeout._onTimeout")])

    assert (moved["symbol"], moved["confidence"]) == ("two", "inferred")
    assert (unknown["symbol"], unknown["confidence"]) == ("run", "exact")


def test_an_uncertain_name_relocates_but_never_downgrades_to_weak():
    ev = _evidence([_module("a.php", [("run", 1, 3), ("step", 10, 14)])])

    [moved] = resolve_frames(ev, [dict(_frame("/x/a.php", 2, "step"), name_uncertain=True)])
    [builtin] = resolve_frames(ev, [dict(_frame("/x/a.php", 2, "intdiv"), name_uncertain=True)])

    assert (moved["symbol"], moved["confidence"]) == ("step", "inferred")
    assert (builtin["symbol"], builtin["confidence"]) == ("run", "exact")


def test_a_method_name_taken_from_the_trace_must_still_be_in_the_class(tmp_path):
    # the scanner lists the class but not its methods; the trace says `sum`, but the file now has `sum_v2`
    (tmp_path / "cart.js").write_text("class Cart {\n  sum_v2() {\n    return 1;\n  }\n}\n")
    ev = {"repository": {"modules": [{"path": "cart.js", "symbols": {"functions": [], "classes": [{"name": "Cart", "start_line": 1, "end_line": 5}]}}]},
          "scanned_at": "2999-01-01T00:00:00+00:00", "repo_path": str(tmp_path)}

    [gone] = resolve_frames(ev, [_frame("/x/cart.js", 3, "Cart.sum")])
    (tmp_path / "cart.js").write_text("class Cart {\n  sum() {\n    return 1;\n  }\n}\n")
    [still_there] = resolve_frames(ev, [_frame("/x/cart.js", 3, "Cart.sum")])

    assert gone["confidence"] == "weak" and "sum" in gone["suggestion"]
    assert (still_there["symbol"], still_there["confidence"]) == ("sum", "inferred")


def test_a_matching_source_line_does_not_hide_that_the_function_is_not_the_one_the_trace_named(tmp_path):
    repo = _repo(tmp_path, "def renamed():\n    return 1 / 0\n")
    ev = _evidence([_module("a.py", [("renamed", 1, 2)])], repo, scanned_at="2999-01-01T00:00:00+00:00")

    [res] = resolve_frames(ev, [_frame("/x/a.py", 2, "original", source="return 1 / 0")])

    assert (res["symbol"], res["confidence"]) == ("renamed", "inferred")
    assert "original" in res["suggestion"]


def test_a_git_failure_is_an_error_not_a_changed_file(git_repo, monkeypatch):
    sha = _git(git_repo, "rev-parse", "HEAD")
    ev = _evidence([_module("a.py", [("f", 1, 2)])], git_repo, scanned_at="2999-01-01T00:00:00+00:00")
    real = subprocess.run

    def broken(cmd, *a, **k):
        if "diff" in cmd:
            return subprocess.CompletedProcess(cmd, 128, "", "fatal: detected dubious ownership")
        return real(cmd, *a, **k)

    monkeypatch.setattr("aletheore.runtime_resolve.subprocess.run", broken)

    with pytest.raises(CommitError, match="dubious ownership"):
        resolve_frames(ev, [_frame("/x/a.py", 2, "f")], commit=sha)


@pytest.mark.parametrize("body,expected", [
    ("class Cart {\n  // sum was removed\n  other() {\n    return 1;\n  }\n}\n", "weak"),          # only a comment names it
    ("class Cart {\n  other() {\n    this.sum();\n    return 1;\n  }\n}\n", "weak"),              # only a call names it
    ("class Cart {\n  async sum() {\n    return 1;\n  }\n}\n", "inferred"),                       # a definition
    ("class Cart {\n  sum = () => {\n    return 1;\n  }\n}\n", "inferred"),                      # an arrow property
])
def test_a_method_taken_from_the_trace_must_be_defined_in_the_class_not_just_mentioned(tmp_path, body, expected):
    (tmp_path / "cart.js").write_text(body)
    last = len(body.splitlines())
    ev = {"repository": {"modules": [{"path": "cart.js", "symbols": {"functions": [], "classes": [{"name": "Cart", "start_line": 1, "end_line": last}]}}]},
          "scanned_at": "2999-01-01T00:00:00+00:00", "repo_path": str(tmp_path)}

    [res] = resolve_frames(ev, [_frame("/x/cart.js", 3, "Cart.sum")])

    assert res["confidence"] == expected


def test_the_modified_after_scan_check_runs_once_per_file(tmp_path, monkeypatch):
    repo = _repo(tmp_path, "def f():\n    pass\n")
    ev = _evidence([_module("a.py", [("f", 1, 2)])], repo, scanned_at="2000-01-01T00:00:00+00:00")
    calls = []
    import aletheore.code_locator as locator
    real = locator._files_changed_since_scan
    monkeypatch.setattr("aletheore.runtime_resolve._files_changed_since_scan", lambda *a: calls.append(a) or real(*a))

    resolve_frames(ev, [_frame("/x/a.py", 2, "f")] * 5)

    assert len(calls) == 1


@pytest.mark.parametrize("commit", ["--output=/tmp/x", "-1", "a b", "", "abc\x00def"])
def test_a_commit_that_looks_like_a_git_option_is_refused(git_repo, commit):
    ev = _evidence([_module("a.py", [("f", 1, 2)])], git_repo)

    with pytest.raises(CommitError):
        resolve_runtime_error(ev, 'Traceback (most recent call last):\n  File "/a.py", line 2, in f\nValueError: x\n', commit=commit)


@pytest.mark.parametrize("body", [
    "class Cart {\n  handler = async (x) => {\n    return 1;\n  };\n}\n",
    "interface Cart {\n  sum(x: number): number;\n}\n",
    "abstract class Cart {\n  abstract int sum(int x);\n}\n",
    "class Cart {\n  export const sum = (x) => {\n    return 1;\n  };\n}\n",
])
def test_defines_reads_declarations_that_end_in_a_semicolon_or_start_with_const(body):
    from aletheore.runtime_resolve import _defines

    name = "handler" if "handler" in body else "sum"

    assert _defines(name, body.splitlines())


def test_defines_still_rejects_a_call_statement():
    from aletheore.runtime_resolve import _defines

    assert not _defines("sum", ["    sum(1, 2);", "    this.sum(3);", "    return sum(4);"])
