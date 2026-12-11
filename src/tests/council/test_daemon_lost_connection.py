"""A connection lost while work is running must put the work back, not lose it (backward review of PRs 1000-1330, F7/F8)."""
from __future__ import annotations

import time
from pathlib import Path

from aletheore.council.daemon import MAX_CLAIM_ATTEMPTS, WorkerDaemon
from aletheore.council.protocol import EventDraft, EventType
from aletheore.council.runners import RunResult, ScriptedRunner
from aletheore.council.state import load_state
from tests.council.world_fixture import daemon, world  # noqa: F401
from tests.symlinks import symlink_or_skip


class FlakyRunner(ScriptedRunner):
    """Loses the connection the first `fail` times it is asked to run, then behaves like a normal runner."""

    def __init__(self, fail: int, **kw) -> None:
        super().__init__(**kw)
        self.fail, self.attempts = fail, 0

    def run(self, instruction, worktree, mcp_config, identity_env, timeout_s, images=(), read_only=False):
        self.attempts += 1
        if self.attempts <= self.fail:
            raise ConnectionError("the server could not be reached")
        return super().run(instruction, worktree, mcp_config, identity_env, timeout_s, images=images, read_only=read_only)


def _passes(d, until, n=40):
    for _ in range(n):
        try:
            d.run_once()
        except ConnectionError:
            pass
        if until():
            return True
        time.sleep(0.05)
    return False


def _status(world, task_id):
    return load_state(world["store"], world["alice"].room_id).tasks[task_id].status


def test_inline_task_cut_off_by_a_lost_connection_is_claimed_again(world):
    task_id = world["alice"].request_task("redis", "build cache")
    runner = FlakyRunner(1, final_text="ok", writes={"redis/n.py": "1\n"})
    d = WorkerDaemon(world["store"], world["alice"], "alice", {"codex": runner}, bundles=world["bundles"])
    assert _passes(d, lambda: _status(world, task_id) == "done"), "the task stayed claimed after the connection came back"
    assert runner.attempts == 2


def test_parallel_task_cut_off_by_a_lost_connection_is_claimed_again(world):
    task_id = world["alice"].request_task("redis", "build cache")
    runner = FlakyRunner(1, final_text="ok", writes={"redis/n.py": "1\n"})
    d = WorkerDaemon(world["store"], world["alice"], "alice", {"codex": runner}, bundles=world["bundles"], parallel=True)
    assert _passes(d, lambda: _status(world, task_id) == "done")
    d.close()
    assert runner.attempts == 2


def test_a_task_that_keeps_losing_its_connection_is_failed_not_retried_forever(world):
    task_id = world["alice"].request_task("redis", "build cache")
    runner = FlakyRunner(10_000, final_text="ok")
    d = WorkerDaemon(world["store"], world["alice"], "alice", {"codex": runner}, bundles=world["bundles"])
    assert _passes(d, lambda: _status(world, task_id) == "failed", n=200)
    assert runner.attempts <= MAX_CLAIM_ATTEMPTS + 1


def test_a_slow_task_running_on_a_worker_thread_is_not_claimed_twice(world):
    import threading

    gate, started = threading.Event(), threading.Event()

    class Slow(ScriptedRunner):
        def run(self, *a, **k):
            started.set()
            gate.wait(10)
            return super().run(*a, **k)

    task_id = world["alice"].request_task("redis", "build cache")
    runner = Slow(final_text="ok", writes={"redis/n.py": "1\n"})
    d = WorkerDaemon(world["store"], world["alice"], "alice", {"codex": runner}, bundles=world["bundles"], parallel=True)
    d.run_once()
    assert started.wait(5)
    for _ in range(5):
        d.run_once()
    claims = [e for e in world["store"].read_after(world["alice"].room_id, 0, limit=500) if e.body.get("op") == "claimed"]
    assert len(claims) == 1
    gate.set()
    d.wait_idle()
    d.close()
    assert _status(world, task_id) == "done"


def test_a_debate_turn_survives_a_lost_connection(world):
    rid = world["alice"].room_id
    world["store"].append(EventDraft(rid, "turn-req:T1", "dbg", EventType.TASK, "alice", None, None,
                                     {"op": "debate_turn", "turn_id": "T1", "participant": "bob", "agent": "claude", "round": 1, "instruction": "argue"}))
    runner = FlakyRunner(1, final_text="my position")
    d = WorkerDaemon(world["store"], world["bob"], "bob", {"claude": runner}, bundles=world["bundles"])
    answered = lambda: any(e.client_event_id == "turn:T1" for e in world["store"].read_after(rid, 0, limit=500))
    assert _passes(d, answered), "the turn was dropped after the connection error"
    assert runner.attempts == 2


def test_a_blocked_task_does_not_leave_its_edits_for_the_next_task(world):
    first = world["alice"].request_task("redis", "build cache")
    blocked = ScriptedRunner(final_text="BLOCKED: no network access", writes={"redis/half.py": "partial\n"})
    d = WorkerDaemon(world["store"], world["alice"], "alice", {"codex": blocked}, bundles=world["bundles"])
    d.run_once()
    assert _status(world, first) == "blocked"
    second = world["alice"].request_task("redis", "build cache again")
    ok = ScriptedRunner(final_text="done", writes={"redis/real.py": "real\n"})
    d2 = WorkerDaemon(world["store"], world["alice"], "alice", {"codex": ok}, bundles=world["bundles"])
    d2.run_once()
    assert _status(world, second) == "done"
    from aletheore.council.worktrees import branch_changed_files

    room = world["alice"]
    branch = load_state(world["store"], room.room_id).tasks[second].branch
    changed = branch_changed_files(room.repo, room.room_id, branch)
    assert "redis/real.py" in changed
    assert "redis/half.py" not in changed, "the abandoned file was committed under the next task"


def test_git_lock_retry_only_for_a_lock_file_that_exists():
    from aletheore.council.worktrees import _is_lock_contention

    assert _is_lock_contention("fatal: Unable to create '/r/.git/index.lock': File exists.")
    assert not _is_lock_contention("error: pathspec 'yarn.lock' did not match any file(s) known to git")


def test_broker_post_that_cannot_reach_the_room_does_not_spend_the_quota():
    import json
    import urllib.request

    from aletheore.council.broker import Broker

    class Store:
        def host_of(self, room_id):
            return "alice"

        def last_seq(self, room_id):
            return 0

        def append(self, draft):
            raise ConnectionError("down")

    broker = Broker(Store(), "r1", "alice")
    url = broker.start()
    try:
        token = broker.mint("claude", max_posts=1)
        request = urllib.request.Request(url + "/post", method="POST", data=json.dumps({"type": "claim", "thread_id": "t", "text": "x"}).encode(),
                                         headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json", "Host": f"127.0.0.1:{broker.port}"})
        for _ in range(3):  # a failing store must not exhaust the single post
            try:
                urllib.request.urlopen(request, timeout=5)
            except urllib.error.HTTPError as exc:
                assert exc.code == 503, exc.code
    finally:
        broker.stop()


def test_claude_read_only_run_hard_denies_write_tools(tmp_path, monkeypatch):
    from aletheore.council import runners

    seen = {}
    monkeypatch.setattr(runners, "_resolve", lambda name: "/bin/claude")

    def fake(argv, cwd, env, timeout_s):
        seen["argv"] = argv
        return 0, '{"type":"result","result":"ok","is_error":false}\n', "", False

    monkeypatch.setattr(runners, "_run_process", fake)
    runner = runners.ClaudeRunner()
    runner.run("hi", tmp_path, tmp_path / "m.json", {}, 5, read_only=True)
    argv = seen["argv"]
    denied = argv[argv.index("--disallowedTools") + 1:argv.index("--allowedTools")]
    assert {"Write", "Edit", "Bash", "NotebookEdit", "MultiEdit"} <= set(denied)
    assert argv[argv.index("--setting-sources") + 1] == "user"
    assert argv.index("--disallowedTools") < argv.index("--allowedTools")
    seen.clear()
    runner.run("hi", tmp_path, tmp_path / "m.json", {}, 5, read_only=False)
    assert "--disallowedTools" not in seen["argv"] and "--setting-sources" not in seen["argv"]


class SymlinkRunner(ScriptedRunner):
    def __init__(self, target, **kw):
        super().__init__(**kw)
        self.target = target

    def run(self, instruction, worktree, mcp_config, identity_env, timeout_s, images=(), read_only=False):
        symlink_or_skip(Path(worktree, "redis", "link"), Path(self.target))
        return super().run(instruction, worktree, mcp_config, identity_env, timeout_s, images=images, read_only=read_only)


def test_a_symlink_that_leaves_the_repository_blocks_the_task(world):
    task_id = world["alice"].request_task("redis", "build cache")
    runner = SymlinkRunner("../../../../etc/passwd", final_text="done", writes={"redis/n.py": "1\n"})
    d = WorkerDaemon(world["store"], world["alice"], "alice", {"codex": runner}, bundles=world["bundles"])
    d.run_once()
    task = load_state(world["store"], world["alice"].room_id).tasks[task_id]
    assert task.status == "blocked" and "redis/link" in task.blocked_files


def test_a_symlink_to_a_file_inside_the_area_is_allowed(world):
    task_id = world["alice"].request_task("redis", "build cache")
    runner = SymlinkRunner("n.py", final_text="done", writes={"redis/n.py": "1\n"})
    d = WorkerDaemon(world["store"], world["alice"], "alice", {"codex": runner}, bundles=world["bundles"])
    d.run_once()
    assert load_state(world["store"], world["alice"].room_id).tasks[task_id].status == "done"


def test_area_globs_star_stays_in_one_folder_and_double_star_crosses():
    from aletheore.council.worktrees import files_outside_area

    assert files_outside_area(["src/a.py", "src/sub/b.py"], ["src/*"]) == ["src/sub/b.py"]
    assert files_outside_area(["src/a.py", "src/sub/b.py", "src/sub/deep/c.py"], ["src/**"]) == []
    assert files_outside_area(["a.md", "docs/a.md", "docs/x/a.md"], ["**/*.md"]) == []
    assert files_outside_area(["x/a.py", "y/a.py"], ["x/**"]) == ["y/a.py"]
    assert files_outside_area(["lib/a1.py", "lib/ab.py", "lib/a/b.py"], ["lib/a?.py"]) == ["lib/a/b.py"]
    assert files_outside_area(["f.py", "g.py", "h.py"], ["[fg].py"]) == ["h.py"]
    assert files_outside_area(["f.py", "g.py", "h.py"], ["[!fg].py"]) == ["f.py", "g.py"]
    assert files_outside_area(["anything/at/all"], ["**"]) == []
    assert files_outside_area(["a+b.py"], ["a+b.py"]) == []


def test_recent_set_forgets_the_oldest_past_its_limit():
    from aletheore.council.daemon import _Recent

    r = _Recent(limit=3)
    for k in "abcd":
        r.add(k)
    assert "a" not in r and all(k in r for k in "bcd") and len(r) == 3
    r.add("b")
    r.add("e")
    assert "c" not in r and "b" in r
