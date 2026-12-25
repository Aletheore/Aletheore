import subprocess

import pytest

from aletheore.decisions import find_decisions


def _git(repo, *args, date=None):
    env = None
    if date:
        import os
        env = {**os.environ, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t.invalid", "-c", "commit.gpgsign=false", *args],
                   cwd=repo, check=True, capture_output=True, env=env)


def _commit(repo, message, files, date="2026-01-01T00:00:00Z"):
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", message, date=date)


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q")
    return tmp_path


def _by_source(result, source):
    return [d for d in result["decisions"] if d["source"] == source]


def test_an_adr_that_names_the_file_is_linked_by_mention(repo):
    _commit(repo, "add", {"src/db.py": "x = 1\n", "docs/adr/001-db.md": "# Use SQLite\n\nAffects src/db.py.\n"})
    (found,) = _by_source(find_decisions(repo, "src/db.py"), "adr")
    assert (found["title"], found["link"]) == ("Use SQLite", "mentioned")


def test_an_adr_without_paths_is_linked_to_the_files_of_its_commit(repo):
    _commit(repo, "add", {"src/db.py": "x = 1\n", "docs/adr/001-db.md": "# Use SQLite\n"})
    (found,) = _by_source(find_decisions(repo, "src/db.py"), "adr")
    assert found["link"] == "same_commit"


def test_an_adr_added_alone_is_linked_by_co_change(repo):
    _commit(repo, "add adr", {"docs/adr/001-db.md": "# Use SQLite\n"})
    _commit(repo, "wire it", {"src/db.py": "x = 1\n", "docs/adr/001-db.md": "# Use SQLite\n\nDone.\n"})
    (found,) = _by_source(find_decisions(repo, "src/db.py"), "adr")
    assert found["link"] == "co_change"


def test_a_commit_that_states_a_reason_is_a_decision(repo):
    _commit(repo, "use a list instead of a set because order matters", {"a.py": "x = []\n"})
    _commit(repo, "rename a variable", {"a.py": "y = []\n"})
    (found,) = _by_source(find_decisions(repo, "a.py"), "commit")
    assert found["title"].startswith("use a list instead of a set")


def test_why_and_decision_comments_are_decisions_and_other_comments_are_not(repo):
    _commit(repo, "add", {"a.py": "# WHY: the API is rate limited\nx = 1\n# just a note\n# DECISION: no cache\n"})
    titles = [d["title"] for d in _by_source(find_decisions(repo, "a.py"), "comment")]
    assert titles == ["WHY: the API is rate limited", "DECISION: no cache"]


def test_a_decision_is_possibly_stale_after_many_later_changes(repo):
    _commit(repo, "cap retries because the API bans clients", {"a.py": "0\n"})
    for i in range(1, 11):
        _commit(repo, f"edit {i}", {"a.py": f"{i}\n"}, date="2026-02-01T00:00:00Z")
    (found,) = _by_source(find_decisions(repo, "a.py"), "commit")
    assert found["possibly_stale"] is True
    assert found["changes_since"] == 10


def test_a_fresh_decision_is_not_stale(repo):
    _commit(repo, "cap retries because the API bans clients", {"a.py": "0\n"})
    (found,) = _by_source(find_decisions(repo, "a.py"), "commit")
    assert (found["possibly_stale"], found["changes_since"]) == (False, 0)


def test_a_commit_touching_many_files_governs_none_of_them(repo):
    _commit(repo, "reformat everything because of the new style", {f"f{i}.py": "1\n" for i in range(30)})
    assert find_decisions(repo, "f1.py")["decisions"] == []


def test_a_path_outside_the_repository_is_refused(repo):
    with pytest.raises(ValueError):
        find_decisions(repo, "../etc/passwd")


def test_a_directory_without_git_still_reports_comments(tmp_path):
    (tmp_path / "a.py").write_text("# WHY: legacy clients\n")
    result = find_decisions(tmp_path, "a.py")
    assert [d["source"] for d in result["decisions"]] == ["comment"]
    assert result["git_history"] is False


def test_a_file_that_does_not_exist_is_an_error_not_an_empty_answer(repo):
    with pytest.raises(ValueError):
        find_decisions(repo, "no/such.py")
