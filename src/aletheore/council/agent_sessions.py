"""Sessions that agents registered for themselves, so a mention can wake them without the user passing a session id.

An agent running inside Claude Code or Codex can read its own session id from its environment. `council register` (and `council wait`) write
it here, on this machine only; the worker looks it up when the agent is mentioned. Nothing here is sent to a server.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from pathlib import Path

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_ENV = (("claude", "CLAUDE_CODE_SESSION_ID"), ("codex", "CODEX_THREAD_ID"), ("codex", "CODEX_SESSION_ID"))


def detect_session(env=None) -> tuple[str, str] | None:
    """(kind, session id) of the agent session this process runs in, or None. Only plain ids are accepted."""
    env = os.environ if env is None else env
    for kind, name in _ENV:
        value = env.get(name, "")
        if _ID.fullmatch(value):
            return kind, value
    return None


class AgentSessions:
    def __init__(self, home: Path) -> None:
        self.path = Path(home) / "agent-sessions.json"

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _key(room: str, me: str, agent: str) -> str:
        return f"{room}|{me}|{agent}"

    def register(self, room: str, me: str, agent: str, session: str, folder: Path) -> None:
        data = self._load()
        data[self._key(room, me, agent)] = {"session": session, "dir": str(folder), "at": time.time()}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".agent-sessions-")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, self.path)

    def lookup(self, room: str, me: str, agent: str) -> tuple[str, Path] | None:
        entry = self._load().get(self._key(room, me, agent))
        if not isinstance(entry, dict) or not _ID.fullmatch(str(entry.get("session", ""))) or not entry.get("dir"):
            return None
        folder = Path(entry["dir"])
        return (entry["session"], folder) if folder.is_dir() else None

    def has(self, room: str, me: str, session: str) -> bool:
        """Is this session already recorded for this person in this room (under any of their agents)?"""
        prefix = f"{room}|{me}|"
        return any(k.startswith(prefix) and isinstance(v, dict) and v.get("session") == session for k, v in self._load().items())
