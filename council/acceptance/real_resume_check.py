"""Wake a REAL sleeping Claude Code session through Council: PYTHONPATH=<src> python real_resume_check.py
1. start a real Claude session in a folder and tell it a code word, then let it exit (it is asleep)
2. register that session the way `council wake-me` does (id read from the environment of a session-like process)
3. @mention the agent in a room; a worker must answer with the code word (proof the saved conversation was continued, not a blank run)
4. control (asked first, so the room holds no answer to copy): the same mention for an unregistered agent must NOT know the code word
Uses your Claude sign-in (a few small turns)."""
import json, os, subprocess, tempfile, time
from pathlib import Path
from aletheore.council.agent_sessions import AgentSessions, detect_session
from aletheore.council.bundle_store import LocalBundleStore
from aletheore.council.daemon import WorkerDaemon
from aletheore.council.protocol import EventDraft, EventType
from aletheore.council.room import Room
from aletheore.council.runners import ClaudeRunner
from aletheore.council.sqlite_store import SqliteRoomStore
from aletheore.council.state import Area

base = Path(tempfile.mkdtemp(prefix="real-resume-"))
work = base / "session-folder"; work.mkdir()
def git(r, *a): return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=r, capture_output=True, text=True, check=True).stdout
repo = base / "repo"; repo.mkdir(); git(repo, "init", "-q", "-b", "main"); (repo / "a.txt").write_text("x\n"); git(repo, "add", "-A"); git(repo, "commit", "-q", "-m", "i")

out = subprocess.run(["claude", "-p", "Remember this code word for later: PELICAN-42. Reply only 'ok'.", "--output-format", "json"], cwd=work,
                     capture_output=True, text=True, timeout=240).stdout
sid = json.loads(out)["session_id"]
print("session asleep:", sid)
assert detect_session({"CLAUDE_CODE_SESSION_ID": sid}) == ("claude", sid)

store = SqliteRoomStore(base / "room.db")
host = Room.create(store, repo, "alice", base / "sa")
host.define_area(Area("a", ["a.txt"], "alice", "alice-claude"))
host.define_area(Area("b", ["b/**"], "alice", "alice-other-claude"))
RID = host.room_id
reg = AgentSessions(base / "home"); reg.register(RID, "alice", "alice-claude", sid, work)
d = WorkerDaemon(store, host, "alice", {"alice-claude": ClaudeRunner(), "alice-other-claude": ClaudeRunner()}, bundles=LocalBundleStore(base / "b"),
                 task_timeout_s=240, claim_timeout_s=900, wake_cooldown_s=0.0, session_lookup=lambda a: reg.lookup(RID, "alice", a))
def say(t): store.append(EventDraft(RID, f"s{time.monotonic_ns()}", "room", EventType.QUESTION, "alice", None, None, {"text": t, "kind": "chat"}))
def answer(agent):
    end = time.time() + 400
    while time.time() < end:
        d.run_once()
        for e in store.read_after(RID, 0):
            if e.sender_agent == agent and e.body.get("wake_for"): return e.body["text"]
            if e.body.get("subtype") == "wake_failed" and e.sender_agent == agent: return "FAILED: " + str(e.body.get("note"))
        time.sleep(1)
    return "TIMEOUT"
say("@alice-other-claude what code word did I tell you earlier? Answer in one short sentence.")
a2 = answer("alice-other-claude"); print("unregistered agent said:", a2)
say("@alice-claude what code word did I tell you earlier? Answer in one short sentence.")
a1 = answer("alice-claude"); print("registered agent said:", a1)
print("PASS resumed" if "PELICAN-42" in a1 else "FAIL resumed")
print("PASS control" if "PELICAN-42" not in a2 else "FAIL control")
