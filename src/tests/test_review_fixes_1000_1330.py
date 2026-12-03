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
