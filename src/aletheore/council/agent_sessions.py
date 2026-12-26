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

from aletheore.council.worker_lock import try_lock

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
        self._cache: tuple[tuple[int, int, int], dict] | None = None   # (mtime_ns, size, inode) -> parsed file; every write replaces the file, so the inode changes even when the other two do not: a worker reads it on every wake

    def _load(self) -> dict:
        try:
            st = self.path.stat()
            stamp = (st.st_mtime_ns, st.st_size, st.st_ino)
            if self._cache and self._cache[0] == stamp:
                return self._cache[1]
            data = json.loads(self.path.read_text(encoding="utf-8"))
            data = data if isinstance(data, dict) else {}
            self._cache = (stamp, data)
            return data
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _key(room: str, me: str, agent: str) -> str:
        return f"{room}|{me}|{agent}"

    def register(self, room: str, me: str, agent: str, session: str, folder: Path) -> None:
        """Read, change and rewrite the file under a lock, so two agents registering at once both keep their entry."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path.with_name(self.path.name + ".lock"), "a+b") as lock:
            deadline = time.monotonic() + 10
            while not try_lock(lock):
                if time.monotonic() > deadline:
                    raise OSError("agent-sessions.json is locked by another process")
                time.sleep(0.05)
            self._aside = None
            data = self._read_for_update()
            data[self._key(room, me, agent)] = {"session": session, "dir": str(folder), "at": time.time()}
            tmp = None
            try:
                fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".agent-sessions-")
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(data, fh)
                os.replace(tmp, self.path)
            except OSError as exc:
                if tmp is not None:
                    try:
                        os.unlink(tmp)                      # a failed write leaves no stray temp file
                    except OSError:
                        pass
                detail = ""
                if self._aside is not None:
                    if not self.path.exists():              # the bad file was set aside and the write failed: put it back
                        try:
                            os.replace(self._aside, self.path)
                        except OSError:
                            detail = f"the previous sessions file could not be put back and is kept as {self._aside}"
                    else:
                        detail = f"the unreadable previous sessions file is kept as {self._aside}"
                if detail:
                    # the same error class and errno (callers can still catch PermissionError, read errno), with the detail in its message
                    raise type(exc)(exc.errno, f"{exc.strerror or exc}; {detail}") from exc
                raise
            self._cache = None                      # closing the lock file frees the lock

    def _read_for_update(self) -> dict:
        """The file's entries, for a rewrite. A file that parses but is not an object, or does not parse, is kept aside under a name of its own
        (agent-sessions.json.bad-<time>), never overwritten. A file that cannot be read at all (locked by another process) stops the write with an
        error: guessing "empty" there would erase every other agent's entry."""
        self._cache = None
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))      # bytes that are not UTF-8 are a corrupt file too, not a crash
        except ValueError:
            data = None
        if isinstance(data, dict):
            return data
        aside = self.path.with_name(f"{self.path.name}.bad-{time.time_ns()}")
        os.replace(self.path, aside)            # if even this fails, the error stops the registration and the file is left as it was
        self._aside = aside
        return {}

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
