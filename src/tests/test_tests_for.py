import json
from pathlib import Path

import pytest

from aletheore.tests_for import TestsForError
from aletheore.tests_for import tests_for_report as render_tests_for

# pytest's default collection prefix matches "tests_for_report" as if it were itself a test function once it's
# imported into this module's namespace - aliasing the import (not the production name) sidesteps that.


def _ev(graph: dict[str, list[str]], scanned_at: str = "2999-01-01T00:00:00+00:00", call_graph: dict | None = None) -> dict:
    evidence: dict = {
        "scanned_at": scanned_at,
        "repository": {"modules": [{"path": p, "imported_by": by} for p, by in graph.items()]},
    }
    if call_graph is not None:
        evidence["repository"]["call_graph"] = call_graph
    return evidence


def _cg(edges: list[tuple[str, str, str, str]], languages: tuple[str, ...] = ("python",)) -> dict:
    """A stored call-graph section: (caller_file, caller, callee_file, callee) rows, as map_call_graph writes them."""
    files: list[str] = []

    def fid(path: str) -> int:
        if path not in files:
            files.append(path)
        return files.index(path)

    rows = [[fid(cf), caller, 1, fid(tf), callee, 1, 0] for cf, caller, tf, callee in edges]
    return {
        "checked": True,
        "version": 2,
        "languages": list(languages),
        "files": files,
        "edges": rows,
        "truncated": False,
        "stats": {"call_sites": len(rows), "edges": len(rows), "external": 0, "unresolved": 0},
    }


def test_direct_importer_that_is_a_test_file_is_found(tmp_path: Path):
    graph = {"a.py": ["tests/test_a.py"], "tests/test_a.py": []}
    text = render_tests_for(_ev(graph), tmp_path, "a.py")
    assert "1 test file(s) likely exercise a.py" in text and "tests/test_a.py" in text


def test_transitive_importer_through_another_module_is_found(tmp_path: Path):
    # tests/test_b.py -> b.py -> a.py ; a test on b transitively covers a, but only via another import, so it
    # lands in the lower-confidence tier, not the direct-import one.
    graph = {"a.py": ["b.py"], "b.py": ["tests/test_b.py"], "tests/test_b.py": []}
    text = render_tests_for(_ev(graph), tmp_path, "a.py")
    assert "tests/test_b.py" in text
    assert "lower confidence" in text


@pytest.mark.parametrize("graph", [
    {"a.py": ["test_a.py"], "test_a.py": []},
    {"a.py": ["b.py"], "b.py": ["test_b.py"], "test_b.py": []},
    {"a.py": []},
])
def test_short_report_omits_appendix_without_dangling_references(tmp_path, graph):
    full = render_tests_for(_ev(graph), tmp_path, "a.py")
    short = render_tests_for(_ev(graph), tmp_path, "a.py", summary_only=True)
    assert "Coverage:" in full
    assert "Coverage" not in short
    for path in ("test_a.py", "test_b.py"):
        assert (path in short) == (path in full)
    if "lower confidence" in full:
        assert "lower confidence" in short


def test_non_test_importer_is_not_counted(tmp_path: Path):
    graph = {"a.py": ["b.py"], "b.py": []}
    text = render_tests_for(_ev(graph), tmp_path, "a.py")
    assert "No test file imports a.py" in text


def test_naming_convention_match_without_any_import(tmp_path: Path):
    # test_a.py never imports a.py (e.g. it only uses a pytest fixture) but still matches by name.
    graph = {"a.py": [], "test_a.py": []}
    text = render_tests_for(_ev(graph), tmp_path, "a.py")
    assert "1 test file(s) likely exercise a.py (direct import or naming match)" in text
    assert "test_a.py" in text
    assert "0 found via direct import, 1 via filename convention" in text


def test_js_style_naming_conventions(tmp_path: Path):
    graph = {"foo.js": [], "foo.test.js": [], "foo_test.js": [], "foo.spec.js": []}
    text = render_tests_for(_ev(graph), tmp_path, "foo.js")
    assert "3 test file(s) likely exercise foo.js" in text
    assert "foo.test.js" in text and "foo_test.js" in text and "foo.spec.js" in text


def test_unrelated_same_stem_in_a_different_directory_is_still_a_convention_match(tmp_path: Path):
    # Documented scope: naming convention matches by basename only, regardless of directory - a deliberate
    # trade for recall over precision (the import-graph signal is the precise one).
    graph = {"pkg/a.py": [], "other/test_a.py": []}
    text = render_tests_for(_ev(graph), tmp_path, "pkg/a.py")
    assert "other/test_a.py" in text


def test_unknown_target_suggests_closest(tmp_path: Path):
    graph = {"a.py": []}
    with pytest.raises(TestsForError, match="a.py"):
        render_tests_for(_ev(graph), tmp_path, "a.pyy")


def test_stale_scan_is_flagged(tmp_path: Path):
    (tmp_path / "a.py").write_text("x")
    ev = _ev({"a.py": ["tests/test_a.py"], "tests/test_a.py": []}, scanned_at="2000-01-01T00:00:00+00:00")
    assert "STALE" in render_tests_for(ev, tmp_path, "a.py")


def test_missing_scan_time_is_unknown_not_current(tmp_path: Path):
    ev = _ev({"a.py": ["tests/test_a.py"], "tests/test_a.py": []})
    del ev["scanned_at"]
    text = render_tests_for(ev, tmp_path, "a.py")
    assert "freshness unknown" in text


def test_dedupes_a_file_found_by_both_signals(tmp_path: Path):
    # tests/test_a.py both imports a.py AND matches the naming convention - must be listed once, and the
    # "naming convention only" count must not include it.
    graph = {"a.py": ["tests/test_a.py"], "tests/test_a.py": []}
    text = render_tests_for(_ev(graph), tmp_path, "a.py")
    assert text.split("Coverage:")[0].count("tests/test_a.py") == 1
    assert "naming convention only" not in text


def test_a_naming_convention_file_cannot_match_itself(tmp_path: Path):
    # Flash Review finding: a target named foo.test.ts strips to "foo.test" and would match the "{stem}.test"
    # pattern against its own name, reporting the file as a test that exercises itself.
    graph = {"foo.test.ts": []}
    text = render_tests_for(_ev(graph), tmp_path, "foo.test.ts")
    assert "No test file imports foo.test.ts" in text


def test_a_hub_module_that_only_transitively_reaches_the_target_is_lower_confidence(tmp_path: Path):
    # tests/test_pkg.py imports pkg/__init__.py, which imports a.py - a direct importer of a.py (__init__.py)
    # that is itself not a test, plus a transitive-only test file reaching a.py through it.
    graph = {
        "a.py": ["pkg/__init__.py"],
        "pkg/__init__.py": ["tests/test_pkg.py"],
        "tests/test_pkg.py": [],
    }
    text = render_tests_for(_ev(graph), tmp_path, "a.py")
    assert "No test file directly imports or is named for a.py, but:" in text
    assert "1 more test file(s) reach it only through other imports - lower confidence" in text
    assert "tests/test_pkg.py" in text


def test_a_direct_importer_is_never_demoted_to_the_lower_confidence_tier(tmp_path: Path):
    graph = {
        "a.py": ["tests/test_a.py", "pkg/__init__.py"],
        "tests/test_a.py": [],
        "pkg/__init__.py": ["tests/test_pkg.py"],
        "tests/test_pkg.py": [],
    }
    text = render_tests_for(_ev(graph), tmp_path, "a.py")
    before_lower = text.split("lower confidence")[0]
    assert "tests/test_a.py" in before_lower


def test_a_deleted_test_file_is_reported_stale_not_fresh(tmp_path: Path):
    # Flash Review finding: _files_changed_since_scan silently skipped a path whose stat() raised OSError, which
    # is exactly what a deleted file does - "no listed file changed" would be wrong, not just incomplete.
    repo = tmp_path
    (repo / "a.py").write_text("x")
    # scanned_at is in the future relative to a.py's real mtime, so a.py itself reads as unchanged; only the
    # listed tests/test_a.py, which was never created on disk (simulating "deleted after the scan"), can trigger
    # staleness here - isolating the fix from a.py's own mtime.
    ev = _ev({"a.py": ["tests/test_a.py"], "tests/test_a.py": []}, scanned_at="2999-01-01T00:00:00+00:00")
    text = render_tests_for(ev, repo, "a.py")
    assert "STALE" in text


def test_cli_tests_for_end_to_end(tmp_path: Path):
    from unittest.mock import patch

    from typer.testing import CliRunner

    from aletheore.cli import app

    graph = {"a.py": ["tests/test_a.py"], "tests/test_a.py": []}
    with patch("aletheore.cli.load_evidence", return_value=_ev(graph)):
        ok = CliRunner().invoke(app, ["tests-for", "a.py", str(tmp_path)])
        bad = CliRunner().invoke(app, ["tests-for", "nope.py", str(tmp_path)])
    assert ok.exit_code == 0 and "1 test file(s) likely exercise a.py" in ok.output
    assert bad.exit_code == 1 and "error:" in bad.output


# ---- third signal: a resolved call path ----


def test_a_test_that_calls_into_the_file_is_found_by_the_call_path(tmp_path: Path):
    graph = {"pkg/a.py": [], "tests/test_handler.py": []}
    cg = _cg([("tests/test_handler.py", "test_it", "pkg/a.py", "run")])
    text = render_tests_for(_ev(graph, call_graph=cg), tmp_path, "pkg/a.py")
    assert "1 test file(s) call into pkg/a.py through a resolved call path (depth 2)" in text
    assert "tests/test_handler.py" in text


def test_the_call_path_follows_a_helper_but_only_as_far_as_the_depth_allows(tmp_path: Path):
    # tests/test_it.py -> src/helper.py -> pkg/a.py: the test is two hops from the file it exercises.
    graph = {"pkg/a.py": [], "src/helper.py": [], "tests/test_it.py": []}
    cg = _cg([
        ("tests/test_it.py", "test_x", "src/helper.py", "call_it"),
        ("src/helper.py", "call_it", "pkg/a.py", "run"),
    ])
    ev = _ev(graph, call_graph=cg)
    assert "tests/test_it.py" not in render_tests_for(ev, tmp_path, "pkg/a.py", call_depth=1)
    assert "tests/test_it.py" in render_tests_for(ev, tmp_path, "pkg/a.py", call_depth=2)


def test_a_language_without_call_edges_says_the_signal_was_not_measured(tmp_path: Path):
    graph = {"pkg/a.ex": ["tests/test_a.exs"], "tests/test_a.exs": []}
    ev = _ev(graph, call_graph=_cg([], languages=("python",)))
    text = render_tests_for(ev, tmp_path, "pkg/a.ex")
    assert "call path not measured: no call-edge extractor handles this file's language" in text


def test_a_scan_without_a_call_graph_says_the_signal_was_not_measured(tmp_path: Path):
    graph = {"a.py": ["tests/test_a.py"], "tests/test_a.py": []}
    text = render_tests_for(_ev(graph), tmp_path, "a.py")
    assert "call path not measured: the scan has no call graph" in text


def test_json_labels_every_test_with_the_signals_that_found_it(tmp_path: Path):
    from aletheore.tests_for import tests_for_data

    graph = {
        "pkg/a.py": ["tests/test_import.py"],
        "tests/test_import.py": [],
        "tests/test_call.py": [],
        "tests/test_a.py": [],
    }
    cg = _cg([("tests/test_call.py", "test_calls", "pkg/a.py", "run")])
    data = tests_for_data(_ev(graph, call_graph=cg), tmp_path, "pkg/a.py")
    signals = {t["path"]: t["signals"] for t in data["tests"]}
    assert signals["tests/test_import.py"] == ["direct-import"]
    assert signals["tests/test_call.py"] == ["call-path-1"]
    assert signals["tests/test_a.py"] == ["naming"]  # named for the file and never importing it
    assert data["via_calls"] == ["tests/test_call.py"]
    assert data["signals"]["call_graph"] == 1 and data["signals"]["call_graph_state"] == "ok"
    assert data["tests"][1]["call_hops"] == 1


def test_the_json_contract_keeps_the_two_old_tiers(tmp_path: Path):
    # `--json` is consumed by the VS Code extension: the call path is added next to the old keys, never in place of one.
    from aletheore.tests_for import tests_for_data

    graph = {"pkg/a.py": ["tests/test_a.py"], "tests/test_a.py": [], "tests/test_call.py": []}
    cg = _cg([("tests/test_call.py", "test_calls", "pkg/a.py", "run")])
    data = tests_for_data(_ev(graph, call_graph=cg), tmp_path, "pkg/a.py")
    assert data["likely"] == ["tests/test_a.py"]
    assert data["transitive_only"] == []
    assert data["all"] == ["tests/test_a.py", "tests/test_call.py"]


# ---- --since REF ----


def _git(repo: Path, *args: str) -> None:
    import subprocess

    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )


def test_since_selects_the_tests_for_every_changed_file(tmp_path: Path):
    from aletheore.tests_for import tests_for_since_data

    (tmp_path / "pkg").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "pkg/a.py").write_text("x = 1\n")
    (tmp_path / "tests/test_a.py").write_text("import pkg.a\n")
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "init")
    (tmp_path / "pkg/a.py").write_text("x = 2\n")

    graph = {"pkg/a.py": ["tests/test_a.py"], "tests/test_a.py": []}
    data = tests_for_since_data(_ev(graph), tmp_path, "HEAD")
    assert data["files"] == ["pkg/a.py"]
    assert [t["path"] for t in data["tests"]] == ["tests/test_a.py"]
    assert data["tests"][0]["for"] == ["pkg/a.py"]
    assert "direct-import" in data["tests"][0]["signals"]


def test_since_selects_the_test_covering_a_production_kotlin_spec(tmp_path: Path):
    from aletheore.tests_for import tests_for_since_data

    (tmp_path / "src/main/kotlin").mkdir(parents=True)
    (tmp_path / "src/test/kotlin").mkdir(parents=True)
    (tmp_path / "src/main/kotlin/ChainSpec.kt").write_text("class ChainSpec\n")
    (tmp_path / "src/test/kotlin/FooSpec.kt").write_text("class FooSpec\n")
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "init")
    (tmp_path / "src/main/kotlin/ChainSpec.kt").write_text("class ChainSpec {\n}\n")

    graph = {
        "src/main/kotlin/ChainSpec.kt": ["src/test/kotlin/FooSpec.kt"],
        "src/test/kotlin/FooSpec.kt": [],
    }
    data = tests_for_since_data(_ev(graph), tmp_path, "HEAD")
    assert data["files"] == ["src/main/kotlin/ChainSpec.kt"]
    assert [t["path"] for t in data["tests"]] == ["src/test/kotlin/FooSpec.kt"]
    assert data["tests"][0]["signals"] == ["direct-import"]


def test_since_reports_a_source_file_the_scan_does_not_know(tmp_path: Path):
    from aletheore.tests_for import tests_for_since_data, tests_for_since_report

    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg/a.py").write_text("x = 1\n")
    (tmp_path / "docs.md").write_text("a\n")
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "init")
    (tmp_path / "docs.md").write_text("b\n")
    (tmp_path / "pkg/new.py").write_text("y = 1\n")  # untracked, and still a file the answer must not lose

    ev = _ev({"pkg/a.py": []})
    data = tests_for_since_data(ev, tmp_path, "HEAD")
    # A source file the scan does not know is reported, because a rescan is what makes it answerable. A docs edit is
    # not, because no rescan would ever change its answer.
    assert data["unscanned"] == ["pkg/new.py"]
    report = tests_for_since_report(ev, tmp_path, "HEAD")
    assert "pkg/new.py" in report and "not in the scan" in report


def test_the_since_header_says_what_the_total_is_made_of(tmp_path: Path):
    from aletheore.tests_for import tests_for_since_report

    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg/a.py").write_text("x = 1\n")
    (tmp_path / "README.md").write_text("hello\n")
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "init")
    (tmp_path / "pkg/a.py").write_text("x = 2\n")
    (tmp_path / "README.md").write_text("hello again\n")

    report = tests_for_since_report(_ev({"pkg/a.py": []}), tmp_path, "HEAD")
    assert "2 file(s) changed since HEAD (1 in the scan, 1 not source files)" in report


def test_since_does_not_report_a_deleted_file(tmp_path: Path):
    from aletheore.tests_for import tests_for_since_data

    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg/a.py").write_text("x = 1\n")
    (tmp_path / "pkg/gone.py").write_text("z = 1\n")
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "init")
    (tmp_path / "pkg/gone.py").unlink()

    data = tests_for_since_data(_ev({"pkg/a.py": []}), tmp_path, "HEAD")
    assert data["files"] == [] and data["unscanned"] == []


def test_since_with_only_a_docs_change_says_no_selection_is_needed(tmp_path: Path):
    from aletheore.tests_for import tests_for_since_data, tests_for_since_report

    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg/a.py").write_text("x = 1\n")
    (tmp_path / "README.md").write_text("hello\n")
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "init")
    (tmp_path / "README.md").write_text("hello again\n")

    ev = _ev({"pkg/a.py": []})
    data = tests_for_since_data(ev, tmp_path, "HEAD")
    assert data["changed"] == 1 and data["files"] == [] and data["unscanned"] == []
    assert "none is a source file the scan covers" in tests_for_since_report(ev, tmp_path, "HEAD")


def test_since_refuses_a_ref_that_git_would_read_as_an_option(tmp_path: Path):
    from aletheore.tests_for import TestsForError, changed_files

    (tmp_path / "a.py").write_text("x = 1\n")
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "init")
    with pytest.raises(TestsForError) as excinfo:
        changed_files(tmp_path, "--force")
    assert "cannot start with '-'" in str(excinfo.value)


def test_a_changed_test_file_selects_itself(tmp_path: Path):
    from aletheore.tests_for import tests_for_since_data

    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_a.py").write_text("def test_x():\n    pass\n")
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "init")
    (tmp_path / "tests/test_a.py").write_text("def test_x():\n    assert True\n")

    ev = _ev({"tests/test_a.py": []})
    data = tests_for_since_data(ev, tmp_path, "HEAD")
    assert [t["path"] for t in data["tests"]] == ["tests/test_a.py"]
    assert data["tests"][0]["signals"] == ["changed-test"]


def test_the_call_block_skips_a_test_already_listed_above(tmp_path: Path):
    graph = {"pkg/a.py": ["tests/test_import.py"], "tests/test_import.py": [], "tests/test_call.py": []}
    cg = _cg([
        ("tests/test_import.py", "test_one", "pkg/a.py", "run"),
        ("tests/test_call.py", "test_two", "pkg/a.py", "run"),
    ])
    text = render_tests_for(_ev(graph, call_graph=cg), tmp_path, "pkg/a.py")
    assert "2 test file(s) call into pkg/a.py through a resolved call path (depth 2), 1 of them already listed above:" in text
    assert "tests/test_call.py" in text


def test_a_test_found_only_by_the_call_path_is_listed_once(tmp_path: Path):
    graph = {"pkg/a.py": ["tests/test_a.py"], "tests/test_a.py": []}
    cg = _cg([("tests/test_a.py", "test_it", "pkg/a.py", "run")])
    text = render_tests_for(_ev(graph, call_graph=cg), tmp_path, "pkg/a.py")
    assert "also call into pkg/a.py through a resolved call path (depth 2), all listed above." in text
    assert text.split("Coverage:")[0].count("tests/test_a.py") == 1


def test_a_scan_whose_call_edge_extraction_failed_says_so(tmp_path: Path):
    graph = {"pkg/a.py": ["tests/test_a.py"], "tests/test_a.py": []}
    cg = _cg([], languages=("python",))
    cg["failed_languages"] = ["python"]
    text = render_tests_for(_ev(graph, call_graph=cg), tmp_path, "pkg/a.py")
    assert "call-edge extraction failed for this language" in text


def test_a_language_the_scan_has_no_edges_for_says_so(tmp_path: Path):
    graph = {"pkg/a.py": ["tests/test_a.py"], "tests/test_a.py": []}
    ev = _ev(graph, call_graph=_cg([], languages=("go",)))
    text = render_tests_for(ev, tmp_path, "pkg/a.py")
    assert "the scan recorded no call edges for this language" in text


def test_since_with_nothing_changed_says_so(tmp_path: Path):
    from aletheore.tests_for import tests_for_since_report

    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg/a.py").write_text("x = 1\n")
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "init")
    assert "No file changed" in tests_for_since_report(_ev({"pkg/a.py": []}), tmp_path, "HEAD")


def test_since_summary_only_drops_the_provenance(tmp_path: Path):
    from aletheore.tests_for import tests_for_since_report

    (tmp_path / "pkg").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "pkg/a.py").write_text("x = 1\n")
    (tmp_path / "tests/test_a.py").write_text("import pkg.a\n")
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "init")
    (tmp_path / "pkg/a.py").write_text("x = 2\n")
    ev = _ev({"pkg/a.py": ["tests/test_a.py"], "tests/test_a.py": []})
    short = tests_for_since_report(ev, tmp_path, "HEAD", summary_only=True)
    assert "tests/test_a.py" in short and "<-" not in short


def test_since_reports_a_bad_ref_instead_of_a_traceback(tmp_path: Path):
    from aletheore.tests_for import TestsForError, tests_for_since_data

    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg/a.py").write_text("x = 1\n")
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "init")
    with pytest.raises(TestsForError) as excinfo:
        tests_for_since_data(_ev({"pkg/a.py": []}), tmp_path, "no-such-ref")
    assert "git diff against 'no-such-ref' failed" in str(excinfo.value)


def test_a_test_found_by_a_call_path_and_a_transitive_import_is_listed_once(tmp_path: Path):
    from aletheore.tests_for import tests_for_data

    graph = {"pkg/a.py": ["src/mid.py"], "src/mid.py": ["tests/test_end.py"], "tests/test_end.py": []}
    cg = _cg([("tests/test_end.py", "test_it", "pkg/a.py", "run")])
    ev = _ev(graph, call_graph=cg)
    data = tests_for_data(ev, tmp_path, "pkg/a.py")
    signals = {t["path"]: t["signals"] for t in data["tests"]}
    # Both facts are true, so both labels are kept even though the report prints the file once.
    assert signals["tests/test_end.py"] == ["call-path-1", "transitive-import"]
    text = render_tests_for(ev, tmp_path, "pkg/a.py")
    assert text.split("Coverage:")[0].count("tests/test_end.py") == 1
    assert "reach it only through other imports" not in text


def test_cli_since_end_to_end_and_the_depth_guard(tmp_path: Path):
    from unittest.mock import patch

    from typer.testing import CliRunner

    from aletheore.cli import app

    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg/a.py").write_text("x = 1\n")
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "init")
    (tmp_path / "pkg/a.py").write_text("x = 2\n")

    graph = {"pkg/a.py": ["tests/test_a.py"], "tests/test_a.py": []}
    with patch("aletheore.cli.load_evidence", return_value=_ev(graph)):
        since = CliRunner().invoke(app, ["tests-for", "--since", "HEAD", "--path", str(tmp_path)])
        deep = CliRunner().invoke(app, ["tests-for", "pkg/a.py", str(tmp_path), "--call-depth", "0"])
        both = CliRunner().invoke(app, ["tests-for", "pkg/a.py", str(tmp_path), "--since", "HEAD"])
        neither = CliRunner().invoke(app, ["tests-for"])
    assert since.exit_code == 0 and "tests/test_a.py" in since.output
    assert deep.exit_code == 1 and "--call-depth must be 1 or more" in deep.output
    assert both.exit_code == 1 and "give a file to look up, or --since REF, not both" in both.output
    assert neither.exit_code == 1 and "give a file to look up, or --since" in neither.output


# ---- a test file is one the runner collects (#1625) ----


def test_a_conftest_that_imports_the_target_is_not_listed_as_a_test(tmp_path: Path):
    # conftest.py is a pytest plugin file: the runner imports it to give the tests their fixtures, and never
    # collects it as a test module. Before #1625 its name matched the path rule, so it was listed as one.
    from aletheore.tests_for import tests_for_data

    graph = {"src/pkg/a.py": ["tests/conftest.py"], "tests/conftest.py": []}
    data = tests_for_data(_ev(graph), tmp_path, "src/pkg/a.py")
    assert data["all"] == []
    assert "tests/conftest.py" not in render_tests_for(_ev(graph), tmp_path, "src/pkg/a.py")


def test_a_helper_module_under_tests_is_not_listed_as_a_test(tmp_path: Path):
    from aletheore.tests_for import tests_for_data

    graph = {
        "src/pkg/a.py": ["tests/helpers.py", "tests/test_a.py"],
        "tests/helpers.py": [],
        "tests/test_a.py": [],
    }
    data = tests_for_data(_ev(graph), tmp_path, "src/pkg/a.py")
    assert data["all"] == ["tests/test_a.py"]
    assert "tests/helpers.py" not in render_tests_for(_ev(graph), tmp_path, "src/pkg/a.py")


def test_a_go_test_file_in_an_ignored_directory_is_not_listed_as_a_test(tmp_path: Path):
    # The go tool ignores testdata/ and directories whose name starts with "_" or ".", so a _test.go file there
    # is never compiled by `go test`.
    from aletheore.tests_for import tests_for_data

    graph = {
        "pkg/a.go": ["pkg/testdata/fixture_test.go", "pkg/_archive/old_test.go", "pkg/a_test.go"],
        "pkg/testdata/fixture_test.go": [],
        "pkg/_archive/old_test.go": [],
        "pkg/a_test.go": [],
    }
    data = tests_for_data(_ev(graph), tmp_path, "pkg/a.go")
    assert data["all"] == ["pkg/a_test.go"]


@pytest.mark.parametrize("path", [
    "tests/test_a.py",
    "pkg/a_test.py",
    "pkg/a_test.go",
    "src/a.test.ts",
    "src/a.spec.tsx",
    "src/a.test.mjs",
    "x/__tests__/a.js",
    "src/__tests__/utils/helper.js",
    "testdata/test_foo.py",
    "Tests/FooTests.swift",
    "src/main/java/FooTest.java",
    "src/main/java/TestParser.java",
    "src/test/java/FooIT.java",
    "src/test/java/Foo1IT.java",
    "src/test/java/MünchenIT.java",
    "src/test/java/CaféIT.java",
    "src/test/java/FooTestCase.java",
    "src/test/java/CaféTestCase.java",
    "src/test/kotlin/FooSpec.kt",
    "src/test/kotlin/CaféSpec.kt",
    "spec/a_spec.rb",
    "test/a_test.exs",
    "tests/a_test.dart",
    "tests/integration.rs",
    "src/AutoMapper.UnitTests/Mappers.cs",
    "src/IntegrationTests/Setup.cs",
    "src/Foo/BarTests/Helper.cs",
    # Cypress E2E tests
    "cypress/e2e/login.cy.js",
    "cypress/e2e/login.cy.jsx",
    "cypress/e2e/login.cy.ts",
    "cypress/e2e/login.cy.tsx",

    # Generic E2E tests
    "e2e/login.e2e.js",
    "e2e/login.e2e.jsx",
    "e2e/login.e2e.ts",
    "e2e/login.e2e.tsx",

    # NestJS E2E tests
    "test/app.e2e-spec.js",
    "test/app.e2e-spec.jsx",
    "test/app.e2e-spec.ts",
    "test/app.e2e-spec.tsx",
])
def test_a_test_file_the_runner_collects_is_recognised(path: str):
    from aletheore.tests_for import _is_test_path

    assert _is_test_path(path), path


@pytest.mark.parametrize("path", [
    "tests/conftest.py",
    "tests/helpers.py",
    "tests/__init__.py",
    "tests/typing/typing_options.py",
    "pkg/testdata/fixture_test.go",
    "pkg/test_helpers.go",  # the go tool collects only *_test.go, not test_*.go
    "pkg/testing.py",
    "src/latest.ts",
    "src/greatest.py",
    "src/Contests/Entry.cs",
    "src/Foo/Bar.cs",
    "src/main/java/Audit.java",
    "src/main/java/EXIT.java",
    "src/test/java/CAFÉIT.java",
    "src/main/kotlin/ChainSpec.kt",
    "src/main/kotlin/CaféSpec.kt",
    "docs/openapi_spec.json",  # a _spec/_test suffix on data, not code, is not a test
    "fixtures/foo_test.json",
    "fixtures/foo_tests.yaml",
    "testdata/golden_spec.txt",
    "src/e2e.ts",
])
def test_a_file_the_runner_does_not_collect_is_not_a_test(path: str):
    from aletheore.tests_for import _is_test_path

    assert not _is_test_path(path), path


def test_a_windows_separator_does_not_hide_a_test_file():
    from aletheore.tests_for import _is_test_path

    assert _is_test_path("tests\\test_a.py")
    assert not _is_test_path("tests\\conftest.py")
    assert not _is_test_path("pkg\\testdata\\fixture_test.go")


def test_a_naming_match_inside_a_directory_go_skips_is_not_listed(tmp_path: Path):
    # pkg/_old/a_test.go matches the name convention but `go test ./...` never enters `_old`, so it cannot run.
    graph = {"pkg/a.go": [], "pkg/a_test.go": [], "pkg/_old/a_test.go": []}
    text = render_tests_for(_ev(graph), tmp_path, "pkg/a.go")
    assert "pkg/a_test.go" in text
    assert "_old/a_test.go" not in text


def test_testdata_outside_go_is_still_a_test(tmp_path: Path):
    # pytest and Jest collect test_*.py and *.test.ts under a testdata directory; only `go test` skips it.
    from aletheore.tests_for import _is_test_path

    assert _is_test_path("testdata/test_foo.py")
    assert _is_test_path("web/testdata/a.test.ts")
    assert not _is_test_path("testdata/foo_test.go")


def _package_json(root: Path, where: str, **content: object) -> None:
    folder = root / where
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "package.json").write_text(json.dumps(content), encoding="utf-8")


@pytest.mark.parametrize("command", [
    "mocha",
    "npx mocha --reporter spec",
    "nyc --reporter=lcov mocha --check-leaks",
    "npm run lint && ./node_modules/.bin/mocha",
    "mocha --require test/support/env --reporter spec test/ test/acceptance/",  # express
    "mocha --require ./test/setup.js",  # --require preloads a file, it does not replace the default spec
    "mocha './test/*'",
    "mocha --spec=test --timeout 5000",
    "mocha -R ./reporter.js --grep a/b --exit 2>&1 | tee out/log.txt",  # option values and redirections are not specs
    "cross-env NODE_ENV=test node --inspect node_modules/mocha/bin/mocha.js",
    "mocha --grep ''",  # an empty quoted argument
])
def test_a_package_whose_script_runs_mocha_on_its_default_folder_collects_test_js(tmp_path: Path, command: str):
    from aletheore.tests_for import collected_test_rule

    _package_json(tmp_path, ".", scripts={"test": command})
    is_test = collected_test_rule(tmp_path)
    for path in ("test/app.js", "test/app.cjs", "test/app.mjs", "test\\app.js"):
        assert is_test(path), path
    # Mocha does not recurse by default, skips dotfiles, and reads only js, cjs and mjs.
    for path in ("test/support/env.js", "test/.eslintrc.js", "test/types.ts", "test/data.json", "lib/app.js"):
        assert not is_test(path), path


@pytest.mark.parametrize("command", [
    "jest",
    "npm run lint && npm run mocha",  # runs another script; that script is read on its own
    "npm install mocha",
    "mocha test/*.test.js",  # ws: names its own files, so test/autobahn.js is not collected
    "mocha spec/unit.js",
    "mocha unit",  # a folder of its own
    "mocha --spec=unit/a.js",
    "mocha --config cfg/mocharc.js",  # may set spec; not read
    "mocha --extension ts",
    "mocha --ignore test/helpers.js",
    "npm i -D mocha",
    "npm run -s mocha",
    "echo mocha",
    "echo 'run && mocha'",
    "mocha --grep '(slow)' unit/a.js",  # a quoted argument that starts like a shell operator is still an argument
    "echo '' mocha",
    "mocha 'unbalanced",
    "(cd sub && mocha)",  # runs Mocha in another folder; the script is not read
    "cd sub && mocha",
    "cd test && mocha",
])
def test_test_js_is_not_a_test_when_no_script_runs_mocha_on_its_default_folder(tmp_path: Path, command: str):
    from aletheore.tests_for import collected_test_rule

    _package_json(tmp_path, ".", scripts={"test": command}, devDependencies={"mocha": "^11.0.0"})
    assert not collected_test_rule(tmp_path)("test/helpers.js")
    assert collected_test_rule(tmp_path)("test/a.test.js")


def test_a_cd_script_does_not_hide_another_script_that_runs_mocha(tmp_path: Path):
    from aletheore.tests_for import collected_test_rule

    _package_json(tmp_path, ".", scripts={"test": "(cd sub && mocha)", "unit": "mocha"})
    assert collected_test_rule(tmp_path)("test/app.js")


def test_a_default_folder_pattern_with_an_extension_collects_only_that_extension(tmp_path: Path):
    from aletheore.tests_for import collected_test_rule

    _package_json(tmp_path, "a", scripts={"test": "mocha ./test/*.mjs"})  # yargs
    _package_json(tmp_path, "b", scripts={"test": "mocha 'test/*.{js,cjs}'"})
    is_test = collected_test_rule(tmp_path)
    assert is_test("a/test/app.mjs")
    assert not is_test("a/test/app.js")
    assert is_test("b/test/app.js")
    assert is_test("b/test/app.cjs")
    assert not is_test("b/test/app.mjs")


def test_a_mocha_config_above_the_package_applies_to_it(tmp_path: Path):
    from aletheore.tests_for import collected_test_rule

    # Mocha searches for its config from the package upwards and uses the nearest one.
    (tmp_path / ".mocharc.json").write_text('{"spec": ["unit/*.js"]}', encoding="utf-8")
    _package_json(tmp_path, "packages/api", scripts={"test": "mocha"})
    _package_json(tmp_path, "packages/cli", scripts={"test": "mocha"})
    (tmp_path / "packages/cli/.mocharc.json").write_text('{"timeout": 5000}', encoding="utf-8")
    is_test = collected_test_rule(tmp_path)
    assert not is_test("packages/api/test/app.js")
    assert is_test("packages/cli/test/app.js")


def test_mocha_is_decided_by_the_package_that_holds_the_test_folder(tmp_path: Path):
    from aletheore.tests_for import collected_test_rule

    _package_json(tmp_path, ".", scripts={"test": "jest"})
    _package_json(tmp_path, "packages/api", scripts={"test": "mocha"})
    is_test = collected_test_rule(tmp_path)
    assert is_test("packages/api/test/app.js")
    assert not is_test("test/setup.js")
    assert not is_test("packages/web/test/setup.js")  # no package.json there


def test_a_mocha_config_that_sets_its_own_spec_turns_the_default_off(tmp_path: Path):
    from aletheore.tests_for import collected_test_rule

    _package_json(tmp_path, "a", scripts={"test": "mocha"}, mocha={"spec": ["test/unit/**/*.js"]})
    _package_json(tmp_path, "d", scripts={"test": "mocha"}, mocha={"extension": ["ts"]})
    _package_json(tmp_path, "b", scripts={"test": "mocha"})
    (tmp_path / "b" / ".mocharc.yml").write_text("spec: test/unit/**/*.js\n", encoding="utf-8")
    _package_json(tmp_path, "c", scripts={"test": "mocha"})
    (tmp_path / "c" / ".mocharc.json").write_text('{"timeout": 5000, "reporter": "spec"}', encoding="utf-8")
    is_test = collected_test_rule(tmp_path)
    assert not is_test("a/test/app.js")
    assert not is_test("b/test/app.js")
    assert not is_test("d/test/app.js")
    assert is_test("c/test/app.js")  # this config changes the reporter, not the files


@pytest.mark.parametrize("content", ["{not json", "[]", '{"scripts": "mocha"}', '{"scripts": {"test": null}}'])
def test_an_unusable_package_json_falls_back_to_the_path_rule(tmp_path: Path, content: str):
    from aletheore.tests_for import collected_test_rule

    (tmp_path / "package.json").write_text(content, encoding="utf-8")
    assert not collected_test_rule(tmp_path)("test/app.js")
    assert collected_test_rule(tmp_path)("test/app.test.js")


def test_tests_for_lists_a_mocha_test_by_import_and_by_call_path(tmp_path: Path):
    from aletheore.tests_for import tests_for_data

    _package_json(tmp_path, ".", scripts={"test": "mocha"})
    graph = {"lib/app.js": ["test/app.js", "test/support/env.js"], "test/app.js": [], "test/support/env.js": [], "test/calls.js": []}
    calls = _cg([("test/calls.js", "run", "lib/app.js", "start")], languages=("typescript",))
    data = tests_for_data(_ev(graph, call_graph=calls), tmp_path, "lib/app.js")
    assert data["likely"] == ["test/app.js"]
    assert data["via_calls"] == ["test/calls.js"]
    assert data["all"] == ["test/app.js", "test/calls.js"]


def test_affected_tests_counts_a_mocha_test_as_a_test(tmp_path: Path):
    from aletheore.change_impact import Seed, affected_tests

    _package_json(tmp_path, ".", scripts={"test": "mocha"})
    evidence = _ev({"lib/app.js": ["test/app.js"], "test/app.js": []})
    result = affected_tests(evidence, tmp_path, [Seed("lib/app.js", "start", "start", "symbol", None)], {"callers": []})
    assert [c["file"] for c in result["candidates"]] == ["test/app.js"]


@pytest.mark.parametrize(("source", "test"), [
    ("src/main/java/a/UserService.java", "src/test/java/a/UserServiceTest.java"),
    ("src/main/java/a/UserService.java", "src/test/java/a/UserServiceTests.java"),
    ("src/main/java/a/UserService.java", "src/test/java/a/TestUserService.java"),
    ("src/main/java/a/UserService.java", "src/test/kotlin/a/UserServiceTest.kt"),
    ("src/main/java/a/UserService.java", "src/test/java/a/UserServiceIT.java"),
    ("src/main/java/a/UserService.java", "src/test/java/a/UserServiceTestCase.java"),
    ("src/main/kotlin/a/UserService.kt", "src/test/kotlin/a/UserServiceSpec.kt"),
    ("Shop/Cart.cs", "Shop.Tests/CartTests.cs"),
    ("src/Cart.php", "tests/CartTest.php"),
    ("Sources/Cart.swift", "Tests/CartTests.swift"),
    ("app/models/user.rb", "spec/models/user_spec.rb"),
    ("pkg/util.py", "tests/util_tests.py"),
    ("src/foo.ts", "src/__tests__/foo.ts"),
])
def test_each_languages_naming_convention_finds_the_test(tmp_path, source, test):
    from aletheore.tests_for import tests_for_data

    modules = [{"path": p, "imports": [], "imported_by": []} for p in (source, test, "x/Unrelated" + Path(test).suffix)]
    data = tests_for_data({"repository": {"modules": modules}, "scanned_at": "2026-01-01T00:00:00+00:00"}, tmp_path, source)
    assert data["likely"] == [test]


@pytest.mark.parametrize(("source", "test"), [
    ("src/Cart.php", "Shop.Tests/CartTests.cs"),  # another language's class of the same name
    ("Shop/Cart.cs", "Shop.Tests/ShoppingCartTests.cs"),
    ("Shop/Cart.cs", "Shop.Tests/CartTestsBase.cs"),
])
def test_a_similar_name_is_not_a_naming_match(tmp_path, source, test):
    from aletheore.tests_for import _matches_naming_convention

    assert _matches_naming_convention(source, test) is False


@pytest.mark.parametrize(("source", "test", "expected"), [
    ("src/main/java/Foo.java", "src/test/java/FooIT.java", True),
    ("src/main/java/Foo1.java", "src/test/java/Foo1IT.java", True),
    ("src/main/java/Café.java", "src/test/java/CaféIT.java", True),
    ("src/main/kotlin/Foo.kt", "src/test/java/FooIT.java", True),
    ("src/main/java/Foo.java", "src/test/kotlin/FooSpec.kt", True),
    ("src/main/java/CAFÉ.java", "src/test/java/CAFÉIT.java", False),
    ("src/main/java/EX.java", "src/test/java/EXIT.java", False),
    ("src/main/java/Foo.java", "src/test/java/FooTestCase.java", True),
    ("src/main/kotlin/Foo.kt", "src/test/kotlin/FooSpec.kt", True),
    ("src/main/kotlin/Foo.kt", "src/main/kotlin/FooSpec.kt", False),
    ("src/main/Cart.cs", "Tests/CartSpec.cs", False),
    ("src/main/java/Foo.java", "Tests/FooSpec.java", False),
    ("src/main/kotlin/Foo.kt", "Tests/FooIT.kt", False),
    ("src/main/java/CAFÉ.java", "Tests/CAFÉIT.java", False),
    ("src/main/java/EX.java", "Tests/EXIT.java", False),
])
def test_new_jvm_naming_conventions_respect_suffix_constraints(source, test, expected):
    from aletheore.tests_for import _matches_naming_convention

    assert _matches_naming_convention(source, test) is expected


@pytest.mark.parametrize("path", [
    "src/foo_test.cc",  # GoogleTest's usual name
    "src/foo_unittest.cc",  # Chromium's
    "src/test_foo.cpp",
    "src/foo_tests.cpp",
    "src/foo_test.c",
    "src/foo_test.cxx",
])
def test_c_and_cpp_test_files_are_recognised(path):
    from aletheore.tests_for import _is_test_path

    assert _is_test_path(path) is True


@pytest.mark.parametrize("path", [
    "src/contest.cc",  # ends in "test" without the separator
    "src/testing.h",  # a header, and "testing" is not "test_"
    "src/foo_test.h",  # a header is never collected
    "src/latest.cpp",
])
def test_c_and_cpp_names_that_only_contain_test_are_not(path):
    from aletheore.tests_for import _is_test_path

    assert _is_test_path(path) is False


def test_a_unittest_file_is_a_naming_match_for_its_source():
    from aletheore.tests_for import _matches_naming_convention

    assert _matches_naming_convention("src/foo.cc", "src/foo_unittest.cc") is True


@pytest.mark.parametrize("source, test, expected", [
    ("src/foo.cc", "src/foo_unittests.cc", True),
    ("src/foo.h", "src/foo_test.cc", True),
    ("src/foo.c", "src/test_foo.cpp", True),
    ("src/foo.py", "src/foo_test.cc", False),
    ("src/foo.py", "src/test_foo.cpp", False),
    ("src/foo.cc", "src/foo_test.py", False),
])
def test_c_and_cpp_naming_matches_stay_inside_the_language(source, test, expected):
    from aletheore.tests_for import _matches_naming_convention

    assert _matches_naming_convention(source, test) is expected


def test_files_changed_since_scan_treats_naive_scanned_at_as_utc(tmp_path):
    import os
    from datetime import datetime, timezone
    from aletheore.tests_for import _files_changed_since_scan

    f = tmp_path / "a.py"
    f.write_text("x = 1\n", encoding="utf-8")
    ts = datetime(2026, 1, 2, 12, 0, 0, tzinfo=timezone.utc).timestamp()
    os.utime(f, (ts, ts))
    assert _files_changed_since_scan(tmp_path, ["a.py"], "2026-01-02T12:00:00") == []
    assert _files_changed_since_scan(tmp_path, ["a.py"], "2026-01-02T11:59:59") == ["a.py"]
