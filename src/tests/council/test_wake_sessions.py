"""A mention wakes a sleeping agent session: the saved conversation is continued, not a blank run started."""
import json
import os
import sys
import textwrap
from pathlib import Path

import pytest
import typer

from aletheore.council.cli import _parse_resume
from aletheore.council.protocol import EventDraft, EventType
from aletheore.council.runners import ClaudeRunner, CodexRunner, ScriptedRunner
from aletheore.council.slots import AgentSlots, LimitedRunner
from tests.council.world_fixture import daemon, uid, world  # noqa: F401

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="fake agent scripts are POSIX shebang scripts")


class ResumableRunner(ScriptedRunner):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.resumed_with = []

    def resumed(self, session, session_dir):
        self.resumed_with.append((session, session_dir))
        return self


def say(world, who, text):
    return world["store"].append(EventDraft(world["alice"].room_id, f"m:{uid()}", "room", EventType.QUESTION, who, None, None, {"text": text, "kind": "chat"}))


def test_a_mention_continues_the_saved_session(world, tmp_path):
    say(world, "alice", "@claude are you there")
    runner = ResumableRunner(final_text="back")
    d, _ = daemon(world, "bob", runner=runner, wake_sessions={"claude": ("abc-123", tmp_path)})
    d.run_once()
    assert runner.resumed_with == [("abc-123", tmp_path)] and len(runner.calls) == 1


def test_an_agent_that_cannot_resume_fails_loudly_not_blank(world, tmp_path):
    say(world, "alice", "@claude are you there")
    runner = ScriptedRunner(final_text="blank run")       # no `resumed`
    d, _ = daemon(world, "bob", runner=runner, wake_sessions={"claude": ("abc-123", tmp_path)})
    d.run_once()
    assert runner.calls == []
    assert any(e.body.get("subtype") == "wake_failed" for e in world["store"].read_after(world["alice"].room_id, 0))


def test_without_a_saved_session_nothing_changes(world):
    say(world, "alice", "@claude hi")
    runner = ResumableRunner(final_text="x")
    d, _ = daemon(world, "bob", runner=runner)
    d.run_once()
    assert runner.resumed_with == [] and len(runner.calls) == 1


def test_limited_runner_keeps_its_slot_limit_when_resumed(tmp_path):
    inner = ClaudeRunner()
    limited = LimitedRunner(inner, AgentSlots(tmp_path, 1))
    r = limited.resumed("s1", tmp_path)
    assert isinstance(r, LimitedRunner) and r.inner.session == "s1"
    assert LimitedRunner(ScriptedRunner(), AgentSlots(tmp_path, 1)).resumed("s1", tmp_path) is None


def test_parse_resume(tmp_path):
    assert _parse_resume(["bob-claude=abc-1", "codex=0199.x"], tmp_path) == {"bob-claude": ("abc-1", tmp_path), "codex": ("0199.x", tmp_path)}
    for bad in ["claude", "claude=", "claude=--help", "claude=a b", "nosuchthing=abc", "=abc"]:
        with pytest.raises(typer.BadParameter):
            _parse_resume([bad], tmp_path)


def _fake(bin_dir, name, argv_file):
    p = bin_dir / name
    out = {"claude": '{"type":"result","result":"woke","is_error":false}', "codex": '{"type":"item.completed","item":{"type":"agent_message","text":"woke"}}'}[name]
    p.write_text(f"#!{sys.executable}\n" + textwrap.dedent(f"""
        import json, os, sys
        open({str(argv_file)!r}, "w").write(json.dumps({{"argv": sys.argv[1:], "cwd": os.getcwd()}}))
        print({out!r})
    """))
    p.chmod(0o755)


@posix_only
@pytest.mark.parametrize("name,runner_cls", [("claude", ClaudeRunner), ("codex", CodexRunner)])
def test_resumed_runs_use_the_session_and_its_folder(tmp_path, monkeypatch, name, runner_cls):
    bin_dir, argv_file, home, wt = tmp_path / "bin", tmp_path / "argv.json", tmp_path / "home", tmp_path / "wt"
    for d in (bin_dir, home, wt):
        d.mkdir()
    monkeypatch.setenv("PATH", str(bin_dir))
    _fake(bin_dir, name, argv_file)
    mcp = tmp_path / "mcp.json"
    mcp.write_text(json.dumps({"mcpServers": {"council": {"command": "/py", "args": ["/s.py"], "env": {}}}}))
    res = runner_cls().resumed("sess-9", home).run("hello", wt, mcp, {}, 20, read_only=True)
    assert res.ok and res.final_text == "woke"
    seen = json.loads(argv_file.read_text())
    assert Path(seen["cwd"]).resolve() == home.resolve()
    assert "sess-9" in seen["argv"] and "hello" in seen["argv"]
    if name == "claude":
        assert seen["argv"][seen["argv"].index("--resume") + 1] == "sess-9"
    else:
        assert seen["argv"][:2] == ["exec", "resume"] and seen["argv"][-2:] == ["sess-9", "hello"]
        assert 'sandbox_mode="read-only"' in seen["argv"]


def test_registered_session_wakes_without_flags(world, tmp_path):
    from aletheore.council.agent_sessions import AgentSessions, detect_session
    reg = AgentSessions(tmp_path)
    assert reg.lookup("r", "bob", "claude") is None
    reg.register("r", "bob", "claude", "sess-1", tmp_path)
    assert reg.lookup("r", "bob", "claude") == ("sess-1", tmp_path)
    assert detect_session({"CLAUDE_CODE_SESSION_ID": "abc-1"}) == ("claude", "abc-1")
    assert detect_session({"CLAUDE_CODE_SESSION_ID": "--help"}) is None and detect_session({}) is None
    say(world, "alice", "@claude hi")
    runner = ResumableRunner(final_text="back")
    d, _ = daemon(world, "bob", runner=runner, session_lookup=lambda a: reg.lookup("r", "bob", a))
    d.run_once()
    assert runner.resumed_with == [("sess-1", tmp_path)]


def test_any_command_in_a_session_records_it_for_the_agents_of_that_kind(world, tmp_path, monkeypatch):
    from aletheore.council import cli
    from aletheore.council.agent_sessions import AgentSessions
    rid = world["alice"].room_id
    monkeypatch.setenv("COUNCIL_HOME", str(tmp_path))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "sess-7")
    monkeypatch.setattr(cli, "open_store", lambda: world["store"])
    cli._note_session(rid, "bob")                      # bob owns the claude agent in the shared world
    assert AgentSessions(tmp_path).lookup(rid, "bob", "claude") is not None
    assert AgentSessions(tmp_path).lookup(rid, "alice", "claude") is None   # not alice's
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")
    cli._note_session(rid, "alice")                    # outside a session: nothing recorded
    assert AgentSessions(tmp_path).lookup(rid, "alice", "codex") is None


def test_noting_a_session_never_breaks_a_command(monkeypatch):
    from aletheore.council import cli
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "sess-7")
    monkeypatch.setattr(cli, "open_store", lambda: (_ for _ in ()).throw(RuntimeError("down")))
    cli._note_session("r", "bob")                      # must not raise


def test_opencode_agy_and_user_agents_continue_a_saved_session(tmp_path):
    from aletheore.council.agent_adapters import Spec, _BUILTIN, AdapterError, _user_adapter
    def spec(session):
        return Spec("/bin/x", "hello", tmp_path, tmp_path / "m.json", None, (), True, None, session)
    oc = _BUILTIN["opencode"].build(spec("ses_1")).argv
    assert oc[oc.index("-s") + 1] == "ses_1" and "-s" not in _BUILTIN["opencode"].build(spec(None)).argv
    agy = _BUILTIN["agy"].build(spec("c-1")).argv
    assert agy[agy.index("--conversation") + 1] == "c-1" and "--conversation" not in _BUILTIN["agy"].build(spec(None)).argv
    mine = _user_adapter("myagent", {"command": ["myagent", "{instruction}"], "read_only_command": ["myagent", "-r", "{instruction}"],
                                     "read_only_resume_command": ["myagent", "--resume", "{session}", "{instruction}"]})
    assert mine.build(spec("s-9")).argv[1:] == ["--resume", "s-9", "hello"]
    nores = _user_adapter("other", {"command": ["o", "{instruction}"], "read_only_command": ["o", "{instruction}"]})
    with pytest.raises(AdapterError):
        nores.build(spec("s-9"))


@posix_only
def test_every_child_process_gets_pwd_of_its_folder(tmp_path, monkeypatch):
    from aletheore.council.runners import _run_process
    out = _run_process([sys.executable, "-c", "import os;print(os.environ['PWD'])"], tmp_path, {"PATH": os.environ["PATH"], "PWD": "/elsewhere"}, 20)[1].strip()
    assert out == str(tmp_path)


def test_concurrent_registrations_all_survive(tmp_path):
    import threading
    from aletheore.council.agent_sessions import AgentSessions
    errors = []

    def go(i):
        try:
            AgentSessions(tmp_path).register("r", "bob", f"a{i}-claude", f"s{i}", tmp_path)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=go, args=(i,)) for i in range(12)]
    [t.start() for t in threads]; [t.join() for t in threads]
    reg = AgentSessions(tmp_path)
    assert not errors and all(reg.lookup("r", "bob", f"a{i}-claude") == (f"s{i}", tmp_path) for i in range(12))


def test_session_placeholder_outside_a_resume_command_is_refused(tmp_path):
    from aletheore.council.agent_adapters import Spec, AdapterError, _user_adapter
    mine = _user_adapter("myagent", {"command": ["myagent", "--s", "{session}", "{instruction}"], "read_only_command": ["myagent", "{instruction}"]})
    plain = Spec("/bin/x", "hi", tmp_path, tmp_path / "m.json", None, (), False, None, None)
    with pytest.raises(AdapterError):
        mine.build(plain)


def test_the_sessions_file_is_parsed_once_until_it_changes(tmp_path):
    from aletheore.council.agent_sessions import AgentSessions
    reg = AgentSessions(tmp_path)
    reg.register("r", "bob", "bob-claude", "s1", tmp_path)
    first = reg._load()
    assert reg._load() is first                                   # same parsed object: no re-read
    AgentSessions(tmp_path).register("r", "bob", "bob-codex", "s2", tmp_path)   # another process changes the file
    assert reg.lookup("r", "bob", "bob-codex") == ("s2", tmp_path)


def test_a_rewrite_with_the_same_size_and_mtime_is_still_seen(tmp_path, monkeypatch):
    from aletheore.council import agent_sessions
    from aletheore.council.agent_sessions import AgentSessions
    monkeypatch.setattr(agent_sessions.time, "time", lambda: 1700000000.0)    # the saved timestamp must not change the file size
    reg = AgentSessions(tmp_path)
    reg.register("r", "bob", "bob-claude", "aaaa-1111", tmp_path)
    assert reg.lookup("r", "bob", "bob-claude")[0] == "aaaa-1111"
    stat = reg.path.stat()
    AgentSessions(tmp_path).register("r", "bob", "bob-claude", "bbbb-2222", tmp_path)   # same length
    os.utime(reg.path, ns=(stat.st_atime_ns, stat.st_mtime_ns))                         # and the old mtime
    assert reg.path.stat().st_size == stat.st_size
    assert reg.lookup("r", "bob", "bob-claude")[0] == "bbbb-2222"


def test_a_corrupt_sessions_file_is_kept_aside_not_erased(tmp_path):
    from aletheore.council.agent_sessions import AgentSessions
    reg = AgentSessions(tmp_path)
    reg.path.write_text('{"r|bob|bob-claude": {"session": "x"', encoding="utf-8")      # truncated
    reg.register("r", "bob", "bob-codex", "s2", tmp_path)
    assert reg.lookup("r", "bob", "bob-codex") == ("s2", tmp_path)
    (bad,) = list(tmp_path.glob("agent-sessions.json.bad-*"))
    assert "bob-claude" in bad.read_text(encoding="utf-8")
    reg.path.write_text("not json at all", encoding="utf-8")                           # corrupt again: the first copy must survive
    reg.register("r", "bob", "bob-claude", "s3", tmp_path)
    assert len(list(tmp_path.glob("agent-sessions.json.bad-*"))) == 2 and bad.exists()


def test_an_unreadable_file_stops_the_write_instead_of_erasing_entries(tmp_path, monkeypatch):
    from aletheore.council.agent_sessions import AgentSessions
    reg = AgentSessions(tmp_path)
    reg.register("r", "bob", "bob-claude", "s1", tmp_path)
    real = Path.read_bytes
    def locked(self, *a, **k):
        if self.name == "agent-sessions.json":
            raise PermissionError("held open by another process")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "read_bytes", locked)
    with pytest.raises(OSError):
        reg.register("r", "bob", "bob-codex", "s2", tmp_path)
    monkeypatch.undo()
    assert reg.lookup("r", "bob", "bob-claude") == ("s1", tmp_path)


def test_a_non_utf8_sessions_file_is_kept_aside_not_a_crash(tmp_path):
    from aletheore.council.agent_sessions import AgentSessions
    reg = AgentSessions(tmp_path)
    reg.path.write_bytes(b'{"x": "\xff\xfe"}')
    reg.register("r", "bob", "bob-claude", "s1", tmp_path)
    assert reg.lookup("r", "bob", "bob-claude") == ("s1", tmp_path)
    assert len(list(tmp_path.glob("agent-sessions.json.bad-*"))) == 1


def test_a_failed_write_after_setting_a_bad_file_aside_puts_it_back(tmp_path, monkeypatch):
    from aletheore.council import agent_sessions
    from aletheore.council.agent_sessions import AgentSessions
    reg = AgentSessions(tmp_path)
    reg.path.write_text("not json", encoding="utf-8")
    monkeypatch.setattr(agent_sessions.tempfile, "mkstemp", lambda **k: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        reg.register("r", "bob", "bob-claude", "s1", tmp_path)
    assert reg.path.read_text(encoding="utf-8") == "not json"


def test_a_failed_write_leaves_no_temp_file_and_a_failed_restore_names_the_kept_copy(tmp_path, monkeypatch):
    from aletheore.council import agent_sessions
    from aletheore.council.agent_sessions import AgentSessions
    reg = AgentSessions(tmp_path)
    reg.register("r", "bob", "bob-claude", "s1", tmp_path)
    real = agent_sessions.os.replace
    monkeypatch.setattr(agent_sessions.os, "replace", lambda a, b: (_ for _ in ()).throw(OSError("denied")) if str(b).endswith("agent-sessions.json") else real(a, b))
    with pytest.raises(OSError):
        reg.register("r", "bob", "bob-codex", "s2", tmp_path)
    assert not list(tmp_path.glob(".agent-sessions-*"))                       # the temp file was removed
    monkeypatch.undo()
    reg.path.write_text("not json", encoding="utf-8")
    monkeypatch.setattr(agent_sessions.os, "replace",
                        lambda a, b: (_ for _ in ()).throw(OSError("denied")) if str(b).endswith("agent-sessions.json") else real(a, b))
    with pytest.raises(OSError) as err:
        reg.register("r", "bob", "bob-codex", "s2", tmp_path)
    (aside,) = list(tmp_path.glob("agent-sessions.json.bad-*"))
    assert aside.name in str(err.value) and aside.read_text(encoding="utf-8") == "not json"


def test_the_original_error_type_and_errno_survive_a_failed_write(tmp_path, monkeypatch):
    import errno
    from aletheore.council import agent_sessions
    from aletheore.council.agent_sessions import AgentSessions
    reg = AgentSessions(tmp_path)
    reg.path.write_text("not json", encoding="utf-8")
    monkeypatch.setattr(agent_sessions.tempfile, "mkstemp", lambda **k: (_ for _ in ()).throw(PermissionError(errno.EACCES, "denied")))
    with pytest.raises(PermissionError) as err:
        reg.register("r", "bob", "bob-claude", "s1", tmp_path)
    assert err.value.errno == errno.EACCES
    assert reg.path.read_text(encoding="utf-8") == "not json" and "kept as" not in str(err.value)   # restored: no misleading note


def test_the_error_message_names_the_kept_file_and_keeps_type_and_errno(tmp_path, monkeypatch):
    import errno
    from aletheore.council import agent_sessions
    from aletheore.council.agent_sessions import AgentSessions
    reg = AgentSessions(tmp_path)
    reg.path.write_text("not json", encoding="utf-8")
    real_replace, real_mk = agent_sessions.os.replace, agent_sessions.tempfile.mkstemp
    def mk(**k):
        reg.path.write_text("{}", encoding="utf-8")        # another process wrote a file meanwhile: the put-back is skipped
        raise PermissionError(errno.EACCES, "denied")
    monkeypatch.setattr(agent_sessions.tempfile, "mkstemp", mk)
    with pytest.raises(PermissionError) as err:
        reg.register("r", "bob", "bob-claude", "s1", tmp_path)
    (aside,) = list(tmp_path.glob("agent-sessions.json.bad-*"))
    assert err.value.errno == errno.EACCES and aside.name in str(err.value) and "denied" in str(err.value)
