"""Wake REAL sleeping sessions of each agent CLI through Council: PYTHONPATH=<src> python real_resume_all_check.py [claude codex opencode agy]
For each agent: start a real session, tell it a code word, let it exit; register the session; @mention the agent in a room; the answer must contain
the code word (a blank run cannot know it). Uses your own sign-ins (a few small turns each)."""
import json, subprocess, sys, tempfile, time
from pathlib import Path
from aletheore.council.agent_adapters import adapter_runner
from aletheore.council.agent_sessions import AgentSessions
from aletheore.council.bundle_store import LocalBundleStore
from aletheore.council.daemon import WorkerDaemon
from aletheore.council.protocol import EventDraft, EventType
from aletheore.council.room import Room
from aletheore.council.runners import ClaudeRunner, CodexRunner
from aletheore.council.sqlite_store import SqliteRoomStore
from aletheore.council.state import Area

WORD = "PELICAN-42"
TELL = f"Remember this code word for later: {WORD}. Reply only 'ok'."


def start(kind, cwd):
    def run(argv):
        return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL, env={**__import__('os').environ, 'PWD': str(cwd)}).stdout
    if kind == "claude":
        return json.loads(run(["claude", "-p", TELL, "--output-format", "json"]))["session_id"]
    if kind == "codex":
        for ln in run(["codex", "exec", "--json", "--skip-git-repo-check", TELL]).splitlines():
            if '"thread.started"' in ln:
                return json.loads(ln)["thread_id"]
    if kind == "opencode":
        return json.loads(run(["opencode", "run", "--pure", "--format=json", "--", TELL]).splitlines()[0])["sessionID"]
    if kind == "agy":
        return json.loads(run(["agy", "--output-format", "json", "--print=" + TELL]))["conversation_id"]
    raise SystemExit(f"unknown {kind}")


def make(kind):
    return {"claude": ClaudeRunner, "codex": CodexRunner}.get(kind, lambda: adapter_runner(kind))()


def check(kind):
    base = Path(tempfile.mkdtemp(prefix=f"resume-{kind}-"))
    work = base / "session-folder"; work.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=work, check=True)
    sid = start(kind, work)
    print(f"[{kind}] session asleep: {sid}", flush=True)
    repo = base / "repo"; repo.mkdir()
    g = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=repo, capture_output=True, text=True, check=True)
    g("init", "-q", "-b", "main"); (repo / "a.txt").write_text("x\n"); g("add", "-A"); g("commit", "-q", "-m", "i")
    store = SqliteRoomStore(base / "room.db")
    host = Room.create(store, repo, "alice", base / "sa")
    agent = f"alice-{kind}"
    host.define_area(Area("a", ["a.txt"], "alice", agent))
    rid = host.room_id
    reg = AgentSessions(base / "home"); (None if __import__("os").environ.get("NO_REG") else reg.register(rid, "alice", agent, sid, work))
    d = WorkerDaemon(store, host, "alice", {agent: make(kind)}, bundles=LocalBundleStore(base / "b"), task_timeout_s=240, claim_timeout_s=900,
                     wake_cooldown_s=0.0, session_lookup=lambda a: reg.lookup(rid, "alice", a))
    store.append(EventDraft(rid, "s1", "room", EventType.QUESTION, "alice", None, None,
                            {"text": f"@{agent} what code word did I tell you earlier? Answer in one short sentence.", "kind": "chat"}))
    end, ans = time.time() + 400, "TIMEOUT"
    while time.time() < end:
        d.run_once()
        got = [e for e in store.read_after(rid, 0) if e.sender_agent == agent and (e.body.get("wake_for") or e.body.get("subtype") == "wake_failed")]
        if got:
            ans = str(got[0].body.get("text") or "FAILED: " + str(got[0].body.get("note"))); break
        time.sleep(1)
    ok = WORD in ans
    print(f"[{kind}] {'PASS' if ok else 'FAIL'}: {ans[:200]!r}", flush=True)
    return ok


kinds = sys.argv[1:] or ["claude", "codex", "opencode", "agy"]
res = {k: check(k) for k in kinds}
print(res)
