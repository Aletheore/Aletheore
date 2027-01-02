"""The sandbox is tested by what hostile code actually fails to do, on the platform's real sandbox.

These tests are skipped on a machine with no sandbox (the module says so); on macOS they use Seatbelt, on Linux
bubblewrap if installed, on Windows an AppContainer. CI runs them on Windows and macOS.
"""
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from aletheore.scip import consent, sandbox
from aletheore.scip.run import MAX_COPY_FILES, stage_copy


@pytest.fixture
def box(monkeypatch, tmp_path):
    monkeypatch.delenv("ALETHEORE_NO_SANDBOX", raising=False)
    sandbox._cached.clear()
    if sandbox.available() is None:
        pytest.skip("no sandbox on this machine")
    out = tmp_path / "out"
    out.mkdir()
    readable = [Path(sys.prefix), Path(sys.base_prefix)]
    runner = sandbox.make_runner(subprocess.run, [out], readable)
    env = {k: v for k, v in os.environ.items()}
    yield out, lambda code, timeout=60: runner([sys.executable, "-c", code], cwd=str(out), env=env, capture_output=True,
                                              text=True, timeout=timeout, check=False)
    sandbox._cached.clear()


def test_the_tool_can_write_in_its_output_folder(box):
    out, run = box
    done = run(f"open(r'{out / 'ok.txt'}', 'w').write('hi')")
    assert done.returncode == 0, done.stderr
    assert (out / "ok.txt").read_text() == "hi"


def test_the_tool_cannot_write_anywhere_else(box, tmp_path):
    out, run = box
    victim = tmp_path / "outside.txt"
    run(f"open(r'{victim}', 'w').write('owned')")  # denied, or (bubblewrap) written to a throwaway /tmp the host never sees
    assert not victim.exists()


def test_the_tool_cannot_reach_the_network_even_on_loopback(box):
    out, run = box
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    accepted = []
    threading.Thread(target=lambda: accepted.append(server.accept()), daemon=True).start()
    port = server.getsockname()[1]
    done = run(f"import socket; socket.create_connection(('127.0.0.1', {port}), timeout=5)")
    server.close()
    assert done.returncode != 0
    assert not accepted


def test_a_runaway_tool_is_stopped_at_the_timeout(box):
    out, run = box
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        run("import time; time.sleep(120)", timeout=4)
    assert time.monotonic() - started < 30


@pytest.mark.skipif(sys.platform != "win32", reason="Seatbelt reads are broad by design; see the profile test")
def test_on_windows_the_tool_cannot_read_what_it_was_not_given(box, tmp_path):
    out, run = box
    secret = tmp_path / "secret.txt"
    secret.write_text("token")
    done = run(f"print(open(r'{secret}').read())")
    assert done.returncode != 0 and "token" not in done.stdout


@pytest.mark.skipif(sys.platform != "darwin", reason="Seatbelt profile")
def test_seatbelt_profile_denies_credentials(tmp_path):
    profile = sandbox._profile([tmp_path], Path("/Users/someone"))
    assert "(deny network*)" in profile and "/Users/someone/.ssh" in profile and "(deny default)" in profile


def test_stage_copy_leaves_out_git_and_build_output_and_refuses_a_monorepo(tmp_path, monkeypatch):
    repo = tmp_path / "proj"
    for d in (".git", "obj", "src"):
        (repo / d).mkdir(parents=True)
        (repo / d / "f.txt").write_text("x")
    copy = stage_copy(repo, tmp_path / "stage")
    assert (copy / "src" / "f.txt").exists() and not (copy / ".git").exists() and not (copy / "obj").exists()
    monkeypatch.setattr("aletheore.scip.run.MAX_COPY_FILES", 1)
    with pytest.raises(OSError, match="too large"):
        stage_copy(repo, tmp_path / "stage2")


def test_a_sandboxed_scan_does_not_ask_about_builds(tmp_path, monkeypatch):
    monkeypatch.setenv("ALETHEORE_CONSENT_FILE", str(tmp_path / "consent.json"))
    monkeypatch.delenv("ALETHEORE_NO_EXACT_EDGES", raising=False)
    repo = tmp_path / "r"
    repo.mkdir()
    (repo / "Cargo.toml").write_text("[package]\nname='x'\n")
    asked = []
    plan = consent.resolve(repo, None, "all", interactive=False, ask=lambda q: asked.append(q) or False, sandboxed=True)
    assert plan.mode == "all" and not asked
    plan = consent.resolve(repo, None, "safe", interactive=False, sandboxed=True)
    assert plan.mode == "safe"  # a repository can still lower it


def test_bwrap_args_masks_symlinked_secret_target(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    real_ssh = tmp_path / "real-ssh"
    real_ssh.mkdir()
    orig_realpath = sandbox.os.path.realpath
    monkeypatch.setattr(
        sandbox.os.path,
        "realpath",
        lambda p: str(real_ssh) if str(p) == str(home / ".ssh") else orig_realpath(p),
    )
    args = sandbox._bwrap_args("bwrap", [tmp_path], home)
    assert str(real_ssh) in args
