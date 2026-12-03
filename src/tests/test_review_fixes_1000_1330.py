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
