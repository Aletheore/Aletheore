"""A connection lost while work is running must put the work back, not lose it (backward review of PRs 1000-1330, F7/F8)."""
from __future__ import annotations

import time

from aletheore.council.daemon import MAX_CLAIM_ATTEMPTS, WorkerDaemon
from aletheore.council.protocol import EventDraft, EventType
from aletheore.council.runners import RunResult, ScriptedRunner
from aletheore.council.state import load_state
from tests.council.world_fixture import daemon, world  # noqa: F401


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
