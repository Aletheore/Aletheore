import subprocess

from aletheore.history import save_snapshot
from aletheore.map_changes import annotate_detail, changed_since_scan, previous_evidence


def module(path, funcs=(), imports=()):
    return {
        "path": path, "language": "python", "imports": list(imports), "imported_by": [],
        "symbols": {"functions": [{"name": n, "start_line": s, "end_line": e, "params": p} for n, s, e, p in funcs]},
    }


def scan(at, modules):
    return {"scanned_at": at, "repository": {"modules": modules, "dependency_graph": {"edges": []}}}


OLD = scan("2026-12-01T10:00:00+00:00", [
    module("app/a.py", [("run", 1, 5, "()"), ("stop", 7, 9, "()")]),
    module("app/b.py", [("helper", 1, 3, "()")]),
    module("app/gone.py", [("x", 1, 2, "()")]),
])
NEW = scan("2026-12-02T10:00:00+00:00", [
    module("app/a.py", [("run", 1, 5, "()"), ("stop", 7, 12, "()")]),      # stop grew: changed
    module("app/b.py", [("helper", 1, 3, "()")]),                         # untouched
    module("app/new.py", [("fresh", 1, 4, "()")]),                        # added
])


def test_added_modified_deleted_between_two_snapshots(tmp_path):
    result = changed_since_scan(tmp_path, NEW, OLD)
    assert result["files"] == {"app/a.py": "modified", "app/new.py": "added", "app/gone.py": "deleted"}
    assert result["source"] == "snapshot" and result["since"] == "2026-12-01T10:00:00+00:00"


def test_changed_functions_detected_by_name_and_size_not_by_line_shift(tmp_path):
    shifted = scan("2026-12-03T10:00:00+00:00", [
        module("app/a.py", [("run", 11, 15, "()"), ("stop", 17, 22, "()")]),  # everything moved down 10 lines
        module("app/b.py", [("helper", 1, 3, "()")]),
        module("app/new.py", [("fresh", 1, 4, "()")]),
    ])
    grew = changed_since_scan(tmp_path, NEW, OLD)
    assert grew["functions"] == {"app/a.py": ["stop"]}
    moved_only = changed_since_scan(tmp_path, shifted, NEW)
    assert moved_only["files"] == {"app/a.py": "modified"} and moved_only["functions"] == {}


def test_previous_evidence_skips_the_current_scan_and_picks_the_latest_older_one(tmp_path):
    save_snapshot(OLD, tmp_path)
    save_snapshot(NEW, tmp_path)
    assert previous_evidence(tmp_path, NEW)["scanned_at"] == OLD["scanned_at"]
    assert previous_evidence(tmp_path, OLD) is None


def test_no_previous_snapshot_and_no_git_returns_unavailable(tmp_path):
    result = changed_since_scan(tmp_path, NEW, None)
    assert "unavailable" in result and "files" not in result


def test_working_tree_fallback_lists_uncommitted_files_when_no_previous_scan(tmp_path):
    run = lambda *a: subprocess.run(a, cwd=tmp_path, check=True, capture_output=True)
    run("git", "init", "-q")
    run("git", "config", "user.email", "t@t.io"); run("git", "config", "user.name", "t")
    (tmp_path / "app").mkdir()
    (tmp_path / "app/a.py").write_text("x = 1\n")
    run("git", "add", "."); run("git", "commit", "-qm", "init")
    (tmp_path / "app/a.py").write_text("x = 2\n")
    (tmp_path / "app/new.py").write_text("y = 1\n")
    result = changed_since_scan(tmp_path, NEW, None)
    assert result["source"] == "working-tree"
    assert result["files"] == {"app/a.py": "modified", "app/new.py": "added"}


def test_annotate_detail_marks_files_and_functions():
    detail = {"files": [{"path": "app/a.py", "funcs": [{"name": "stop"}, {"name": "run"}]}, {"path": "app/b.py", "funcs": []}]}
    changes = {"files": {"app/a.py": "modified"}, "functions": {"app/a.py": ["stop"]}}
    annotate_detail(detail, changes)
    a, b = detail["files"]
    assert a["change"] == "modified" and [f.get("changed") for f in a["funcs"]] == [True, False]
    assert b["change"] is None


# ---------------------------------------------------------------- PR / branch overlay (Task 13)
import pytest

from aletheore.map_changes import OverlayError, overlay_for_diff


def _git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def pr_repo(tmp_path):
    repo = tmp_path / "r"
    (repo / "app/web").mkdir(parents=True)
    (repo / "app/db").mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t.io"); _git(repo, "config", "user.name", "t")
    (repo / "app/db/models.py").write_text("def load():\n    return 1\n\n\ndef save():\n    return 2\n")
    (repo / "app/web/views.py").write_text("from app.db import models\n\n\ndef index():\n    return models.load()\n")
    _git(repo, "add", "."); _git(repo, "commit", "-qm", "base")
    _git(repo, "checkout", "-qb", "feature")
    (repo / "app/db/models.py").write_text("def load():\n    return 1\n\n\ndef save():\n    return 3\n")   # edits save() only
    (repo / "app/db/new.py").write_text("x = 1\n")
    _git(repo, "add", "."); _git(repo, "commit", "-qm", "change")
    return repo


def _evidence():
    def mod(p, funcs=(), imported_by=()):
        return {"path": p, "language": "python", "imports": [], "imported_by": list(imported_by),
                "symbols": {"functions": [{"name": n, "start_line": s, "end_line": e, "params": "()"} for n, s, e in funcs]}}
    return {"repository": {"modules": [
        mod("app/db/models.py", [("load", 1, 2), ("save", 5, 6)], ["app/web/views.py"]),
        mod("app/web/views.py", [("index", 4, 5)]),
        mod("app/db/new.py")],
        "dependency_graph": {"edges": [["app/web/views.py", "app/db/models.py"]]}}}


def test_changed_functions_from_hunk_ranges(pr_repo):
    result = overlay_for_diff(pr_repo, _evidence(), "main", "feature")
    assert result["files"] == {"app/db/models.py": "modified", "app/db/new.py": "added"}
    assert result["functions"] == {"app/db/models.py": ["save"]}      # load() was not touched
    assert result["nodes"] == ["app/db"]


def test_blast_is_union_of_importers_of_changed_files(pr_repo):
    assert overlay_for_diff(pr_repo, _evidence(), "main", "feature")["blast"] == ["app/web"]


def test_invalid_ref_returns_clear_error(pr_repo):
    with pytest.raises(OverlayError, match="not a branch, tag or commit"):
        overlay_for_diff(pr_repo, _evidence(), "main", "no-such-branch")


@pytest.mark.parametrize("ref", ["main; rm -rf /", "$(whoami)", "--output=/tmp/x", "a b", "`id`", "main|cat", "", "x" * 300])
def test_ref_with_shell_metacharacters_rejected(pr_repo, ref):
    with pytest.raises(OverlayError, match="not a valid"):
        overlay_for_diff(pr_repo, _evidence(), ref, "feature")


def test_no_git_returns_unavailable(tmp_path):
    with pytest.raises(OverlayError, match="git"):
        overlay_for_diff(tmp_path, _evidence(), "main", "feature")
