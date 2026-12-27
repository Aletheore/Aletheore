"""Pin the exit codes documented for scan, index, audit, query, dependents, cycles, healthcheck and dashboard.

Each case stops before any real scan, network call, or LLM run: the path
checks, the workspace guard, and the unknown-agent check all run first, and
the cases that need a scan use a small evidence dict instead.
"""

import socket
import urllib.error
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from aletheore import ui
from aletheore.cli import app

runner = CliRunner()

# a.py and b.py import each other; nothing imports c.py.
EVIDENCE = {
    "scanned_at": "2999-01-01T00:00:00+00:00",
    "repository": {
        "modules": [
            {"path": "a.py", "language": "python", "imports": ["b.py"], "imported_by": ["b.py"]},
            {"path": "b.py", "language": "python", "imports": ["a.py"], "imported_by": ["a.py"]},
            {"path": "c.py", "language": "python", "imports": [], "imported_by": []},
        ],
        "unparseable_files": [],
        "api_endpoints": {"endpoints": [{"method": "GET", "path": "/health", "file": "a.py"}]},
        "database": {"schema": {"checked": False, "reason": "not asked for"}},
    },
}

# The arguments each command needs before it gets as far as the path and evidence checks.
COMMANDS = {
    "dependents": ["dependents", "a.py"],
    "cycles": ["cycles"],
    "healthcheck": ["healthcheck", "--base-url", "http://localhost:5000"],
    "dashboard": ["dashboard"],
}


def _run_with_evidence(*args):
    with patch("aletheore.cli.load_evidence", return_value=EVIDENCE):
        result = runner.invoke(app, list(args))
    # An uncaught exception also reports exit code 1, so make sure the command chose its own.
    assert result.exception is None or isinstance(result.exception, SystemExit)
    return result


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


@pytest.mark.parametrize("command", COMMANDS)
def test_missing_path_exits_1(tmp_path, command):
    result = runner.invoke(app, [*COMMANDS[command], "--path", str(tmp_path / "nope")])
    assert result.exit_code == 1
    assert "does not exist" in result.output


@pytest.mark.parametrize("command", COMMANDS)
def test_path_argument_and_path_option_conflict_exits_2(tmp_path, command):
    first = tmp_path / "one"
    second = tmp_path / "two"
    first.mkdir()
    second.mkdir()

    result = runner.invoke(app, [*COMMANDS[command], str(first), "--path", str(second)])

    assert result.exit_code == 2
    assert "different folders" in result.output


@pytest.mark.parametrize("command", ["dependents", "cycles", "healthcheck"])
def test_without_a_prior_scan_exits_1(tmp_path, command):
    result = runner.invoke(app, [*COMMANDS[command], "--path", str(tmp_path)])
    assert result.exit_code == 1
    assert "no evidence found" in result.output


def test_query_without_a_kind_exits_0():
    assert runner.invoke(app, ["query"]).exit_code == 0


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["no-such-kind"], "not a valid query kind"),
        (["imports"], "requires a target argument"),
        (["ast-pattern", "(identifier) @x"], "requires --language"),
        (["search-codebase", "how does auth work?"], "error:"),
        (["ownership"], "no evidence found"),
    ],
)
def test_query_that_cannot_be_answered_exits_1(tmp_path, args, message):
    if args == ["imports"]:
        result = _run_with_evidence("query", *args, "--path", str(tmp_path))
    else:
        result = runner.invoke(app, ["query", *args, "--path", str(tmp_path)])
    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert message in result.output


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["imports", "nope.py"], "nope.py"),
        (["schema"], "schema mapping not run"),
        (["imports", "a.py", "--no-tests"], "are supported for"),
    ],
)
def test_query_the_scan_does_not_cover_exits_1(tmp_path, args, message):
    result = _run_with_evidence("query", *args, "--path", str(tmp_path))
    assert result.exit_code == 1
    assert message in result.output


def test_query_missing_path_exits_1(tmp_path):
    result = runner.invoke(app, ["query", "ownership", "--path", str(tmp_path / "nope")])
    assert result.exit_code == 1
    assert "does not exist" in result.output


def test_query_file_path_exits_1(tmp_path):
    plain_file = tmp_path / "file.py"
    plain_file.write_text("x = 1\n", encoding="utf-8")
    for args in (
        ["query", "ownership", "--path", str(plain_file)],
        ["query", "ast-pattern", "(identifier) @x", "--language", "python", "--path", str(plain_file)],
    ):
        result = runner.invoke(app, args)
        assert result.exit_code == 1
        assert result.stdout == ""
        assert "not a directory" in result.stderr


@pytest.mark.parametrize("args", [["--k", "0"], ["--path", ""]])
def test_query_invalid_option_value_exits_2(args):
    assert runner.invoke(app, ["query", "ownership", *args]).exit_code == 2


def test_dependents_exit_codes_with_a_scan(tmp_path):
    assert _run_with_evidence("dependents", "c.py", str(tmp_path)).exit_code == 0

    result = _run_with_evidence("dependents", "nope.py", str(tmp_path))
    assert result.exit_code == 1
    assert "nope.py" in result.output


def test_dependents_without_a_file_exits_2():
    assert runner.invoke(app, ["dependents"]).exit_code == 2


def test_cycles_exits_0_when_it_finds_a_cycle(tmp_path):
    result = _run_with_evidence("cycles", str(tmp_path))
    assert result.exit_code == 0
    assert "a.py" in result.output


@pytest.mark.parametrize("extra_args", [[], ["--json"]])
def test_healthcheck_without_base_url_exits_1(tmp_path, extra_args):
    result = runner.invoke(app, ["healthcheck", str(tmp_path), *extra_args])
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "--base-url is required" in result.stderr


def test_healthcheck_base_url_that_is_not_http_exits_1(tmp_path):
    result = _run_with_evidence("healthcheck", str(tmp_path), "--base-url", "file:///etc")
    assert result.exit_code == 1
    assert "error:" in result.output


def test_healthcheck_unreachable_endpoint_exits_1(tmp_path):
    with patch(
        "aletheore.healthcheck._NO_REDIRECT_OPENER.open",
        side_effect=urllib.error.URLError("connection refused"),
    ):
        # --json, because the text report has its own tests in test_cli.py.
        result = _run_with_evidence(
            "healthcheck", str(tmp_path), "--base-url", "http://localhost:5000", "--json"
        )
    assert result.exit_code == 1


def test_dashboard_port_out_of_range_exits_1(tmp_path):
    result = runner.invoke(app, ["dashboard", str(tmp_path), "--port", "70000"])
    assert result.exit_code == 1
    assert "--port must be between" in result.output


def test_dashboard_port_in_use_exits_1(tmp_path):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker:
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        port = blocker.getsockname()[1]
        result = runner.invoke(app, ["dashboard", str(tmp_path), "--port", str(port)])
    assert result.exit_code == 1
    assert "already in use" in result.output


def test_dashboard_without_a_scan_or_a_terminal_exits_1(tmp_path, monkeypatch):
    monkeypatch.setattr(ui, "is_interactive", lambda: False)
    monkeypatch.setattr("aletheore.cli._port_is_available", lambda host, port: True)

    result = runner.invoke(app, ["dashboard", str(tmp_path)])

    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)


def test_dashboard_broad_directory_without_a_terminal_or_yes_exits_2(tmp_path, monkeypatch):
    monkeypatch.setattr(ui, "broad_directory_reason", lambda path: "your Desktop folder")
    monkeypatch.setattr(ui, "is_interactive", lambda: False)

    result = runner.invoke(app, ["dashboard", str(tmp_path)])

    assert result.exit_code == 2
    assert "--yes" in result.output


def test_dashboard_export_without_a_scan_exits_1(tmp_path):
    result = runner.invoke(app, ["dashboard", str(tmp_path), "--export", str(tmp_path / "map.html")])
    assert result.exit_code == 1
    assert "no usable scan" in result.output
