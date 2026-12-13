"""Fix-commit labels for the risk calibration. Run: pytest benchmarks/change-impact/test_calibration_labels.py"""
import subprocess  # nosec B404 - test helper running git with literal arguments
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from calibration import is_fix_message, later_fix_in_file, later_fix_in_function, later_fix_of_change, later_revert  # noqa: E402

DAY = 86400


def _git(repo, *args, env=None):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", *args],  # nosec B603 B607 - literal git arguments in a throwaway test repo
                          capture_output=True, text=True, encoding="utf-8", check=True, env=env).stdout.strip()


def _commit(repo, message, day):
    stamp = f"{1_700_000_000 + day * DAY} +0000"
    import os

    env = {**os.environ, "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message, env=env)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q")
    (tmp_path / "a.py").write_text("def alpha():\n    return 1\n\n\ndef beta():\n    return 2\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("def gamma():\n    return 3\n", encoding="utf-8")
    first = _commit(tmp_path, "add files", 0)
    return tmp_path, first


@pytest.mark.parametrize("message,expected", [
    ("fix: handle empty input", True), ("Fixes #123", True), ("bugfix for the parser", True), ("Fix crash on startup", True),
    ("Revert \"add cache\"", True), ("regression in routing", True), ("add a prefix helper", False), ("refactor the fixture loader", False),
    ("update docs", False), ("hotfix release", True), ("prefix", False),
])
def test_is_fix_message_matches_whole_words_only(message, expected):
    assert is_fix_message(message) is expected


def test_a_later_fix_commit_touching_the_file_inside_the_window_is_found(repo):
    path, first = repo
    (path / "a.py").write_text((path / "a.py").read_text().replace("return 1", "return 10"), encoding="utf-8")
    _commit(path, "fix: wrong value", 30)
    head = _git(path, "rev-parse", "HEAD")

    assert later_fix_in_file(path, first, head, "a.py", window_days=180) is True


def test_a_fix_that_touches_a_different_file_does_not_count(repo):
    path, first = repo
    (path / "b.py").write_text("def gamma():\n    return 30\n", encoding="utf-8")
    _commit(path, "fix: gamma", 30)

    assert later_fix_in_file(path, first, _git(path, "rev-parse", "HEAD"), "a.py", window_days=180) is False


def test_a_fix_after_the_window_does_not_count_and_a_non_fix_commit_does_not_count(repo):
    path, first = repo
    (path / "a.py").write_text((path / "a.py").read_text().replace("return 1", "return 10"), encoding="utf-8")
    _commit(path, "add a feature", 10)                      # touches the file, not a fix
    (path / "a.py").write_text((path / "a.py").read_text().replace("return 10", "return 11"), encoding="utf-8")
    _commit(path, "fix: late", 400)                          # a fix, but a year later
    head = _git(path, "rev-parse", "HEAD")

    assert later_fix_in_file(path, first, head, "a.py", window_days=180) is False


def test_the_seed_commit_itself_is_never_its_own_later_fix(repo):
    path, first = repo
    (path / "a.py").write_text((path / "a.py").read_text().replace("return 1", "return 10"), encoding="utf-8")
    fix_itself = _commit(path, "fix: this is the commit under test", 5)

    assert later_fix_in_file(path, fix_itself, fix_itself, "a.py", window_days=180) is False


def test_a_later_fix_to_one_function_does_not_label_a_change_to_another_function(repo):
    path, first = repo
    (path / "a.py").write_text((path / "a.py").read_text().replace("return 2", "return 20"), encoding="utf-8")  # beta
    _commit(path, "fix: beta was wrong", 20)
    head = _git(path, "rev-parse", "HEAD")

    assert later_fix_in_function(path, first, head, "a.py", ["beta"], window_days=180) is True
    assert later_fix_in_function(path, first, head, "a.py", ["alpha"], window_days=180) is False


def test_a_function_git_cannot_find_is_unknown_not_false(repo):
    path, first = repo
    (path / "a.py").write_text((path / "a.py").read_text().replace("return 2", "return 20"), encoding="utf-8")
    _commit(path, "fix: beta", 20)

    assert later_fix_in_function(path, first, _git(path, "rev-parse", "HEAD"), "a.py", ["no_such_function"], window_days=180) is None


# ---- fixes traced to the change, and reverts ----

def _dated(day):
    import os

    stamp = f"{1_700_000_000 + day * DAY} +0000"
    return {**os.environ, "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}


def _edit(path, name, old, new):
    (path / name).write_text((path / name).read_text().replace(old, new), encoding="utf-8")


def test_a_fix_that_rewrites_lines_the_change_introduced_is_traced_to_it(repo):
    path, _ = repo
    _edit(path, "a.py", "return 1", "return 10")
    change = _commit(path, "tweak alpha", 10)
    _edit(path, "a.py", "return 10", "return 11")
    _commit(path, "fix alpha result", 20)

    assert later_fix_of_change(path, change, "HEAD", "a.py", window_days=180) is True


def test_a_fix_to_other_lines_of_the_same_file_is_not_traced_to_the_change(repo):
    path, _ = repo
    _edit(path, "a.py", "return 1", "return 10")
    change = _commit(path, "tweak alpha", 10)
    _edit(path, "a.py", "return 2", "return 22")
    _commit(path, "fix beta", 20)

    assert later_fix_in_file(path, change, "HEAD", "a.py", window_days=180) is True  # the coarse label says yes
    assert later_fix_of_change(path, change, "HEAD", "a.py", window_days=180) is False


def test_a_traced_fix_outside_the_window_or_without_a_fix_message_does_not_count(repo):
    path, _ = repo
    _edit(path, "a.py", "return 1", "return 10")
    change = _commit(path, "tweak alpha", 10)
    _edit(path, "a.py", "return 10", "return 11")
    _commit(path, "rework alpha", 20)
    assert later_fix_of_change(path, change, "HEAD", "a.py", window_days=180) is False
    _edit(path, "a.py", "return 11", "return 12")
    _commit(path, "fix alpha again", 400)
    assert later_fix_of_change(path, change, "HEAD", "a.py", window_days=180) is False


def test_a_commit_that_reverts_the_change_inside_the_window_is_found(repo):
    path, _ = repo
    _edit(path, "b.py", "return 3", "return 30")
    change = _commit(path, "tweak gamma", 10)
    _git(path, "revert", "--no-edit", change, env=_dated(20))

    assert later_revert(path, change, "HEAD", window_days=5) is False  # outside a short window
    assert later_revert(path, change, "HEAD", window_days=180) is True


def test_no_revert_or_a_revert_of_another_commit_is_not_a_revert_of_this_one(repo):
    path, first = repo
    _edit(path, "b.py", "return 3", "return 30")
    change = _commit(path, "tweak gamma", 10)
    _edit(path, "a.py", "return 1", "return 5")
    other = _commit(path, "tweak alpha", 12)
    _git(path, "revert", "--no-edit", other, env=_dated(20))

    assert later_revert(path, change, "HEAD", window_days=180) is False


# ---- file risk from git alone ----

def test_file_risk_at_a_commit_ranks_the_busier_file_higher_and_ignores_later_history(repo):
    from label_study import file_risk_at

    path, _ = repo
    for day in (1, 2, 3):
        _edit(path, "a.py", "return 1" if day == 1 else f"return {day - 1}0", f"return {day}0")
        _commit(path, f"tweak {day}", day)
    head = _git(path, "rev-parse", "HEAD")
    before = file_risk_at(path, head)
    for day in (4, 5, 6):
        _edit(path, "b.py", "return 3" if day == 4 else f"return {day - 1}0", f"return {day}0")
        _commit(path, f"later {day}", day)

    assert before["a.py"] > before["b.py"]
    assert file_risk_at(path, head) == before  # b.py's later churn is invisible at `head`


def test_a_tests_directory_counts_as_a_test_whatever_the_file_name():
    from label_study import _is_test

    assert _is_test("tests/helpers/bar.py") and _is_test("pkg/tests/foo.py") and _is_test("test/x.js") and _is_test("a/b_test.go")
    assert not _is_test("src/contest.py") and not _is_test("src/latest/app.py")


def test_file_risk_at_keeps_files_with_non_ascii_names(repo):
    from label_study import file_risk_at

    path, _ = repo
    (path / "café.py").write_text("x = 1\n" * 40, encoding="utf-8")
    _commit(path, "add a non-ascii name", 1)

    assert "café.py" in file_risk_at(path, "HEAD")
