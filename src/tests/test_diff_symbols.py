import subprocess
from pathlib import Path

import pytest

from aletheore.diff_symbols import DiffError, FileChange, Hunk, git_changes, git_diff_text, parse_unified_diff

MODIFIED = """diff --git a/app/a.py b/app/a.py
index 111..222 100644
--- a/app/a.py
+++ b/app/a.py
@@ -10,2 +10,3 @@ def f():
-x
-y
+x1
+y1
+z1
@@ -20 +21 @@
-a
+b
@@ -30,0 +32,2 @@
+new1
+new2
"""

ADDED = """diff --git a/new.py b/new.py
new file mode 100644
index 0000000..333
--- /dev/null
+++ b/new.py
@@ -0,0 +1,3 @@
+a
+b
+c
"""

DELETED = """diff --git a/old.py b/old.py
deleted file mode 100644
index 444..0000000
--- a/old.py
+++ /dev/null
@@ -1,3 +0,0 @@
-a
-b
-c
"""

RENAMED = """diff --git a/x.py b/y.py
similarity index 90%
rename from x.py
rename to y.py
index 555..666 100644
--- a/x.py
+++ b/y.py
@@ -2 +2 @@
-old
+new
"""

PURE_RENAME = """diff --git a/p.py b/q.py
similarity index 100%
rename from p.py
rename to q.py
"""

BINARY_AND_MODE = """diff --git a/logo.png b/logo.png
index 1..2 100644
Binary files a/logo.png and b/logo.png differ
diff --git a/run.sh b/run.sh
old mode 100644
new mode 100755
"""

SPACES = """diff --git a/my app/x.py b/my app/x.py
index 1..2 100644
--- a/my app/x.py\t
+++ b/my app/x.py\t
@@ -1 +1 @@
-a
+b
"""


def test_modified_file_hunks():
    [change] = parse_unified_diff(MODIFIED)

    assert (change.path, change.old_path, change.status) == ("app/a.py", "app/a.py", "modified")
    assert change.hunks == [Hunk(10, 2, 10, 3), Hunk(20, 1, 21, 1), Hunk(30, 0, 32, 2)]  # no count means 1; ,0 is a pure insertion


def test_added_deleted_and_renamed_files():
    [added] = parse_unified_diff(ADDED)
    [deleted] = parse_unified_diff(DELETED)
    [renamed] = parse_unified_diff(RENAMED)

    assert (added.path, added.old_path, added.status, added.hunks) == ("new.py", None, "added", [Hunk(0, 0, 1, 3)])
    assert (deleted.path, deleted.old_path, deleted.status, deleted.hunks) == ("old.py", "old.py", "deleted", [Hunk(1, 3, 0, 0)])
    assert (renamed.path, renamed.old_path, renamed.status, renamed.hunks) == ("y.py", "x.py", "renamed", [Hunk(2, 1, 2, 1)])


def test_a_rename_with_no_edits_is_kept_with_no_hunks():
    [change] = parse_unified_diff(PURE_RENAME)

    assert (change.path, change.old_path, change.status, change.hunks) == ("q.py", "p.py", "renamed", [])


def test_a_rename_between_directories_named_a_and_b_keeps_both():
    # Real git output for `git mv a/x.py b/x.py`: rename from/to carry no a/ b/ prefix,
    # so those are the directories the file moved between, not prefixes to strip.
    diff = ("diff --git a/a/x.py b/b/x.py\nsimilarity index 100%\n"
            "rename from a/x.py\nrename to b/x.py\n")

    [change] = parse_unified_diff(diff)

    assert (change.path, change.old_path, change.status) == ("b/x.py", "a/x.py", "renamed")


def test_a_rename_with_edits_between_directories_named_a_and_b_keeps_both():
    # Below 100% similarity the ---/+++ lines follow; they must not overwrite
    # the rename paths (their a/a/x.py strips to a/x.py only by accident here).
    diff = ("diff --git a/a/x.py b/b/x.py\nsimilarity index 90%\n"
            "rename from a/x.py\nrename to b/x.py\n"
            "--- a/a/x.py\n+++ b/b/x.py\n@@ -2 +2 @@\n-old\n+new\n")

    [change] = parse_unified_diff(diff)

    assert (change.path, change.old_path, change.status, change.hunks) == ("b/x.py", "a/x.py", "renamed", [Hunk(2, 1, 2, 1)])


def test_a_quoted_rename_path_is_unquoted_without_stripping_a_or_b():
    diff = ('diff --git "a/a/sp\\303\\251.py" "b/b/sp\\303\\251.py"\nsimilarity index 100%\n'
            'rename from "a/sp\\303\\251.py"\nrename to "b/sp\\303\\251.py"\n')

    [change] = parse_unified_diff(diff)

    assert (change.path, change.old_path, change.status) == ("b/spé.py", "a/spé.py", "renamed")


def test_a_rename_path_ending_in_a_space_keeps_it():
    # Git does not pad rename lines, so a trailing space is part of the name.
    diff = ("diff --git a/a/x.py b/b/x.py \nsimilarity index 100%\n"
            "rename from a/x.py\nrename to b/x.py \n")

    [change] = parse_unified_diff(diff)

    assert (change.path, change.old_path, change.status) == ("b/x.py ", "a/x.py", "renamed")


def test_no_prefix_diff_preserves_directories_named_a_and_b():
    diff = (
        "diff --git a/x.py a/x.py\nindex 111..222 100644\n"
        "--- a/x.py\n+++ a/x.py\n@@ -1 +1 @@\n-old\n+new\n"
        "diff --git b/y.py b/y.py\nindex 111..222 100644\n"
        "--- b/y.py\t\n+++ b/y.py\t\n@@ -2 +2 @@\n-a\n+b\n"
        "diff --git a/new.py a/new.py\nnew file mode 100644\nindex 0000000..333\n"
        "--- /dev/null\n+++ a/new.py\n@@ -0,0 +1 @@\n+hi\n"
        "diff --git b/old.py b/old.py\ndeleted file mode 100644\nindex 333..0000000\n"
        "--- b/old.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-bye\n"
        "diff --git a/empty.py a/empty.py\nnew file mode 100644\nindex 0000000..e69de29\n"
    )

    changes = parse_unified_diff(diff)

    assert [(c.path, c.old_path, c.status, c.hunks) for c in changes] == [
        ("a/x.py", "a/x.py", "modified", [Hunk(1, 1, 1, 1)]),
        ("b/y.py", "b/y.py", "modified", [Hunk(2, 1, 2, 1)]),
        ("a/new.py", None, "added", [Hunk(0, 0, 1, 1)]),
        ("b/old.py", "b/old.py", "deleted", [Hunk(1, 1, 0, 0)]),
        ("a/empty.py", None, "added", []),
    ]


def test_no_prefix_rename_with_edit_between_a_and_b_preserves_paths():
    diff = (
        "diff --git a/x.py b/y.py\nsimilarity index 80%\n"
        "rename from a/x.py\nrename to b/y.py\nindex 111..222 100644\n"
        "--- a/x.py\n+++ b/y.py\n@@ -1 +1 @@\n-old\n+new\n"
    )

    [change] = parse_unified_diff(diff)

    assert (change.path, change.old_path, change.status, change.hunks) == (
        "b/y.py",
        "a/x.py",
        "renamed",
        [Hunk(1, 1, 1, 1)],
    )


def test_binary_and_mode_only_changes_are_skipped():
    assert parse_unified_diff(BINARY_AND_MODE) == []


def test_paths_with_spaces_are_kept_whole():
    [change] = parse_unified_diff(SPACES)

    assert change.path == "my app/x.py"


def test_a_quoted_path_is_decoded_in_one_pass_not_twice():
    diff = ('diff --git "a/we\\\\tird.py" "b/we\\\\tird.py"\nindex 1..2 100644\n--- "a/we\\\\tird.py"\n+++ "b/we\\\\tird.py"\n'
            "@@ -1 +1 @@\n-a\n+b\n")
    [change] = parse_unified_diff(diff)

    assert change.path == "we\\tird.py"  # a literal backslash then t, not a tab


def test_a_quoted_path_with_octal_escapes_is_decoded_as_utf8():
    diff = ('diff --git "a/caf\\303\\251.py" "b/caf\\303\\251.py"\nindex 1..2 100644\n--- "a/caf\\303\\251.py"\n+++ "b/caf\\303\\251.py"\n'
            "@@ -1 +1 @@\n-a\n+b\n")

    assert [c.path for c in parse_unified_diff(diff)] == ["café.py"]


def test_empty_diff_gives_no_changes():
    assert parse_unified_diff("") == []
    assert parse_unified_diff("\n\n") == []


def test_several_files_in_one_diff():
    changes = parse_unified_diff(MODIFIED + ADDED + DELETED)

    assert [c.path for c in changes] == ["app/a.py", "new.py", "old.py"]


# ---- against a real repository ----

def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", *args],
                          capture_output=True, text=True, encoding="utf-8", check=True).stdout


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q")
    (tmp_path / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "one")
    return tmp_path


def test_git_diff_text_against_head_sees_working_tree_and_index_edits(repo):
    (repo / "a.py").write_text("def f():\n    return 2\n", encoding="utf-8")

    changes = parse_unified_diff(git_diff_text(repo, None))

    assert [(c.path, c.hunks) for c in changes] == [("a.py", [Hunk(2, 1, 2, 1)])]


def test_git_diff_text_preserves_a_dir_when_diff_noprefix_is_enabled(repo):
    (repo / "a").mkdir()
    (repo / "a" / "x.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "a/x.py")
    _git(repo, "commit", "-q", "-m", "add a/x.py")
    _git(repo, "config", "diff.noprefix", "true")
    (repo / "a" / "x.py").write_text("x = 2\n", encoding="utf-8")

    changes = git_changes(repo, None)

    assert [(c.path, c.old_path, c.status, c.hunks) for c in changes] == [
        ("a/x.py", "a/x.py", "modified", [Hunk(1, 1, 1, 1)])
    ]


def test_git_diff_text_against_a_base_compares_base_to_head_and_ignores_the_working_tree(repo):
    base = _git(repo, "rev-parse", "HEAD").strip()
    (repo / "a.py").write_text("def f():\n    return 2\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "two")
    (repo / "a.py").write_text("def f():\n    return 3\n", encoding="utf-8")  # uncommitted, must not appear

    text = git_diff_text(repo, base)

    assert "+    return 2" in text and "return 3" not in text


def test_non_ascii_paths_are_not_quoted(repo):
    (repo / "dé.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "-A")

    [change] = [c for c in git_changes(repo, None) if c.path != "a.py"]

    assert change.path == "dé.py"


def test_untracked_files_are_reported_as_added_when_diffing_the_working_tree(repo):
    (repo / "b.py").write_text("x = 1\n", encoding="utf-8")

    changes = git_changes(repo, None)

    assert [(c.path, c.status, c.hunks) for c in changes] == [("b.py", "added", [])]


def test_untracked_files_are_not_added_when_diffing_against_a_base(repo):
    (repo / "b.py").write_text("x = 1\n", encoding="utf-8")

    assert git_changes(repo, "HEAD") == []


@pytest.mark.parametrize("ref", ["--output=x", "-1", "a b", "", "abc\x00def"])
def test_a_ref_that_looks_like_an_option_is_refused(repo, ref):
    with pytest.raises(DiffError):
        git_diff_text(repo, ref)


def test_unknown_ref_raises_diff_error_with_gits_message(repo):
    with pytest.raises(DiffError, match="nosuchref"):
        git_diff_text(repo, "nosuchref")


def test_not_a_git_repo_raises_diff_error(tmp_path):
    with pytest.raises(DiffError):
        git_diff_text(tmp_path, None)


def test_parse_unified_diff_unquotes_c_escaped_header_for_empty_added_or_deleted_file():
    added = (
        'diff --git "a/caf\\303\\251.py" "b/caf\\303\\251.py"\n'
        "new file mode 100644\n"
        "index 0000000..e69de29\n"
    )
    deleted = (
        'diff --git "a/dir \\"q\\"/caf\\303\\251.py" "b/dir \\"q\\"/caf\\303\\251.py"\n'
        "deleted file mode 100644\n"
        "index e69de29..0000000\n"
    )
    assert [(c.path, c.old_path, c.status, c.hunks) for c in parse_unified_diff(added)] == [
        ("café.py", None, "added", [])
    ]
    assert [(c.path, c.old_path, c.status, c.hunks) for c in parse_unified_diff(deleted)] == [
        ('dir "q"/café.py', 'dir "q"/café.py', "deleted", [])
    ]
