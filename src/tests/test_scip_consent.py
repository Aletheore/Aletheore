"""Who may download tools and run a project's build for exact edges."""
import json

import pytest

from aletheore.scip import consent, provision


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("ALETHEORE_NO_EXACT_EDGES", raising=False)
    monkeypatch.delenv("ALETHEORE_NO_INDEXER_DOWNLOAD", raising=False)
    provision.set_downloads(None)


def _repo(tmp_path, *files):
    repo = tmp_path / "repo"
    repo.mkdir()
    for f in files:
        (repo / f).write_text("")
    return repo


def _asker(answers):
    seen = []

    def ask(question):
        seen.append(question)
        return answers.pop(0)
    ask.seen = seen
    return ask


def test_no_terminal_means_safe_and_no_downloads(tmp_path):
    plan = consent.resolve(_repo(tmp_path, "Cargo.toml", "go.mod"), None, "all", interactive=False)
    assert (plan.mode, plan.downloads) == ("safe", False)
    assert plan.notes and "--exact-edges" in plan.notes[0]


def test_explicit_flag_is_consent_to_everything(tmp_path):
    plan = consent.resolve(_repo(tmp_path, "Cargo.toml"), True, "all", interactive=False)
    assert (plan.mode, plan.downloads) == ("all", True)


def test_repository_file_cannot_raise_but_can_lower(tmp_path):
    repo = _repo(tmp_path, "Cargo.toml")
    assert consent.resolve(repo, None, "safe", interactive=True, ask=lambda q: True).mode == "safe"
    assert consent.resolve(repo, True, "off", interactive=False).mode == "all"  # only the user's own flag beats the file
    assert consent.resolve(repo, None, "off", interactive=True, ask=lambda q: True).mode == "off"


def test_off_switches_win(tmp_path, monkeypatch):
    repo = _repo(tmp_path, "Cargo.toml")
    assert consent.resolve(repo, False, "all", interactive=True, ask=lambda q: True).mode == "off"
    monkeypatch.setenv("ALETHEORE_NO_EXACT_EDGES", "1")
    assert consent.resolve(repo, True, "all", interactive=True, ask=lambda q: True).mode == "off"


def test_terminal_is_asked_both_questions_and_yes_allows_all(tmp_path):
    ask = _asker([True, True])
    plan = consent.resolve(_repo(tmp_path, "Cargo.toml"), None, "all", interactive=True, ask=ask)
    assert (plan.mode, plan.downloads) == ("all", True)
    assert len(ask.seen) == 2 and "executes code" in ask.seen[1]


def test_no_to_the_build_keeps_safe_mode_but_downloads_stay_allowed(tmp_path):
    plan = consent.resolve(_repo(tmp_path, "Cargo.toml"), None, "all", interactive=True, ask=_asker([True, False]))
    assert (plan.mode, plan.downloads) == ("safe", True)


def test_no_to_downloads_is_remembered_and_not_asked_again(tmp_path):
    repo = _repo(tmp_path, "go.mod")
    first = consent.resolve(repo, None, "all", interactive=True, ask=_asker([False]))
    assert first.downloads is False
    ask = _asker([])
    second = consent.resolve(repo, None, "all", interactive=True, ask=ask)
    assert second.downloads is False and ask.seen == []


def test_build_answer_is_per_repository(tmp_path):
    a = _repo(tmp_path, "Cargo.toml")
    b = tmp_path / "other"
    b.mkdir()
    (b / "Cargo.toml").write_text("")
    consent.resolve(a, None, "all", interactive=True, ask=_asker([True, True]))
    ask = _asker([False])
    plan_b = consent.resolve(b, None, "all", interactive=True, ask=ask)  # downloads already answered; builds asked for b
    assert plan_b.mode == "safe" and len(ask.seen) == 1
    again_a = consent.resolve(a, None, "all", interactive=True, ask=_asker([]))
    assert again_a.mode == "all"


def test_nothing_is_asked_when_no_language_needs_it(tmp_path):
    ask = _asker([])
    plan = consent.resolve(_repo(tmp_path), None, "all", interactive=True, ask=ask)
    assert ask.seen == [] and plan.mode == "all"
    assert not consent._state_file().exists()


def test_a_corrupt_state_file_is_treated_as_unanswered(tmp_path):
    consent._state_file().parent.mkdir(parents=True, exist_ok=True)
    consent._state_file().write_text("{not json")
    plan = consent.resolve(_repo(tmp_path, "Cargo.toml"), None, "all", interactive=False)
    assert plan.mode == "safe"
    assert json.loads(json.dumps(plan.notes))


def test_download_override_and_env(monkeypatch):
    provision.set_downloads(False)
    assert provision.downloads_allowed() is False
    provision.set_downloads(True)
    assert provision.downloads_allowed() is True
    monkeypatch.setenv("ALETHEORE_NO_INDEXER_DOWNLOAD", "1")
    assert provision.downloads_allowed() is False
    provision.set_downloads(None)


# ---- findings from the safety audit ----

def test_a_saved_yes_is_not_honoured_without_a_terminal(tmp_path):
    repo = _repo(tmp_path, "Cargo.toml")
    consent.resolve(repo, None, "all", interactive=True, ask=_asker([True, True]))
    assert consent.resolve(repo, None, "all", interactive=True, ask=_asker([])).mode == "all"
    assert consent.resolve(repo, None, "all", interactive=False).mode == "safe"


def test_a_saved_yes_is_asked_again_when_the_build_files_change(tmp_path):
    repo = _repo(tmp_path, "Cargo.toml")
    consent.resolve(repo, None, "all", interactive=True, ask=_asker([True, True]))
    (repo / "build.rs").write_text("fn main() { /* new */ }")
    ask = _asker([False])
    plan = consent.resolve(repo, None, "all", interactive=True, ask=ask)
    assert plan.mode == "safe" and len(ask.seen) == 1 and ask.seen[0].startswith("This repository's build files changed")
    (repo / "build.rs").unlink()  # back to what was approved, but the refusal was recorded
    assert consent.resolve(repo, None, "all", interactive=True, ask=_asker([True])).mode == "all"


def test_a_wrong_shaped_state_file_is_ignored_not_a_crash(tmp_path):
    consent._state_file().parent.mkdir(parents=True, exist_ok=True)
    consent._state_file().write_text(json.dumps({"downloads": "yes", "builds": ["x"]}))
    plan = consent.resolve(_repo(tmp_path, "Cargo.toml"), None, "all", interactive=False)
    assert plan.mode == "safe"


@pytest.mark.skipif(__import__("os").name == "nt", reason="POSIX permissions")
def test_a_state_file_others_can_write_is_not_believed(tmp_path):
    import os
    repo = _repo(tmp_path, "Cargo.toml")
    consent.resolve(repo, None, "all", interactive=True, ask=_asker([True, True]))
    os.chmod(consent._state_file(), 0o666)
    ask = _asker([False, False])
    assert consent.resolve(repo, None, "all", interactive=True, ask=ask).mode == "safe"
    assert len(ask.seen) == 2  # both questions asked again


def test_the_state_file_is_private(tmp_path):
    import os
    import stat
    consent.resolve(_repo(tmp_path, "go.mod"), None, "all", interactive=True, ask=_asker([True]))
    if os.name != "nt":
        assert stat.S_IMODE(consent._state_file().stat().st_mode) == 0o600


def test_child_processes_do_not_inherit_secrets(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghs_secret")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "x")
    monkeypatch.setenv("LC_ALL", "C")
    env = provision.child_env({"PATH": "/runtime/bin", "JAVA_HOME": "/runtime"})
    assert "GITHUB_TOKEN" not in env and "AWS_SECRET_ACCESS_KEY" not in env
    assert env["PATH"].startswith("/runtime/bin") and env["JAVA_HOME"] == "/runtime" and env["LC_ALL"] == "C"
    assert env["GOTOOLCHAIN"] == "local" and env["npm_config_ignore_scripts"] == "true"
