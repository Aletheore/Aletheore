import subprocess
from pathlib import Path

from aletheore.air_schema import validate_evidence
from aletheore.evidence import is_evidence_version_compatible, scan_repository
from aletheore.scan_state import scan_state
from tests.air_fixtures import minimal_air_evidence


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", *args],
                          capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()


def _repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    (tmp_path / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "one")
    return tmp_path


def test_commit_and_clean_in_a_fresh_repo(tmp_path):
    repo = _repo(tmp_path)

    assert scan_state(repo) == {"commit": _git(repo, "rev-parse", "HEAD"), "dirty": False}


def test_dirty_after_an_edit(tmp_path):
    repo = _repo(tmp_path)
    (repo / "a.py").write_text("def f():\n    return 2\n", encoding="utf-8")

    assert scan_state(repo)["dirty"] is True


def test_dirty_after_an_untracked_source_file(tmp_path):
    repo = _repo(tmp_path)
    (repo / "b.py").write_text("x = 1\n", encoding="utf-8")

    assert scan_state(repo)["dirty"] is True


def test_aletheore_directory_alone_is_not_dirty(tmp_path):
    repo = _repo(tmp_path)
    (repo / ".aletheore").mkdir()
    (repo / ".aletheore" / "air.json").write_text("{}", encoding="utf-8")

    assert scan_state(repo)["dirty"] is False


def test_the_root_gitignore_alone_is_not_dirty(tmp_path):
    # a scan adds the .aletheore/ entry to it; that cannot change symbols or call edges
    repo = _repo(tmp_path)
    (repo / ".gitignore").write_text(".aletheore/\n", encoding="utf-8")

    assert scan_state(repo)["dirty"] is False


def test_not_a_git_repo_returns_none_values(tmp_path):
    assert scan_state(tmp_path) == {"commit": None, "dirty": None}


def test_a_repo_with_no_commits_returns_none_values(tmp_path):
    _git(tmp_path, "init", "-q")

    assert scan_state(tmp_path) == {"commit": None, "dirty": None}


def test_scan_repository_writes_scan_state(tmp_path):
    repo = _repo(tmp_path)

    evidence = scan_repository(repo, check_vulnerabilities=False, check_licenses=False, scan_git_history=False)

    assert evidence["scan_state"] == {"commit": _git(repo, "rev-parse", "HEAD"), "dirty": False}
    assert validate_evidence(evidence) == []


def test_evidence_without_scan_state_still_validates_and_the_previous_minor_is_readable():
    evidence = minimal_air_evidence()
    assert "scan_state" not in evidence

    assert validate_evidence(evidence) == []
    assert is_evidence_version_compatible("0.10.0")
    assert is_evidence_version_compatible("0.11.0")
