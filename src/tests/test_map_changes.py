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


@pytest.mark.parametrize("config_key", ["diff.noprefix", "diff.mnemonicPrefix"])
def test_overlay_for_diff_with_non_default_diff_prefix(tmp_path, config_key):
    repo = tmp_path / "r"
    (repo / "b").mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t.io")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", config_key, "true")
    (repo / "b/mod.py").write_text("def untouched():\n    return 1\n\n\ndef target():\n    return 2\n")
    (repo / "top.py").write_text("def run():\n    return 1\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "checkout", "-qb", "feature")
    (repo / "b/mod.py").write_text("def untouched():\n    return 1\n\n\ndef target():\n    return 3\n")
    (repo / "top.py").write_text("def run():\n    return 2\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "change")

    def mod(p, funcs):
        return {"path": p, "language": "python", "imports": [], "imported_by": [],
                "symbols": {"functions": [{"name": n, "start_line": s, "end_line": e, "params": "()"} for n, s, e in funcs]}}

    ev = {"repository": {"modules": [
        mod("b/mod.py", [("untouched", 1, 2), ("target", 5, 6)]),
        mod("top.py", [("run", 1, 2)]),
    ], "dependency_graph": {"edges": []}}}

    result = overlay_for_diff(repo, ev, "main", "feature")
    assert result["files"] == {"b/mod.py": "modified", "top.py": "modified"}
    assert result["functions"] == {"b/mod.py": ["target"], "top.py": ["run"]}


@pytest.mark.parametrize("raw,expected", [
    ("b/m.py", "m.py"),
    ("m.py", "m.py"),
    ("w/m.py", "m.py"),
    ("i/m.py", "m.py"),
    ("c/m.py", "m.py"),
    ("o/m.py", "m.py"),
    ("b/sp ace.py\t", "sp ace.py"),
    ("sp ace.py\t", "sp ace.py"),
    ('"b/caf\\303\\251.py"', "café.py"),
    ('"caf\\303\\251.py"', "café.py"),
    ("/dev/null", None),
    ("", None),
])
def test_diff_path_prefixes_and_dev_null(raw, expected):
    from aletheore.map_changes import _diff_path

    assert _diff_path(raw) == expected


def test_changed_ranges_handles_noprefix_and_mnemonic_prefix():
    from aletheore.map_changes import _changed_ranges

    prefixed = "diff --git a/m.py b/m.py\n--- a/m.py\n+++ b/m.py\n@@ -1 +1 @@\n-x\n+y\n"
    noprefix = "diff --git m.py m.py\n--- m.py\n+++ m.py\n@@ -1 +1 @@\n-x\n+y\n"
    mnemonic = "diff --git i/m.py w/m.py\n--- i/m.py\n+++ w/m.py\n@@ -1 +1 @@\n-x\n+y\n"
    deleted = "diff --git a/old.py /dev/null\n--- a/old.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-x\n"
    assert _changed_ranges(prefixed) == {"m.py": [(1, 1)]}
    assert _changed_ranges(noprefix) == {"m.py": [(1, 1)]}
    assert _changed_ranges(mnemonic) == {"m.py": [(1, 1)]}
    assert _changed_ranges(deleted) == {}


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


# ---------------------------------------------------------------- compare two scans (Task 16)
def _m(nodes, edges):
    return {"nodes": [{"id": n, "files": f} for n, f in nodes.items()], "edges": [{"a": a, "b": b, "n": n} for (a, b), n in edges.items()]}


def test_added_and_removed_nodes():
    from aletheore.map_changes import compare_maps

    got = compare_maps(_m({"a": 3, "b": 4}, {}), _m({"b": 4, "c": 2}, {}))
    assert got["added_nodes"] == ["c"] and got["removed_nodes"] == ["a"]


def test_edge_weight_changes_reported():
    from aletheore.map_changes import compare_maps

    old = _m({"a": 1, "b": 1, "c": 1}, {("a", "b"): 5, ("b", "c"): 2})
    new = _m({"a": 1, "b": 1, "c": 1}, {("a", "b"): 8, ("a", "c"): 1})
    got = compare_maps(old, new)
    assert got["added_edges"] == [{"a": "a", "b": "c", "n": 1}]
    assert got["removed_edges"] == [{"a": "b", "b": "c", "n": 2}]
    assert got["changed_edges"] == [{"a": "a", "b": "b", "old": 5, "new": 8}]


def test_grown_reports_file_count_deltas():
    from aletheore.map_changes import compare_maps

    got = compare_maps(_m({"a": 3, "b": 4, "c": 1}, {}), _m({"a": 5, "b": 4, "c": 0}, {}))
    assert got["grown"] == {"a": 2, "c": -1}


def test_compare_with_self_is_empty():
    from aletheore.map_changes import compare_maps

    m = _m({"a": 3, "b": 4}, {("a", "b"): 2})
    got = compare_maps(m, m)
    assert got == {"added_nodes": [], "removed_nodes": [], "added_edges": [], "removed_edges": [], "changed_edges": [], "grown": {}}


def test_incompatible_snapshot_skipped_with_reason(tmp_path):
    import json
    from aletheore.map_changes import load_snapshot_for_compare

    snaps = tmp_path / ".aletheore" / "history"
    snaps.mkdir(parents=True)
    (snaps / "2026-01-01T00-00-00+00-00.json").write_text(json.dumps({"aletheore_version": "0.1.0", "scanned_at": "2026-01-01"}))
    (snaps / "2026-01-02T00-00-00+00-00.json").write_text("{broken")
    old, why = load_snapshot_for_compare(tmp_path, "2026-01-01T00-00-00+00-00.json")
    assert old is None and "re-run" in why or "schema" in why
    old, why = load_snapshot_for_compare(tmp_path, "2026-01-02T00-00-00+00-00.json")
    assert old is None and why
    old, why = load_snapshot_for_compare(tmp_path, "../air.json")
    assert old is None and "snapshot" in why
