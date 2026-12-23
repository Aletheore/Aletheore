import sys

import pytest

from aletheore.ast_pattern import (
    InvalidPatternError,
    UnknownLanguageError,
    search_ast_pattern,
)


class _FakeFuture:
    """Stands in for concurrent.futures.Future so batch-outcome handling
    (BrokenProcessPool / timeout / any other exception) can be exercised
    deterministically and fast - a real segfault or a real hung worker is
    exactly what this module's own docstring says is probabilistic and
    needs a real large repo to reproduce even then, unsuitable for a fast
    unit test."""

    def __init__(self, value=None, exc=None):
        self._value = value
        self._exc = exc

    def result(self, timeout=None):
        if self._exc is not None:
            raise self._exc
        return self._value


class _FakeProcess:
    def __init__(self):
        self.terminated = False

    def terminate(self):
        self.terminated = True


class _FakeExecutor:
    """Stands in for ProcessPoolExecutor - submit() hands back the next
    pre-scripted future in order, one per real batch search_ast_pattern
    would submit."""

    def __init__(self, futures):
        self.futures = list(futures)
        self.submitted_calls = []
        self._processes = {"fake-pid": _FakeProcess()}

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def submit(self, fn, *args, **kwargs):
        self.submitted_calls.append((fn, args, kwargs))
        return self.futures.pop(0)


class _BrokenProcessesExecutor(_FakeExecutor):
    """Simulates `_processes` being unavailable - e.g. a future Python
    version renaming/removing the private attribute the best-effort
    timeout termination relies on."""

    @property
    def _processes(self):
        raise AttributeError("simulated: _processes no longer exists")

    @_processes.setter
    def _processes(self, value):
        pass


def test_search_ast_pattern_matches_a_function_with_a_try_statement(tmp_path):
    (tmp_path / "app.py").write_text(
        "def plain():\n"
        "    return 1\n"
        "\n"
        "def guarded():\n"
        "    try:\n"
        "        return risky()\n"
        "    except ValueError:\n"
        "        return None\n"
    )

    result = search_ast_pattern(
        tmp_path,
        "python",
        "(function_definition name: (identifier) @name body: (block (try_statement))) @whole",
    )

    assert result["truncated"] is False
    assert len(result["matches"]) == 1
    match = result["matches"][0]
    assert match["file"] == "app.py"
    assert match["captures"]["name"][0]["text"] == "guarded"
    assert match["captures"]["whole"][0]["start_line"] == 4


def test_search_ast_pattern_respects_ignored_paths(tmp_path):
    # Real bug found via audit: this used to always walk every file
    # regardless of the repo's own .aletheore.json ignored_paths config -
    # aletheore_search (mcp_server.py's _search_files) correctly loaded
    # and passed it through, but aletheore_ast_pattern silently didn't,
    # still returning matches from inside a directory the repo owner had
    # deliberately excluded (a vendored/generated/third-party tree).
    vendor = tmp_path / "vendor"
    vendor.mkdir()
    (vendor / "generated.py").write_text("def vendored_func():\n    pass\n")
    (tmp_path / "app.py").write_text("def real_func():\n    pass\n")

    result = search_ast_pattern(
        tmp_path,
        "python",
        "(function_definition name: (identifier) @name)",
        ignored_paths=["vendor/**"],
    )

    files = {m["file"] for m in result["matches"]}
    assert files == {"app.py"}


def test_search_ast_pattern_returns_nothing_when_no_file_matches(tmp_path):
    (tmp_path / "app.py").write_text("def plain():\n    return 1\n")

    result = search_ast_pattern(
        tmp_path, "python", "(function_definition body: (block (try_statement))) @whole"
    )

    assert result["matches"] == []
    assert result["truncated"] is False


def test_search_ast_pattern_reports_line_numbers_one_indexed(tmp_path):
    (tmp_path / "app.py").write_text(
        "\n\ndef third_line():\n    pass\n"
    )

    result = search_ast_pattern(tmp_path, "python", "(function_definition) @f")

    assert result["matches"][0]["captures"]["f"][0]["start_line"] == 3


def test_search_ast_pattern_rejects_an_unknown_language(tmp_path):
    with pytest.raises(UnknownLanguageError):
        search_ast_pattern(tmp_path, "cobol", "(anything)")


def test_search_ast_pattern_rejects_a_query_that_fails_to_compile(tmp_path):
    (tmp_path / "app.py").write_text("def f():\n    pass\n")

    with pytest.raises(InvalidPatternError):
        search_ast_pattern(tmp_path, "python", "(this_node_type_does_not_exist)")


def test_search_ast_pattern_works_for_a_second_language_not_just_python(tmp_path):
    """Proves the mechanism is language-agnostic, not hardcoded to Python -
    same function, a Rust grammar and query instead."""
    (tmp_path / "main.rs").write_text(
        "fn plain() -> i32 { 1 }\n\n"
        "fn guarded() -> Result<i32, String> {\n"
        "    match risky() {\n"
        "        Ok(v) => Ok(v),\n"
        "        Err(e) => Err(e),\n"
        "    }\n"
        "}\n"
    )

    result = search_ast_pattern(
        tmp_path,
        "rust",
        "(function_item name: (identifier) @name "
        "body: (block (expression_statement (match_expression))))",
    )

    assert len(result["matches"]) == 1
    assert result["matches"][0]["captures"]["name"][0]["text"] == "guarded"


def test_search_ast_pattern_typescript_covers_both_ts_and_tsx_grammars(tmp_path):
    """Real regression risk: .ts and .tsx are different grammar objects
    (TS_LANGUAGE vs TSX_LANGUAGE) under the same "typescript" language
    name - a query compiled against only one would silently miss the
    other extension entirely."""
    (tmp_path / "plain.ts").write_text("function greet(): string {\n  return 'hi';\n}\n")
    (tmp_path / "component.tsx").write_text("function Greet(): string {\n  return 'hi';\n}\n")

    result = search_ast_pattern(
        tmp_path, "typescript", "(function_declaration name: (identifier) @name) @whole"
    )

    matched_files = {r["file"] for r in result["matches"]}
    assert matched_files == {"plain.ts", "component.tsx"}


def test_search_ast_pattern_matches_in_a_file_above_old_size_cap(tmp_path):
    (tmp_path / "app.py").write_bytes(
        b"def large_file_match():\n    pass\n" + (b"#" * (2 * 1024 * 1024))
    )

    result = search_ast_pattern(tmp_path, "python", "(function_definition) @f")

    assert [match["captures"]["f"][0]["text"] for match in result["matches"]] == [
        "def large_file_match():\n    pass"
    ]


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="chmod(0) doesn't make a file unreadable to its own owner on Windows",
)
def test_search_ast_pattern_skips_an_unreadable_file_without_losing_other_results(tmp_path):
    """Real regression: an unhandled OSError on one file used to crash the
    whole call, losing every other file's real matches too. A genuine
    chmod-000 file, not a monkeypatched _read_and_parse - the parse-and-
    query work now runs inside a subprocess (see ast_pattern.py's module
    docstring), which does its own fresh import and never sees a patch
    applied to this test's own process; real filesystem permissions do
    propagate correctly."""
    (tmp_path / "good.py").write_text("def real_match():\n    pass\n")
    bad = tmp_path / "bad.py"
    bad.write_text("def also_matches():\n    pass\n")
    bad.chmod(0)
    try:
        result = search_ast_pattern(tmp_path, "python", "(function_definition) @f")
    finally:
        bad.chmod(0o644)  # tmp_path cleanup needs this back or it can't delete the file

    matched_files = {m["file"] for m in result["matches"]}
    assert matched_files == {"good.py"}
    assert result["truncated"] is False


def test_search_ast_pattern_reports_oversized_files_and_continues(tmp_path, monkeypatch):
    from aletheore.ast_pattern import _search_file_batch
    import aletheore.source_io as source_io

    monkeypatch.setattr(source_io, "MAX_SOURCE_FILE_BYTES", 30)
    (tmp_path / "large.py").write_text("# too large for this test budget\n")
    (tmp_path / "good.py").write_text("def real_match():\n    pass\n")

    matches, _chars, truncated, skipped_files = _search_file_batch(
        str(tmp_path), "python", "(function_definition) @f", ["large.py", "good.py"], 10, 1000
    )

    assert {match["file"] for match in matches} == {"good.py"}
    assert truncated is False
    assert skipped_files == [
        {"file": "large.py", "reason": "file exceeds 30-byte read limit"}
    ]


def test_search_ast_pattern_truncates_past_the_match_cap(tmp_path, monkeypatch):
    import aletheore.ast_pattern as ast_pattern_module

    monkeypatch.setattr(ast_pattern_module, "_AST_PATTERN_MATCH_CAP", 3)
    source = "\n\n".join(f"def f{i}():\n    pass" for i in range(10))
    (tmp_path / "app.py").write_text(source)

    result = search_ast_pattern(tmp_path, "python", "(function_definition) @f")

    assert len(result["matches"]) == 3
    assert result["truncated"] is True


def test_search_ast_pattern_truncates_past_the_char_budget(tmp_path, monkeypatch):
    import aletheore.ast_pattern as ast_pattern_module

    monkeypatch.setattr(ast_pattern_module, "_AST_PATTERN_TOTAL_CHAR_BUDGET", 20)
    source = "\n\n".join(f"def f{i}():\n    pass" for i in range(10))
    (tmp_path / "app.py").write_text(source)

    result = search_ast_pattern(tmp_path, "python", "(function_definition) @f")

    assert len(result["matches"]) < 10
    assert result["truncated"] is True


def test_search_ast_pattern_drops_a_single_match_that_alone_exceeds_the_char_budget(
    tmp_path, monkeypatch
):
    """Real Flash Review finding on this PR: checking only whether
    total_chars had ALREADY reached the budget let one oversized match
    through in full regardless of size, pushing the real total arbitrarily
    far past _AST_PATTERN_TOTAL_CHAR_BUDGET. A match whose own captures
    alone exceed the budget must be dropped entirely, not appended and
    then merely flagged."""
    import aletheore.ast_pattern as ast_pattern_module

    monkeypatch.setattr(ast_pattern_module, "_AST_PATTERN_TOTAL_CHAR_BUDGET", 20)
    (tmp_path / "app.py").write_text(
        "def small():\n    pass\n\n"
        "def big():\n    " + "x = 1\n    " * 20 + "\n"
    )

    result = search_ast_pattern(tmp_path, "python", "(function_definition) @f")

    total_chars = sum(
        len(capture["text"])
        for match in result["matches"]
        for capture_list in match["captures"].values()
        for capture in capture_list
    )
    assert total_chars <= 20
    assert result["truncated"] is True


def test_search_ast_pattern_keeps_earlier_batches_when_a_later_worker_raises(tmp_path, monkeypatch):
    """Real bug found via audit: only BrokenProcessPool was caught, so any
    OTHER exception inside a batch's worker (a bug in match/capture
    processing, MemoryError/RecursionError on a pathological file)
    propagated out of search_ast_pattern entirely, discarding every
    earlier batch's real, already-collected results instead of honoring
    the same truncation contract a segfault gets."""
    import aletheore.ast_pattern as ast_pattern_module

    monkeypatch.setattr(ast_pattern_module, "_AST_PATTERN_BATCH_SIZE", 1)
    (tmp_path / "a.py").write_text("def f():\n    pass\n")
    (tmp_path / "b.py").write_text("def g():\n    pass\n")

    futures = [
        _FakeFuture(value=([{"file": "a.py", "captures": {}}], 10, False, [])),
        _FakeFuture(exc=RuntimeError("simulated worker bug")),
    ]
    fake_executor = _FakeExecutor(futures)
    monkeypatch.setattr(ast_pattern_module, "ProcessPoolExecutor", lambda *a, **k: fake_executor)

    result = search_ast_pattern(tmp_path, "python", "(function_definition) @f")

    assert result["matches"] == [{"file": "a.py", "captures": {}}]
    assert result["truncated"] is True


def test_search_ast_pattern_terminates_and_truncates_on_a_hung_worker(tmp_path, monkeypatch):
    """Real bug found via audit: a hung worker (an infinite loop, not a
    crash) had no time bound at all - future.result() was called with no
    timeout. On a timeout, the still-alive worker process must be
    terminated too, or the executor's own shutdown() at the `with` block's
    exit would block waiting for it to exit, for exactly as long as the
    hang lasts - defeating the timeout's purpose."""
    import aletheore.ast_pattern as ast_pattern_module

    monkeypatch.setattr(ast_pattern_module, "_AST_PATTERN_BATCH_SIZE", 1)
    (tmp_path / "a.py").write_text("def f():\n    pass\n")

    fake_executor = _FakeExecutor([_FakeFuture(exc=ast_pattern_module.FutureTimeoutError())])
    monkeypatch.setattr(ast_pattern_module, "ProcessPoolExecutor", lambda *a, **k: fake_executor)

    result = search_ast_pattern(tmp_path, "python", "(function_definition) @f")

    assert result["matches"] == []
    assert result["truncated"] is True
    assert all(p.terminated for p in fake_executor._processes.values())


def test_search_ast_pattern_logs_but_does_not_crash_if_termination_itself_fails(
    tmp_path, monkeypatch, caplog
):
    """Real Flash Review finding on this PR: the best-effort termination's
    own `except Exception: pass` swallowed a failure with zero logging -
    if `_processes` (private API) ever becomes unavailable, there would
    be no way to notice. Must degrade to "still bounded by the timeout,
    just couldn't terminate the worker" - never crash the whole search,
    and never stay silent about it either."""
    import aletheore.ast_pattern as ast_pattern_module

    monkeypatch.setattr(ast_pattern_module, "_AST_PATTERN_BATCH_SIZE", 1)
    (tmp_path / "a.py").write_text("def f():\n    pass\n")

    fake_executor = _BrokenProcessesExecutor(
        [_FakeFuture(exc=ast_pattern_module.FutureTimeoutError())]
    )
    monkeypatch.setattr(ast_pattern_module, "ProcessPoolExecutor", lambda *a, **k: fake_executor)

    with caplog.at_level("WARNING", logger="aletheore.ast_pattern"):
        result = search_ast_pattern(tmp_path, "python", "(function_definition) @f")

    assert result == {"matches": [], "truncated": True, "skipped_files": []}
    assert any("could not terminate" in record.message for record in caplog.records)


def test_search_ast_pattern_still_honors_broken_process_pool(tmp_path, monkeypatch):
    from concurrent.futures.process import BrokenProcessPool

    import aletheore.ast_pattern as ast_pattern_module

    monkeypatch.setattr(ast_pattern_module, "_AST_PATTERN_BATCH_SIZE", 1)
    (tmp_path / "a.py").write_text("def f():\n    pass\n")
    (tmp_path / "b.py").write_text("def g():\n    pass\n")

    futures = [
        _FakeFuture(value=([{"file": "a.py", "captures": {}}], 10, False, [])),
        _FakeFuture(exc=BrokenProcessPool("simulated segfault")),
    ]
    fake_executor = _FakeExecutor(futures)
    monkeypatch.setattr(ast_pattern_module, "ProcessPoolExecutor", lambda *a, **k: fake_executor)

    result = search_ast_pattern(tmp_path, "python", "(function_definition) @f")

    assert result["matches"] == [{"file": "a.py", "captures": {}}]
    assert result["truncated"] is True


def test_search_ast_pattern_uses_a_fresh_worker_process_per_batch(tmp_path, monkeypatch):
    """max_tasks_per_child=1 is load-bearing (see module docstring) - the
    default reuses one worker across every submitted batch, which would
    recreate the exact unbounded in-process accumulation the batching fix
    exists to prevent."""
    import aletheore.ast_pattern as ast_pattern_module

    captured_kwargs = {}

    def fake_process_pool_executor(*args, **kwargs):
        captured_kwargs.update(kwargs)
        return _FakeExecutor([_FakeFuture(value=([], 0, False, []))])

    (tmp_path / "a.py").write_text("def f():\n    pass\n")
    monkeypatch.setattr(ast_pattern_module, "ProcessPoolExecutor", fake_process_pool_executor)

    search_ast_pattern(tmp_path, "python", "(function_definition) @f")

    assert captured_kwargs.get("max_tasks_per_child") == 1
