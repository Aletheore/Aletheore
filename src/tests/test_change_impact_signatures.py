import subprocess
from pathlib import Path

import pytest

from aletheore.change_impact import signature_changes
from aletheore.diff_symbols import FileChange, git_changes


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", *args],
                          capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()


def _write(repo: Path, rel: str, text: str) -> None:
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).write_text(text, encoding="utf-8")


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q")
    _write(tmp_path, "a.py", "def f(a):\n    return a\n\n\ndef g(x):\n    return x\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "one")
    return tmp_path


def _run(repo, base=None):
    return signature_changes(repo, git_changes(repo, base), base)


def test_an_added_required_parameter_is_reported(repo):
    _write(repo, "a.py", "def f(a, b):\n    return a\n\n\ndef g(x):\n    return x\n")

    changes, skipped = _run(repo)

    assert [(c["file"], c["function"], c["backward_compatible"]) for c in changes] == [("a.py", "f", False)]
    assert "b" in changes[0]["new_params"] and "b" not in changes[0]["old_params"]
    assert skipped == 0


def test_an_added_optional_parameter_is_not_reported(repo):
    _write(repo, "a.py", "def f(a, b=1):\n    return a\n\n\ndef g(x):\n    return x\n")

    assert _run(repo) == ([], 0)


def test_a_renamed_parameter_is_reported(repo):
    _write(repo, "a.py", "def f(a):\n    return a\n\n\ndef g(y):\n    return y\n")

    changes, _ = _run(repo)

    assert [c["function"] for c in changes] == ["g"]


def test_a_function_added_or_removed_is_not_a_signature_change(repo):
    _write(repo, "a.py", "def g(x):\n    return x\n\n\ndef h(z):\n    return z\n")  # f removed, h added

    assert _run(repo) == ([], 0)


def test_an_added_or_deleted_file_is_ignored_and_not_counted_as_a_failure(repo):
    _write(repo, "new.py", "def n(a):\n    return a\n")
    (repo / "a.py").unlink()

    assert _run(repo) == ([], 0)


def test_non_source_files_are_ignored(repo):
    _write(repo, "README.md", "# changed\n")
    _git(repo, "add", "README.md")

    assert _run(repo) == ([], 0)


def test_a_change_whose_old_version_cannot_be_read_is_counted_not_raised(repo):
    ghost = FileChange("a.py", "ghost.py", "renamed", [])  # ghost.py was never in HEAD

    assert signature_changes(repo, [ghost], None) == ([], 1)


def test_a_renamed_file_compares_old_and_new_under_one_name(repo):
    _git(repo, "mv", "a.py", "b.py")
    _write(repo, "b.py", "def f(a, b):\n    return a\n\n\ndef g(x):\n    return x\n")

    changes, _ = _run(repo)

    assert [(c["file"], c["function"]) for c in changes] == [("b.py", "f")]


def test_a_commit_range_compares_the_base_to_head_and_ignores_the_working_tree(repo):
    base = _git(repo, "rev-parse", "HEAD")
    _write(repo, "a.py", "def f(a, b):\n    return a\n\n\ndef g(x):\n    return x\n")
    _git(repo, "commit", "-qam", "two")
    _write(repo, "a.py", "def f(a, b, c):\n    return a\n\n\ndef g(x):\n    return x\n")  # uncommitted: must not count

    changes, _ = _run(repo, base)

    assert [(c["function"], "c" in c["new_params"]) for c in changes] == [("f", False)]


def test_go_signatures_are_compared_too(tmp_path):
    _git(tmp_path, "init", "-q")
    _write(tmp_path, "m.go", "package main\n\nfunc F(a int) int { return a }\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "one")
    _write(tmp_path, "m.go", "package main\n\nfunc F(a int, b int) int { return a }\n")

    changes, _ = signature_changes(tmp_path, git_changes(tmp_path, None), None)

    assert [(c["file"], c["function"]) for c in changes] == [("m.go", "F")]


def test_temporary_directories_are_cleaned_up(repo, monkeypatch):
    seen = []
    import aletheore.change_impact as module

    real = module.tempfile.TemporaryDirectory

    class Spy(real):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            seen.append(Path(self.name))

    monkeypatch.setattr(module.tempfile, "TemporaryDirectory", Spy)
    _write(repo, "a.py", "def f(a, b):\n    return a\n\n\ndef g(x):\n    return x\n")

    _run(repo)

    assert seen and not any(p.exists() for p in seen)
