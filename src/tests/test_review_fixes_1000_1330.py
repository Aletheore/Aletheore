"""Regression tests for fixes from the backward review of PRs 1000-1330 (docs/backward-review-1000-1330.md)."""
from __future__ import annotations

import json
import os
import stat
import sys

import pytest

from aletheore import read_guard


def test_read_guard_does_not_read_files_a_whole_file_read_cannot_show(tmp_path, monkeypatch):
    big = tmp_path / "huge.log"
    big.write_bytes(b"x\n" * 10)
    monkeypatch.setattr(read_guard, "_MAX_TRACKED_BYTES", 5)
    reads = []
    original = type(big).read_bytes

    def spy(self):
        reads.append(self)
        return original(self)

    monkeypatch.setattr(type(big), "read_bytes", spy)
    assert read_guard._file_digest(big) is None
    assert reads == [], "the file must be stat-ed, not read, when it is over the cap"


def test_read_guard_still_tracks_ordinary_files(tmp_path):
    small = tmp_path / "a.py"
    small.write_text("print(1)\n")
    assert read_guard._file_digest(small) is not None


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_council_mcp_config_is_private_and_isolated(tmp_path):
    from aletheore.council.room import Room

    class _Store:
        pass

    room = Room.__new__(Room)
    room.state_dir, room.room_id = tmp_path, "r1"
    room._identity = lambda participant, agent: {"COUNCIL_BROKER_TOKEN": "secret"}
    path = tmp_path / "mcp" / "r1" / "claude.json"
    path.parent.mkdir(parents=True)
    path.write_text("old")
    os.chmod(path, 0o644)  # an earlier version left it world-readable
    result = Room._mcp_config(room, "me", "claude")
    assert stat.S_IMODE(os.stat(result).st_mode) == 0o600
    entry = json.loads(result.read_text())["mcpServers"]["council"]
    assert entry["command"] == sys.executable
    assert entry["args"][:3] == ["-P", "-m", "aletheore.council.mcp_tools"]


def test_evidence_hook_git_search_ignores_relative_path_entries(tmp_path, monkeypatch):
    from aletheore import evidence_hook

    seen = {}

    def fake_executable(*, absolute_path_only=False):
        seen["absolute_only"] = absolute_path_only
        return sys.executable

    monkeypatch.setattr(evidence_hook, "git_executable", fake_executable)
    monkeypatch.setattr(evidence_hook.subprocess, "run", lambda *a, **k: type("R", (), {"returncode": 1, "stdout": ""})())
    evidence_hook._fill_history_from_git(tmp_path, {"files": {}})
    assert seen.get("absolute_only") is True


def _scan_names(root):
    from aletheore.scanner.graph import _iter_source_files

    return sorted(p.relative_to(root).as_posix() for p in _iter_source_files(root, None))


def test_build_output_beside_a_manifest_is_skipped_even_under_src(tmp_path):
    # a Python project rooted at src/ leaves src/build/lib/... behind after `pip install .`
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pyproject.toml").write_text('[project]\nname = "p"\n')
    (tmp_path / "src" / "pkg" / "a.py").write_text("def f(): pass\n")
    (tmp_path / "src" / "build" / "lib" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "build" / "lib" / "pkg" / "a.py").write_text("def f(): pass\n")
    (tmp_path / "src" / "dist").mkdir()
    (tmp_path / "src" / "dist" / "gen.py").write_text("x = 1\n")
    names = _scan_names(tmp_path)
    assert "src/pkg/a.py" in names
    assert not [n for n in names if n.startswith(("src/build/", "src/dist/"))]


def test_a_source_package_named_build_without_a_manifest_beside_it_is_kept(tmp_path):
    # Java's org.apache.commons.io.build: a real package, no manifest next to it
    package = tmp_path / "src" / "main" / "java" / "org" / "x" / "build"
    package.mkdir(parents=True)
    (package / "Builder.java").write_text("package org.x.build;\npublic class Builder {}\n")
    assert "src/main/java/org/x/build/Builder.java" in _scan_names(tmp_path)


def test_shield_pin_cache_version_includes_the_grammars(monkeypatch):
    from aletheore.shield import deps

    monkeypatch.setattr(deps, "_parser_version_cache", None)
    first = deps._parser_version()
    assert "+" in first
    import aletheore.file_cache as file_cache

    monkeypatch.setattr(deps, "_parser_version_cache", None)
    monkeypatch.setattr(file_cache, "_grammar_versions", lambda: "tree-sitter=999")
    assert deps._parser_version() != first


def test_endpoint_list_is_capped(tmp_path, monkeypatch):
    from aletheore import endpoints

    (tmp_path / "app.py").write_text("from flask import Flask\napp = Flask(__name__)\n" + "".join(f"@app.route('/r{i}')\ndef f{i}(): pass\n" for i in range(20)))
    monkeypatch.setattr(endpoints, "MAX_ENDPOINTS", 5)
    result = endpoints.map_api_endpoints(tmp_path)
    assert len(result["endpoints"]) == 5 and result["truncated"] is True and result["total"] == 20
    monkeypatch.setattr(endpoints, "MAX_ENDPOINTS", 50)
    assert "truncated" not in endpoints.map_api_endpoints(tmp_path)


def test_one_malformed_server_skill_entry_does_not_abort_the_merge(monkeypatch):
    from aletheore import skill_hub_sync

    class Resp:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            pass

        def json(self):
            return self.payload

    listing = {"account_id": "a", "skills": [{"nothing": 1}, "junk", {"name": "../evil"}, {"name": "good-skill"}]}
    merged = []
    monkeypatch.setattr(skill_hub_sync, "_personal_token", lambda: "t")
    monkeypatch.setattr(skill_hub_sync.httpx, "get", lambda *a, **k: Resp(listing))
    monkeypatch.setattr(skill_hub_sync, "_handle_account_switch", lambda account: None)
    monkeypatch.setattr(skill_hub_sync, "_load_pending_deletes", lambda: set())
    monkeypatch.setattr(skill_hub_sync, "_load_sync_state", lambda: {})
    monkeypatch.setattr(skill_hub_sync.skill_hub, "list_custom_skill_names", lambda: [])
    monkeypatch.setattr(skill_hub_sync, "_merge_one_server_skill", lambda name, *a, **k: merged.append(name))
    skill_hub_sync.pull_merge_custom_skills()
    assert merged == ["good-skill"]


@pytest.mark.parametrize("raw", ["/", "", "\\", "//"])
def test_under_that_means_the_whole_repo_by_accident_is_flagged(capsys, raw):
    from aletheore.cli import _warn_unmatched_under

    _warn_unmatched_under({"repository": {"modules": [{"path": "src/a.py"}]}}, [raw])
    assert "whole repository" in capsys.readouterr().err


@pytest.mark.parametrize("raw", [".", "./", "src"])
def test_under_dot_or_a_real_folder_is_not_flagged(capsys, raw):
    from aletheore.cli import _warn_unmatched_under

    _warn_unmatched_under({"repository": {"modules": [{"path": "src/a.py"}]}}, [raw])
    assert "whole repository" not in capsys.readouterr().err


def test_hook_waits_end_before_the_hard_stop(tmp_path, monkeypatch):
    import time

    from aletheore.shield import fsutil

    monkeypatch.setattr(fsutil, "_RETRY_REPLACE", True)

    def refuse(source, target):
        raise PermissionError("sharing violation")

    monkeypatch.setattr(fsutil.os, "replace", refuse)
    source = tmp_path / "s"
    source.write_text("x")
    fsutil.set_hook_deadline(time.monotonic() + 0.05)
    try:
        started = time.monotonic()
        with pytest.raises(PermissionError):
            fsutil._replace(str(source), tmp_path / "t")
        assert time.monotonic() - started < 0.5, "the retry ran past the hook's stop instead of failing cleanly"
    finally:
        fsutil.set_hook_deadline(None)
    assert fsutil.bounded_budget(2.0) == 2.0


def test_hook_main_sets_and_the_budget_shrinks(monkeypatch):
    from aletheore.shield import fsutil

    now = [1_000_000.0]
    monkeypatch.setattr(fsutil.time, "monotonic", lambda: now[0])

    fsutil.set_hook_deadline(now[0] + 1.0)
    try:
        assert fsutil.bounded_budget(5.0) == 1.0
        now[0] += 0.25
        assert fsutil.bounded_budget(5.0) == 0.75
        fsutil.set_hook_deadline(now[0] - 1.0)
        assert fsutil.bounded_budget(5.0) == 0.0
    finally:
        fsutil.set_hook_deadline(None)


def test_bounded_budget_clamps_negative_and_nan_values(monkeypatch):
    from aletheore.shield import fsutil

    monkeypatch.setattr(fsutil, "_hook_deadline", None)
    assert fsutil.bounded_budget(-2.0) == 0.0
    assert fsutil.bounded_budget(float("nan")) == 0.0

    monkeypatch.setattr(fsutil, "_hook_deadline", float("nan"))
    assert fsutil.bounded_budget(5.0) == 0.0

    monkeypatch.setattr(fsutil, "_hook_deadline", fsutil.time.monotonic() + 10.0)
    assert fsutil.bounded_budget(-1.0) == 0.0
    assert fsutil.bounded_budget(float("nan")) == 0.0


@pytest.mark.parametrize("worker_raises", [False, True])
def test_the_hook_deadline_ends_with_the_hook(monkeypatch, worker_raises):
    """#1428: a hook run in this process must not cut later lock waits and replace retries down to nothing."""
    import io

    from aletheore.shield import fsutil, hooks

    monkeypatch.setattr(fsutil, "_hook_deadline", None)  # put back afterwards, whatever this test leaves
    during = []

    def work(event, args, stdin):
        during.append(fsutil.bounded_budget(60.0))
        if worker_raises:
            raise RuntimeError("worker failed")

    monkeypatch.setattr(hooks, "_work", work)
    assert hooks.main(["post-edit"], stdout=io.StringIO(), stderr=io.StringIO()) == 0
    assert during and 0.0 < during[0] <= hooks.POST_EDIT_STOP_S, "the deadline did not apply while the hook ran"
    assert fsutil.bounded_budget(60.0) == 60.0, "the finished hook's deadline still limits this process"


def test_a_git_tracked_build_dir_beside_a_manifest_is_kept_as_source():
    from aletheore.scanner.detect import is_ignored_dir_name, visible_key

    assert not is_ignored_dir_name("build", "", frozenset({visible_key("build")}), "build", ("Makefile", "main.c"))
    assert is_ignored_dir_name("build", "", frozenset(), "build", ("Makefile",))
