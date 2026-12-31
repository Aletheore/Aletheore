"""`aletheore coverage-diff`: which added or changed lines did no test run."""
import json
import os
import subprocess

import pytest
from typer.testing import CliRunner

from aletheore.cli import app


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
                   check=True, capture_output=True)


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _lcov(repo, **files):
    """lcov(repo, **{path: {line: hits}})"""
    text = "".join(f"SF:{name}\n" + "".join(f"DA:{n},{h}\n" for n, h in lines.items()) + "end_of_record\n" for name, lines in files.items())
    _write(repo / "lcov.info", text)


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    _write(tmp_path / "pkg/a.py", "def f():\n    return 1\n")
    _write(tmp_path / ".gitignore", "lcov.info\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "one")
    return tmp_path


def _run(*args):
    return CliRunner().invoke(app, ["coverage-diff", *map(str, args)])


def _json(*args):
    result = _run(*args, "--json")
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


ADDED = "def f():\n    return 1\n\n# note\ndef g():\n    return 2\n"


def test_only_added_executable_lines_count(repo):
    _write(repo / "pkg/a.py", ADDED)
    _lcov(repo, **{"pkg/a.py": {1: 1, 2: 0, 5: 1, 6: 0}})     # line 2 is uncovered but did not change
    data = _json(repo)
    assert data["files"] == [{"path": "pkg/a.py", "covered_lines": [5], "uncovered_lines": [6]}]
    assert (data["covered"], data["total"], data["percent"]) == (1, 2, 50.0)


def test_an_explicit_jacoco_report_reaches_its_parser(repo):
    _write(repo / "pkg/a.py", ADDED)
    _write(repo / "jacoco.xml",
           '<!DOCTYPE report PUBLIC "-//JACOCO//DTD Report 1.1//EN" "report.dtd">'
           '<report><sourcefiles><sourcefile name="pkg/a.py">'
           '<line nr="5" ci="2" mi="0"/><line nr="6" ci="0" mi="1"/></sourcefile></sourcefiles></report>')
    data = _json(repo, "--coverage", "jacoco.xml")
    assert data["files"] == [{"path": "pkg/a.py", "covered_lines": [5], "uncovered_lines": [6]}]


def test_base_compares_commits_and_follows_a_rename(repo):
    before = "def f():\n    return 1\n\ndef h():\n    return 'long enough for git to see a rename'\n"
    _write(repo / "pkg/a.py", before)
    _git(repo, "commit", "-qam", "longer")
    _git(repo, "checkout", "-qb", "work")
    _git(repo, "mv", "pkg/a.py", "pkg/b.py")
    _write(repo / "pkg/b.py", before + "\ndef g():\n    return 2\n")
    _git(repo, "commit", "-qam", "two")
    _lcov(repo, **{"pkg/b.py": {1: 1, 2: 1, 4: 1, 5: 0, 7: 1, 8: 0}})
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "main"], capture_output=True, text=True).stdout.strip()
    assert _json(repo, "--base", base)["files"] == [{"path": "pkg/b.py", "covered_lines": [7], "uncovered_lines": [8]}]


def test_an_untracked_file_counts_in_full_and_a_file_the_report_lacks_is_named(repo):
    _write(repo / "pkg/new.py", "x = 1\n")
    _write(repo / "pkg/never_imported.py", "y = 1\n")
    _lcov(repo, **{"pkg/new.py": {1: 0}})
    data = _json(repo)
    assert data["files"] == [{"path": "pkg/new.py", "covered_lines": [], "uncovered_lines": [1]}]
    assert data["not_in_report"] == ["pkg/never_imported.py"]


def test_a_directory_below_the_repository_root_still_matches(repo):
    _write(repo / "pkg/a.py", ADDED)
    _write(repo / "pkg/lcov.info", "SF:a.py\nDA:6,0\nend_of_record\n")
    data = _json(repo / "pkg")
    assert data["files"] == [{"path": "a.py", "covered_lines": [], "uncovered_lines": [6]}]


def test_a_file_changed_after_the_report_is_flagged(repo):
    _write(repo / "pkg/a.py", ADDED)
    _lcov(repo, **{"pkg/a.py": {6: 1}})
    os.utime(repo / "lcov.info", (1, 1))
    assert _json(repo)["changed_after_report"] == ["pkg/a.py"]


@pytest.mark.parametrize("threshold,code", [("50", 0), ("51", 1)])
def test_fail_under(repo, threshold, code):
    _write(repo / "pkg/a.py", ADDED)
    _lcov(repo, **{"pkg/a.py": {5: 1, 6: 0}})
    assert _run(repo, "--fail-under", threshold).exit_code == code


def test_the_text_report_lists_uncovered_lines(repo):
    _write(repo / "pkg/a.py", ADDED)
    _lcov(repo, **{"pkg/a.py": {5: 0, 6: 0}})
    out = _run(repo).output
    assert "pkg/a.py: 5-6" in out and "0 of 2" in out


@pytest.mark.parametrize("args,needle", [([], "no coverage report"), (["--base", "nope", "--coverage", "lcov.info"], "nope")])
def test_errors_exit_2(repo, args, needle):
    if args:
        _lcov(repo, **{"pkg/a.py": {1: 1}})
    result = _run(repo, *args)
    assert result.exit_code == 2 and needle in result.output.lower()


def test_base_refuses_a_file_with_uncommitted_edits(repo):
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    _write(repo / "pkg/a.py", ADDED)
    _git(repo, "commit", "-qam", "two")
    _write(repo / "pkg/a.py", "x = 0\n" + ADDED)
    _lcov(repo, **{"pkg/a.py": {6: 1, 7: 0}})
    result = _run(repo, "--base", base)
    assert result.exit_code == 2 and "uncommitted" in result.output and "pkg/a.py" in result.output


def test_fail_under_uses_the_exact_percentage(repo):
    _write(repo / "pkg/new.py", "a = 1\nb = 2\nc = 3\n")
    _lcov(repo, **{"pkg/new.py": {1: 1, 2: 1, 3: 0}})
    assert _run(repo, "--fail-under", "66.67").exit_code == 1


@pytest.mark.parametrize("setting", [("diff.relative", "true"), ("diff.interHunkContext", "3")])
def test_user_git_settings_do_not_change_the_lines(repo, setting):
    _write(repo / "pkg/a.py", "a = 1\nb = 2\nc = 3\n")
    _git(repo, "commit", "-qam", "three")
    _git(repo, "config", *setting)
    _write(repo / "pkg/a.py", "a = 10\nb = 2\nc = 30\n")
    _write(repo / "pkg/lcov.info", "SF:a.py\nDA:1,0\nDA:2,1\nDA:3,0\nend_of_record\n")
    data = _json(repo / "pkg")
    assert (data["covered"], data["total"]) == (0, 2)


def test_a_report_in_a_subdirectory_is_not_listed_as_a_changed_file(repo):
    _write(repo / "coverage/report.info", "SF:pkg/a.py\nDA:1,1\nend_of_record\n")   # not git-ignored
    assert _json(repo, "--coverage", "coverage/report.info")["not_in_report"] == []


def test_an_edit_after_the_report_is_flagged_even_with_no_measured_line(repo):
    _lcov(repo, **{"pkg/a.py": {1: 1, 2: 1}})
    os.utime(repo / "lcov.info", (1, 1))
    _write(repo / "pkg/a.py", "def f():\n    return 1\nx = 1\n")
    assert _json(repo)["changed_after_report"] == ["pkg/a.py"]


def test_untracked_paths_stay_relative_to_the_directory_for_other_callers(repo):
    from aletheore.diff_symbols import git_changes

    _write(repo / "pkg/new.py", "x = 1\n")
    assert [c.path for c in git_changes(repo / "pkg", None)] == ["new.py"]


def test_patch_coverage_tolerates_source_stat_oserror(repo, monkeypatch):
    from pathlib import Path
    from aletheore.coverage_reports import CoverageFile, CoverageReport
    from aletheore.diff_symbols import FileChange, Hunk
    from aletheore.patch_coverage import patch_coverage

    report_path = repo / "coverage.json"
    report_path.write_text("{}", encoding="utf-8")
    target = repo / "pkg/a.py"
    _write(target, "x = 1\n")
    orig_stat = Path.stat

    def fake_stat(self, *args, **kwargs):
        if self == target:
            raise OSError("vanished")
        return orig_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", fake_stat)
    report = CoverageReport(format="coverage.py-json", files=(CoverageFile("pkg/a.py", (1,), ()),))
    changes = [FileChange("pkg/a.py", None, "modified", [Hunk(1, 1, 1, 1)])]
    out = patch_coverage(repo, report, report_path, changes)
    assert out["changed_after_report"] == []
