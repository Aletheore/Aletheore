import pytest
from typer.testing import CliRunner

from aletheore.cli import app

runner = CliRunner()

TRACE = 'Traceback (most recent call last):\n  File "/srv/app/main.py", line 5, in get_user\nKeyError: id\n'


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("def other():\n    pass\n\n\ndef get_user(user_id):\n    return {}\n")
    result = runner.invoke(app, ["scan", str(repo), "--no-check-vulnerabilities", "--no-check-licenses"])
    assert result.exit_code == 0, result.output
    return repo


def test_runtime_error_resolves_stdin_trace(repo):
    out = runner.invoke(app, ["runtime-error", str(repo)], input=TRACE)

    assert out.exit_code == 0, out.output
    assert "KeyError: id" in out.output
    assert "main.py:5 in get_user" in out.output
    assert "[exact]" in out.output


def test_runtime_error_reads_a_file(repo, tmp_path):
    trace = tmp_path / "trace.txt"
    trace.write_text(TRACE)

    out = runner.invoke(app, ["runtime-error", str(repo), "--file", str(trace)])

    assert out.exit_code == 0
    assert "get_user" in out.output


def test_runtime_error_exits_1_for_text_without_frames(repo):
    out = runner.invoke(app, ["runtime-error", str(repo)], input="just some text")

    assert out.exit_code == 1


def test_runtime_error_exits_1_when_the_repo_was_not_scanned(tmp_path):
    out = runner.invoke(app, ["runtime-error", str(tmp_path)], input=TRACE)

    assert out.exit_code == 1


def test_runtime_error_exits_1_for_a_missing_file(repo, tmp_path):
    out = runner.invoke(app, ["runtime-error", str(repo), "--file", str(tmp_path / "nope.txt")])

    assert out.exit_code == 1


def test_runtime_error_prints_the_cause_of_a_chained_exception(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "cfg.py").write_text("def load():\n    pass\n\n\ndef parse():\n    pass\n")
    assert runner.invoke(app, ["scan", str(repo), "--no-check-vulnerabilities", "--no-check-licenses"]).exit_code == 0
    trace = (
        "Traceback (most recent call last):\n  File \"/srv/cfg.py\", line 6, in parse\nValueError: bad\n\n"
        "The above exception was the direct cause of the following exception:\n\n"
        "Traceback (most recent call last):\n  File \"/srv/cfg.py\", line 2, in load\nRuntimeError: config failed\n"
    )

    out = runner.invoke(app, ["runtime-error", str(repo)], input=trace)

    assert out.exit_code == 0
    assert out.output.index("RuntimeError: config failed") < out.output.index("caused by:") < out.output.index("ValueError: bad")
    assert "cfg.py:6 in parse" in out.output


def test_runtime_error_rejects_a_commit_it_cannot_find(repo):
    out = runner.invoke(app, ["runtime-error", str(repo), "--commit", "deadbeef"], input=TRACE)

    assert out.exit_code == 1
    assert "deadbeef" in out.output
