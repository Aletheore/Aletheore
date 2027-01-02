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


def test_a_markdown_bullet_is_not_a_comment_but_a_block_comment_line_is(repo):
    _commit(repo, "add", {"notes.md": "* NOTE: cache is cold\n", "a.c": "/*\n * WHY: the clock can jump\n */\n"})
    assert find_decisions(repo, "notes.md")["decisions"] == []
    assert [d["title"] for d in find_decisions(repo, "a.c")["decisions"]] == ["WHY: the clock can jump"]


def test_a_control_character_in_a_commit_message_does_not_break_the_report(repo):
    _commit(repo, "odd \x01 message because \x02 reasons", {"a.py": "1\n"})
    _commit(repo, "plain", {"a.py": "2\n"})
    (found,) = _by_source(find_decisions(repo, "a.py"), "commit")
    assert found["changes_since"] == 1


def test_later_changes_in_the_same_second_are_counted(repo):
    _commit(repo, "cap retries because the API bans clients", {"a.py": "0\n"})
    for i in range(1, 11):
        _commit(repo, f"edit {i}", {"a.py": f"{i}\n"})
    (found,) = _by_source(find_decisions(repo, "a.py"), "commit")
    assert (found["changes_since"], found["possibly_stale"]) == (10, True)


def test_a_change_made_inside_a_merge_counts(repo):
    _commit(repo, "cap retries because the API bans clients", {"a.py": "0\n"})
    _git(repo, "checkout", "-qb", "side")
    _commit(repo, "side", {"b.py": "1\n"})
    _git(repo, "checkout", "-q", "-")
    _git(repo, "merge", "--no-ff", "--no-commit", "side")
    _commit(repo, "merge side", {"a.py": "1\n"})
    (found,) = _by_source(find_decisions(repo, "a.py"), "commit")
    assert found["changes_since"] == 1


def test_an_adr_is_dated_from_the_commit_that_added_it(repo, monkeypatch):
    from aletheore import decisions

    _commit(repo, "add", {"src/db.py": "1\n", "docs/adr/001-db.md": "# Use SQLite\n"}, date="2025-01-01T00:00:00Z")
    _commit(repo, "edit adr", {"docs/adr/001-db.md": "# Use SQLite\n\nMore.\n"}, date="2026-01-01T00:00:00Z")
    monkeypatch.setattr(decisions, "_MAX_COMMITS", 1)
    (found,) = _by_source(find_decisions(repo, "src/db.py"), "adr")
    assert (found["date"], found["link"]) == ("2025-01-01", "same_commit")


def test_a_form_feed_does_not_shift_comment_lines(repo):
    _commit(repo, "add", {"a.py": "x = 1\n\f\n# WHY: order matters\n"})
    (found,) = _by_source(find_decisions(repo, "a.py"), "comment")
    assert found["evidence"] == "a.py:3" and found["date"] == "2026-01-01"


def test_blame_runs_once_however_many_comments_there_are(repo, monkeypatch):
    from aletheore import decisions

    _commit(repo, "add", {"a.py": "".join(f"# NOTE: number {i}\n" for i in range(20))})
    calls, real = [], decisions._git
    monkeypatch.setattr(decisions, "_git", lambda r, *a: (calls.append(a[0]), real(r, *a))[1])
    assert len(find_decisions(repo, "a.py")["decisions"]) == 20
    assert calls.count("blame") == 1


def test_a_shallow_clone_says_so_and_does_not_date_the_boundary(repo, tmp_path_factory):
    _commit(repo, "add", {"a.py": "# WHY: legacy clients\n"}, date="2025-01-01T00:00:00Z")
    _commit(repo, "later", {"b.py": "1\n"})
    clone = tmp_path_factory.mktemp("clone") / "c"
    _git(repo, "clone", "-q", "--depth", "1", f"file://{repo}", str(clone))
    result = find_decisions(clone, "a.py")
    assert result["history_shallow"] is True
    (found,) = result["decisions"]
    assert (found["date"], found["changes_since"]) == (None, None)


def test_skipped_adr_documents_are_reported(repo):
    (repo / "docs/adr").mkdir(parents=True)
    (repo / "docs/adr/001-bad.md").write_bytes(b"\xff\xfe\x00bad")
    _commit(repo, "add", {"a.py": "1\n"})
    assert find_decisions(repo, "a.py")["adr_documents_skipped"] == [{"path": "docs/adr/001-bad.md", "reason": "unreadable"}]


def test_history_and_changes_since_handle_malformed_git_output(repo, monkeypatch):
    from aletheore import decisions

    raw_log = "\x00\x00" + "a" * 40 + "\x00not-a-timestamp\x00msg\x00a.py\x00"
    monkeypatch.setattr(decisions, "_git", lambda r, *args: raw_log if args[0] == "log" else "not-a-count")
    assert [(c["sha"], c["time"]) for c in decisions._history(repo)] == [("a" * 40, 0)]
    assert decisions._changes_since(repo, "a" * 40, "a.py", {}) is None


def test_added_and_blame_handle_malformed_timestamps(repo, monkeypatch):
    from aletheore import decisions

    monkeypatch.setattr(decisions, "_git", lambda r, *args: "bad-line" if args[0] == "log" else ("a" * 40 + " 1 1 1\ncommitter-time not-int\n"))
    assert decisions._added(repo, "a.py") is None
    assert decisions._blame(repo, "a.py", False) == {}
