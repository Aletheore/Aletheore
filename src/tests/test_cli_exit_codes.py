"""Pin the exit codes documented for scan, index, and audit.

Each case stops before any real scan, network call, or LLM run: the path
checks, the workspace guard, and the unknown-agent check all run first.
"""

from typer.testing import CliRunner

from aletheore import ui
from aletheore.cli import app

runner = CliRunner()


def test_scan_missing_path_exits_1(tmp_path):
    result = runner.invoke(app, ["scan", str(tmp_path / "nope")])
    assert result.exit_code == 1
    assert "does not exist" in result.output


def test_scan_broad_directory_without_a_terminal_or_yes_exits_2(tmp_path, monkeypatch):
    monkeypatch.setattr(ui, "broad_directory_reason", lambda path: "your Desktop folder")
    monkeypatch.setattr(ui, "is_interactive", lambda: False)

    result = runner.invoke(app, ["scan", str(tmp_path)])

    assert result.exit_code == 2
    assert "--yes" in result.output


def test_scan_path_argument_and_path_option_conflict_exits_2(tmp_path):
    first = tmp_path / "one"
    second = tmp_path / "two"
    first.mkdir()
    second.mkdir()

    result = runner.invoke(app, ["scan", str(first), "--path", str(second)])

    assert result.exit_code == 2
    assert "different folders" in result.output


def test_index_without_a_prior_scan_exits_1(tmp_path):
    result = runner.invoke(app, ["index", str(tmp_path)])
    assert result.exit_code == 1
    assert "no evidence found" in result.output


def test_index_missing_path_exits_1(tmp_path):
    result = runner.invoke(app, ["index", str(tmp_path / "nope")])
    assert result.exit_code == 1
    assert "does not exist" in result.output


def test_index_path_argument_and_path_option_conflict_exits_2(tmp_path):
    first = tmp_path / "one"
    second = tmp_path / "two"
    first.mkdir()
    second.mkdir()

    result = runner.invoke(app, ["index", str(first), "--path", str(second)])

    assert result.exit_code == 2
    assert "different folders" in result.output


def test_audit_unknown_agent_exits_2(tmp_path):
    result = runner.invoke(app, ["audit", str(tmp_path), "--agent", "not-a-real-agent"])
    assert result.exit_code == 2
    assert "unknown agent" in result.output


def test_audit_missing_path_exits_1(tmp_path):
    result = runner.invoke(app, ["audit", str(tmp_path / "nope")])
    assert result.exit_code == 1
    assert "does not exist" in result.output
