"""Fix-commit labels for the risk calibration. Run: pytest benchmarks/change-impact/test_calibration_labels.py"""
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from calibration import is_fix_message, later_fix_in_file, later_fix_in_function  # noqa: E402

DAY = 86400


def _git(repo, *args, env=None):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", *args],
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
