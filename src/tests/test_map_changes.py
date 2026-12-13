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
