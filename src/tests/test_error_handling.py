from pathlib import Path

from aletheore.error_handling import MAX_HANDLERS, MAX_RAISE_SITES, map_error_handling


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _names(items: list[dict], key: str = "name") -> set[str]:
    return {item[key] for item in items}


def test_python_error_types_follow_the_hierarchy_through_repo_classes(tmp_path):
    _write(tmp_path, "pkg/errors.py", (
        "class AppError(Exception):\n    pass\n\n"
        "class ConfigError(AppError):\n    pass\n\n"
        "class NotAnError:\n    pass\n"
    ))
    result = map_error_handling(tmp_path)
    assert result["checked"] is True
    by_name = {t["name"]: t for t in result["error_types"]}
    assert set(by_name) == {"AppError", "ConfigError"}
    assert by_name["ConfigError"]["bases"] == ["AppError"]
    assert by_name["AppError"]["file"] == "pkg/errors.py"
    assert by_name["AppError"]["line"] == 1


def test_python_raise_sites_record_type_line_and_enclosing_function(tmp_path):
    _write(tmp_path, "a.py", (
        "def load(path):\n"
        "    if not path:\n"
        "        raise ValueError('empty')\n"
        "    try:\n"
        "        return open(path)\n"
        "    except OSError:\n"
        "        raise\n"
        "def other():\n"
        "    raise CustomError\n"
    ))
    sites = {(s["line"], s["error_type"], s["function"]) for s in map_error_handling(tmp_path)["raise_sites"]}
    assert (3, "ValueError", "load") in sites
    assert (7, "(re-raise)", "load") in sites
    assert (9, "CustomError", "other") in sites


def test_python_handlers_record_what_they_catch(tmp_path):
    _write(tmp_path, "a.py", (
        "def f():\n"
        "    try:\n        pass\n"
        "    except (KeyError, ValueError):\n        pass\n"
        "    except OSError as exc:\n        pass\n"
        "    except:\n        pass\n"
    ))
    handlers = {h["line"]: h["catches"] for h in map_error_handling(tmp_path)["handlers"]}
    assert handlers[4] == ["KeyError", "ValueError"]
    assert handlers[6] == ["OSError"]
    assert handlers[8] == ["(any)"]


def test_cpp_error_types_throw_sites_and_catch_handlers(tmp_path):
    _write(tmp_path, "include/err.h", (
        "class format_error : public std::runtime_error {};\n"
        "struct plain {};\n"
    ))
    _write(tmp_path, "src/use.cc", (
        "void g() {\n"
        "  throw std::out_of_range(\"x\");\n"
        "  FMT_THROW(format_error(\"bad\"));\n"
        "  try {} catch (const format_error& e) {} catch (...) {}\n"
        "}\n"
    ))
    result = map_error_handling(tmp_path)
    assert _names(result["error_types"]) == {"format_error"}
    sites = {(s["file"], s["line"], s["error_type"], s["function"]) for s in result["raise_sites"]}
    assert ("src/use.cc", 2, "std::out_of_range", "g") in sites
    assert ("src/use.cc", 3, "format_error", "g") in sites
    all_catches = [c for h in result["handlers"] for c in h["catches"]]
    assert "format_error" in all_catches and "..." in all_catches


def test_by_error_type_counts_raised_and_caught_and_is_sorted_by_use(tmp_path):
    _write(tmp_path, "a.py", (
        "class AppError(Exception):\n    pass\n"
        "def f():\n"
        "    raise AppError()\n"
        "def g():\n"
        "    raise AppError()\n"
        "def h():\n"
        "    try:\n        pass\n    except AppError:\n        pass\n"
        "    raise KeyError()\n"
    ))
    summary = map_error_handling(tmp_path)["by_error_type"]
    top = summary[0]
    assert (top["name"], top["raised"], top["caught"]) == ("AppError", 2, 1)
    assert top["defined_in"] == "a.py"
    assert {s["name"] for s in summary} == {"AppError", "KeyError"}


def test_ignored_directories_and_other_languages_are_skipped(tmp_path):
    _write(tmp_path, "node_modules/x/e.py", "def f():\n    raise ValueError()\n")
    _write(tmp_path, "notes.md", "raise ValueError")
    assert map_error_handling(tmp_path)["raise_sites"] == []


def test_output_is_capped_and_says_so(tmp_path):
    body = "".join(f"def f{i}():\n    raise ValueError()\n" for i in range(MAX_RAISE_SITES + 5))
    _write(tmp_path, "many.py", body)
    result = map_error_handling(tmp_path)
    assert len(result["raise_sites"]) == MAX_RAISE_SITES
    assert result["truncated"] is True
    # the summary counts everything, not just what fit
    assert result["by_error_type"][0]["raised"] == MAX_RAISE_SITES + 5


def test_an_empty_repo_is_checked_and_empty(tmp_path):
    result = map_error_handling(tmp_path)
    assert result == {
        "checked": True, "error_types": [], "raise_sites": [], "handlers": [],
        "by_error_type": [], "truncated": False, "tools_skipped": [],
    }


def test_mapping_race_is_reported_and_does_not_fail_error_scan(tmp_path, monkeypatch):
    import aletheore.error_handling as eh

    _write(tmp_path, "changing.py", "class SampleError(Exception):\n    pass\n")

    def fail_mapping(*_args, **_kwargs):
        raise ValueError("file was truncated before mapping")

    monkeypatch.setattr(eh, "mapped_or_read", fail_mapping)
    result = map_error_handling(tmp_path)

    assert result["error_types"] == []
    assert any("changing.py" in reason and "changed" in reason for reason in result["tools_skipped"])


def test_handler_cap_exists():
    assert MAX_HANDLERS > 0


def test_test_framework_throw_macros_are_not_throw_sites(tmp_path):
    _write(tmp_path, "t.cc", "void t() { EXPECT_THROW(f(), std::runtime_error); FMT_THROW(my_error(\"x\")); }\n")
    types = [s["error_type"] for s in map_error_handling(tmp_path)["raise_sites"]]
    assert types == ["my_error"]


def test_a_cpp_error_class_behind_an_attribute_macro_is_still_found(tmp_path):
    _write(tmp_path, "base.h", (
        "// class commented_out : public std::runtime_error {\n"
        "class FMT_SO_VISIBILITY(\"default\") format_error : public std::runtime_error {\n"
        " public:\n  using std::runtime_error::runtime_error;\n};\n"
    ))
    types = {t["name"]: t["line"] for t in map_error_handling(tmp_path)["error_types"]}
    assert types == {"format_error": 2}


def _scan(tmp_path, rel, text):
    _write(tmp_path, rel, text)
    return map_error_handling(tmp_path)


def _sites(result):
    return {(s["line"], s["error_type"], s["function"]) for s in result["raise_sites"]}


def _catches(result):
    return {h["line"]: h["catches"] for h in result["handlers"]}


def test_javascript_errors(tmp_path):
    r = _scan(tmp_path, "a.js", (
        "class AppError extends Error {}\n"
        "function load() {\n"
        "  try { run(); } catch (e) { throw e; }\n"
        "  throw new AppError('x');\n"
        "}\n"
    ))
    assert _names(r["error_types"]) == {"AppError"}
    assert (3, "(re-raise)", "load") in _sites(r)
    assert (4, "AppError", "load") in _sites(r)
    assert _catches(r)[3] == ["(any)"]


def test_typescript_errors_and_typed_catch(tmp_path):
    r = _scan(tmp_path, "a.ts", (
        "class E2 extends AppError {}\nclass AppError extends Error {}\n"
        "function f(): void {\n  try {} catch (e: MyError) {}\n  throw makeErr();\n}\n"
    ))
    assert _names(r["error_types"]) == {"E2", "AppError"}
    assert _catches(r)[4] == ["MyError"]
    assert (5, "makeErr", "f") in _sites(r)


def test_java_errors(tmp_path):
    r = _scan(tmp_path, "A.java", (
        "class AppEx extends RuntimeException {}\n"
        "class A {\n  void f() {\n    try {} catch (IOException | AppEx e) {}\n    throw new AppEx(\"x\");\n  }\n}\n"
    ))
    assert _names(r["error_types"]) == {"AppEx"}
    assert _catches(r)[4] == ["IOException", "AppEx"]
    assert (5, "AppEx", "f") in _sites(r)


def test_csharp_errors(tmp_path):
    r = _scan(tmp_path, "A.cs", (
        "class AppEx : Exception {}\n"
        "class A {\n  void F() {\n    try {} catch (IOException e) {} catch {}\n    throw new AppEx(\"x\");\n  }\n}\n"
    ))
    assert _names(r["error_types"]) == {"AppEx"}
    assert _catches(r)[4] == ["IOException"] or "IOException" in [c for h in r["handlers"] for c in h["catches"]]
    assert (5, "AppEx", "F") in _sites(r)
    assert "(any)" in [c for h in r["handlers"] for c in h["catches"]]


def test_php_errors(tmp_path):
    r = _scan(tmp_path, "a.php", (
        "<?php\nclass AppEx extends \\RuntimeException {}\n"
        "function f() {\n  try {} catch (IOException | AppEx $e) {}\n  throw new AppEx('x');\n}\n"
    ))
    assert _names(r["error_types"]) == {"AppEx"}
    assert _catches(r)[4] == ["IOException", "AppEx"]
    assert (5, "AppEx", "f") in _sites(r)


def test_kotlin_errors(tmp_path):
    r = _scan(tmp_path, "a.kt", (
        "class AppEx : RuntimeException()\n"
        "fun f() {\n  try {} catch (e: IOException) {}\n  throw AppEx(\"x\")\n}\n"
    ))
    assert _names(r["error_types"]) == {"AppEx"}
    assert "IOException" in [c for h in r["handlers"] for c in h["catches"]]
    assert any(t == "AppEx" for _, t, _ in _sites(r))


def test_ruby_errors(tmp_path):
    r = _scan(tmp_path, "a.rb", (
        "class AppError < StandardError; end\n"
        "def f\n  raise AppError, 'x'\nrescue IOError, AppError => e\n  raise AppError.new('y')\nrescue\n  raise\nend\n"
    ))
    assert _names(r["error_types"]) == {"AppError"}
    assert {t for _, t, _ in _sites(r)} >= {"AppError", "(re-raise)"}
    catches = [c for h in r["handlers"] for c in h["catches"]]
    assert "IOError" in catches and "AppError" in catches and "(any)" in catches


def test_swift_errors(tmp_path):
    r = _scan(tmp_path, "a.swift", (
        "enum AppErr: Error { case bad }\n"
        "func f() throws {\n  do { try g() } catch AppErr.bad { } catch { }\n  throw AppErr.bad\n}\n"
    ))
    assert _names(r["error_types"]) == {"AppErr"}
    assert any(t == "AppErr" for _, t, _ in _sites(r))
    catches = [c for h in r["handlers"] for c in h["catches"]]
    assert "AppErr" in catches and "(any)" in catches


def test_go_errors_are_values_sentinels_custom_types_and_panics(tmp_path):
    r = _scan(tmp_path, "a.go", (
        "package p\n"
        "var ErrNotFound = errors.New(\"nf\")\n"
        "type MyErr struct{}\n"
        "func (e *MyErr) Error() string { return \"x\" }\n"
        "func f() error {\n"
        "  defer func() { recover() }()\n"
        "  if errors.Is(err, ErrNotFound) { panic(\"boom\") }\n"
        "  return fmt.Errorf(\"w: %w\", err)\n"
        "}\n"
    ))
    assert _names(r["error_types"]) == {"ErrNotFound", "MyErr"}
    types = {t for _, t, _ in _sites(r)}
    assert "fmt.Errorf" in types and "(value)" in types  # the panic string
    assert "errors.New" not in types  # the sentinel's own constructor is a definition, not a raise
    catches = [c for h in r["handlers"] for c in h["catches"]]
    assert "(any)" in catches and "ErrNotFound" in catches


def test_go_errors_as_does_not_record_its_pointer_target_as_a_caught_type(tmp_path):
    # Real gap: errors.As(err, &perr)'s second argument is a pointer
    # destination, not a type or a sentinel - recording "perr" as a caught
    # error type pollutes by_error_type's summary with a local variable
    # name. errors.Is keeps recording its sentinel argument (ErrNotFound
    # above), since that one is at least a plausible error identifier.
    r = _scan(tmp_path, "a.go", (
        "package p\n"
        "func f() error {\n"
        "  var perr *MyErr\n"
        "  if errors.As(err, &perr) { return perr }\n"
        "  return nil\n"
        "}\n"
    ))
    catches = [c for h in r["handlers"] for c in h["catches"]]
    assert "perr" not in catches
    # _add_handler turns an empty catches list into ["(any)"], same as
    # recover() above - an errors.As handler with no identifiable type.
    assert catches == ["(any)"]


def test_rust_errors(tmp_path):
    r = _scan(tmp_path, "a.rs", (
        "#[derive(Debug, thiserror::Error)]\nenum AppError { #[error(\"x\")] Bad }\n"
        "struct E2;\nimpl std::error::Error for E2 {}\nstruct NotAnError;\n"
        "fn f() -> Result<(), AppError> {\n  if x { return Err(AppError::Bad); }\n  panic!(\"no\");\n}\n"
    ))
    assert _names(r["error_types"]) == {"AppError", "E2"}
    types = {t for _, t, _ in _sites(r)}
    assert "AppError" in types and "panic!" in types


def test_plain_c_files_are_skipped(tmp_path):
    # C has no classes, throw or catch; walking every .c file found nothing
    # and was most of this stage's cost on C-heavy repos like the kernel.
    _write(tmp_path, "src/driver.c", "struct dev { int x; };\nint probe(void) { return 0; }\n")
    result = map_error_handling(tmp_path)
    assert result["error_types"] == [] and result["raise_sites"] == [] and result["handlers"] == []


def test_error_handling_maps_source_past_two_megabytes(tmp_path, monkeypatch):
    # Keep the padding as one comment line: the test exercises source reading,
    # not parser cost from millions of extra syntax nodes.
    _write(tmp_path, "large.py", "#" + ("x" * (2 * 1024 * 1024)) + "\nclass LargeError(Exception):\n    pass\n")

    def reject_whole_file_read(_path):
        raise AssertionError("error-handling scanner must parse mapped source")

    monkeypatch.setattr(Path, "read_bytes", reject_whole_file_read)
    result = map_error_handling(tmp_path)
    assert "LargeError" in _names(result["error_types"])


def test_parallel_and_sequential_paths_give_identical_output(tmp_path, monkeypatch):
    import aletheore.error_handling as eh

    for i in range(6):
        _write(tmp_path, f"pkg/m{i}.py", (
            f"class E{i}(Exception):\n    pass\n\n"
            f"def f{i}():\n    try:\n        raise E{i}()\n    except E{i}:\n        pass\n"
        ))
        _write(tmp_path, f"cpp/m{i}.hpp", (
            f"class Err{i} : public std::runtime_error {{}};\n"
            f"void g{i}() {{ try {{ throw Err{i}(); }} catch (const Err{i}& e) {{}} }}\n"
        ))
    monkeypatch.setattr(eh, "PARALLEL_PARSE_MIN_FILES", 10**9)
    sequential = map_error_handling(tmp_path)
    monkeypatch.setattr(eh, "PARALLEL_PARSE_MIN_FILES", 1)
    monkeypatch.setenv("ALETHEORE_PARALLEL_PARSE_JOBS", "2")
    parallel = map_error_handling(tmp_path)
    assert parallel == sequential
    assert len(sequential["error_types"]) == 12


def test_cpp_text_fallback_dedupes_within_a_file_only(tmp_path):
    # A header the grammar can't fully parse still gets its error classes from
    # the text fallback, and two files can each define a same-named class.
    broken = "MACRO_THAT_BREAKS_PARSING(\nclass ParseError : public std::exception {};\n"
    _write(tmp_path, "a/errors.h", broken)
    _write(tmp_path, "b/errors.h", broken)
    result = map_error_handling(tmp_path)
    files = sorted(t["file"] for t in result["error_types"] if t["name"] == "ParseError")
    assert files == ["a/errors.h", "b/errors.h"]


def test_ts_and_tsx_each_parse_with_their_own_grammar(tmp_path):
    # .ts and .tsx share the language name "typescript" but not the grammar. A
    # parser cached by that name parsed whichever came second with the wrong
    # grammar: JSX under the plain TypeScript grammar loses the arrow
    # function's name (found on prometheus's web UI).
    _write(tmp_path, "a.ts", "export function plain(): void {\n  try {} catch (e) {}\n}\n")
    _write(tmp_path, "b.tsx", (
        "const EndpointLink = () => {\n  try {\n    f();\n  } catch (err) {\n    g();\n  }\n"
        "  return (\n    <>\n      {xs.map((x) => {\n        return <Badge key={x}>{x}</Badge>;\n"
        "      })}\n    </>\n  );\n};\n"
    ))
    handlers = map_error_handling(tmp_path)["handlers"]
    assert {(h["file"], h["function"]) for h in handlers} == {("a.ts", "plain"), ("b.tsx", "EndpointLink")}


def _fake_pool_factory(plan, workers_seen, items_seen):
    """A stand-in for ProcessPoolExecutor. plan[i] is how many items the i-th pool
    yields before raising BrokenProcessPool (None means it completes). Raising
    from inside the map() generator mirrors the real thing: results yielded
    before the worker died are already in the caller's list."""
    from concurrent.futures.process import BrokenProcessPool

    plan = list(plan)

    class _FakePool:
        def __init__(self, max_workers=None, **kwargs):
            workers_seen.append(max_workers)
            self._limit = plan.pop(0) if plan else None

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

        def map(self, fn, items, **kwargs):
            items = list(items)
            items_seen.append(len(items))
            for index, item in enumerate(items):
                if self._limit is not None and index >= self._limit:
                    raise BrokenProcessPool("simulated dead worker")
                yield fn(item)

    return _FakePool


def test_extract_many_recovers_real_results_when_a_worker_dies(monkeypatch):
    import aletheore.error_handling as eh
    import aletheore.scanner.graph as graph

    monkeypatch.setattr(eh, "PARALLEL_PARSE_MIN_FILES", 0)
    monkeypatch.setattr(graph, "_available_parallelism", lambda: 4)
    monkeypatch.setattr(eh, "_extract_one", lambda job: ([{"file": job[1]}], [], [], []))
    monkeypatch.setattr(graph, "ProcessPoolExecutor", _fake_pool_factory([1, None], [], []))

    results = eh._extract_many([(Path(n), n) for n in ("a.py", "b.py", "c.py")])

    assert [r[0][0]["file"] for r in results] == ["a.py", "b.py", "c.py"]


def test_extract_many_fails_instead_of_caching_empty_extractions_for_unparsed_files(monkeypatch):
    import pytest
    from concurrent.futures.process import BrokenProcessPool
    import aletheore.error_handling as eh
    import aletheore.scanner.graph as graph

    monkeypatch.setattr(eh, "PARALLEL_PARSE_MIN_FILES", 0)
    monkeypatch.setattr(graph, "_available_parallelism", lambda: 2)
    monkeypatch.setattr(eh, "_extract_one", lambda job: ([{"file": job[1]}], [], [], []))
    monkeypatch.setattr(graph, "ProcessPoolExecutor", _fake_pool_factory([1, 0, 0], [], []))

    with pytest.raises(BrokenProcessPool, match="2 of 3 files were not parsed"):
        eh._extract_many([(Path(n), n) for n in ("a.py", "b.py", "c.py")])


def _rust_handlers(tmp_path, body: str):
    r = _scan(tmp_path, "a.rs", body)
    return [(h["catches"]) for h in r["handlers"]]


def test_rust_match_with_an_err_arm_is_a_handler(tmp_path):
    got = _rust_handlers(tmp_path, "fn f() {\n  match g() {\n    Ok(_) => {}\n    Err(AppError::NotFound) => {}\n    Err(_) => {}\n  }\n}\n")
    assert len(got) == 1 and "AppError" in got[0]


def test_rust_match_without_an_err_arm_is_not_a_handler(tmp_path):
    assert _rust_handlers(tmp_path, "fn f() {\n  match x {\n    Some(_) => {}\n    None => {}\n  }\n}\n") == []


def test_rust_if_let_err_and_while_let_err_are_handlers(tmp_path):
    got = _rust_handlers(tmp_path, "fn f() {\n  if let Err(e) = g() { let _ = e; }\n  while let Err(MyErr::Retry) = h() {}\n}\n")
    assert len(got) == 2 and got[0] == ["(any)"] and "MyErr" in got[1]


def test_rust_map_err_and_or_else_are_handlers(tmp_path):
    got = _rust_handlers(tmp_path, "fn f() {\n  let a = g().map_err(|e| Wrapped::from(e));\n  let b = h().or_else(|_| k());\n}\n")
    assert len(got) == 2


def test_rust_question_mark_is_propagation_not_handling(tmp_path):
    assert _rust_handlers(tmp_path, "fn f() -> Result<(), E> {\n  g()?;\n  Ok(())\n}\n") == []


def test_rust_err_in_a_non_result_enum_pattern_is_not_confused(tmp_path):
    # `Error(...)`/`Errors(...)` are not the Result variant
    assert _rust_handlers(tmp_path, "fn f() {\n  match t {\n    Token::Error(m) => {}\n    _ => {}\n  }\n}\n") == []


def test_swift_try_question_mark_is_a_handler_but_plain_try_and_force_try_are_not(tmp_path):
    r = _scan(tmp_path, "a.swift", "func f() {\n  _ = try? g()\n  _ = try! g()\n  _ = try g()\n}\n")
    assert [h["line"] for h in r["handlers"]] == [2]  # only `try?` discards the error on purpose


def test_rust_fully_qualified_result_map_err_is_a_handler_but_an_unrelated_path_is_not(tmp_path):
    got = _rust_handlers(tmp_path, "fn f() {\n  let a = Result::map_err(g(), |e| Wrapped::from(e));\n  let b = Mine::map_err(g());\n}\n")
    assert len(got) == 1


def test_rust_option_or_else_without_an_error_parameter_is_not_a_handler(tmp_path):
    assert _rust_handlers(tmp_path, "fn f() {\n  let a = o.or_else(|| default());\n}\n") == []


def test_rust_or_else_with_a_function_path_or_error_parameter_is_a_handler(tmp_path):
    got = _rust_handlers(tmp_path, "fn f() {\n  let a = g().or_else(recover);\n  let b = g().or_else(|e| fix(e));\n}\n")
    assert len(got) == 2


def test_rust_let_else_on_ok_is_a_handler(tmp_path):
    got = _rust_handlers(tmp_path, "fn f() {\n  let Ok(v) = g() else { return; };\n  let Some(w) = h() else { return; };\n}\n")
    assert got == [["(any)"]]


def test_python_missing_class_name_and_non_utf8_bytes_do_not_crash(tmp_path):
    _write(tmp_path, "broken.py", "class :\n    pass\ndef ok():\n    raise ValueError()\n")
    (tmp_path / "latin1.cpp").write_bytes(b"void f() { throw MyErr\xe9(); }\n")
    res = map_error_handling(tmp_path)
    assert res["checked"] is True
    assert any(s["file"] == "broken.py" and s["error_type"] == "ValueError" for s in res["raise_sites"])
    assert any(s["file"] == "latin1.cpp" for s in res["raise_sites"])


def _summary(tmp_path, rel, text):
    _write(tmp_path, rel, text)
    result = map_error_handling(tmp_path)
    return result, {e["name"] for e in result["by_error_type"]}


def test_raising_a_caught_variable_again_does_not_invent_an_error_type(tmp_path):
    sources = {
        "a.py": "def f():\n    try:\n        pass\n    except ValueError as e:\n        raise e\n",
        "a.kt": "fun f() {\n  try { g() } catch (e: ValueError) { throw e }\n}\n",
        "a.rb": "def f\n  g\nrescue ValueError => e\n  raise e\nend\n",
        "a.swift": "func f() throws {\n  do { try g() } catch let e as ValueError { throw e }\n}\n",
    }
    for rel, text in sources.items():
        root = tmp_path / rel.replace(".", "_")
        result, names = _summary(root, rel, text)
        assert [s["error_type"] for s in result["raise_sites"]] == ["(re-raise)"], rel
        assert names == {"ValueError"}, rel


def test_raising_a_variable_outside_a_handler_is_a_value(tmp_path):
    result, names = _summary(tmp_path, "a.py", "def f(last_error):\n    raise last_error\n")
    assert result["raise_sites"][0]["error_type"] == "(value)" and names == set()


def test_a_lowercase_exception_class_defined_in_the_file_keeps_its_name(tmp_path):
    result, _ = _summary(tmp_path, "a.py", "class error(Exception):\n    pass\ndef f():\n    raise error\n")
    assert result["raise_sites"][0]["error_type"] == "error"


def test_python_exception_groups_are_error_types(tmp_path):
    result, _ = _summary(tmp_path, "a.py", "class Many(ExceptionGroup):\n    pass\nclass Stop(GeneratorExit):\n    pass\n")
    assert _names(result["error_types"]) == {"Many", "Stop"}


def test_typescript_abstract_and_expression_classes_are_error_types(tmp_path):
    result, _ = _summary(tmp_path, "a.ts", (
        "export abstract class BaseErr extends Error {}\n"
        "export class HttpErr extends BaseErr {}\n"
        "const LocalErr = class extends HttpErr {};\n"
        "function f() { try {} catch (e) { throw (e as Error); } }\n"
    ))
    assert _names(result["error_types"]) == {"BaseErr", "HttpErr", "LocalErr"}
    assert result["raise_sites"][0]["error_type"] == "(re-raise)"


def test_kotlin_error_objects_are_error_types(tmp_path):
    result, _ = _summary(tmp_path, "a.kt", "sealed class Dom : Exception() {\n  object NotFound : Dom()\n}\n")
    assert _names(result["error_types"]) == {"Dom", "NotFound"}


def test_ruby_namespaced_and_generated_error_classes(tmp_path):
    result, names = _summary(tmp_path, "a.rb", (
        "module M\n  NotFound = Class.new(StandardError)\n  class Gone < M::NotFound; end\nend\n"
        "def f\n  raise M::NotFound\n  raise M::Gone.new('x')\nend\n"
    ))
    assert _names(result["error_types"]) == {"NotFound", "Gone"}
    assert [s["error_type"] for s in result["raise_sites"]] == ["M::NotFound", "M::Gone"]
    assert names == {"NotFound", "Gone"}


def test_cpp_brace_initialised_throw_names_its_type(tmp_path):
    result, _ = _summary(tmp_path, "a.cpp", 'void f() {\n  throw std::logic_error{"a"};\n}\n')
    assert result["raise_sites"][0]["error_type"] == "std::logic_error"


def test_rust_macro_called_by_its_path_is_a_raise(tmp_path):
    result, _ = _summary(tmp_path, "a.rs", 'fn f() {\n  anyhow::bail!("x");\n}\n')
    assert [s["error_type"] for s in result["raise_sites"]] == ["bail!"]


def test_generic_error_types_are_named_without_their_parameters(tmp_path):
    _write(tmp_path, "a.rs", "impl<T> std::error::Error for Wrap<T> {}\n")
    result, _ = _summary(tmp_path, "a.go", 'package a\ntype W[T any] struct{}\nfunc (w *W[T]) Error() string { return "" }\n')
    assert _names(result["error_types"]) == {"Wrap", "W"}


def test_php_types_written_with_a_leading_backslash_are_counted_with_the_plain_name(tmp_path):
    _, names = _summary(tmp_path, "a.php", (
        "<?php\nfunction f() { try { throw new \\RuntimeException('x'); } catch (RuntimeException $e) {} }\n"
    ))
    assert names == {"RuntimeException"}
