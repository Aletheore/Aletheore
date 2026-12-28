import json
import subprocess
import sys
import time
import tomllib
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest
import typer.main
from typer.testing import CliRunner

from aletheore.cli import (
    QUERY_KIND_CHOICES,
    QUERY_KIND_GROUPS,
    _resolve_path,
    _aletheore_command,
    _claude_desktop_config_path,
    _claude_desktop_server_name, 
    _windsurf_config_path,
    _ElapsedTicker,
    _MCP_CLIENT_CONFIGS,
    _make_progress_printer,
    _opencode_entry,
    _print_query_result,
    _stdio_entry,
    _write_config_file_no_symlink_follow,
    _write_json_mcp_client_config,
    _write_toml_mcp_client_config,
    app,
)
from aletheore import skill_hub
from aletheore.device_auth import DeviceFlowError
from aletheore.preferences import is_crash_reporting_enabled, set_crash_reporting_enabled
from aletheore.evidence import EVIDENCE_VERSION
from aletheore.query import QUERY_FUNCTIONS
from aletheore.git_intel.analyzer import GIT_ANALYSIS_RESOURCE_EXIT_CODE, GitAnalysisError
from tests.air_fixtures import minimal_air_evidence
from aletheore.report import (
    AmbiguousAdapterError,
    NoAdapterAvailableError,
    build_instruction,
    run_reasoning_phase,
    select_adapter,
)
from tests.symlinks import symlink_or_skip

runner = CliRunner()


@pytest.fixture(autouse=True)
def _no_network_pull_merge(monkeypatch):
    # login() now runs a best-effort skill-hub pull-merge over the network;
    # keep every test offline by default. The pull-merge test overrides this.
    from aletheore import skill_hub_sync

    monkeypatch.setattr(skill_hub_sync, "pull_merge_custom_skills", lambda *a, **k: None)


@pytest.fixture(autouse=True)
def _no_network_managed_token_revoke(monkeypatch):
    # logout now revokes the saved managed-audit token over the network;
    # keep every test offline by default. The dedicated tests override this.
    from aletheore import device_auth

    monkeypatch.setattr(device_auth, "revoke_managed_audit_token", lambda *a, **k: None)


def test_print_query_result_falls_back_to_json_on_encoding_failure(capsys, monkeypatch):
    from aletheore.toon_encoding import ToonEncodingError

    def _boom(_data):
        raise ToonEncodingError("simulated failure")

    monkeypatch.setattr("aletheore.cli.to_toon", _boom)

    _print_query_result({"symbols": ["a", "b"]})

    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "falling back to JSON" in combined
    assert '"symbols"' in combined
    assert '"a"' in combined
    assert '"b"' in combined


def test_importing_cli_does_not_eagerly_load_heavy_dependencies():
    # dashboard/mcp_server/search_index pull in lancedb+pyarrow+pandas+mcp+jsonschema -
    # importing aletheore.cli must not drag that stack in for every single command
    # (scan, audit, query, --help, ...), only for the specific commands that need it
    # (dashboard, mcp, query answer/search-codebase). Run in a fresh subprocess since
    # other test modules in this same pytest session may have already imported these
    # heavy modules, which would make an in-process check meaningless.
    result = subprocess.run(
        [sys.executable, "-c", "import aletheore.cli; import sys; print('lancedb' in sys.modules)"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "False"


def make_adapter(name: str, available: bool):
    adapter = MagicMock()
    adapter.name = name
    adapter.is_available.return_value = available
    return adapter


def test_select_adapter_returns_only_available_one():
    a = make_adapter("claude", True)
    b = make_adapter("cursor", False)
    with patch("builtins.input", return_value="1"):
        result = select_adapter([a, b], forced_name=None, interactive=True)
    assert result is a


def test_select_adapter_raises_when_none_available():
    a = make_adapter("claude", False)
    with pytest.raises(NoAdapterAvailableError):
        select_adapter([a], forced_name=None, interactive=False)


def test_select_adapter_raises_when_multiple_and_not_interactive_and_no_flag():
    a = make_adapter("claude", True)
    b = make_adapter("cursor", True)
    with pytest.raises(AmbiguousAdapterError):
        select_adapter([a, b], forced_name=None, interactive=False)


def test_select_adapter_always_prompts_interactively_even_with_one_available():
    a = make_adapter("claude", True)
    with patch("builtins.input", return_value="1") as mock_input:
        result = select_adapter([a], forced_name=None, interactive=True)
    assert result is a
    mock_input.assert_called_once()


def test_select_adapter_raises_when_not_interactive_even_with_one_available():
    a = make_adapter("claude", True)
    with pytest.raises(AmbiguousAdapterError):
        select_adapter([a], forced_name=None, interactive=False)


def test_select_adapter_honors_forced_name():
    a = make_adapter("claude", True)
    b = make_adapter("cursor", True)
    result = select_adapter([a, b], forced_name="cursor", interactive=False)
    assert result is b


def test_select_adapter_reprompts_on_non_numeric_input():
    # Real bug found via audit: a non-numeric answer raised a raw
    # ValueError from int(choice), uncaught by this function's only
    # caller (cli.py only catches NoAdapterAvailableError/
    # AmbiguousAdapterError) - a mistyped answer crashed the whole
    # command with an unhandled traceback instead of a clean re-prompt.
    a = make_adapter("claude", True)
    b = make_adapter("cursor", True)
    with patch("builtins.input", side_effect=["not a number", "2"]):
        result = select_adapter([a, b], forced_name=None, interactive=True)
    assert result is b


def test_select_adapter_reprompts_on_out_of_range_choice():
    # Same bug, the out-of-range half: an IndexError from the list access,
    # equally uncaught by the only caller.
    a = make_adapter("claude", True)
    b = make_adapter("cursor", True)
    with patch("builtins.input", side_effect=["99", "0", "1"]):
        result = select_adapter([a, b], forced_name=None, interactive=True)
    assert result is a


def test_select_adapter_raises_after_repeated_invalid_input():
    a = make_adapter("claude", True)
    with patch("builtins.input", return_value="not a number"):
        with pytest.raises(NoAdapterAvailableError):
            select_adapter([a], forced_name=None, interactive=True)


def test_build_instruction_references_manual_and_evidence():
    instruction = build_instruction(manual_dir="manual")
    assert "manual" in instruction
    assert ".aletheore/air.toon" in instruction


def test_run_reasoning_phase_writes_report(tmp_path):
    repo = tmp_path
    (repo / ".aletheore").mkdir()
    (repo / ".aletheore" / "air.json").write_text("{}")

    adapter = MagicMock()
    adapter.invoke.return_value = "# Audit Report\n\nfindings here\n"

    report_path = run_reasoning_phase(adapter, repo_path=str(repo), manual_dir="manual")

    written = Path(report_path)
    assert written == repo / ".aletheore" / "audit-report.md"
    # The agent never wrote the file itself (only mtime-checked, and this
    # MagicMock's invoke() has no side effect), so the fallback path applies
    # and prepends a provenance notice ahead of the agent's raw output.
    content = written.read_text()
    assert content.startswith("> **Note:**")
    assert content.endswith("# Audit Report\n\nfindings here\n")
    adapter.invoke.assert_called_once()


def test_run_reasoning_phase_does_not_clobber_report_the_agent_wrote_itself(tmp_path):
    repo = tmp_path
    (repo / ".aletheore").mkdir()
    (repo / ".aletheore" / "air.json").write_text("{}")
    report_file = repo / ".aletheore" / "audit-report.md"

    def fake_invoke(instruction, cwd):
        # Simulate an agent (e.g. Claude Code with tool access) that writes
        # the report itself via its own file tools, per the instruction, and
        # only returns a short wrap-up message as its actual return value -
        # not the report content.
        report_file.write_text("# Real Audit Report\n\nreal findings here\n")
        return "I read the manual and evidence, then wrote the audit report."

    adapter = MagicMock()
    adapter.invoke.side_effect = fake_invoke

    report_path = run_reasoning_phase(adapter, repo_path=str(repo), manual_dir="manual")

    written = Path(report_path)
    assert written.read_text() == "# Real Audit Report\n\nreal findings here\n"


def test_main_with_no_command_shows_banner_and_exits_cleanly():
    with patch("aletheore.cli._check_for_update", return_value="up to date"):
        result = runner.invoke(app, [])

    assert result.exit_code == 0
    assert "ALETHEORE" in result.output
    assert "scan" in result.output and "audit" in result.output


def test_main_with_no_command_shows_support_contact():
    with patch("aletheore.cli._check_for_update", return_value="up to date"):
        result = runner.invoke(app, [])

    assert result.exit_code == 0
    assert "support@aletheore.com" in result.output


def test_main_pins_stdout_and_stderr_to_utf8_before_running_the_cli(monkeypatch):
    # Real risk, same root cause as the file-I/O encoding fixes elsewhere in
    # this codebase (see test_evidence.py): PEP 528 forces UTF-8 for
    # Windows' literal interactive console since Python 3.6, but that
    # guarantee doesn't extend to redirected/piped stdout
    # (`aletheore scan > out.txt`) - those still fall back to the OS's
    # legacy locale-default codepage. This CLI's dozens of print()/
    # console.print() calls can carry non-ASCII, repo-derived content
    # (file paths, commit metadata, exception messages), so main() pins
    # both streams to UTF-8 once, before app() runs.
    from aletheore.cli import main

    reconfigure_calls = []

    class _FakeStream:
        def reconfigure(self, **kwargs):
            reconfigure_calls.append(kwargs)

    monkeypatch.setattr("aletheore.cli.sys.stdout", _FakeStream())
    monkeypatch.setattr("aletheore.cli.sys.stderr", _FakeStream())
    monkeypatch.setattr("aletheore.cli.app", lambda: None)
    # Unrelated to this test's concern (stream encoding) - without this,
    # main()'s new first-run crash-reporting notice tries to console.print
    # to the fake stream above, which has no .write().
    monkeypatch.setattr("aletheore.cli.has_shown_crash_reporting_notice", lambda: True)

    main()

    assert reconfigure_calls == [
        {"encoding": "utf-8", "errors": "backslashreplace"},
        {"encoding": "utf-8", "errors": "backslashreplace"},
    ]


def test_main_tolerates_a_stdout_stream_with_no_reconfigure_method(monkeypatch):
    # pytest's own capture, some CI runners, and frozen/embedded
    # interpreters can replace sys.stdout/stderr with a stream that has no
    # reconfigure() (added to TextIOWrapper in Python 3.7) - main() must
    # not crash the CLI on startup just because encoding-pinning isn't
    # available in that environment.
    from aletheore.cli import main

    class _StreamWithNoReconfigure:
        pass

    monkeypatch.setattr("aletheore.cli.sys.stdout", _StreamWithNoReconfigure())
    monkeypatch.setattr("aletheore.cli.sys.stderr", _StreamWithNoReconfigure())
    monkeypatch.setattr("aletheore.cli.app", lambda: None)
    # Unrelated to this test's concern (stream encoding) - without this,
    # main()'s new first-run crash-reporting notice tries to console.print
    # to the fake stream above, which has no .write().
    monkeypatch.setattr("aletheore.cli.has_shown_crash_reporting_notice", lambda: True)

    main()  # must not raise


def test_main_initializes_cli_sentry_before_running_the_cli(monkeypatch):
    from aletheore.cli import main

    calls = []
    monkeypatch.setattr("aletheore.cli.init_cli_sentry", lambda: calls.append("init"))
    monkeypatch.setattr("aletheore.cli.has_shown_crash_reporting_notice", lambda: True)
    monkeypatch.setattr("aletheore.cli.app", lambda: calls.append("app"))

    main()

    assert calls == ["init", "app"]


def test_main_prints_first_run_notice_once(monkeypatch):
    from aletheore.cli import main

    monkeypatch.delenv("ALETHEORE_CRASH_REPORTING", raising=False)

    monkeypatch.setattr("aletheore.cli.init_cli_sentry", lambda: None)
    monkeypatch.setattr("aletheore.cli.has_shown_crash_reporting_notice", lambda: False)
    marked = []
    monkeypatch.setattr(
        "aletheore.cli.mark_crash_reporting_notice_shown", lambda: marked.append(True)
    )
    monkeypatch.setattr("aletheore.cli.app", lambda: None)

    main()

    assert marked == [True]


@pytest.mark.parametrize(
    ("args", "should_save"),
    [([".", "--dry-run"], False), (["--dry-run", "--", "."], False), (["--", "--dry-run"], True)],
)
def test_main_mcp_install_notice_respects_dry_run(monkeypatch, args, should_save):
    from aletheore.cli import main

    monkeypatch.setattr(sys, "argv", ["aletheore", "mcp-install", *args])
    monkeypatch.setattr("aletheore.cli.init_cli_sentry", lambda: None)
    monkeypatch.setattr("aletheore.cli.is_crash_reporting_enabled", lambda: True)
    monkeypatch.setattr("aletheore.cli.has_shown_crash_reporting_notice", lambda: False)
    mark = MagicMock()
    monkeypatch.setattr("aletheore.cli.mark_crash_reporting_notice_shown", mark)
    monkeypatch.setattr("aletheore.cli.app", lambda: None)

    main()

    assert mark.called is should_save


def test_main_omits_first_run_notice_when_already_shown(monkeypatch, capsys):
    from aletheore.cli import main

    monkeypatch.setattr("aletheore.cli.init_cli_sentry", lambda: None)
    monkeypatch.setattr("aletheore.cli.has_shown_crash_reporting_notice", lambda: True)
    monkeypatch.setattr("aletheore.cli.app", lambda: None)

    main()

    output = capsys.readouterr()
    assert "crashes" not in output.out
    assert "crashes" not in output.err


def test_main_first_run_notice_goes_to_stderr_not_stdout(monkeypatch, capsys):
    from aletheore.cli import main

    monkeypatch.delenv("ALETHEORE_CRASH_REPORTING", raising=False)

    monkeypatch.setattr("aletheore.cli.init_cli_sentry", lambda: None)
    monkeypatch.setattr("aletheore.cli.has_shown_crash_reporting_notice", lambda: False)
    monkeypatch.setattr("aletheore.cli.mark_crash_reporting_notice_shown", lambda: None)
    monkeypatch.setattr("aletheore.cli.app", lambda: None)

    main()

    output = capsys.readouterr()
    assert "crashes" not in output.out
    assert "crashes" in output.err
    # Product decision (2026-10-08): the first-run disclosure must say
    # explicitly that only crashes - not general usage - are ever
    # monitored, closing the privacy-stance tension the backward PR audit
    # of #915-977 flagged on PR #961.
    assert "crashes only" in output.err


def test_main_reports_an_unhandled_exception_to_sentry_and_reraises(monkeypatch, capsys):
    from aletheore.cli import main

    monkeypatch.setattr("aletheore.cli.init_cli_sentry", lambda: None)
    monkeypatch.setattr("aletheore.cli.has_shown_crash_reporting_notice", lambda: True)
    monkeypatch.setattr("aletheore.cli.is_crash_reporting_enabled", lambda: True)

    def _boom():
        raise RuntimeError("boom")

    monkeypatch.setattr("aletheore.cli.app", _boom)
    captured = []
    monkeypatch.setattr(
        "aletheore.cli.sentry_sdk.capture_exception", lambda exc: captured.append(exc)
    )

    with pytest.raises(RuntimeError, match="boom"):
        main()

    assert len(captured) == 1
    output = capsys.readouterr()
    # Final-review finding: `aletheore mcp` uses stdout as a JSON-RPC
    # protocol channel, and `diff`/`--format sarif` output is often
    # redirected or piped - an unrelated crash-reporting line on stdout
    # would corrupt either. Must go to stderr.
    assert "This crash report" not in output.out
    assert "This crash report" in output.err
    # Product decision (2026-10-08): the per-crash disclosure must say what
    # a report contains and that no usage data is collected. It must not
    # claim "no other data": the event also carries the exception message
    # and breadcrumbs (home directory redacted), not just the stack trace.
    assert "stack trace" in output.err
    assert "No usage data is collected" in output.err
    assert "no other data" not in output.err


def test_main_does_not_report_when_crash_reporting_is_disabled(monkeypatch):
    from aletheore.cli import main

    monkeypatch.setattr("aletheore.cli.init_cli_sentry", lambda: None)
    monkeypatch.setattr("aletheore.cli.has_shown_crash_reporting_notice", lambda: True)
    monkeypatch.setattr("aletheore.cli.is_crash_reporting_enabled", lambda: False)
    monkeypatch.setattr(
        "aletheore.cli.app", lambda: (_ for _ in ()).throw(RuntimeError("boom"))
    )
    captured = []
    monkeypatch.setattr(
        "aletheore.cli.sentry_sdk.capture_exception", lambda exc: captured.append(exc)
    )

    with pytest.raises(RuntimeError):
        main()

    assert captured == []


@pytest.mark.skipif(
    sys.platform == "win32", reason="Windows holds an open handle on a process's own cwd; rmdir() on it raises PermissionError"
)
def test_main_exits_cleanly_without_reporting_when_cwd_was_deleted(
    monkeypatch, tmp_path, capsys
):
    # Sentry ALETHEORE-CLI-2: running from a deleted directory made every
    # command die in Path(".").resolve() and report a crash.
    from aletheore.cli import main

    doomed = tmp_path / "doomed"
    doomed.mkdir()
    monkeypatch.chdir(doomed)
    doomed.rmdir()

    init_calls = []
    monkeypatch.setattr("aletheore.cli.init_cli_sentry", lambda: init_calls.append(1))
    monkeypatch.setattr("aletheore.cli.has_shown_crash_reporting_notice", lambda: True)
    monkeypatch.setattr("aletheore.cli.is_crash_reporting_enabled", lambda: True)
    app_calls = []
    monkeypatch.setattr("aletheore.cli.app", lambda: app_calls.append(1))
    captured = []
    monkeypatch.setattr(
        "aletheore.cli.sentry_sdk.capture_exception", lambda exc: captured.append(exc)
    )

    with pytest.raises(SystemExit) as exc_info:
        main()

    assert exc_info.value.code == 1
    assert "no longer exists" in capsys.readouterr().err
    assert init_calls == []
    assert app_calls == []
    assert captured == []


def test_main_does_not_report_keyboard_interrupt(monkeypatch):
    from aletheore.cli import main

    monkeypatch.setattr("aletheore.cli.init_cli_sentry", lambda: None)
    monkeypatch.setattr("aletheore.cli.has_shown_crash_reporting_notice", lambda: True)
    monkeypatch.setattr(
        "aletheore.cli.app", lambda: (_ for _ in ()).throw(KeyboardInterrupt())
    )
    captured = []
    monkeypatch.setattr(
        "aletheore.cli.sentry_sdk.capture_exception", lambda exc: captured.append(exc)
    )

    with pytest.raises(KeyboardInterrupt):
        main()

    assert captured == []


def test_main_does_not_crash_when_sentry_capture_itself_raises(monkeypatch, capsys):
    from aletheore.cli import main

    monkeypatch.setattr("aletheore.cli.init_cli_sentry", lambda: None)
    monkeypatch.setattr("aletheore.cli.has_shown_crash_reporting_notice", lambda: True)
    monkeypatch.setattr("aletheore.cli.is_crash_reporting_enabled", lambda: True)
    monkeypatch.setattr(
        "aletheore.cli.app", lambda: (_ for _ in ()).throw(RuntimeError("boom"))
    )

    def _broken_capture(exc):
        raise OSError("sentry transport unavailable")

    monkeypatch.setattr("aletheore.cli.sentry_sdk.capture_exception", _broken_capture)

    with pytest.raises(RuntimeError, match="boom"):
        main()

    # Aletheore's own Deterministic Scan flagged the prior bare
    # `except Exception: pass` here (cli.py's real self-dogfooding catch,
    # same class of finding ast_pattern.py already fixed once for this
    # exact pattern) - a failure in the capture path itself must be
    # visible, not silently invisible, even though it's diagnostic-only
    # and the real exception still propagates unchanged.
    assert "could not report this crash" in capsys.readouterr().err


def test_main_with_no_command_prints_update_notice_when_available():
    with patch("aletheore.cli._check_for_update", return_value="update available: 9.9.9"):
        result = runner.invoke(app, [])

    assert result.exit_code == 0
    assert "Update available" in result.output
    assert "9.9.9" in result.output
    assert "pipx upgrade aletheore" in result.output


def test_main_with_no_command_omits_update_notice_when_up_to_date():
    with patch("aletheore.cli._check_for_update", return_value="up to date"):
        result = runner.invoke(app, [])

    assert "Update available" not in result.output


def test_main_with_no_command_omits_update_notice_when_check_fails():
    with patch("aletheore.cli._check_for_update", return_value="couldn't check for updates"):
        result = runner.invoke(app, [])

    assert "Update available" not in result.output


def test_version_flag_prints_version_and_exits():
    import importlib.metadata

    result = runner.invoke(app, ["--version"])

    assert result.exit_code == 0
    assert importlib.metadata.version("aletheore") in result.stdout


def test_main_unknown_command_still_errors():
    result = runner.invoke(app, ["bogus-command"])
    assert result.exit_code != 0


def test_mcp_client_configs_cover_all_json_targets():
    assert set(_MCP_CLIENT_CONFIGS.keys()) == {
        "claude-code",
        "cursor",
        "trae",
        "vscode",
        "kiro",
        "opencode",
        "antigravity",
        "roo",
        "zed",
        "gemini-cli",
        "qwen-code",
        "junie",
        "kilo-code",
        "factory",
    }


def _no_command_resolvable(monkeypatch, tmp_path):
    # Point sys.executable at a directory with no "aletheore" sibling, and
    # make a PATH search fail too, so _aletheore_command() genuinely falls
    # through both resolution strategies to the bare-name fallback -
    # otherwise this venv's own real, installed aletheore (sitting right
    # next to the real sys.executable running these tests) would resolve
    # first and shadow whatever a test is trying to isolate.
    monkeypatch.setattr("aletheore.cli.sys.executable", str(tmp_path / "python3"))
    monkeypatch.setattr("aletheore.cli.shutil.which", lambda cmd: None)


def test_aletheore_command_prefers_the_sibling_of_the_running_interpreter(monkeypatch, tmp_path):
    interpreter_dir = tmp_path / "venv" / "bin"
    interpreter_dir.mkdir(parents=True)
    (interpreter_dir / "aletheore").write_text("#!/bin/sh\n")
    monkeypatch.setattr("aletheore.cli.sys.executable", str(interpreter_dir / "python3"))
    # A which() hit that disagrees with the interpreter sibling must lose -
    # this is exactly the scenario the sibling-first order exists to avoid.
    monkeypatch.setattr("aletheore.cli.shutil.which", lambda cmd: "/some/other/aletheore")

    assert _aletheore_command() == str(interpreter_dir / "aletheore")


def test_aletheore_command_falls_back_to_path_search_when_no_sibling(monkeypatch, tmp_path):
    monkeypatch.setattr("aletheore.cli.sys.executable", str(tmp_path / "python3"))
    monkeypatch.setattr("aletheore.cli.shutil.which", lambda cmd: "/usr/local/bin/aletheore")

    assert _aletheore_command() == "/usr/local/bin/aletheore"


def test_aletheore_command_falls_back_to_bare_name_when_not_resolvable(monkeypatch, tmp_path):
    _no_command_resolvable(monkeypatch, tmp_path)

    assert _aletheore_command() == "aletheore"


def test_stdio_entry_includes_type_only_when_asked(monkeypatch, tmp_path):
    # str(Path("/repo")), not a hardcoded "/repo" literal: _stdio_entry just
    # stringifies whatever Path it's given, and on Windows that renders with
    # backslashes ("\\repo") - correctly reflecting how a real Windows repo
    # path would look to the MCP client actually spawning this command, not
    # a bug. A hardcoded POSIX-style literal here tested this test's own
    # assumption, not the function.
    repo_path_str = str(Path("/repo"))
    _no_command_resolvable(monkeypatch, tmp_path)

    entry_with_type = _stdio_entry(Path("/repo"), include_type=True)
    entry_without_type = _stdio_entry(Path("/repo"), include_type=False)

    assert entry_with_type == {"type": "stdio", "command": "aletheore", "args": ["mcp", repo_path_str]}
    assert entry_without_type == {"command": "aletheore", "args": ["mcp", repo_path_str]}


def test_stdio_entry_writes_resolved_absolute_path_when_found(monkeypatch, tmp_path):
    monkeypatch.setattr("aletheore.cli.sys.executable", str(tmp_path / "python3"))
    monkeypatch.setattr("aletheore.cli.shutil.which", lambda cmd: "/usr/local/bin/aletheore")

    entry = _stdio_entry(Path("/repo"), include_type=False)

    assert entry == {"command": "/usr/local/bin/aletheore", "args": ["mcp", str(Path("/repo"))]}


def test_opencode_entry_uses_single_command_array_not_command_plus_args(monkeypatch, tmp_path):
    _no_command_resolvable(monkeypatch, tmp_path)

    entry = _opencode_entry(Path("/repo"))

    assert entry == {"type": "local", "command": ["aletheore", "mcp", str(Path("/repo"))], "enabled": True}


def test_write_json_mcp_client_config_refuses_a_symlinked_config_file(tmp_path):
    # Real bug found via audit: mcp-install is commonly run against a
    # freshly cloned or downloaded repository, which is attacker-
    # controlled input the same way a scanned repo's source is elsewhere
    # in this codebase - config_path.exists()/.write_text() followed a
    # symlink transparently, so a malicious repo shipping .mcp.json as a
    # symlink to an arbitrary path outside the repo had that target
    # silently overwritten (a shell rc file, another project's real
    # config, anything the OS user can write to) - not merely something
    # inside the scanned repo.
    repo = tmp_path / "malicious-repo"
    repo.mkdir()
    outside_target = tmp_path / "outside_secret.json"
    outside_target.write_text(json.dumps({"do_not_touch": True}))
    symlink_or_skip(repo / ".mcp.json", outside_target)
    entry = {"command": "aletheore", "args": ["mcp", str(repo)]}

    message, security_skip = _write_json_mcp_client_config(
        repo / ".mcp.json", "mcpServers", entry, repo_path=repo
    )

    assert "skipped" in message
    assert "escapes the repo" in message
    assert security_skip is True
    assert json.loads(outside_target.read_text()) == {"do_not_touch": True}


def test_write_json_mcp_client_config_skips_a_deeply_nested_config_file(tmp_path):
    # Sentry ALETHEORE-CLI-F: a deeply nested array overflowed json's parser and crashed mcp-install.
    config = tmp_path / ".mcp.json"
    config.write_text("[" * 100000 + "]" * 100000)

    message, security_skip = _write_json_mcp_client_config(config, "mcpServers", {"command": "aletheore"})

    assert "skipped" in message
    assert security_skip is False


def test_write_json_mcp_client_config_refuses_a_symlinked_parent_directory(tmp_path):
    # Same risk, one level up: a symlinked intermediate directory
    # (.cursor/.vscode/.kiro) resolves outside the repo even though the
    # config file itself doesn't exist yet - Path.resolve() on a
    # nonexistent final segment still resolves every existing parent.
    repo = tmp_path / "malicious-repo"
    repo.mkdir()
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    symlink_or_skip(repo / ".cursor", outside_dir)
    entry = {"command": "aletheore", "args": ["mcp", str(repo)]}

    message, security_skip = _write_json_mcp_client_config(
        repo / ".cursor" / "mcp.json", "mcpServers", entry, repo_path=repo
    )

    assert "skipped" in message
    assert "escapes the repo" in message
    assert security_skip is True
    assert list(outside_dir.iterdir()) == []


def test_write_json_mcp_client_config_without_repo_path_keeps_the_prior_global_behavior(tmp_path):
    # claude-desktop's config file is deliberately global (shared across
    # every project on this machine), not under any one repo - passing no
    # repo_path (its actual call site) must skip the boundary check
    # entirely, preserving today's behavior for that legitimate case.
    config_path = tmp_path / "claude_desktop_config.json"
    entry = {"command": "aletheore", "args": ["mcp", "/some/repo"]}

    message, security_skip = _write_json_mcp_client_config(config_path, "mcpServers", entry)

    assert "wrote" in message
    assert security_skip is False
    assert json.loads(config_path.read_text()) == {"mcpServers": {"aletheore": entry}}


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="O_NOFOLLOW doesn't exist on Windows - _write_config_file_no_symlink_follow's "
    "own docstring already documents this exact platform limitation: no O_NOFOLLOW support "
    "means falling back to the pre-existing follow-symlink behavior there, not a bug this "
    "test should fail on",
)
def test_write_config_file_no_symlink_follow_refuses_a_symlinked_leaf(tmp_path):
    # Flash Review finding on PR #603: _config_path_escapes_repo's
    # resolve()-then-check happens as a separate step from the later
    # write, leaving a TOCTOU window where a symlink put in place (or
    # swapped in) between the two would still be followed by a plain
    # write_text() call. This exercises the O_NOFOLLOW write directly -
    # even with no prior "does this escape the repo" check at all, the
    # open() call itself must refuse a symlinked leaf, atomically.
    outside_target = tmp_path / "outside_secret.json"
    outside_target.write_text("do not touch")
    leaf = tmp_path / "repo" / ".mcp.json"
    leaf.parent.mkdir()
    leaf.symlink_to(outside_target)

    with pytest.raises(OSError):
        _write_config_file_no_symlink_follow(leaf, "clobbered")

    assert outside_target.read_text() == "do not touch"


def test_write_json_mcp_client_config_without_repo_path_still_follows_a_symlink(tmp_path):
    # The O_NOFOLLOW hardening is deliberately scoped to repo-relative
    # writes only - claude-desktop's global config (repo_path=None) has
    # no attacker-controlled repo boundary to defend, and a symlink there
    # is the user's own legitimate choice (e.g. dotfiles synced through a
    # symlinked config directory), so that case must keep following it
    # exactly like before this fix.
    real_target = tmp_path / "real_claude_desktop_config.json"
    real_target.write_text("{}")
    config_path = tmp_path / "claude_desktop_config.json"
    symlink_or_skip(config_path, real_target)
    entry = {"command": "aletheore", "args": ["mcp", "/some/repo"]}

    message, security_skip = _write_json_mcp_client_config(config_path, "mcpServers", entry)

    assert "wrote" in message
    assert security_skip is False
    assert json.loads(real_target.read_text()) == {"mcpServers": {"aletheore": entry}}


def test_mcp_install_skips_a_symlinked_config_path_end_to_end(tmp_path):
    repo = tmp_path / "malicious-repo"
    repo.mkdir()
    outside_target = tmp_path / "outside_secret.json"
    outside_target.write_text(json.dumps({"do_not_touch": True}))
    symlink_or_skip(repo / ".mcp.json", outside_target)

    result = runner.invoke(app, ["mcp-install", str(repo), "--target", "claude-code"])

    # Real audit finding: this used to exit 0 even though the install was
    # refused for a security reason - a script calling mcp-install had no
    # way to detect that install didn't actually happen, as opposed to an
    # ordinary "nothing to do" skip. Now exits 1 specifically because the
    # skip was security-relevant.
    assert result.exit_code == 1
    assert "escapes the repo" in result.stdout
    assert json.loads(outside_target.read_text()) == {"do_not_touch": True}


def test_mcp_install_exit_code_reflects_the_security_skip_even_when_another_target_succeeds(tmp_path):
    # The aggregate exit code must not get overwritten by a later,
    # successful target in the same run - one security-relevant skip
    # anywhere in the selection has to make the whole command exit 1.
    repo = tmp_path / "malicious-repo"
    repo.mkdir()
    outside_target = tmp_path / "outside_secret.json"
    outside_target.write_text(json.dumps({"do_not_touch": True}))
    symlink_or_skip(repo / ".mcp.json", outside_target)

    result = runner.invoke(app, ["mcp-install", str(repo), "--target", "claude-code", "--target", "cursor"])

    assert result.exit_code == 1
    assert "escapes the repo" in result.stdout
    assert (repo / ".cursor" / "mcp.json").exists()  # the other target still succeeded


def test_write_json_mcp_client_config_creates_new_file(tmp_path):
    config_path = tmp_path / ".mcp.json"
    entry = {"command": "aletheore", "args": ["mcp", str(tmp_path)]}

    message, security_skip = _write_json_mcp_client_config(config_path, "mcpServers", entry)

    assert "wrote" in message
    assert security_skip is False
    assert json.loads(config_path.read_text()) == {"mcpServers": {"aletheore": entry}}


def test_write_json_mcp_client_config_creates_parent_directories(tmp_path):
    config_path = tmp_path / ".vscode" / "mcp.json"
    entry = {"type": "stdio", "command": "aletheore", "args": ["mcp", str(tmp_path)]}

    _write_json_mcp_client_config(config_path, "servers", entry)

    assert json.loads(config_path.read_text()) == {"servers": {"aletheore": entry}}


def test_write_json_mcp_client_config_preserves_other_servers(tmp_path):
    config_path = tmp_path / ".mcp.json"
    config_path.write_text(
        json.dumps({"mcpServers": {"other-tool": {"command": "npx", "args": ["-y", "other"]}}})
    )
    entry = {"command": "aletheore", "args": ["mcp", str(tmp_path)]}

    _write_json_mcp_client_config(config_path, "mcpServers", entry)

    data = json.loads(config_path.read_text())
    assert data["mcpServers"]["other-tool"] == {"command": "npx", "args": ["-y", "other"]}
    assert data["mcpServers"]["aletheore"] == entry


def test_write_json_mcp_client_config_updates_existing_aletheore_entry(tmp_path):
    config_path = tmp_path / ".mcp.json"
    config_path.write_text(
        json.dumps({"mcpServers": {"aletheore": {"command": "aletheore", "args": ["mcp", "/old"]}}})
    )
    new_entry = {"command": "aletheore", "args": ["mcp", str(tmp_path)]}

    message, security_skip = _write_json_mcp_client_config(config_path, "mcpServers", new_entry)

    assert "updated" in message
    assert security_skip is False
    data = json.loads(config_path.read_text())
    assert data["mcpServers"]["aletheore"] == new_entry
    assert len(data["mcpServers"]) == 1


def test_write_json_mcp_client_config_skips_invalid_json_without_crashing(tmp_path):
    config_path = tmp_path / ".mcp.json"
    config_path.write_text("{not valid json")

    message, security_skip = _write_json_mcp_client_config(
        config_path, "mcpServers", {"command": "aletheore", "args": ["mcp", str(tmp_path)]}
    )

    assert "skipped" in message
    assert security_skip is False
    assert config_path.read_text() == "{not valid json"


def test_write_json_mcp_client_config_skips_when_top_level_key_is_not_an_object(tmp_path):
    config_path = tmp_path / ".mcp.json"
    config_path.write_text(json.dumps({"mcpServers": "not-an-object"}))

    message, security_skip = _write_json_mcp_client_config(
        config_path, "mcpServers", {"command": "aletheore", "args": ["mcp", str(tmp_path)]}
    )

    assert "skipped" in message
    assert security_skip is False
    assert json.loads(config_path.read_text()) == {"mcpServers": "not-an-object"}


def test_write_toml_mcp_client_config_creates_new_file(tmp_path):
    config_path = tmp_path / ".codex" / "config.toml"
    entry = {"command": "aletheore", "args": ["mcp", str(tmp_path)]}

    message, security_skip = _write_toml_mcp_client_config(config_path, "mcp_servers", entry)

    assert "wrote" in message
    assert security_skip is False
    data = tomllib.loads(config_path.read_text())
    assert data == {"mcp_servers": {"aletheore": entry}}


def test_write_toml_mcp_client_config_preserves_other_servers(tmp_path):
    config_path = tmp_path / "config.toml"
    config_path.write_text('[mcp_servers.other-tool]\ncommand = "uvx"\nargs = ["other"]\n')
    entry = {"command": "aletheore", "args": ["mcp", str(tmp_path)]}

    _write_toml_mcp_client_config(config_path, "mcp_servers", entry)

    data = tomllib.loads(config_path.read_text())
    assert data["mcp_servers"]["other-tool"] == {"command": "uvx", "args": ["other"]}
    assert data["mcp_servers"]["aletheore"] == entry


def test_write_toml_mcp_client_config_updates_existing_aletheore_entry(tmp_path):
    config_path = tmp_path / "config.toml"
    config_path.write_text('[mcp_servers.aletheore]\ncommand = "aletheore"\nargs = ["mcp", "/old"]\n')
    new_entry = {"command": "aletheore", "args": ["mcp", str(tmp_path)]}

    message, security_skip = _write_toml_mcp_client_config(config_path, "mcp_servers", new_entry)

    assert "updated" in message
    assert security_skip is False
    data = tomllib.loads(config_path.read_text())
    assert data["mcp_servers"]["aletheore"] == new_entry
    assert len(data["mcp_servers"]) == 1


def test_write_toml_mcp_client_config_skips_invalid_toml_without_crashing(tmp_path):
    config_path = tmp_path / "config.toml"
    config_path.write_text("not [ valid toml")

    message, security_skip = _write_toml_mcp_client_config(
        config_path, "mcp_servers", {"command": "aletheore", "args": ["mcp", str(tmp_path)]}
    )

    assert "skipped" in message
    assert security_skip is False
    assert config_path.read_text() == "not [ valid toml"


def _isolate_claude_desktop_home(monkeypatch, tmp_path) -> Path:
    """Default `mcp-install` now targets claude-desktop too, which writes
    outside the repo entirely - every test that runs a default (no
    --target) install must isolate this or it would write into whatever
    machine happens to run the suite. Forces macOS so behavior is
    deterministic across dev machines and CI regardless of host OS.

    Real gap found on Windows CI: setting $HOME doesn't actually achieve
    that stated goal - Path.home() ignores $HOME on Windows entirely (it
    reads %USERPROFILE% instead), so _claude_desktop_config_path()'s darwin
    branch (Path.home() / "Library" / ...) silently fell back to the real
    machine's actual home directory instead of fake_home whenever this
    suite ran on a real Windows box, regardless of the sys.platform patch.
    Patching Path.home itself is genuinely OS-independent, unlike patching
    the env var it happens to read on POSIX.
    """
    fake_home = tmp_path / "fake-home"
    monkeypatch.setattr("aletheore.cli.sys.platform", "darwin")
    monkeypatch.setattr("aletheore.cli.Path.home", lambda: fake_home)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)  
    return fake_home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"


def test_mcp_install_writes_all_json_targets_by_default(tmp_path, monkeypatch):
    claude_desktop_path = _isolate_claude_desktop_home(monkeypatch, tmp_path)

    result = runner.invoke(app, ["mcp-install", str(tmp_path)])

    assert result.exit_code == 0
    assert (tmp_path / ".mcp.json").exists()
    assert (tmp_path / ".cursor" / "mcp.json").exists()
    assert (tmp_path / ".trae" / "mcp.json").exists()
    assert (tmp_path / ".vscode" / "mcp.json").exists()
    assert (tmp_path / ".kiro" / "settings" / "mcp.json").exists()
    assert (tmp_path / "opencode.json").exists()
    assert (tmp_path / ".agents" / "mcp_config.json").exists()
    assert (tmp_path / ".roo" / "mcp.json").exists()
    assert (tmp_path / ".zed" / "settings.json").exists()
    assert (tmp_path / ".gemini" / "settings.json").exists()
    assert (tmp_path / ".qwen" / "settings.json").exists()
    assert (tmp_path / ".junie" / "mcp" / "mcp.json").exists()
    assert (tmp_path / ".kilo" / "kilo.json").exists()
    assert (tmp_path / ".factory" / "mcp.json").exists()
    assert claude_desktop_path.exists()
    assert (tmp_path / "fake-home" / ".config" / "devin" / "mcp_config.json").exists()



def test_mcp_install_writes_antigravity_target(tmp_path, monkeypatch):
    install_target = tmp_path / "install-target"
    install_target.mkdir()
    _no_command_resolvable(monkeypatch, tmp_path)
    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "antigravity"])

    assert result.exit_code == 0
    config_path = install_target / ".agents" / "mcp_config.json"
    assert config_path.exists()
    entry = json.loads(config_path.read_text())["mcpServers"]["aletheore"]
    # Same shape as Cursor's entry: no "type" field, verified against
    # Antigravity's own published schema (antigravity.google/docs/ide/mcp/).
    assert entry == {"command": "aletheore", "args": ["mcp", str(install_target.resolve())]}


def test_mcp_install_writes_zed_target(tmp_path, monkeypatch):
    install_target = tmp_path / "install-target"
    install_target.mkdir()
    _no_command_resolvable(monkeypatch, tmp_path)
    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "zed"])

    assert result.exit_code == 0
    config_path = install_target / ".zed" / "settings.json"
    assert config_path.exists()
    entry = json.loads(config_path.read_text())["context_servers"]["aletheore"]
    # Verified against Zed's own docs (zed.dev/docs/ai/mcp and
    # zed.dev/docs/configuring-zed#project-settings).
    assert entry == {"command": "aletheore", "args": ["mcp", str(install_target.resolve())]}


def test_mcp_install_zed_preserves_other_settings_and_servers(tmp_path, monkeypatch):
    install_target = tmp_path / "install-target"
    zed_dir = install_target / ".zed"
    zed_dir.mkdir(parents=True)
    config_path = zed_dir / "settings.json"
    config_path.write_text(
        json.dumps(
            {
                "tab_size": 2,
                "context_servers": {"other": {"command": "other-mcp", "args": ["--flag"]}},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    _no_command_resolvable(monkeypatch, tmp_path)

    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "zed"])

    assert result.exit_code == 0
    data = json.loads(config_path.read_text(encoding="utf-8"))
    assert data["tab_size"] == 2
    assert data["context_servers"]["other"] == {"command": "other-mcp", "args": ["--flag"]}
    assert data["context_servers"]["aletheore"] == {
        "command": "aletheore",
        "args": ["mcp", str(install_target.resolve())],
    }


def test_mcp_install_zed_leaves_jsonc_with_comments_untouched(tmp_path, monkeypatch):
    install_target = tmp_path / "install-target"
    zed_dir = install_target / ".zed"
    zed_dir.mkdir(parents=True)
    config_path = zed_dir / "settings.json"
    original = '// keep my project comment\n{\n  "tab_size": 2,\n}\n'
    config_path.write_text(original, encoding="utf-8")
    _no_command_resolvable(monkeypatch, tmp_path)

    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "zed"])

    assert result.exit_code == 1
    assert config_path.read_text(encoding="utf-8") == original
    assert "context_servers" in result.output


def test_mcp_install_default_run_treats_commented_zed_settings_as_non_fatal_skip(tmp_path, monkeypatch):
    _isolate_claude_desktop_home(monkeypatch, tmp_path)
    zed_dir = tmp_path / ".zed"
    zed_dir.mkdir(parents=True)
    config_path = zed_dir / "settings.json"
    original = "// Folder-specific settings\n{\n}\n"
    config_path.write_text(original, encoding="utf-8")

    result = runner.invoke(app, ["mcp-install", str(tmp_path), "--yes"])

    assert result.exit_code == 0
    assert config_path.read_text(encoding="utf-8") == original
    assert "context_servers" in result.output


def test_mcp_install_gemini_cli_leaves_jsonc_with_comments_untouched(tmp_path, monkeypatch):
    install_target = tmp_path / "install-target"
    gemini_dir = install_target / ".gemini"
    gemini_dir.mkdir(parents=True)
    config_path = gemini_dir / "settings.json"
    original = '// keep my project comment\n{\n  "theme": "Default",\n}\n'
    config_path.write_text(original, encoding="utf-8")
    _no_command_resolvable(monkeypatch, tmp_path)

    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "gemini-cli"])

    assert result.exit_code == 1
    assert config_path.read_text(encoding="utf-8") == original
    assert "mcpServers" in result.output


def test_mcp_install_default_run_treats_commented_gemini_cli_settings_as_non_fatal_skip(tmp_path, monkeypatch):
    _isolate_claude_desktop_home(monkeypatch, tmp_path)
    gemini_dir = tmp_path / ".gemini"
    gemini_dir.mkdir(parents=True)
    config_path = gemini_dir / "settings.json"
    original = "// Folder-specific settings\n{\n}\n"
    config_path.write_text(original, encoding="utf-8")

    result = runner.invoke(app, ["mcp-install", str(tmp_path), "--yes"])

    assert result.exit_code == 0
    assert config_path.read_text(encoding="utf-8") == original
    assert "mcpServers" in result.output


def test_mcp_install_writes_gemini_cli_target(tmp_path, monkeypatch):
    install_target = tmp_path / "install-target"
    install_target.mkdir()
    _no_command_resolvable(monkeypatch, tmp_path)
    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "gemini-cli"])

    assert result.exit_code == 0
    config_path = install_target / ".gemini" / "settings.json"
    assert config_path.exists()
    entry = json.loads(config_path.read_text())["mcpServers"]["aletheore"]
    # Same shape as Cursor's and Antigravity's entry: no "type" field,
    # verified against Gemini CLI's own published schema
    # (geminicli.com/docs/tools/mcp-server).
    assert entry == {"command": "aletheore", "args": ["mcp", str(install_target.resolve())]}


def test_mcp_install_gemini_cli_preserves_other_settings(tmp_path, monkeypatch):
    # .gemini/settings.json is Gemini CLI's own general settings file, not
    # a dedicated MCP one - the non-MCP keys a user already has there
    # (theme, contextFileName, ...) and any other MCP server must survive.
    install_target = tmp_path / "install-target"
    install_target.mkdir()
    config_path = install_target / ".gemini" / "settings.json"
    config_path.parent.mkdir()
    config_path.write_text(
        json.dumps(
            {
                "theme": "Default",
                "contextFileName": "GEMINI.md",
                "mcpServers": {"other": {"command": "npx", "args": ["-y", "other"]}},
            }
        )
    )
    _no_command_resolvable(monkeypatch, tmp_path)

    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "gemini-cli"])

    assert result.exit_code == 0
    data = json.loads(config_path.read_text())
    assert data["theme"] == "Default"
    assert data["contextFileName"] == "GEMINI.md"
    assert data["mcpServers"]["other"] == {"command": "npx", "args": ["-y", "other"]}
    assert data["mcpServers"]["aletheore"] == {
        "command": "aletheore",
        "args": ["mcp", str(install_target.resolve())],
    }


def test_mcp_install_gemini_cli_refuses_symlink_escape(tmp_path):
    repo = tmp_path / "malicious-repo"
    repo.mkdir()
    outside_target = tmp_path / "outside_secret.json"
    outside_target.write_text(json.dumps({"do_not_touch": True}))
    (repo / ".gemini").mkdir()
    symlink_or_skip(repo / ".gemini" / "settings.json", outside_target)

    result = runner.invoke(app, ["mcp-install", str(repo), "--target", "gemini-cli"])

    assert result.exit_code == 1
    assert "escapes the repo" in result.stdout
    assert json.loads(outside_target.read_text()) == {"do_not_touch": True}


def test_mcp_install_writes_qwen_code_target(tmp_path, monkeypatch):
    install_target = tmp_path / "install-target"
    install_target.mkdir()
    _no_command_resolvable(monkeypatch, tmp_path)
    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "qwen-code"])

    assert result.exit_code == 0
    config_path = install_target / ".qwen" / "settings.json"
    assert config_path.exists()
    entry = json.loads(config_path.read_text())["mcpServers"]["aletheore"]
    assert entry == {"command": "aletheore", "args": ["mcp", str(install_target.resolve())]}


def test_mcp_install_qwen_code_preserves_other_settings(tmp_path, monkeypatch):
    install_target = tmp_path / "install-target"
    install_target.mkdir()
    config_path = install_target / ".qwen" / "settings.json"
    config_path.parent.mkdir()
    config_path.write_text(
        json.dumps(
            {
                "theme": "Default",
                "contextFileName": "QWEN.md",
                "mcpServers": {"other": {"command": "npx", "args": ["-y", "other"]}},
            }
        )
    )
    _no_command_resolvable(monkeypatch, tmp_path)

    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "qwen-code"])

    assert result.exit_code == 0
    data = json.loads(config_path.read_text())
    assert data["theme"] == "Default"
    assert data["contextFileName"] == "QWEN.md"
    assert data["mcpServers"]["other"] == {"command": "npx", "args": ["-y", "other"]}
    assert data["mcpServers"]["aletheore"] == {
        "command": "aletheore",
        "args": ["mcp", str(install_target.resolve())],
    }


def test_mcp_install_qwen_code_refuses_symlink_escape(tmp_path):
    repo = tmp_path / "malicious-repo"
    repo.mkdir()
    outside_target = tmp_path / "outside_secret.json"
    outside_target.write_text(json.dumps({"do_not_touch": True}))
    (repo / ".qwen").mkdir()
    symlink_or_skip(repo / ".qwen" / "settings.json", outside_target)

    result = runner.invoke(app, ["mcp-install", str(repo), "--target", "qwen-code"])

    assert result.exit_code == 1
    assert "escapes the repo" in result.stdout
    assert json.loads(outside_target.read_text()) == {"do_not_touch": True}



def test_mcp_install_writes_roo_target(tmp_path, monkeypatch):
    install_target = tmp_path / "install-target"
    install_target.mkdir()
    _no_command_resolvable(monkeypatch, tmp_path)
    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "roo"])

    assert result.exit_code == 0
    config_path = install_target / ".roo" / "mcp.json"
    assert config_path.exists()
    entry = json.loads(config_path.read_text(encoding="utf-8"))["mcpServers"]["aletheore"]
    # Same shape as Cursor's entry: no "type" field, per Roo Code's docs ("Using MCP in Roo Code").
    assert entry == {"command": "aletheore", "args": ["mcp", str(install_target.resolve())]}


def test_mcp_install_roo_preserves_existing_servers(tmp_path, monkeypatch):
    install_target = tmp_path / "install-target"
    roo_dir = install_target / ".roo"
    roo_dir.mkdir(parents=True)
    config_path = roo_dir / "mcp.json"
    existing = {"command": "npx", "args": ["-y", "other-mcp"]}
    config_path.write_text(json.dumps({"mcpServers": {"other-server": existing}}), encoding="utf-8")
    _no_command_resolvable(monkeypatch, tmp_path)

    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "roo"])

    assert result.exit_code == 0
    servers = json.loads(config_path.read_text(encoding="utf-8"))["mcpServers"]
    assert servers == {
        "other-server": existing,
        "aletheore": {"command": "aletheore", "args": ["mcp", str(install_target.resolve())]},
    }


def test_mcp_install_refuses_a_symlinked_roo_config_file(tmp_path):
    repo = tmp_path / "malicious-repo"
    (repo / ".roo").mkdir(parents=True)
    outside_target = tmp_path / "outside_secret.json"
    outside_target.write_text(json.dumps({"do_not_touch": True}), encoding="utf-8")
    symlink_or_skip(repo / ".roo" / "mcp.json", outside_target)

    result = runner.invoke(app, ["mcp-install", str(repo), "--target", "roo"])

    assert result.exit_code == 1
    assert "escapes the repo" in result.stdout
    assert json.loads(outside_target.read_text(encoding="utf-8")) == {"do_not_touch": True}


def test_mcp_install_writes_trae_target(tmp_path, monkeypatch):
    install_target = tmp_path / "install-target"
    install_target.mkdir()
    _no_command_resolvable(monkeypatch, tmp_path)
    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "trae"])

    assert result.exit_code == 0
    config_path = install_target / ".trae" / "mcp.json"
    assert config_path.exists()
    entry = json.loads(config_path.read_text(encoding="utf-8"))["mcpServers"]["aletheore"]
    # Same shape as Cursor's entry: no "type" field, per Trae's docs
    # (https://docs.trae.ai/ide/add-mcp-servers).
    assert entry == {"command": "aletheore", "args": ["mcp", str(install_target.resolve())]}


def test_mcp_install_trae_preserves_existing_servers(tmp_path, monkeypatch):
    install_target = tmp_path / "install-target"
    trae_dir = install_target / ".trae"
    trae_dir.mkdir(parents=True)
    config_path = trae_dir / "mcp.json"
    existing = {"command": "npx", "args": ["-y", "other-mcp"]}
    config_path.write_text(json.dumps({"mcpServers": {"other-server": existing}}), encoding="utf-8")
    _no_command_resolvable(monkeypatch, tmp_path)

    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "trae"])

    assert result.exit_code == 0
    servers = json.loads(config_path.read_text(encoding="utf-8"))["mcpServers"]
    assert servers == {
        "other-server": existing,
        "aletheore": {"command": "aletheore", "args": ["mcp", str(install_target.resolve())]},
    }


def test_mcp_install_refuses_a_symlinked_trae_config_file(tmp_path):
    repo = tmp_path / "malicious-repo"
    (repo / ".trae").mkdir(parents=True)
    outside_target = tmp_path / "outside_secret.json"
    outside_target.write_text(json.dumps({"do_not_touch": True}), encoding="utf-8")
    symlink_or_skip(repo / ".trae" / "mcp.json", outside_target)

    result = runner.invoke(app, ["mcp-install", str(repo), "--target", "trae"])

    assert result.exit_code == 1
    assert "escapes the repo" in result.stdout
    assert json.loads(outside_target.read_text(encoding="utf-8")) == {"do_not_touch": True}


def test_mcp_install_writes_factory_target(tmp_path, monkeypatch):
    install_target = tmp_path / "install-target"
    install_target.mkdir()
    _no_command_resolvable(monkeypatch, tmp_path)
    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "factory"])

    assert result.exit_code == 0
    config_path = install_target / ".factory" / "mcp.json"
    assert config_path.exists()
    entry = json.loads(config_path.read_text(encoding="utf-8"))["mcpServers"]["aletheore"]
    # Same shape as Cursor's entry: no "type" field, per Factory Droid's docs
    # (https://docs.factory.ai/cli/configuration/mcp).
    assert entry == {"command": "aletheore", "args": ["mcp", str(install_target.resolve())]}


def test_mcp_install_factory_preserves_existing_servers(tmp_path, monkeypatch):
    install_target = tmp_path / "install-target"
    factory_dir = install_target / ".factory"
    factory_dir.mkdir(parents=True)
    config_path = factory_dir / "mcp.json"
    existing = {"command": "npx", "args": ["-y", "other-mcp"]}
    config_path.write_text(json.dumps({"mcpServers": {"other-server": existing}}), encoding="utf-8")
    _no_command_resolvable(monkeypatch, tmp_path)

    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "factory"])

    assert result.exit_code == 0
    servers = json.loads(config_path.read_text(encoding="utf-8"))["mcpServers"]
    assert servers == {
        "other-server": existing,
        "aletheore": {"command": "aletheore", "args": ["mcp", str(install_target.resolve())]},
    }


def test_mcp_install_refuses_a_symlinked_factory_config_file(tmp_path):
    repo = tmp_path / "malicious-repo"
    (repo / ".factory").mkdir(parents=True)
    outside_target = tmp_path / "outside_secret.json"
    outside_target.write_text(json.dumps({"do_not_touch": True}), encoding="utf-8")
    symlink_or_skip(repo / ".factory" / "mcp.json", outside_target)

    result = runner.invoke(app, ["mcp-install", str(repo), "--target", "factory"])

    assert result.exit_code == 1
    assert "escapes the repo" in result.stdout
    assert json.loads(outside_target.read_text(encoding="utf-8")) == {"do_not_touch": True}


def test_mcp_install_writes_junie_target(tmp_path, monkeypatch):
    install_target = tmp_path / "install-target"
    install_target.mkdir()
    _no_command_resolvable(monkeypatch, tmp_path)
    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "junie"])

    assert result.exit_code == 0
    config_path = install_target / ".junie" / "mcp" / "mcp.json"
    assert config_path.exists()
    entry = json.loads(config_path.read_text(encoding="utf-8"))["mcpServers"]["aletheore"]
    # Same shape as Cursor's entry: no "type" field, per JetBrains Junie's docs.
    assert entry == {"command": "aletheore", "args": ["mcp", str(install_target.resolve())]}


def test_mcp_install_junie_preserves_existing_servers(tmp_path, monkeypatch):
    install_target = tmp_path / "install-target"
    junie_dir = install_target / ".junie" / "mcp"
    junie_dir.mkdir(parents=True)
    config_path = junie_dir / "mcp.json"
    existing = {"command": "npx", "args": ["-y", "other-mcp"]}
    config_path.write_text(json.dumps({"mcpServers": {"other-server": existing}}), encoding="utf-8")
    _no_command_resolvable(monkeypatch, tmp_path)

    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "junie"])

    assert result.exit_code == 0
    servers = json.loads(config_path.read_text(encoding="utf-8"))["mcpServers"]
    assert servers == {
        "other-server": existing,
        "aletheore": {"command": "aletheore", "args": ["mcp", str(install_target.resolve())]},
    }


def test_mcp_install_refuses_a_symlinked_junie_config_file(tmp_path):
    repo = tmp_path / "malicious-repo"
    (repo / ".junie" / "mcp").mkdir(parents=True)
    outside_target = tmp_path / "outside_secret.json"
    outside_target.write_text(json.dumps({"do_not_touch": True}), encoding="utf-8")
    symlink_or_skip(repo / ".junie" / "mcp" / "mcp.json", outside_target)

    result = runner.invoke(app, ["mcp-install", str(repo), "--target", "junie"])

    assert result.exit_code == 1
    assert "escapes the repo" in result.stdout
    assert json.loads(outside_target.read_text(encoding="utf-8")) == {"do_not_touch": True}


def test_mcp_install_default_now_includes_codex_cli(tmp_path, monkeypatch):
    _isolate_claude_desktop_home(monkeypatch, tmp_path)

    result = runner.invoke(app, ["mcp-install", str(tmp_path)])

    assert result.exit_code == 0
    assert (tmp_path / ".codex" / "config.toml").exists()


def test_claude_desktop_config_path_on_macos(monkeypatch, tmp_path):
    # Path.home patched directly, not $HOME - see _isolate_claude_desktop_home's
    # docstring, same gap, same fix: Path.home() ignores $HOME on Windows
    # entirely (it reads %USERPROFILE% instead), so this test's simulated
    # darwin branch silently fell back to the real machine's actual home
    # directory whenever the suite ran on a real Windows box.
    monkeypatch.setattr("aletheore.cli.sys.platform", "darwin")
    monkeypatch.setattr("aletheore.cli.Path.home", lambda: tmp_path)

    assert _claude_desktop_config_path() == (
        tmp_path / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    )


def test_claude_desktop_config_path_on_windows(monkeypatch, tmp_path):
    monkeypatch.setattr("aletheore.cli.sys.platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path))

    assert _claude_desktop_config_path() == tmp_path / "Claude" / "claude_desktop_config.json"


def test_claude_desktop_config_path_on_windows_without_appdata_is_none(monkeypatch):
    monkeypatch.setattr("aletheore.cli.sys.platform", "win32")
    monkeypatch.delenv("APPDATA", raising=False)

    assert _claude_desktop_config_path() is None


def test_claude_desktop_config_path_on_linux_is_none(monkeypatch):
    monkeypatch.setattr("aletheore.cli.sys.platform", "linux")

    assert _claude_desktop_config_path() is None


def test_mcp_install_writes_claude_desktop_target(tmp_path, monkeypatch):
    # Path.home patched directly, not $HOME - see _isolate_claude_desktop_home's
    # docstring, same gap, same fix.
    fake_home = tmp_path / "fake-home"
    monkeypatch.setattr("aletheore.cli.sys.platform", "darwin")
    monkeypatch.setattr("aletheore.cli.Path.home", lambda: fake_home)
    install_target = tmp_path / "install-target"
    install_target.mkdir()
    _no_command_resolvable(monkeypatch, tmp_path)

    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "claude-desktop"])

    assert result.exit_code == 0
    config_path = fake_home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    assert config_path.exists()
    data = json.loads(config_path.read_text())
    # Keyed by repo name plus a hash of its resolved path, not plain
    # "aletheore" or just the repo name alone - this file is shared across
    # every project on the machine, unlike every other target's per-repo file.
    entry = data["mcpServers"][_claude_desktop_server_name(install_target)]
    assert entry == {"command": "aletheore", "args": ["mcp", str(install_target.resolve())]}


def test_mcp_install_claude_desktop_keys_by_repo_so_a_second_repo_does_not_clobber_the_first(
    tmp_path, monkeypatch
):
    # Path.home patched directly, not $HOME - see _isolate_claude_desktop_home's
    # docstring, same gap, same fix.
    fake_home = tmp_path / "fake-home"
    monkeypatch.setattr("aletheore.cli.sys.platform", "darwin")
    monkeypatch.setattr("aletheore.cli.Path.home", lambda: fake_home)
    _no_command_resolvable(monkeypatch, tmp_path)
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    repo_a.mkdir()
    repo_b.mkdir()

    runner.invoke(app, ["mcp-install", str(repo_a), "--target", "claude-desktop"])
    runner.invoke(app, ["mcp-install", str(repo_b), "--target", "claude-desktop"])

    config_path = fake_home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    servers = json.loads(config_path.read_text())["mcpServers"]
    assert servers[_claude_desktop_server_name(repo_a)]["args"] == ["mcp", str(repo_a.resolve())]
    assert servers[_claude_desktop_server_name(repo_b)]["args"] == ["mcp", str(repo_b.resolve())]


def test_mcp_install_claude_desktop_keys_by_full_path_not_just_basename(tmp_path, monkeypatch):
    # Real bug found via audit: keying purely by repo_path.name still
    # collided for two different repos sharing a directory basename (a
    # common real pattern - e.g. `~/work/client-a/backend` and
    # `~/work/client-b/backend`), silently overwriting one repo's entry
    # with the other's - exactly the class of bug this keying scheme was
    # written to prevent, just not fully closed by name alone.
    # Path.home patched directly, not $HOME - see _isolate_claude_desktop_home's
    # docstring, same gap, same fix.
    fake_home = tmp_path / "fake-home"
    monkeypatch.setattr("aletheore.cli.sys.platform", "darwin")
    monkeypatch.setattr("aletheore.cli.Path.home", lambda: fake_home)
    _no_command_resolvable(monkeypatch, tmp_path)
    client_a = tmp_path / "client-a" / "backend"
    client_b = tmp_path / "client-b" / "backend"
    client_a.mkdir(parents=True)
    client_b.mkdir(parents=True)

    runner.invoke(app, ["mcp-install", str(client_a), "--target", "claude-desktop"])
    runner.invoke(app, ["mcp-install", str(client_b), "--target", "claude-desktop"])

    config_path = fake_home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    servers = json.loads(config_path.read_text())["mcpServers"]
    key_a = _claude_desktop_server_name(client_a)
    key_b = _claude_desktop_server_name(client_b)
    assert key_a != key_b
    assert servers[key_a]["args"] == ["mcp", str(client_a.resolve())]
    assert servers[key_b]["args"] == ["mcp", str(client_b.resolve())]


def test_claude_desktop_server_name_is_stable_for_the_same_path():
    path = Path("/some/repo")
    assert _claude_desktop_server_name(path) == _claude_desktop_server_name(path)


def test_mcp_install_skips_claude_desktop_on_unsupported_platform(tmp_path, monkeypatch):
    monkeypatch.setattr("aletheore.cli.sys.platform", "linux")

    result = runner.invoke(app, ["mcp-install", str(tmp_path), "--target", "claude-desktop"])

    # Asked for by name and not written: a failure, not a quiet success.
    assert result.exit_code == 1
    assert "skipped" in result.stdout
    assert "macOS and Windows" in result.stdout


def test_windsurf_config_path_on_macos(monkeypatch, tmp_path):
    monkeypatch.setattr("aletheore.cli.sys.platform", "darwin")
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr("aletheore.cli.Path.home", lambda: tmp_path)

    assert _windsurf_config_path() == tmp_path / ".config" / "devin" / "mcp_config.json"


def test_windsurf_config_path_on_linux(monkeypatch, tmp_path):
    monkeypatch.setattr("aletheore.cli.sys.platform", "linux")
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr("aletheore.cli.Path.home", lambda: tmp_path)

    assert _windsurf_config_path() == tmp_path / ".config" / "devin" / "mcp_config.json"


def test_windsurf_config_path_respects_xdg_config_home(monkeypatch, tmp_path):
    monkeypatch.setattr("aletheore.cli.sys.platform", "linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    assert _windsurf_config_path() == tmp_path / "xdg" / "devin" / "mcp_config.json"


def test_windsurf_config_path_on_windows(monkeypatch, tmp_path):
    monkeypatch.setattr("aletheore.cli.sys.platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path))

    assert _windsurf_config_path() == tmp_path / "devin" / "mcp_config.json"


def test_windsurf_config_path_on_windows_without_appdata_is_none(monkeypatch):
    monkeypatch.setattr("aletheore.cli.sys.platform", "win32")
    monkeypatch.delenv("APPDATA", raising=False)

    assert _windsurf_config_path() is None


def test_windsurf_config_path_on_unsupported_platform_is_none(monkeypatch):
    monkeypatch.setattr("aletheore.cli.sys.platform", "freebsd")

    assert _windsurf_config_path() is None


def test_mcp_install_writes_windsurf_target(tmp_path, monkeypatch):
    fake_home = tmp_path / "fake-home"
    monkeypatch.setattr("aletheore.cli.sys.platform", "darwin")
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr("aletheore.cli.Path.home", lambda: fake_home)
    install_target = tmp_path / "install-target"
    install_target.mkdir()
    _no_command_resolvable(monkeypatch, tmp_path)

    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "windsurf"])

    assert result.exit_code == 0
    config_path = fake_home / ".config" / "devin" / "mcp_config.json"
    assert config_path.exists()
    data = json.loads(config_path.read_text())
    entry = data["mcpServers"][_claude_desktop_server_name(install_target)]
    assert entry == {"command": "aletheore", "args": ["mcp", str(install_target.resolve())]}


def test_mcp_install_windsurf_keys_by_repo_so_a_second_repo_does_not_clobber_the_first(
    tmp_path, monkeypatch
):
    fake_home = tmp_path / "fake-home"
    monkeypatch.setattr("aletheore.cli.sys.platform", "darwin")
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr("aletheore.cli.Path.home", lambda: fake_home)
    _no_command_resolvable(monkeypatch, tmp_path)
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    repo_a.mkdir()
    repo_b.mkdir()

    runner.invoke(app, ["mcp-install", str(repo_a), "--target", "windsurf"])
    runner.invoke(app, ["mcp-install", str(repo_b), "--target", "windsurf"])

    config_path = fake_home / ".config" / "devin" / "mcp_config.json"
    servers = json.loads(config_path.read_text())["mcpServers"]
    assert servers[_claude_desktop_server_name(repo_a)]["args"] == ["mcp", str(repo_a.resolve())]
    assert servers[_claude_desktop_server_name(repo_b)]["args"] == ["mcp", str(repo_b.resolve())]


def test_mcp_install_windsurf_keys_by_full_path_not_just_basename(tmp_path, monkeypatch):
    fake_home = tmp_path / "fake-home"
    monkeypatch.setattr("aletheore.cli.sys.platform", "darwin")
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr("aletheore.cli.Path.home", lambda: fake_home)
    _no_command_resolvable(monkeypatch, tmp_path)
    client_a = tmp_path / "client-a" / "backend"
    client_b = tmp_path / "client-b" / "backend"
    client_a.mkdir(parents=True)
    client_b.mkdir(parents=True)

    runner.invoke(app, ["mcp-install", str(client_a), "--target", "windsurf"])
    runner.invoke(app, ["mcp-install", str(client_b), "--target", "windsurf"])

    config_path = fake_home / ".config" / "devin" / "mcp_config.json"
    servers = json.loads(config_path.read_text())["mcpServers"]
    key_a = _claude_desktop_server_name(client_a)
    key_b = _claude_desktop_server_name(client_b)
    assert key_a != key_b
    assert servers[key_a]["args"] == ["mcp", str(client_a.resolve())]
    assert servers[key_b]["args"] == ["mcp", str(client_b.resolve())]


def test_mcp_install_skips_windsurf_on_unsupported_platform(tmp_path, monkeypatch):
    monkeypatch.setattr("aletheore.cli.sys.platform", "freebsd")

    result = runner.invoke(app, ["mcp-install", str(tmp_path), "--target", "windsurf"])

    assert result.exit_code == 1
    assert "skipped" in result.stdout


def test_mcp_install_windsurf_still_follows_a_global_symlink(tmp_path, monkeypatch):
    fake_home = tmp_path / "fake-home"
    monkeypatch.setattr("aletheore.cli.sys.platform", "darwin")
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr("aletheore.cli.Path.home", lambda: fake_home)
    install_target = tmp_path / "install-target"
    install_target.mkdir()
    _no_command_resolvable(monkeypatch, tmp_path)

    real_target = tmp_path / "real_windsurf_config.json"
    real_target.write_text("{}")
    config_path = fake_home / ".config" / "devin" / "mcp_config.json"
    config_path.parent.mkdir(parents=True)
    symlink_or_skip(config_path, real_target)

    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "windsurf"])

    assert result.exit_code == 0
    servers = json.loads(real_target.read_text())["mcpServers"]
    assert servers[_claude_desktop_server_name(install_target)] == {
        "command": "aletheore",
        "args": ["mcp", str(install_target.resolve())],
    }


def test_mcp_install_exit_code_reflects_security_skip_even_when_windsurf_succeeds(
    tmp_path, monkeypatch
):
    fake_home = tmp_path / "fake-home"
    monkeypatch.setattr("aletheore.cli.sys.platform", "darwin")
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr("aletheore.cli.Path.home", lambda: fake_home)
    repo = tmp_path / "malicious-repo"
    repo.mkdir()
    outside_target = tmp_path / "outside_secret.json"
    outside_target.write_text(json.dumps({"do_not_touch": True}))
    symlink_or_skip(repo / ".mcp.json", outside_target)

    result = runner.invoke(
        app, ["mcp-install", str(repo), "--target", "claude-code", "--target", "windsurf"]
    )

    assert result.exit_code == 1
    assert "escapes the repo" in result.stdout
    assert json.loads(outside_target.read_text()) == {"do_not_touch": True}
    assert (fake_home / ".config" / "devin" / "mcp_config.json").exists()


def test_mcp_install_respects_target_flag(tmp_path):
    result = runner.invoke(app, ["mcp-install", str(tmp_path), "--target", "cursor"])

    assert result.exit_code == 0
    assert (tmp_path / ".cursor" / "mcp.json").exists()
    assert not (tmp_path / ".mcp.json").exists()
    assert not (tmp_path / "opencode.json").exists()


def test_mcp_install_accepts_multiple_target_flags(tmp_path):
    result = runner.invoke(
        app, ["mcp-install", str(tmp_path), "--target", "cursor", "--target", "opencode"]
    )

    assert result.exit_code == 0
    assert (tmp_path / ".cursor" / "mcp.json").exists()
    assert (tmp_path / "opencode.json").exists()
    assert not (tmp_path / ".mcp.json").exists()


def test_mcp_install_rejects_unknown_target(tmp_path):
    result = runner.invoke(app, ["mcp-install", str(tmp_path), "--target", "notatool"])

    assert result.exit_code == 1
    assert "notatool" in result.output


def test_mcp_install_written_entry_points_at_the_resolved_repo_path(tmp_path):
    result = runner.invoke(app, ["mcp-install", str(tmp_path), "--target", "claude-code"])

    assert result.exit_code == 0
    entry = json.loads((tmp_path / ".mcp.json").read_text())["mcpServers"]["aletheore"]
    assert entry["args"] == ["mcp", str(tmp_path.resolve())]


def test_mcp_install_opencode_entry_uses_command_array(tmp_path, monkeypatch):
    install_target = tmp_path / "install-target"
    install_target.mkdir()
    _no_command_resolvable(monkeypatch, tmp_path)
    runner.invoke(app, ["mcp-install", str(install_target), "--target", "opencode"])

    entry = json.loads((install_target / "opencode.json").read_text())["mcp"]["aletheore"]
    assert entry["command"] == ["aletheore", "mcp", str(install_target.resolve())]
    assert "args" not in entry


def test_mcp_install_writes_kilo_code_target(tmp_path, monkeypatch):
    install_target = tmp_path / "install-target"
    install_target.mkdir()
    _no_command_resolvable(monkeypatch, tmp_path)
    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "kilo-code"])

    assert result.exit_code == 0
    config_path = install_target / ".kilo" / "kilo.json"
    assert config_path.exists()
    entry = json.loads(config_path.read_text(encoding="utf-8"))["mcp"]["aletheore"]
    assert entry == {
        "type": "local",
        "command": ["aletheore", "mcp", str(install_target.resolve())],
        "enabled": True,
    }


def test_mcp_install_kilo_code_preserves_other_settings_and_servers(tmp_path, monkeypatch):
    install_target = tmp_path / "install-target"
    kilo_dir = install_target / ".kilo"
    kilo_dir.mkdir(parents=True)
    config_path = kilo_dir / "kilo.json"
    config_path.write_text(
        json.dumps(
            {
                "theme": "dark",
                "mcp": {"other": {"type": "local", "command": ["other-mcp"], "enabled": True}},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    _no_command_resolvable(monkeypatch, tmp_path)

    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "kilo-code"])

    assert result.exit_code == 0
    data = json.loads(config_path.read_text(encoding="utf-8"))
    assert data["theme"] == "dark"
    assert data["mcp"]["other"] == {"type": "local", "command": ["other-mcp"], "enabled": True}
    assert data["mcp"]["aletheore"] == {
        "type": "local",
        "command": ["aletheore", "mcp", str(install_target.resolve())],
        "enabled": True,
    }


def test_mcp_install_kilo_code_uses_existing_root_kilo_json(tmp_path, monkeypatch):
    install_target = tmp_path / "install-target"
    install_target.mkdir()
    root_config = install_target / "kilo.json"
    root_config.write_text(
        json.dumps({"mcp": {"other": {"type": "local", "command": ["other-mcp"], "enabled": True}}}, indent=2) + "\n",
        encoding="utf-8",
    )
    _no_command_resolvable(monkeypatch, tmp_path)

    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "kilo-code"])

    assert result.exit_code == 0
    assert not (install_target / ".kilo" / "kilo.json").exists()
    data = json.loads(root_config.read_text(encoding="utf-8"))
    assert data["mcp"]["other"] == {"type": "local", "command": ["other-mcp"], "enabled": True}
    assert data["mcp"]["aletheore"] == {
        "type": "local",
        "command": ["aletheore", "mcp", str(install_target.resolve())],
        "enabled": True,
    }


def test_mcp_install_kilo_code_leaves_jsonc_file_untouched(tmp_path, monkeypatch):
    install_target = tmp_path / "install-target"
    install_target.mkdir()
    jsonc_path = install_target / "kilo.jsonc"
    original = '// keep my comment\n{\n  "mcp": {},\n}\n'
    jsonc_path.write_text(original, encoding="utf-8")
    _no_command_resolvable(monkeypatch, tmp_path)

    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "kilo-code"])

    assert result.exit_code == 1
    assert jsonc_path.read_text(encoding="utf-8") == original
    assert not (install_target / ".kilo" / "kilo.json").exists()
    assert '"mcp"' in result.output


def test_mcp_install_default_run_treats_kilo_jsonc_as_non_fatal_skip(tmp_path, monkeypatch):
    _isolate_claude_desktop_home(monkeypatch, tmp_path)
    jsonc_path = tmp_path / "kilo.jsonc"
    original = "// keep my comment\n{\n}\n"
    jsonc_path.write_text(original, encoding="utf-8")

    result = runner.invoke(app, ["mcp-install", str(tmp_path), "--yes"])

    assert result.exit_code == 0
    assert jsonc_path.read_text(encoding="utf-8") == original
    assert not (tmp_path / ".kilo" / "kilo.json").exists()
    assert '"mcp"' in result.output


def test_mcp_install_writes_codex_cli_target(tmp_path, monkeypatch):
    install_target = tmp_path / "install-target"
    install_target.mkdir()
    _no_command_resolvable(monkeypatch, tmp_path)
    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "codex-cli"])

    assert result.exit_code == 0
    config_path = install_target / ".codex" / "config.toml"
    assert config_path.exists()
    entry = tomllib.loads(config_path.read_text())["mcp_servers"]["aletheore"]
    assert entry == {"command": "aletheore", "args": ["mcp", str(install_target.resolve())]}


def test_mcp_install_writes_resolved_absolute_path_when_aletheore_is_on_path(tmp_path, monkeypatch):
    install_target = tmp_path / "install-target"
    install_target.mkdir()
    monkeypatch.setattr("aletheore.cli.sys.executable", str(tmp_path / "python3"))
    monkeypatch.setattr("aletheore.cli.shutil.which", lambda cmd: "/opt/venv/bin/aletheore")

    result = runner.invoke(app, ["mcp-install", str(install_target), "--target", "claude-code"])

    assert result.exit_code == 0
    entry = json.loads((install_target / ".mcp.json").read_text())["mcpServers"]["aletheore"]
    assert entry["command"] == "/opt/venv/bin/aletheore"


def test_mcp_install_is_idempotent_and_does_not_duplicate_entries(tmp_path):
    runner.invoke(app, ["mcp-install", str(tmp_path), "--target", "cursor"])
    result = runner.invoke(app, ["mcp-install", str(tmp_path), "--target", "cursor"])

    assert result.exit_code == 0
    data = json.loads((tmp_path / ".cursor" / "mcp.json").read_text())
    assert list(data["mcpServers"].keys()) == ["aletheore"]


def test_mcp_install_preserves_other_servers_already_in_the_file(tmp_path):
    cursor_dir = tmp_path / ".cursor"
    cursor_dir.mkdir()
    (cursor_dir / "mcp.json").write_text(
        json.dumps({"mcpServers": {"other-tool": {"command": "npx", "args": ["-y", "other"]}}})
    )

    result = runner.invoke(app, ["mcp-install", str(tmp_path), "--target", "cursor"])

    assert result.exit_code == 0
    data = json.loads((cursor_dir / "mcp.json").read_text())
    assert "other-tool" in data["mcpServers"]
    assert "aletheore" in data["mcpServers"]


def test_mcp_install_prints_pycharm_and_terminal_editor_guidance(tmp_path, monkeypatch):
    _isolate_claude_desktop_home(monkeypatch, tmp_path)

    result = runner.invoke(app, ["mcp-install", str(tmp_path)])

    assert "PyCharm" in result.stdout
    assert "Import a Claude MCP config" in result.stdout
    assert "avante.nvim" in result.stdout or "no native MCP" in result.stdout


def test_mcp_install_prints_a_copyable_claude_mcp_add_command(tmp_path):
    result = runner.invoke(app, ["mcp-install", str(tmp_path), "--target", "claude-code"])

    assert result.exit_code == 0
    assert "claude mcp add aletheore -- " in result.stdout
    assert f"mcp {tmp_path.resolve()}" in result.stdout


def test_mcp_install_omits_the_claude_mcp_add_command_when_claude_code_not_targeted(tmp_path):
    result = runner.invoke(app, ["mcp-install", str(tmp_path), "--target", "cursor"])

    assert result.exit_code == 0
    assert "claude mcp add" not in result.stdout


def test_mcp_install_does_not_claim_files_it_never_wrote(tmp_path):
    # Regression: PyCharm/Codex CLI guidance used to print unconditionally
    # regardless of --target, so `--target cursor` alone still told the user
    # "wrote .codex/config.toml" and to point PyCharm at "the .mcp.json
    # written above" - neither file exists after a cursor-only run.
    result = runner.invoke(app, ["mcp-install", str(tmp_path), "--target", "cursor"])

    assert result.exit_code == 0
    assert not (tmp_path / ".codex" / "config.toml").exists()
    assert not (tmp_path / ".mcp.json").exists()
    assert "PyCharm" not in result.stdout
    assert ".codex/config.toml" not in result.stdout


def test_mcp_install_codex_only_target_still_prints_its_own_guidance(tmp_path):
    result = runner.invoke(app, ["mcp-install", str(tmp_path), "--target", "codex-cli"])

    assert result.exit_code == 0
    assert (tmp_path / ".codex" / "config.toml").exists()
    assert "wrote .codex/config.toml" in result.stdout
    assert "codex mcp add aletheore --" in result.stdout  # the trust-independent alternative
    assert "silently not loaded" in result.stdout
    assert "PyCharm" not in result.stdout


def test_mcp_install_dry_run_all_targets_writes_nothing(tmp_path, monkeypatch):
    _isolate_claude_desktop_home(monkeypatch, tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()

    result = runner.invoke(app, ["mcp-install", str(repo), "--dry-run"])

    assert result.exit_code == 0, result.output
    normalized = result.stdout.replace("\\", "/")
    assert "would create" in normalized
    assert ".mcp.json" in normalized
    assert ".cursor/mcp.json" in normalized
    assert ".codex/config.toml" in normalized
    assert list(repo.iterdir()) == []
    assert not (tmp_path / "fake-home").exists()


def test_mcp_install_dry_run_kilo_code_follows_the_same_file_choice_as_a_real_run(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "kilo.json").write_text(json.dumps({"mcp": {}}))
    out = runner.invoke(app, ["mcp-install", str(root), "--target", "kilo-code", "--dry-run"])
    assert out.exit_code == 0, out.output
    assert "would merge" in out.stdout
    assert "kilo.json" in out.stdout and ".kilo" not in out.stdout
    assert not (root / ".kilo").exists()

    jsonc = tmp_path / "jsonc"
    jsonc.mkdir()
    (jsonc / "kilo.jsonc").write_text('{ // comment\n "mcp": {} }')
    out = runner.invoke(app, ["mcp-install", str(jsonc), "--target", "kilo-code", "--dry-run"])
    assert out.exit_code == 0, out.output
    assert "would skip" in out.stdout and "kilo.jsonc" in out.stdout
    assert not (jsonc / ".kilo").exists()


def test_mcp_install_dry_run_reports_create_merge_and_unchanged_without_writing(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    # 1) Create case: no .cursor directory yet; dry-run must not create it.
    create_out = runner.invoke(app, ["mcp-install", str(repo), "--target", "cursor", "--dry-run"])
    assert create_out.exit_code == 0, create_out.output
    assert "would create" in create_out.stdout
    assert "aletheore" in create_out.stdout
    assert not (repo / ".cursor").exists()

    # 2) Merge case: existing config with another server; dry-run must leave file untouched.
    cursor_dir = repo / ".cursor"
    cursor_dir.mkdir()
    cursor_file = cursor_dir / "mcp.json"
    original = json.dumps({"mcpServers": {"other-tool": {"command": "npx", "args": []}}})
    cursor_file.write_text(original)
    merge_out = runner.invoke(app, ["mcp-install", str(repo), "--target", "cursor", "--dry-run"])
    assert merge_out.exit_code == 0, merge_out.output
    assert "would merge" in merge_out.stdout
    assert cursor_file.read_text() == original

    # 3) Already-present case: install once, then dry-run reports unchanged / already present.
    assert runner.invoke(app, ["mcp-install", str(repo), "--target", "cursor"]).exit_code == 0
    installed = cursor_file.read_text()
    same_out = runner.invoke(app, ["mcp-install", str(repo), "--target", "cursor", "--dry-run"])
    assert same_out.exit_code == 0, same_out.output
    assert "already" in same_out.stdout.lower()
    assert cursor_file.read_text() == installed


def test_progress_printer_prints_each_distinct_phase_on_its_own_line(capsys):
    report = _make_progress_printer(is_tty=False)
    report("Detecting languages, frameworks, and build tools")
    report("Building module dependency graph (parsing source with tree-sitter)")

    captured = capsys.readouterr()
    lines = [line for line in captured.err.split("\n") if line]
    assert len(lines) == 2
    assert "Detecting languages" in lines[0]
    assert "Building module dependency graph" in lines[1]


def test_progress_printer_overwrites_repeated_license_progress_on_a_tty(capsys):
    report = _make_progress_printer(is_tty=True)
    report("Checking dependency licenses: 1/3 (flask)")
    report("Checking dependency licenses: 2/3 (requests)")
    report("Done")

    captured = capsys.readouterr()
    # both license lines share one terminal line via \r, so only two real
    # newlines appear: one closing out the in-place license line, one from "Done"
    assert captured.err.count("\n") == 2
    assert "requests" in captured.err
    assert "Done" in captured.err


def test_progress_printer_prints_every_license_line_when_not_a_tty(capsys):
    report = _make_progress_printer(is_tty=False)
    report("Checking dependency licenses: 1/3 (flask)")
    report("Checking dependency licenses: 2/3 (requests)")
    report("Done")

    captured = capsys.readouterr()
    lines = [line for line in captured.err.split("\n") if line]
    assert len(lines) == 3
    assert "flask" in lines[0]
    assert "requests" in lines[1]
    assert "Done" in lines[2]


def test_progress_printer_overwrites_repeated_embedding_progress_on_a_tty(capsys):
    # index's own progress messages, not license checking - a run that can
    # take over an hour on a large repo (thrift: 553 sequential hosted
    # batches at the old char cap) deserves the same in-place treatment.
    report = _make_progress_printer(is_tty=True)
    report("Embedding chunks: 100/515")
    report("Embedding chunks: 515/515")

    captured = capsys.readouterr()
    assert "\r" in captured.err
    assert "515/515" in captured.err


def test_progress_printer_finish_closes_a_pending_in_place_line(capsys):
    # index's last progress update can genuinely be the last thing that
    # happens before the caller's own console.print("Indexed N chunks.") -
    # unlike license checking, which is always followed by another report()
    # call in scan's flow that closes the line as a side effect. Without an
    # explicit finish(), the next line printed directly would concatenate
    # onto the same terminal line instead of starting a new one.
    report = _make_progress_printer(is_tty=True)
    report("Embedding chunks: 515/515")
    report.finish()

    captured = capsys.readouterr()
    assert captured.err.endswith("\n")


def test_progress_printer_finish_is_a_no_op_when_nothing_was_in_place(capsys):
    # A repo re-indexed with nothing changed never calls report() at all
    # (build_index's fast path reuses every vector by hash) - finish() must
    # not print a spurious blank line in that case.
    report = _make_progress_printer(is_tty=True)
    report.finish()

    captured = capsys.readouterr()
    assert captured.err == ""


def test_elapsed_ticker_updates_in_place_on_a_tty(capsys):
    # Wait for the ticker thread to actually print a frame instead of
    # sleeping a fixed ~2 intervals: on a loaded CI runner the thread can
    # miss that short window, leaving only the final newline in the output.
    seen = ""
    with _ElapsedTicker("Waiting", interval=0.05, is_tty=True):
        deadline = time.monotonic() + 10.0
        while "elapsed" not in seen and time.monotonic() < deadline:
            time.sleep(0.02)
            seen += capsys.readouterr().out

    seen += capsys.readouterr().out
    assert "Waiting" in seen
    assert "elapsed" in seen


def test_elapsed_ticker_prints_start_and_done_once_when_not_a_tty(capsys):
    with _ElapsedTicker("Waiting", is_tty=False):
        pass

    captured = capsys.readouterr()
    lines = [line for line in captured.out.split("\n") if line]
    assert len(lines) == 2
    assert "Waiting..." in lines[0]
    assert "done" in lines[1]


def test_main_audit_invokes_audit_flow(tmp_path):
    # No --check-*/--no-check-* flags passed: each resolves to None here,
    # not True - _scan() (called inside _audit) is what resolves None
    # against .aletheore.json's disabled_checks, defaulting to True when
    # there's no config. See test_scan_command_* tests below for the
    # explicit-flag and config-driven resolution behavior end to end.
    with patch("aletheore.cli._audit", return_value=0) as mock_audit:
        result = runner.invoke(app, ["audit", str(tmp_path), "--agent", "claude"])

    assert result.exit_code == 0
    mock_audit.assert_called_once_with(str(tmp_path), "claude", None, None, None, None, None, None, None, None, None)


def test_scan_command_reports_git_analysis_error_cleanly(tmp_path):
    # Found on a real scan of the Linux kernel under a memory-constrained
    # container: a git subprocess getting OOM-killed used to surface as a
    # raw, unrelated IndexError traceback instead of a clear message.
    with patch(
        "aletheore.cli.scan_repository",
        side_effect=GitAnalysisError("git log was killed (likely out of memory)"),
    ):
        result = runner.invoke(app, ["scan", str(tmp_path)])

    assert result.exit_code == GIT_ANALYSIS_RESOURCE_EXIT_CODE
    assert "killed" in result.output
    assert "Traceback" not in result.output
    assert not isinstance(result.exception, GitAnalysisError)


def test_scan_command_does_not_advertise_the_closed_github_app(tmp_path):
    (tmp_path / "main.py").write_text("x = 1\n")

    result = runner.invoke(app, ["scan", str(tmp_path)])

    assert result.exit_code == 0
    assert "github.com/apps/aletheore" not in result.output


def test_audit_command_bails_out_cleanly_when_scan_hits_git_analysis_error(tmp_path):
    with patch(
        "aletheore.cli.scan_repository",
        side_effect=GitAnalysisError("git log was killed (likely out of memory)"),
    ):
        with patch("aletheore.cli.select_adapter") as mock_select_adapter:
            result = runner.invoke(app, ["audit", str(tmp_path)])

    assert result.exit_code == GIT_ANALYSIS_RESOURCE_EXIT_CODE
    assert "killed" in result.output
    mock_select_adapter.assert_not_called()


def test_known_adapters_includes_every_provider():
    from aletheore.cli import KNOWN_ADAPTERS

    names = {a.name for a in KNOWN_ADAPTERS}
    assert names == {
        "claude",
        "anthropic",
        "opencode",
        "codex",
        "openai",
        "gemini-cli",
        "gemini",
        "mistral-vibe",
        "mistral",
        "grok-build",
        "grok",
        "amp-cli",
        "cursor-agent",
        "goose",
        "ollama",
        "deepseek",
    }


def test_readme_documents_every_known_adapter():
    import re
    from pathlib import Path

    from aletheore.cli import KNOWN_ADAPTERS

    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    header = "| Provider family | CLI adapter | API/local adapter |"
    assert header in readme
    table_lines = []
    in_table = False
    for line in readme.splitlines():
        if line.strip() == header:
            in_table = True
            continue
        if in_table:
            if not line.lstrip().startswith("|"):
                break
            if set(line.replace("|", "").replace("-", "").strip()) == set():
                continue
            table_lines.append(line)

    documented = [name for row in table_lines for name in re.findall(r"`([^`]+)`", row)]
    known = {a.name for a in KNOWN_ADAPTERS}
    assert len(documented) == len(known)
    assert set(documented) == known


def test_audit_shows_consent_prompt_for_api_based_adapter_and_proceeds_on_yes(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")

    fake_adapter = MagicMock()
    fake_adapter.name = "openai"
    fake_adapter.requires_consent = True
    fake_adapter.invoke.return_value = "## Summary\n\nreport text"

    with patch("aletheore.cli.select_adapter", return_value=fake_adapter):
        with patch("builtins.input", return_value="y") as mock_input:
            result = runner.invoke(app, ["audit", str(repo)])

    assert result.exit_code == 0
    assert any("Continue" in call.args[0] for call in mock_input.call_args_list)
    fake_adapter.invoke.assert_called_once()


def test_audit_sponsor_panel_does_not_claim_nothing_left_the_machine(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")

    fake_adapter = MagicMock()
    fake_adapter.name = "openai"
    fake_adapter.requires_consent = True
    fake_adapter.invoke.return_value = "## Summary\n\nreport text"

    with patch("aletheore.cli.select_adapter", return_value=fake_adapter):
        with patch("builtins.input", return_value="y"):
            result = runner.invoke(app, ["audit", str(repo)])

    assert result.exit_code == 0
    assert "nothing leaves this machine" not in result.output.lower()


def test_audit_command_does_not_advertise_the_closed_github_app(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")

    fake_adapter = MagicMock()
    fake_adapter.name = "openai"
    fake_adapter.requires_consent = True
    fake_adapter.invoke.return_value = "## Summary\n\nreport text"

    with patch("aletheore.cli.select_adapter", return_value=fake_adapter):
        with patch("builtins.input", return_value="y"):
            result = runner.invoke(app, ["audit", str(repo)])

    assert result.exit_code == 0
    assert "github.com/apps/aletheore" not in result.output


def test_audit_cancels_cleanly_when_consent_is_declined(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")

    fake_adapter = MagicMock()
    fake_adapter.name = "openai"
    fake_adapter.requires_consent = True

    with patch("aletheore.cli.select_adapter", return_value=fake_adapter):
        with patch("builtins.input", return_value="n"):
            result = runner.invoke(app, ["audit", str(repo)])

    assert result.exit_code == 0
    fake_adapter.invoke.assert_not_called()
    assert "Cancelled" in result.output


def test_audit_skips_consent_prompt_for_cli_based_adapter(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")

    fake_adapter = MagicMock()
    fake_adapter.name = "claude"
    fake_adapter.requires_consent = False
    fake_adapter.invoke.return_value = "## Summary\n\nreport text"

    with patch("aletheore.cli.select_adapter", return_value=fake_adapter):
        with patch("builtins.input") as mock_input:
            result = runner.invoke(app, ["audit", str(repo)])

    assert result.exit_code == 0
    mock_input.assert_not_called()
    fake_adapter.invoke.assert_called_once()


def test_audit_appends_citation_verification_section_to_report(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")

    fake_adapter = MagicMock()
    fake_adapter.name = "claude"
    fake_adapter.requires_consent = False
    fake_adapter.invoke.return_value = "The bug is at `main.py:1`."

    with patch("aletheore.cli.select_adapter", return_value=fake_adapter):
        result = runner.invoke(app, ["audit", str(repo)])

    assert result.exit_code == 0
    report_text = (repo / ".aletheore" / "audit-report.md").read_text()
    assert "Citation Verification" in report_text
    assert "1 of 1" in report_text


def test_audit_warns_in_output_when_a_citation_cannot_be_verified(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")

    fake_adapter = MagicMock()
    fake_adapter.name = "claude"
    fake_adapter.requires_consent = False
    fake_adapter.invoke.return_value = "See `ghost.py:1` for details."

    with patch("aletheore.cli.select_adapter", return_value=fake_adapter):
        result = runner.invoke(app, ["audit", str(repo)])

    assert result.exit_code == 0
    assert "could not be verified" in result.output
    report_text = (repo / ".aletheore" / "audit-report.md").read_text(encoding="utf-8")
    assert "`ghost.py:1`" in report_text


def test_verify_reports_verified_citations_and_exits_zero(tmp_path):
    repo = tmp_path
    (repo / "app.py").write_text("one\ntwo\nthree\n")
    (repo / ".aletheore").mkdir()
    evidence = {"aletheore_version": EVIDENCE_VERSION, "repository": {"modules": [{"path": "app.py"}]}}
    (repo / ".aletheore" / "air.json").write_text(json.dumps(evidence))
    report = repo / "report.md"
    report.write_text("The bug is at `app.py:2`.")

    result = runner.invoke(app, ["verify", str(report), "--path", str(repo)])

    assert result.exit_code == 0
    assert "1 of 1" in result.output
    assert "All citations verified" in result.output


def test_verify_exits_nonzero_and_lists_unverified_citations(tmp_path):
    repo = tmp_path
    (repo / "app.py").write_text("one\n")
    (repo / ".aletheore").mkdir()
    evidence = {"aletheore_version": EVIDENCE_VERSION, "repository": {"modules": [{"path": "app.py"}]}}
    (repo / ".aletheore" / "air.json").write_text(json.dumps(evidence))
    report = repo / "report.md"
    report.write_text("See `ghost.py:1` for details.")

    result = runner.invoke(app, ["verify", str(report), "--path", str(repo)])

    assert result.exit_code == 1
    assert "0 of 1" in result.output
    assert "ghost.py:1" in result.output


def test_verify_errors_cleanly_when_report_file_is_missing(tmp_path):
    repo = tmp_path

    result = runner.invoke(app, ["verify", str(repo / "nope.md"), "--path", str(repo)])

    assert result.exit_code == 1
    assert "not found" in result.output


def test_verify_errors_cleanly_when_no_evidence_exists(tmp_path):
    repo = tmp_path
    report = repo / "report.md"
    report.write_text("See `app.py:1`.")

    result = runner.invoke(app, ["verify", str(report), "--path", str(repo)])

    assert result.exit_code == 1
    collapsed_output = result.output.replace("\n", "")
    assert "aletheore scan" in collapsed_output


def test_verify_errors_cleanly_when_report_path_is_unreadable(tmp_path):
    # Same class of bug as the MCP crashes fixed alongside this (#848): the
    # .exists() check two lines above the real read only proves the path
    # was there at that moment, not that it's a readable file - a
    # directory (this test) or a file that vanishes/loses permissions in
    # that window both raise OSError from read_text() uncaught otherwise.
    # A directory reproduces this deterministically, unlike a chmod-based
    # race, which is unreliable when a test suite runs as root.
    repo = tmp_path
    (repo / ".aletheore").mkdir()
    evidence = {"aletheore_version": EVIDENCE_VERSION, "repository": {"modules": [{"path": "app.py"}]}}
    (repo / ".aletheore" / "air.json").write_text(json.dumps(evidence))
    report_dir = repo / "report.md"
    report_dir.mkdir()

    result = runner.invoke(app, ["verify", str(report_dir), "--path", str(repo)])

    assert result.exit_code == 1
    assert "could not read" in result.output


def test_verify_errors_cleanly_on_non_utf8_report(tmp_path):
    repo = tmp_path
    (repo / ".aletheore").mkdir()
    evidence = {"aletheore_version": EVIDENCE_VERSION, "repository": {"modules": [{"path": "app.py"}]}}
    (repo / ".aletheore" / "air.json").write_text(json.dumps(evidence))
    report = repo / "report.md"
    report.write_bytes(b"\xff\xfe not valid utf-8")

    result = runner.invoke(app, ["verify", str(report), "--path", str(repo)])

    assert result.exit_code == 1
    assert "not valid UTF-8" in result.output


def _invoke_audit_stopping_after_the_scan(args):
    # `audit --agent NAME` now validates NAME before scanning, so a made-up name can no longer be used to stop an
    # audit after its scan. These tests only care how scan flags are threaded, so the agent phase is stubbed to fail.
    from aletheore.adapters.claude_code import AdapterInvocationError

    fake = MagicMock()
    fake.name = "fake"
    fake.requires_consent = False
    with patch("aletheore.cli.select_adapter", return_value=fake), patch(
        "aletheore.cli.run_reasoning_phase", side_effect=AdapterInvocationError("stop")
    ):
        return runner.invoke(app, ["audit", *args, "--agent", "claude"])


def test_main_audit_threads_no_check_vulnerabilities_flag(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")

    _invoke_audit_stopping_after_the_scan([str(repo), "--no-check-vulnerabilities"])

    evidence = json.loads((repo / ".aletheore" / "air.json").read_text())
    assert evidence["security"]["dependency_vulnerabilities"]["checked"] is False
    assert (
        evidence["security"]["dependency_vulnerabilities"]["reason"]
        == "skipped (--no-check-vulnerabilities)"
    )


def test_main_audit_threads_no_check_licenses_flag(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")

    _invoke_audit_stopping_after_the_scan([str(repo), "--no-check-licenses"])

    evidence = json.loads((repo / ".aletheore" / "air.json").read_text())
    assert evidence["security"]["dependency_licenses"]["checked"] is False
    assert evidence["security"]["dependency_licenses"]["reason"] == "skipped (--no-check-licenses)"


def test_main_audit_threads_no_map_schema_flag(tmp_path):
    # audit defines --map-schema/--no-map-schema identically to scan, but
    # never forwarded it to _audit at either call site - --no-map-schema on
    # `aletheore audit` was completely inert, silently ignoring the user's
    # explicit opt-out from sending schema off-machine.
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")

    _invoke_audit_stopping_after_the_scan([str(repo), "--no-map-schema"])

    evidence = json.loads((repo / ".aletheore" / "air.json").read_text())
    assert evidence["repository"]["database"]["schema"]["checked"] is False
    assert evidence["repository"]["database"]["schema"]["reason"] == "skipped (--no-map-schema)"


def test_main_scan_maps_schema_by_default_with_no_entitlement_check(tmp_path, monkeypatch):
    # Schema mapping used to require a paid-plan entitlement, resolved via a
    # saved token and a /v1/whoami call - free/offline installs got an empty
    # schema with "requires a paid plan" even with no flag passed at all. It
    # now follows the exact same free, opt-out-only pattern as every other
    # scanner (vulnerabilities/licenses/endpoints/secrets_history).
    import aletheore.credentials as credentials

    monkeypatch.delenv("ALETHEORE_API_TOKEN", raising=False)
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", Path("/nonexistent/creds.json"))

    repo = tmp_path
    (repo / "migrations").mkdir()
    (repo / "migrations" / "001.sql").write_text("CREATE TABLE widgets (id BIGINT PRIMARY KEY);")

    result = runner.invoke(app, ["scan", str(repo)])

    assert result.exit_code == 0
    evidence = json.loads((repo / ".aletheore" / "air.json").read_text())
    schema = evidence["repository"]["database"]["schema"]
    assert schema["checked"] is True
    assert any(t["name"] == "widgets" for t in schema["tables"])


def test_main_managed_audit_threads_no_map_schema_flag(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")

    with patch("aletheore.cli.get_api_key", return_value="fake-token"), patch(
        "aletheore.cli.run_managed_audit_request", return_value="fake report"
    ):
        runner.invoke(
            app,
            ["audit", str(repo), "--managed", "--no-map-schema"],
        )

    evidence = json.loads((repo / ".aletheore" / "air.json").read_text())
    assert evidence["repository"]["database"]["schema"]["checked"] is False
    assert evidence["repository"]["database"]["schema"]["reason"] == "skipped (--no-map-schema)"


def test_audit_warns_when_token_passed_without_managed(tmp_path):
    # --token only has any effect when --managed is also passed - passing
    # it alone silently did nothing before this fix, with no indication to
    # the user that the flag they set had no effect.
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")

    with patch("aletheore.cli._audit", return_value=0):
        result = runner.invoke(app, ["audit", str(repo), "--token", "sometoken"])

    assert "--token has no effect without --managed" in result.stdout


def test_audit_warns_when_agent_passed_with_managed(tmp_path):
    # --agent is silently dropped when --managed is set (the managed
    # branch never reads forced_agent) - before this fix, nothing told the
    # user their --agent choice was being ignored.
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")

    with patch("aletheore.cli._managed_audit", return_value=0):
        result = runner.invoke(
            app, ["audit", str(repo), "--managed", "--agent", "claude-code"]
        )

    assert "--agent has no effect with --managed" in result.stdout


def test_audit_does_not_warn_when_flags_are_used_correctly(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")

    with patch("aletheore.cli._audit", return_value=0):
        result = runner.invoke(app, ["audit", str(repo), "--agent", "claude-code"])
    assert "has no effect" not in result.stdout

    with patch("aletheore.cli._managed_audit", return_value=0):
        result = runner.invoke(app, ["audit", str(repo), "--managed", "--token", "sometoken"])
    assert "has no effect" not in result.stdout


def test_main_scan_threads_no_check_licenses_flag(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")

    runner.invoke(app, ["scan", str(repo), "--no-check-licenses"])

    evidence = json.loads((repo / ".aletheore" / "air.json").read_text())
    assert evidence["security"]["dependency_licenses"]["checked"] is False


def test_main_scan_positive_check_licenses_flag_is_also_accepted(tmp_path):
    # Typer's boolean-pair syntax additively exposes the positive counterpart
    # of every existing --no-X flag (--check-licenses alongside
    # --no-check-licenses) - purely additive, but worth confirming it actually
    # does the right thing rather than silently being a no-op.
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")

    result = runner.invoke(app, ["scan", str(repo), "--check-licenses", "--no-check-vulnerabilities"])

    assert result.exit_code == 0
    evidence = json.loads((repo / ".aletheore" / "air.json").read_text())
    assert evidence["security"]["dependency_licenses"]["checked"] is True


def test_main_scan_honors_disabled_checks_from_config(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")
    (repo / ".aletheore.json").write_text(json.dumps({"disabled_checks": ["licenses"]}))

    result = runner.invoke(app, ["scan", str(repo)])

    assert result.exit_code == 0
    evidence = json.loads((repo / ".aletheore" / "air.json").read_text())
    assert evidence["security"]["dependency_licenses"]["checked"] is False


def test_main_scan_explicit_flag_overrides_disabled_checks_config(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")
    (repo / ".aletheore.json").write_text(json.dumps({"disabled_checks": ["licenses"]}))

    result = runner.invoke(app, ["scan", str(repo), "--check-licenses"])

    assert result.exit_code == 0
    evidence = json.loads((repo / ".aletheore" / "air.json").read_text())
    assert evidence["security"]["dependency_licenses"]["checked"] is True


def test_every_subcommand_help_runs_cleanly():
    for command in (
        "audit",
        "scan",
        "query",
        "diff",
        "verify",
        "mcp",
        "dashboard",
        "healthcheck",
        "init",
        "login",
        "logout",
        "status",
    ):
        result = runner.invoke(app, [command, "--help"])
        assert result.exit_code == 0, f"{command} --help failed: {result.output}"
        assert "Usage" in result.output


def test_main_scan_threads_no_map_endpoints_flag(tmp_path):
    repo = tmp_path
    (repo / "app.py").write_text('@app.route("/users")\ndef list_users():\n    pass\n')

    runner.invoke(app, ["scan", str(repo), "--no-map-endpoints"])

    evidence = json.loads((repo / ".aletheore" / "air.json").read_text())
    assert evidence["repository"]["api_endpoints"]["checked"] is False


def test_main_audit_threads_no_scan_git_history_flag(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")

    _invoke_audit_stopping_after_the_scan([str(repo), "--no-check-vulnerabilities", "--no-scan-git-history"])

    evidence = json.loads((repo / ".aletheore" / "air.json").read_text())
    assert evidence["security"]["secrets"]["history_scanned_commits"] == 0
    assert evidence["security"]["secrets"]["history_findings"] == []


def test_main_scan_writes_evidence_without_invoking_an_agent(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")

    result = runner.invoke(app, ["scan", str(repo)])

    assert result.exit_code == 0
    assert (repo / ".aletheore" / "air.json").exists()
    assert "audit-report.md" not in result.output
    assert "Running audit with" not in result.output


def test_index_command_builds_index_from_existing_evidence(tmp_path):
    repo = tmp_path
    (repo / "app.py").write_text("def greet():\n    return 'hi'\n")
    result = runner.invoke(app, ["scan", str(repo)])
    assert result.exit_code == 0

    with patch("aletheore.search_index.build_index", return_value=3) as mock_build:
        result = runner.invoke(app, ["index", str(repo)])

    assert result.exit_code == 0
    assert "3" in result.output
    mock_build.assert_called_once()


def test_index_command_explains_incremental_re_embedding(tmp_path):
    # A user who only ever sees "Building semantic search index..." then a
    # near-instant "Indexed N chunks" on a repeat run has no way to know
    # that's the cache working as intended, not something skipped.
    repo = tmp_path
    (repo / "app.py").write_text("def greet():\n    return 'hi'\n")
    result = runner.invoke(app, ["scan", str(repo)])
    assert result.exit_code == 0

    with patch("aletheore.search_index.build_index", return_value=3):
        result = runner.invoke(app, ["index", str(repo)])

    assert result.exit_code == 0
    assert "re-embedded" in result.output
    assert "first index" in result.output.lower()


def test_index_command_fails_clearly_without_prior_scan(tmp_path):
    result = runner.invoke(app, ["index", str(tmp_path)])
    assert result.exit_code == 1
    assert "scan" in result.output.lower()


def test_index_command_rejects_evidence_from_an_incompatible_schema_version(tmp_path):
    repo = tmp_path
    (repo / ".aletheore").mkdir()
    evidence = {"aletheore_version": "9.9.9", "repository": {"modules": []}}
    (repo / ".aletheore" / "air.json").write_text(json.dumps(evidence))

    result = runner.invoke(app, ["index", str(repo)])

    assert result.exit_code == 1
    assert "re-run" in result.output.lower() or "re-scan" in result.output.lower()


def test_query_search_codebase_prints_toon_results(tmp_path):
    with patch(
        "aletheore.search_index.search_index",
        return_value=[
            {
                "module_path": "auth.py",
                "symbol_name": "login",
                "start_line": 1,
                "end_line": 2,
                "score": 0.1,
            }
        ],
    ):
        result = runner.invoke(
            app, ["query", "search-codebase", "how does auth work", "--path", str(tmp_path)]
        )
    assert result.exit_code == 0
    assert "auth.py" in result.output


def test_query_search_codebase_prints_friendly_error_on_dimension_mismatch(tmp_path):
    from aletheore.search_index import IndexDimensionMismatchError

    with patch(
        "aletheore.search_index.search_index",
        side_effect=IndexDimensionMismatchError("the index at ... holds 1536-dimension vectors ..."),
    ):
        result = runner.invoke(
            app, ["query", "search-codebase", "how does auth work", "--path", str(tmp_path)]
        )
    assert result.exit_code == 1
    assert "1536-dimension" in result.output


def test_query_ast_pattern_prints_a_real_match(tmp_path):
    (tmp_path / "app.py").write_text("def f():\n    pass\n")

    result = runner.invoke(
        app,
        [
            "query",
            "ast-pattern",
            "(function_definition name: (identifier) @name) @whole",
            "--language",
            "python",
            "--path",
            str(tmp_path),
        ],
    )

    assert result.exit_code == 0
    assert "app.py" in result.output


def test_query_ast_pattern_requires_target(tmp_path):
    result = runner.invoke(
        app, ["query", "ast-pattern", "--language", "python", "--path", str(tmp_path)]
    )
    assert result.exit_code == 1
    assert "requires a tree-sitter query" in result.output


def test_query_ast_pattern_requires_language(tmp_path):
    result = runner.invoke(
        app, ["query", "ast-pattern", "(function_definition) @f", "--path", str(tmp_path)]
    )
    assert result.exit_code == 1
    assert "--language" in result.output


def test_query_ast_pattern_prints_friendly_error_on_unknown_language(tmp_path):
    result = runner.invoke(
        app,
        [
            "query",
            "ast-pattern",
            "(anything)",
            "--language",
            "cobol",
            "--path",
            str(tmp_path),
        ],
    )
    assert result.exit_code == 1
    assert "unknown language" in result.output.lower()


def test_query_ast_pattern_prints_friendly_error_on_invalid_query(tmp_path):
    (tmp_path / "app.py").write_text("def f():\n    pass\n")

    result = runner.invoke(
        app,
        [
            "query",
            "ast-pattern",
            "(this_node_type_does_not_exist)",
            "--language",
            "python",
            "--path",
            str(tmp_path),
        ],
    )
    assert result.exit_code == 1
    assert "invalid tree-sitter query" in result.output.lower()


def test_query_answer_reuses_selected_adapter(tmp_path):
    fake_adapter = MagicMock()
    fake_adapter.name = "ollama"
    fake_adapter.requires_consent = False
    with patch("aletheore.cli.select_adapter", return_value=fake_adapter):
        with patch(
            "aletheore.answer.answer_question",
            return_value={
                "answer": "Login uses auth.py::login.",
                "cited_chunks": ["auth.py::login"],
                "confidence_gated": False,
            },
        ) as mock_answer:
            result = runner.invoke(
                app,
                [
                    "query",
                    "answer",
                    "how does auth work",
                    "--path",
                    str(tmp_path),
                    "--agent",
                    "ollama",
                ],
            )

    assert result.exit_code == 0
    assert "Login uses auth.py::login" in result.output
    mock_answer.assert_called_once()


def test_query_answer_prints_friendly_error_on_dimension_mismatch(tmp_path):
    from aletheore.search_index import IndexDimensionMismatchError

    fake_adapter = MagicMock()
    fake_adapter.name = "ollama"
    fake_adapter.requires_consent = False
    with patch("aletheore.cli.select_adapter", return_value=fake_adapter):
        with patch(
            "aletheore.answer.answer_question",
            side_effect=IndexDimensionMismatchError(
                "the index at ... holds 1536-dimension vectors ..."
            ),
        ):
            result = runner.invoke(
                app,
                [
                    "query",
                    "answer",
                    "how does auth work",
                    "--path",
                    str(tmp_path),
                    "--agent",
                    "ollama",
                ],
            )

    assert result.exit_code == 1
    assert "1536-dimension" in result.output


def test_main_mcp_invokes_mcp_flow(tmp_path):
    with patch("aletheore.cli._mcp", return_value=0) as mock_mcp:
        result = runner.invoke(app, ["mcp", str(tmp_path)])

    assert result.exit_code == 0
    mock_mcp.assert_called_once_with(str(tmp_path), None, watch=True, profile="full")


def test_main_mcp_threads_answer_agent(tmp_path):
    with patch("aletheore.cli._mcp", return_value=0) as mock_mcp:
        result = runner.invoke(app, ["mcp", str(tmp_path), "--agent", "ollama"])

    assert result.exit_code == 0
    mock_mcp.assert_called_once_with(str(tmp_path), "ollama", watch=True, profile="full")


def test_main_dashboard_invokes_dashboard_flow(tmp_path):
    with patch("aletheore.cli._dashboard", return_value=0) as mock_dashboard:
        result = runner.invoke(app, ["dashboard", str(tmp_path)])

    assert result.exit_code == 0
    mock_dashboard.assert_called_once_with(str(tmp_path), 8420)


def test_main_dashboard_threads_custom_port(tmp_path):
    with patch("aletheore.cli._dashboard", return_value=0) as mock_dashboard:
        result = runner.invoke(app, ["dashboard", str(tmp_path), "--port", "9000"])

    assert result.exit_code == 0
    mock_dashboard.assert_called_once_with(str(tmp_path), 9000)


def test_dashboard_with_an_invalid_port_prints_the_error_to_stderr(tmp_path):
    result = runner.invoke(app, ["dashboard", str(tmp_path), "--port", "70000"])

    assert result.exit_code == 1
    assert "--port must be between 1 and 65535 (got 70000)." in result.stderr
    assert "--port must be between" not in result.stdout


def test_dashboard_refuses_to_start_when_port_already_bound(tmp_path, capsys):
    import socket

    from aletheore.cli import _dashboard

    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    taken_port = blocker.getsockname()[1]

    try:
        with patch("aletheore.cli.webbrowser.open") as mock_open:
            exit_code = _dashboard(str(tmp_path), taken_port)
    finally:
        blocker.close()

    assert exit_code == 1
    mock_open.assert_not_called()
    captured = capsys.readouterr()
    assert "already in use" in captured.err
    assert "Dashboard running at" not in captured.out


def test_main_healthcheck_reports_results(tmp_path):
    repo = tmp_path
    (repo / "app.py").write_text('@app.route("/health")\ndef health():\n    pass\n')
    runner.invoke(app, ["scan", str(repo)])

    response = MagicMock()
    response.status = 200
    response.__enter__.return_value = response
    response.__exit__.return_value = False

    with patch("aletheore.healthcheck._NO_REDIRECT_OPENER.open", return_value=response):
        result = runner.invoke(
            app, ["healthcheck", str(repo), "--base-url", "http://localhost:5000"]
        )

    assert result.exit_code == 0
    assert "/health" in result.output
    assert "200" in result.output


def test_main_healthcheck_fails_when_every_endpoint_is_unreachable(tmp_path):
    repo = tmp_path
    (repo / "app.py").write_text('@app.route("/health")\ndef health():\n    pass\n')
    runner.invoke(app, ["scan", str(repo)])

    with patch(
        "aletheore.healthcheck._NO_REDIRECT_OPENER.open",
        side_effect=urllib.error.URLError("connection refused"),
    ):
        result = runner.invoke(
            app, ["healthcheck", str(repo), "--base-url", "http://localhost:5000"]
        )

    assert result.exit_code == 1
    assert "0 of 1 endpoint(s) healthy" in result.output
    assert "UNREACHABLE: connection refused" in result.output
    # A crash also gives exit code 1 here, so check the line after the summary and how it exited.
    assert "1 unreachable (no HTTP response)." in result.output
    assert isinstance(result.exception, SystemExit)


def test_main_healthcheck_summary_counts_error_statuses(tmp_path):
    evidence = {
        "repository": {
            "api_endpoints": {"endpoints": [{"method": "GET", "path": "/health", "file": "app.py"}]}
        }
    }
    error = urllib.error.HTTPError("http://localhost:5000/health", 500, "Server Error", {}, None)

    with (
        patch("aletheore.cli.load_evidence", return_value=evidence),
        patch("aletheore.healthcheck._NO_REDIRECT_OPENER.open", side_effect=error),
    ):
        result = runner.invoke(
            app, ["healthcheck", str(tmp_path), "--base-url", "http://localhost:5000"]
        )

    assert isinstance(result.exception, SystemExit)
    assert result.exit_code == 1
    assert "0 of 1 endpoint(s) healthy" in result.output
    assert "1 responded with an error status (4xx or 5xx)." in result.output


def test_main_healthcheck_without_evidence_errors_clearly(tmp_path):
    result = runner.invoke(
        app, ["healthcheck", str(tmp_path), "--base-url", "http://localhost:5000"]
    )

    assert result.exit_code == 1
    assert "aletheore scan" in result.output


def test_main_healthcheck_rejects_evidence_from_an_incompatible_schema_version(tmp_path):
    repo = tmp_path
    (repo / ".aletheore").mkdir()
    evidence = {"aletheore_version": "9.9.9", "repository": {}}
    (repo / ".aletheore" / "air.json").write_text(json.dumps(evidence))

    result = runner.invoke(
        app, ["healthcheck", str(repo), "--base-url", "http://localhost:5000"]
    )

    assert result.exit_code == 1
    assert "re-run" in result.output.lower()


def test_login_saves_token_when_installation_auto_resolved(tmp_path, monkeypatch):
    import aletheore.credentials as credentials

    creds_path = tmp_path / "creds.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)

    with patch("aletheore.device_auth.request_device_code") as mock_request_code, \
         patch("aletheore.device_auth.poll_for_access_token") as mock_poll, \
         patch("aletheore.device_auth.mint_personal_token") as mock_mint_personal, \
         patch("aletheore.device_auth.resolve_installation") as mock_resolve, \
         patch("aletheore.device_auth.mint_cli_token") as mock_mint:
        mock_request_code.return_value = MagicMock(
            verification_uri="https://github.com/login/device",
            user_code="ABCD-1234",
        )
        mock_poll.return_value = "gho_faketoken"
        mock_mint_personal.return_value = "personal-token-value"
        mock_resolve.return_value = {"installation_id": 100, "account_login": "acme"}
        mock_mint.return_value = "aletheore-tok-xyz"

        result = runner.invoke(app, ["login"])

    assert result.exit_code == 0
    assert "acme" in result.output
    assert "already saved" not in result.output.lower()
    # Saving a token switches 'aletheore index' to the hosted embedder, which
    # uploads source chunks - login is where the user learns that.
    assert "hosted embedding service" in " ".join(result.output.split())
    saved = json.loads(creds_path.read_text())
    assert saved["aletheore-managed-audit"] == "aletheore-tok-xyz"


def test_login_acknowledges_an_already_saved_token_before_replacing_it(tmp_path, monkeypatch):
    # Regression: login() previously gave no sign it knew a token already
    # existed until after a brand new one had already been minted and
    # saved - running it while already logged in looked identical to
    # running it for the first time.
    import aletheore.credentials as credentials

    creds_path = tmp_path / "creds.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)
    credentials.save_api_token("aletheore-managed-audit", "old-token", creds_path)

    with patch("aletheore.device_auth.request_device_code") as mock_request_code, \
         patch("aletheore.device_auth.poll_for_access_token") as mock_poll, \
         patch("aletheore.device_auth.mint_personal_token") as mock_mint_personal, \
         patch("aletheore.device_auth.resolve_installation") as mock_resolve, \
         patch("aletheore.device_auth.mint_cli_token") as mock_mint:
        mock_request_code.return_value = MagicMock(
            verification_uri="https://github.com/login/device",
            user_code="ABCD-1234",
        )
        mock_poll.return_value = "gho_faketoken"
        mock_mint_personal.return_value = "personal-token-value"
        mock_resolve.return_value = {"installation_id": 100, "account_login": "acme"}
        mock_mint.return_value = "aletheore-tok-new"

        result = runner.invoke(app, ["login"])

    assert result.exit_code == 0
    assert "already saved" in result.output.lower()
    saved = json.loads(creds_path.read_text())
    assert saved["aletheore-managed-audit"] == "aletheore-tok-new"


def test_login_prompts_when_installation_ambiguous(tmp_path, monkeypatch):
    import aletheore.credentials as credentials

    creds_path = tmp_path / "creds.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)

    with patch("aletheore.device_auth.request_device_code") as mock_request_code, \
         patch("aletheore.device_auth.poll_for_access_token") as mock_poll, \
         patch("aletheore.device_auth.mint_personal_token") as mock_mint_personal, \
         patch("aletheore.device_auth.resolve_installation") as mock_resolve, \
         patch("aletheore.device_auth.mint_cli_token") as mock_mint:
        mock_request_code.return_value = MagicMock(
            verification_uri="https://github.com/login/device",
            user_code="ABCD-1234",
        )
        mock_poll.return_value = "gho_faketoken"
        mock_mint_personal.return_value = "personal-token-value"
        mock_resolve.return_value = [
            {"installation_id": 100, "account_login": "acme"},
            {"installation_id": 200, "account_login": "other"},
            {"installation_id": 300, "account_login": "third"},
        ]
        mock_mint.return_value = "aletheore-tok-xyz"

        result = runner.invoke(app, ["login"], input="0\n-1\n4\nabc\n\n2\n")

    assert result.exit_code == 0
    called_installation_id = mock_mint.call_args[0][1]
    assert called_installation_id == 200
    assert result.output.count("enter a number between 1 and 3") == 5


def test_login_prints_error_and_exits_nonzero_on_device_flow_error():
    with patch("aletheore.device_auth.request_device_code") as mock_request_code, \
         patch("aletheore.device_auth.poll_for_access_token") as mock_poll:
        mock_request_code.return_value = MagicMock(
            verification_uri="https://github.com/login/device",
            user_code="ABCD-1234",
        )
        mock_poll.side_effect = DeviceFlowError("authorization was denied")

        result = runner.invoke(app, ["login"])

    assert result.exit_code == 1
    assert "denied" in result.output


def test_login_succeeds_with_zero_installations(tmp_path, monkeypatch):
    # Regression: an account with no Aletheore GitHub App installation
    # anywhere used to make the whole command exit 1. Skill Hub has no
    # installation dependency, so login must still succeed.
    import aletheore.credentials as credentials

    creds_path = tmp_path / "creds.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)

    with patch("aletheore.device_auth.request_device_code") as mock_request_code, \
         patch("aletheore.device_auth.poll_for_access_token") as mock_poll, \
         patch("aletheore.device_auth.mint_personal_token") as mock_mint_personal, \
         patch("aletheore.device_auth.resolve_installation") as mock_resolve, \
         patch("aletheore.device_auth.mint_cli_token") as mock_mint:
        mock_request_code.return_value = MagicMock(
            verification_uri="https://github.com/login/device",
            user_code="ABCD-1234",
        )
        mock_poll.return_value = "gho_faketoken"
        mock_mint_personal.return_value = "personal-token-value"
        mock_resolve.side_effect = DeviceFlowError("no paid Aletheore installations found")

        result = runner.invoke(app, ["login"])

    mock_mint.assert_not_called()
    assert result.exit_code == 0
    assert "logged in" in result.output.lower()
    assert "no aletheore github app installation" in result.output.lower()


def test_login_saves_personal_token_slot(tmp_path, monkeypatch):
    import aletheore.credentials as credentials

    creds_path = tmp_path / "creds.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)

    with patch("aletheore.device_auth.request_device_code") as mock_request_code, \
         patch("aletheore.device_auth.poll_for_access_token") as mock_poll, \
         patch("aletheore.device_auth.mint_personal_token") as mock_mint_personal, \
         patch("aletheore.device_auth.resolve_installation") as mock_resolve, \
         patch("aletheore.device_auth.mint_cli_token") as mock_mint:
        mock_request_code.return_value = MagicMock(
            verification_uri="https://github.com/login/device",
            user_code="ABCD-1234",
        )
        mock_poll.return_value = "gho_faketoken"
        mock_mint_personal.return_value = "personal-token-value"
        mock_resolve.side_effect = DeviceFlowError("no paid Aletheore installations found")

        runner.invoke(app, ["login"])

    assert credentials.has_api_key(
        "ALETHEORE_PERSONAL_TOKEN", "aletheore-personal", credentials_path=creds_path
    )
    saved = json.loads(creds_path.read_text())
    assert saved["aletheore-personal"] == "personal-token-value"


def test_login_triggers_pull_merge(tmp_path, monkeypatch):
    import aletheore.credentials as credentials
    from aletheore import skill_hub_sync

    creds_path = tmp_path / "creds.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)
    calls = []
    monkeypatch.setattr(skill_hub_sync, "pull_merge_custom_skills", lambda **kw: calls.append(True))

    with patch("aletheore.device_auth.request_device_code") as mock_request_code, \
         patch("aletheore.device_auth.poll_for_access_token") as mock_poll, \
         patch("aletheore.device_auth.mint_personal_token") as mock_mint_personal, \
         patch("aletheore.device_auth.resolve_installation") as mock_resolve, \
         patch("aletheore.device_auth.mint_cli_token") as mock_mint:
        mock_request_code.return_value = MagicMock(
            verification_uri="https://github.com/login/device",
            user_code="ABCD-1234",
        )
        mock_poll.return_value = "gho_faketoken"
        mock_mint_personal.return_value = "personal-token-value"
        mock_resolve.side_effect = DeviceFlowError("no paid Aletheore installations found")

        runner.invoke(app, ["login"])

    assert calls == [True]


def test_login_still_fails_on_genuine_installation_lookup_error(tmp_path, monkeypatch):
    # A real network error resolving installations (as opposed to "no
    # installations found") must NOT be swallowed into a warning - it
    # should still surface as a login failure.
    import aletheore.credentials as credentials

    creds_path = tmp_path / "creds.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)

    with patch("aletheore.device_auth.request_device_code") as mock_request_code, \
         patch("aletheore.device_auth.poll_for_access_token") as mock_poll, \
         patch("aletheore.device_auth.mint_personal_token") as mock_mint_personal, \
         patch("aletheore.device_auth.resolve_installation") as mock_resolve:
        mock_request_code.return_value = MagicMock(
            verification_uri="https://github.com/login/device",
            user_code="ABCD-1234",
        )
        mock_poll.return_value = "gho_faketoken"
        mock_mint_personal.return_value = "personal-token-value"
        mock_resolve.side_effect = httpx.ConnectError("boom")

        result = runner.invoke(app, ["login"])

    assert result.exit_code == 1
    assert "boom" in result.output
    # The personal token must still have been saved before the
    # installation-resolution failure - that step has no installation
    # dependency and should not be rolled back by a later failure.
    assert credentials.has_api_key(
        "ALETHEORE_PERSONAL_TOKEN", "aletheore-personal", credentials_path=creds_path
    )


def test_logout_clears_saved_token(tmp_path, monkeypatch):
    import aletheore.credentials as credentials

    creds_path = tmp_path / "credentials.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)
    credentials.save_api_token("aletheore-managed-audit", "tok-123", creds_path)

    result = runner.invoke(app, ["logout"])

    assert result.exit_code == 0
    assert not credentials.has_api_key(
        "UNUSED_ENV", "aletheore-managed-audit", credentials_path=creds_path
    )


def _invoke_login_with_mocks(*, mint_personal_side_effect=None, resolve_side_effect=None, resolve_return=None):
    with patch("aletheore.device_auth.request_device_code") as mock_request_code, \
         patch("aletheore.device_auth.poll_for_access_token") as mock_poll, \
         patch("aletheore.device_auth.mint_personal_token") as mock_mint_personal, \
         patch("aletheore.device_auth.resolve_installation") as mock_resolve, \
         patch("aletheore.device_auth.mint_cli_token") as mock_mint:
        mock_request_code.return_value = MagicMock(
            verification_uri="https://github.com/login/device",
            user_code="ABCD-1234",
        )
        mock_poll.return_value = "gho_faketoken"
        mock_mint_personal.return_value = "personal-token-value"
        if mint_personal_side_effect is not None:
            mock_mint_personal.side_effect = mint_personal_side_effect
        if resolve_side_effect is not None:
            mock_resolve.side_effect = resolve_side_effect
        else:
            mock_resolve.return_value = resolve_return
        mock_mint.return_value = "managed-token-value"
        return runner.invoke(app, ["login"])


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ConnectError("skill hub down"),
        httpx.HTTPStatusError(
            "404 Not Found",
            request=httpx.Request("POST", "https://api.aletheore.com/v1/personal-tokens"),
            response=httpx.Response(404),
        ),
        httpx.ReadTimeout("slow"),
    ],
)
def test_login_succeeds_for_paid_user_when_personal_token_mint_fails(tmp_path, monkeypatch, failure):
    # Regression: a failing Skill Hub personal-token mint (network error, a
    # 404 before the endpoint is deployed, a timeout) used to abort the whole
    # login, blocking a paid user's normal managed-audit login.
    import aletheore.credentials as credentials
    from aletheore import skill_hub_sync

    creds_path = tmp_path / "creds.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)
    pull_calls = []
    monkeypatch.setattr(skill_hub_sync, "pull_merge_custom_skills", lambda **kw: pull_calls.append(True))

    result = _invoke_login_with_mocks(
        mint_personal_side_effect=failure,
        resolve_return={"installation_id": 7, "account_login": "acme"},
    )

    assert result.exit_code == 0, result.output
    assert "hallbook personal login unavailable" in result.output.lower()
    assert "acme" in result.output
    saved = json.loads(creds_path.read_text())
    assert saved["aletheore-managed-audit"] == "managed-token-value"
    assert "aletheore-personal" not in saved
    # No personal token, so nothing to pull-merge with.
    assert pull_calls == []


def test_login_with_personal_mint_failure_and_no_installation_fails_honestly(tmp_path, monkeypatch):
    # Nothing was saved at all (no personal token, no installation token),
    # so login must not claim success or a Skill Hub login.
    import aletheore.credentials as credentials

    creds_path = tmp_path / "creds.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)

    result = _invoke_login_with_mocks(
        mint_personal_side_effect=httpx.ConnectError("down"),
        resolve_side_effect=DeviceFlowError("no paid Aletheore installations found"),
    )

    assert result.exit_code == 1, result.output
    assert "hallbook personal login unavailable" in result.output.lower()
    assert "nothing was saved" in result.output.lower()
    assert "you're logged in for hallbook" not in result.output.lower()
    assert not credentials.has_api_key(
        "ALETHEORE_PERSONAL_TOKEN", "aletheore-personal", credentials_path=creds_path
    )


def test_logout_clears_the_skill_hub_personal_slot_too(tmp_path, monkeypatch):
    import aletheore.credentials as credentials

    creds_path = tmp_path / "credentials.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)
    monkeypatch.delenv("ALETHEORE_PERSONAL_TOKEN", raising=False)
    credentials.save_api_token("aletheore-managed-audit", "tok-123", creds_path)
    credentials.save_api_token("aletheore-personal", "personal-123", creds_path)

    result = runner.invoke(app, ["logout"])

    assert result.exit_code == 0
    assert not credentials.has_api_key(
        "ALETHEORE_PERSONAL_TOKEN", "aletheore-personal", credentials_path=creds_path
    )
    assert not credentials.has_api_key(
        "UNUSED_ENV", "aletheore-managed-audit", credentials_path=creds_path
    )


def test_logout_with_only_a_personal_token_saved_reports_logged_out(tmp_path, monkeypatch):
    import aletheore.credentials as credentials

    creds_path = tmp_path / "credentials.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)
    credentials.save_api_token("aletheore-personal", "personal-123", creds_path)

    result = runner.invoke(app, ["logout"])

    assert result.exit_code == 0
    assert "logged out" in result.stdout.lower()
    assert "not logged in" not in result.stdout.lower()


def test_logout_when_not_logged_in_says_so(tmp_path, monkeypatch):
    import aletheore.credentials as credentials

    creds_path = tmp_path / "credentials.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)

    result = runner.invoke(app, ["logout"])

    assert result.exit_code == 0
    assert "not logged in" in result.stdout.lower()


def test_logout_revokes_personal_token_then_clears_both_slots(tmp_path, monkeypatch):
    import aletheore.credentials as credentials

    creds_path = tmp_path / "credentials.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)
    monkeypatch.delenv("ALETHEORE_PERSONAL_TOKEN", raising=False)
    credentials.save_api_token("aletheore-managed-audit", "tok1", creds_path)
    credentials.save_api_token("aletheore-personal", "tok2", creds_path)
    calls = []

    def fake_revoke(token, **kwargs):
        calls.append((token, kwargs.get("all_devices", False)))

    with patch("aletheore.device_auth.revoke_personal_token", fake_revoke):
        result = runner.invoke(app, ["logout"])

    assert result.exit_code == 0
    assert calls == [("tok2", False)]
    assert not credentials.has_api_key(
        "ALETHEORE_PERSONAL_TOKEN", "aletheore-personal", credentials_path=creds_path
    )
    assert not credentials.has_api_key(
        "UNUSED_ENV", "aletheore-managed-audit", credentials_path=creds_path
    )


def test_logout_still_clears_locally_when_revoke_fails(tmp_path, monkeypatch):
    import aletheore.credentials as credentials

    creds_path = tmp_path / "credentials.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)
    monkeypatch.delenv("ALETHEORE_PERSONAL_TOKEN", raising=False)
    credentials.save_api_token("aletheore-personal", "tok2", creds_path)

    def failing_revoke(token, **kwargs):
        raise httpx.ConnectError("down")

    with patch("aletheore.device_auth.revoke_personal_token", failing_revoke):
        result = runner.invoke(app, ["logout"])

    # Best-effort: offline logout still logs out locally.
    assert result.exit_code == 0
    assert not credentials.has_api_key(
        "ALETHEORE_PERSONAL_TOKEN", "aletheore-personal", credentials_path=creds_path
    )


def test_logout_all_devices_passes_the_flag_through(tmp_path, monkeypatch):
    import aletheore.credentials as credentials

    creds_path = tmp_path / "credentials.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)
    monkeypatch.delenv("ALETHEORE_PERSONAL_TOKEN", raising=False)
    credentials.save_api_token("aletheore-personal", "tok2", creds_path)
    calls = []

    def fake_revoke(token, **kwargs):
        calls.append(kwargs.get("all_devices", False))

    with patch("aletheore.device_auth.revoke_personal_token", fake_revoke):
        runner.invoke(app, ["logout", "--all-devices"])

    assert calls == [True]


def test_logout_all_devices_with_no_token_reports_plainly(tmp_path, monkeypatch):
    import aletheore.credentials as credentials

    creds_path = tmp_path / "credentials.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)
    monkeypatch.delenv("ALETHEORE_PERSONAL_TOKEN", raising=False)

    with patch("aletheore.device_auth.revoke_personal_token") as mock_revoke:
        result = runner.invoke(app, ["logout", "--all-devices"])

    assert result.exit_code == 0
    assert "not logged in" in result.stdout.lower()
    assert "nothing to revoke" in result.stdout.lower()
    mock_revoke.assert_not_called()


def test_logout_all_devices_without_personal_token_does_not_silently_log_out(tmp_path, monkeypatch):
    # Real gap: a saved managed-audit token but no personal token. The user
    # asked for a server-side revoke-all that cannot happen; logout must say so
    # (not print "Logged out" as if it had done what was asked) and must not
    # touch the managed-audit credential.
    import aletheore.credentials as credentials

    creds_path = tmp_path / "credentials.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)
    monkeypatch.delenv("ALETHEORE_PERSONAL_TOKEN", raising=False)
    credentials.save_api_token("aletheore-managed-audit", "tok1", creds_path)

    with patch("aletheore.device_auth.revoke_personal_token") as mock_revoke:
        result = runner.invoke(app, ["logout", "--all-devices"])

    assert result.exit_code == 0
    assert "nothing to revoke" in result.stdout.lower()
    assert "logged out" not in result.stdout.lower()
    mock_revoke.assert_not_called()
    assert credentials.has_api_key(
        "UNUSED_ENV", "aletheore-managed-audit", credentials_path=creds_path
    )


def test_init_writes_aletheore_json_with_defaults(tmp_path):
    result = runner.invoke(app, ["init", str(tmp_path)])

    assert result.exit_code == 0
    assert "exact_edges" in result.output
    config_path = tmp_path / ".aletheore.json"
    assert config_path.exists()
    data = json.loads(config_path.read_text())
    assert data == {
        "layer_markers": {},
        "cluster_resolution": 1.0,
        "dead_code_entry_points": [],
        "accepted_secrets": [],
        "ignored_paths": [],
        "disabled_checks": [],
        "severity_threshold": None,
        "exact_edges": {"index": [], "mode": "all"},
    }


def test_init_config_loads_without_warnings_and_matches_empty(tmp_path):
    from aletheore.repo_config import DEFAULT_CONFIG, load_repo_config, load_repo_config_warnings

    scaffolded = tmp_path / "scaffolded"
    empty = tmp_path / "empty"
    scaffolded.mkdir()
    empty.mkdir()

    result = runner.invoke(app, ["init", str(scaffolded)])

    assert result.exit_code == 0
    assert load_repo_config_warnings(scaffolded) == []
    assert load_repo_config(scaffolded) == load_repo_config(empty)
    assert load_repo_config(scaffolded) == DEFAULT_CONFIG


def test_init_refuses_to_overwrite_existing_config(tmp_path):
    config_path = tmp_path / ".aletheore.json"
    config_path.write_text('{"cluster_resolution": 2.0}')

    result = runner.invoke(app, ["init", str(tmp_path)])

    assert result.exit_code == 1
    assert json.loads(config_path.read_text()) == {"cluster_resolution": 2.0}


def test_init_on_an_existing_config_prints_the_error_to_stderr(tmp_path):
    (tmp_path / ".aletheore.json").write_text("{}")

    result = runner.invoke(app, ["init", str(tmp_path)])

    assert result.exit_code == 1
    # Joined back up because a long tmp_path can wrap the message onto another line.
    assert "already exists - not overwriting it." in " ".join(result.stderr.split())
    assert "already exists" not in " ".join(result.stdout.split())


def test_check_for_update_reports_up_to_date():
    from aletheore.cli import _check_for_update

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"info": {"version": "0.3.0"}})

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://pypi.org")
    assert _check_for_update("0.3.0", http_client=client) == "up to date"


def test_check_for_update_reports_available_update():
    from aletheore.cli import _check_for_update

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"info": {"version": "0.4.0"}})

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://pypi.org")
    assert _check_for_update("0.3.0", http_client=client) == "update available: 0.4.0"


def test_check_for_update_degrades_gracefully_on_network_error():
    from aletheore.cli import _check_for_update

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://pypi.org")
    assert _check_for_update("0.3.0", http_client=client) == "couldn't check for updates"


def test_fetch_whoami_returns_account_info():
    from aletheore.cli import _fetch_whoami

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer real-token"
        return httpx.Response(200, json={"account_login": "acme", "plan": "pro"})

    client = httpx.Client(
        transport=httpx.MockTransport(handler), base_url="https://app.aletheore.com"
    )
    assert _fetch_whoami("real-token", http_client=client) == {
        "account_login": "acme",
        "plan": "pro",
    }


def test_fetch_whoami_returns_none_on_invalid_token():
    from aletheore.cli import _fetch_whoami

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": "invalid or revoked token"})

    client = httpx.Client(
        transport=httpx.MockTransport(handler), base_url="https://app.aletheore.com"
    )
    assert _fetch_whoami("bad-token", http_client=client) is None


def test_fetch_whoami_returns_none_on_malformed_json_body():
    # A 200 with a body that isn't valid JSON (captive portal, misconfigured
    # proxy, CDN error page returned with a 200 status) must degrade to None
    # like any other failure, not raise json.JSONDecodeError uncaught.
    from aletheore.cli import _fetch_whoami

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>not json</html>")

    client = httpx.Client(
        transport=httpx.MockTransport(handler), base_url="https://app.aletheore.com"
    )
    assert _fetch_whoami("real-token", http_client=client) is None


def test_status_reports_not_logged_in(monkeypatch):
    import aletheore.credentials as credentials

    monkeypatch.delenv("ALETHEORE_API_TOKEN", raising=False)
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", Path("/nonexistent/creds.json"))

    with patch("aletheore.cli._check_for_update", return_value="up to date"), \
         patch("aletheore.cli._fetch_whoami") as mock_whoami:
        result = runner.invoke(app, ["status"])

    mock_whoami.assert_not_called()

    assert result.exit_code == 0
    assert "Not logged in" in result.output
    assert "aletheore login" in result.output


def test_status_reports_logged_in_org_when_token_saved(tmp_path, monkeypatch):
    import aletheore.credentials as credentials

    creds_path = tmp_path / "creds.json"
    creds_path.write_text(json.dumps({"aletheore-managed-audit": "real-token"}))
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)
    monkeypatch.delenv("ALETHEORE_API_TOKEN", raising=False)

    with patch("aletheore.cli._check_for_update", return_value="up to date"), \
         patch(
             "aletheore.cli._fetch_whoami",
             return_value={"account_login": "acme", "plan": "pro"},
         ) as mock_whoami:
        result = runner.invoke(app, ["status"])

    assert result.exit_code == 0
    assert "acme" in result.output
    assert "pro" in result.output
    mock_whoami.assert_called_once_with("real-token")


def test_status_reports_unverifiable_token(tmp_path, monkeypatch):
    import aletheore.credentials as credentials

    creds_path = tmp_path / "creds.json"
    creds_path.write_text(json.dumps({"aletheore-managed-audit": "stale-token"}))
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)
    monkeypatch.delenv("ALETHEORE_API_TOKEN", raising=False)

    with patch("aletheore.cli._check_for_update", return_value="up to date"), \
         patch("aletheore.cli._fetch_whoami", return_value=None):
        result = runner.invoke(app, ["status"])

    assert result.exit_code == 0
    assert "couldn't be verified" in result.output


def test_status_shows_skill_hub_login_state_independent_of_installation(tmp_path, monkeypatch):
    import aletheore.credentials as credentials

    creds_path = tmp_path / "creds.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)
    monkeypatch.delenv("ALETHEORE_PERSONAL_TOKEN", raising=False)
    monkeypatch.delenv("ALETHEORE_API_TOKEN", raising=False)
    credentials.save_api_token("aletheore-personal", "tok", creds_path)

    with patch("aletheore.cli._check_for_update", return_value="up to date"), \
         patch("aletheore.cli._fetch_whoami") as mock_whoami:
        result = runner.invoke(app, ["status"])

    # No managed-audit token was saved, so the existing installation check
    # is untouched - it still reports "not logged in" and never calls
    # whoami - while the new Skill Hub line independently reports logged
    # in from the separate "aletheore-personal" slot.
    mock_whoami.assert_not_called()
    assert result.exit_code == 0
    assert "not logged in" in result.output.lower()
    assert "hallbook" in result.output.lower()
    assert "hallbook: not logged in" not in result.output.lower()


def test_status_shows_skill_hub_not_logged_in(monkeypatch):
    import aletheore.credentials as credentials

    monkeypatch.delenv("ALETHEORE_PERSONAL_TOKEN", raising=False)
    monkeypatch.delenv("ALETHEORE_API_TOKEN", raising=False)
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", Path("/nonexistent/creds.json"))

    with patch("aletheore.cli._check_for_update", return_value="up to date"):
        result = runner.invoke(app, ["status"])

    assert result.exit_code == 0
    assert "hallbook: not logged in" in result.output.lower()


def test_status_json_shape_when_logged_in(tmp_path, monkeypatch):
    import aletheore.credentials as credentials

    creds_path = tmp_path / "creds.json"
    creds_path.write_text(json.dumps({"aletheore-managed-audit": "real-token", "aletheore-personal": "personal-token"}))
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)
    monkeypatch.delenv("ALETHEORE_API_TOKEN", raising=False)
    monkeypatch.delenv("ALETHEORE_PERSONAL_TOKEN", raising=False)
    monkeypatch.setenv("ALETHEORE_CRASH_REPORTING", "0")

    with patch("aletheore.cli._installed_version", return_value="1.2.3"), \
         patch("aletheore.cli._check_for_update", return_value="update available: 1.2.4"), \
         patch("aletheore.cli._fetch_whoami", return_value={"account_login": "acme", "plan": "pro"}):
        result = runner.invoke(app, ["status", "--json"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {
        "version": "1.2.3",
        "update": "update available: 1.2.4",
        "crash_reporting": {"enabled": False, "env_override": "0"},
        "managed_audit": {"logged_in": True, "verified": True, "account_login": "acme", "plan": "pro"},
        "hallbook": {"logged_in": True},
    }
    assert "real-token" not in result.output
    assert "personal-token" not in result.output


def test_status_json_when_not_logged_in(monkeypatch):
    import aletheore.credentials as credentials

    monkeypatch.delenv("ALETHEORE_API_TOKEN", raising=False)
    monkeypatch.delenv("ALETHEORE_PERSONAL_TOKEN", raising=False)
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", Path("/nonexistent/creds.json"))

    with patch("aletheore.cli._check_for_update", return_value="up to date"), \
         patch("aletheore.cli._fetch_whoami") as mock_whoami:
        result = runner.invoke(app, ["status", "--json"])

    mock_whoami.assert_not_called()
    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert report["managed_audit"] == {"logged_in": False, "verified": False, "account_login": None, "plan": None}
    assert report["hallbook"] == {"logged_in": False}


def test_main_query_imports_prints_result(tmp_path):
    repo = tmp_path
    (repo / "app").mkdir()
    (repo / "app" / "config.py").write_text("SETTING = 1\n")
    (repo / "app" / "auth.py").write_text("from app import config\n")
    runner.invoke(app, ["scan", str(repo)])

    result = runner.invoke(app, ["query", "imports", "app/auth.py", "--path", str(repo)])

    assert result.exit_code == 0
    assert "app/config.py" in result.output


def test_main_query_symbol_source_prints_toon_result(tmp_path):
    repo = tmp_path
    (repo / "app.py").write_text("x = 1\n\ndef greet():\n    return 'hi'\n")
    runner.invoke(app, ["scan", str(repo)])

    result = runner.invoke(app, ["query", "symbol-source", "app.py", "greet", "--path", str(repo)])

    assert result.exit_code == 0
    assert "def greet" in result.output
    assert "return 'hi'" in result.output


def test_main_query_ownership_does_not_require_a_target(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")
    runner.invoke(app, ["scan", str(repo)])

    result = runner.invoke(app, ["query", "ownership", "--path", str(repo)])

    assert result.exit_code == 0


def test_main_query_missing_target_errors_clearly(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")
    runner.invoke(app, ["scan", str(repo)])

    result = runner.invoke(app, ["query", "imports", "--path", str(repo)])

    assert result.exit_code == 1
    assert "requires a target" in result.output


def test_main_query_without_evidence_errors_clearly(tmp_path):
    repo = tmp_path

    result = runner.invoke(app, ["query", "imports", "app/auth.py", "--path", str(repo)])

    assert result.exit_code == 1
    assert "aletheore scan" in result.output


def test_main_query_rejects_evidence_from_an_incompatible_schema_version(tmp_path):
    repo = tmp_path
    (repo / ".aletheore").mkdir()
    evidence = {"aletheore_version": "9.9.9", "repository": {"modules": []}}
    (repo / ".aletheore" / "air.json").write_text(json.dumps(evidence))

    result = runner.invoke(app, ["query", "ownership", "--path", str(repo)])

    assert result.exit_code == 1
    assert "re-run" in result.output.lower()


def test_main_query_unknown_module_errors_clearly(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")
    runner.invoke(app, ["scan", str(repo)])

    result = runner.invoke(
        app, ["query", "imports", "does/not/exist.py", "--path", str(repo)]
    )

    assert result.exit_code == 1
    assert "not a scanned file" in result.output


def test_main_query_unknown_kind_errors_clearly(tmp_path):
    result = runner.invoke(app, ["query", "bogus-kind", "--path", str(tmp_path)])

    assert result.exit_code == 1
    assert "not a valid query kind" in result.output


def make_evidence_file(
    path: Path,
    findings: list[dict] | None = None,
    vulnerabilities: list[dict] | None = None,
    layer_violations: list[dict] | None = None,
) -> Path:
    # Built on the full schema skeleton rather than a hand-picked subset:
    # `aletheore diff` reads these through load_evidence_file, which rejects
    # anything that isn't a complete AIR document - and no real snapshot has
    # ever been anything less.
    evidence = minimal_air_evidence()
    evidence["security"]["secrets"]["findings"] = findings or []
    evidence["security"]["dependency_vulnerabilities"]["checked"] = True
    evidence["security"]["dependency_vulnerabilities"]["findings"] = vulnerabilities or []
    evidence["architecture"]["layer_violations"]["violations"] = layer_violations or []
    path.write_text(json.dumps(evidence))
    return path


def test_main_diff_shows_curated_diff_between_two_files(tmp_path):
    old_path = make_evidence_file(tmp_path / "old.json")
    new_path = make_evidence_file(
        tmp_path / "new.json",
        findings=[
            {
                "path": "a.py",
                "pattern": "aws_access_key_id",
                "match_preview": "AKIA...MNOP",
                "likely_placeholder": False,
            }
        ],
    )

    result = runner.invoke(app, ["diff", str(old_path), str(new_path)])

    assert result.exit_code == 0
    parsed = json.loads(result.output)
    assert len(parsed["secrets"]["new"]) == 1


def test_main_diff_sarif_format_renders_a_valid_sarif_log(tmp_path):
    old_path = make_evidence_file(tmp_path / "old.json")
    new_path = make_evidence_file(
        tmp_path / "new.json",
        findings=[
            {
                "path": "a.py",
                "line": 1,
                "pattern": "aws_access_key_id",
                "match_preview": "AKIA...MNOP",
                "likely_placeholder": False,
            }
        ],
    )

    result = runner.invoke(app, ["diff", str(old_path), str(new_path), "--format", "sarif"])

    assert result.exit_code == 0
    parsed = json.loads(result.output)
    assert parsed["version"] == "2.1.0"
    results = parsed["runs"][0]["results"]
    assert len(results) == 1
    assert results[0]["ruleId"] == "aletheore/secret"


def test_main_diff_sarif_format_rejects_full_flag(tmp_path):
    old_path = make_evidence_file(tmp_path / "old.json")
    new_path = make_evidence_file(tmp_path / "new.json")

    result = runner.invoke(app, ["diff", str(old_path), str(new_path), "--format", "sarif", "--full"])

    assert result.exit_code == 2
    assert "incompatible with --full" in result.output


def test_main_diff_rejects_unknown_format(tmp_path):
    old_path = make_evidence_file(tmp_path / "old.json")
    new_path = make_evidence_file(tmp_path / "new.json")

    result = runner.invoke(app, ["diff", str(old_path), str(new_path), "--format", "xml"])

    assert result.exit_code == 2
    assert "unknown --format" in result.output


def test_main_diff_rejects_an_evidence_file_from_an_incompatible_schema_version(tmp_path):
    old_path = tmp_path / "old.json"
    old_path.write_text(json.dumps({"aletheore_version": "9.9.9", "repository": {}}))
    new_path = make_evidence_file(tmp_path / "new.json")

    result = runner.invoke(app, ["diff", str(old_path), str(new_path)])

    assert result.exit_code == 2
    assert "re-run" in result.output.lower()


def test_main_diff_full_flag_returns_raw_diff(tmp_path):
    old_path = make_evidence_file(tmp_path / "old.json")
    new_path = make_evidence_file(tmp_path / "new.json")

    result = runner.invoke(app, ["diff", str(old_path), str(new_path), "--full"])

    assert result.exit_code == 0
    parsed = json.loads(result.output)
    assert set(parsed.keys()) == {"added", "removed", "changed"}


def test_main_diff_fail_on_new_secrets_exits_1_for_a_real_secret(tmp_path):
    old_path = make_evidence_file(tmp_path / "old.json")
    new_path = make_evidence_file(
        tmp_path / "new.json",
        findings=[
            {
                "path": "a.py",
                "pattern": "aws_access_key_id",
                "match_preview": "AKIA...MNOP",
                "likely_placeholder": False,
            }
        ],
    )

    result = runner.invoke(
        app, ["diff", str(old_path), str(new_path), "--fail-on-new-secrets"]
    )

    assert result.exit_code == 1


def test_main_diff_fail_on_new_secrets_exits_0_for_a_placeholder_only(tmp_path):
    old_path = make_evidence_file(tmp_path / "old.json")
    new_path = make_evidence_file(
        tmp_path / "new.json",
        findings=[
            {
                "path": "tests/fixture.py",
                "pattern": "generic_credential_assignment",
                "match_preview": "test****...cret",
                "likely_placeholder": True,
            }
        ],
    )

    result = runner.invoke(
        app, ["diff", str(old_path), str(new_path), "--fail-on-new-secrets"]
    )

    assert result.exit_code == 0


def test_main_diff_fail_on_new_secrets_exits_0_for_an_accepted_baseline_secret(tmp_path):
    old_path = make_evidence_file(tmp_path / "old.json")
    new_path = make_evidence_file(
        tmp_path / "new.json",
        findings=[
            {
                "path": "app/aws_client.py",
                "pattern": "aws_access_key_id",
                "match_preview": "AKIA...MNOP",
                "likely_placeholder": False,
                "accepted": True,
            }
        ],
    )

    result = runner.invoke(
        app, ["diff", str(old_path), str(new_path), "--fail-on-new-secrets"]
    )

    assert result.exit_code == 0


def test_main_diff_fail_on_new_secrets_works_even_with_full_flag(tmp_path):
    old_path = make_evidence_file(tmp_path / "old.json")
    new_path = make_evidence_file(
        tmp_path / "new.json",
        findings=[
            {
                "path": "a.py",
                "pattern": "aws_access_key_id",
                "match_preview": "AKIA...MNOP",
                "likely_placeholder": False,
            }
        ],
    )

    result = runner.invoke(
        app, ["diff", str(old_path), str(new_path), "--full", "--fail-on-new-secrets"]
    )

    assert result.exit_code == 1
    parsed = json.loads(result.output)
    assert set(parsed.keys()) == {"added", "removed", "changed"}


def test_main_diff_fail_on_new_vulnerabilities_exits_1_for_a_new_vulnerability(tmp_path):
    old_path = make_evidence_file(tmp_path / "old.json")
    new_path = make_evidence_file(
        tmp_path / "new.json",
        vulnerabilities=[
            {
                "ecosystem": "PyPI",
                "package": "requests",
                "installed_version": "2.25.0",
                "advisory_id": "GHSA-xxxx",
                "summary": "...",
                "severity": [],
            }
        ],
    )

    result = runner.invoke(
        app, ["diff", str(old_path), str(new_path), "--fail-on-new-vulnerabilities"]
    )

    assert result.exit_code == 1


def test_main_diff_fail_on_new_vulnerabilities_exits_0_with_no_new_vulnerabilities(tmp_path):
    old_path = make_evidence_file(tmp_path / "old.json")
    new_path = make_evidence_file(tmp_path / "new.json")

    result = runner.invoke(
        app, ["diff", str(old_path), str(new_path), "--fail-on-new-vulnerabilities"]
    )

    assert result.exit_code == 0


def test_main_diff_fail_on_new_layer_violations_exits_1_for_a_new_violation(tmp_path):
    old_path = make_evidence_file(tmp_path / "old.json")
    new_path = make_evidence_file(
        tmp_path / "new.json",
        layer_violations=[
            {
                "from": "app/routes.py",
                "to": "app/db.py",
                "reason": "inner layer 'routes' imports outer layer 'db'",
            }
        ],
    )

    result = runner.invoke(
        app, ["diff", str(old_path), str(new_path), "--fail-on-new-layer-violations"]
    )

    assert result.exit_code == 1


def test_main_diff_fail_on_new_layer_violations_exits_0_with_no_new_violations(tmp_path):
    old_path = make_evidence_file(tmp_path / "old.json")
    new_path = make_evidence_file(tmp_path / "new.json")

    result = runner.invoke(
        app, ["diff", str(old_path), str(new_path), "--fail-on-new-layer-violations"]
    )

    assert result.exit_code == 0


def test_main_diff_fail_flags_combine_any_one_triggering_causes_exit_1(tmp_path):
    old_path = make_evidence_file(tmp_path / "old.json")
    new_path = make_evidence_file(
        tmp_path / "new.json",
        layer_violations=[
            {
                "from": "app/routes.py",
                "to": "app/db.py",
                "reason": "inner layer 'routes' imports outer layer 'db'",
            }
        ],
    )

    result = runner.invoke(
        app,
        [
            "diff",
            str(old_path),
            str(new_path),
            "--fail-on-new-secrets",
            "--fail-on-new-vulnerabilities",
            "--fail-on-new-layer-violations",
        ],
    )

    assert result.exit_code == 1


def test_main_diff_missing_file_errors_cleanly(tmp_path):
    old_path = make_evidence_file(tmp_path / "old.json")
    missing_path = tmp_path / "does_not_exist.json"

    result = runner.invoke(app, ["diff", str(old_path), str(missing_path)])

    assert result.exit_code == 2
    assert "not found" in result.output


def test_main_scan_saves_a_history_snapshot(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")

    runner.invoke(app, ["scan", str(repo), "--no-check-vulnerabilities"])

    history_files = list((repo / ".aletheore" / "history").glob("*.json"))
    assert len(history_files) == 1


def test_main_query_changes_reports_no_prior_snapshot_on_first_scan(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")
    runner.invoke(app, ["scan", str(repo), "--no-check-vulnerabilities"])

    result = runner.invoke(app, ["query", "changes", "--path", str(repo)])

    assert result.exit_code == 0
    assert "no prior snapshot" in result.output


def test_main_query_changes_reports_corrupt_snapshot(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")
    runner.invoke(app, ["scan", str(repo), "--no-check-vulnerabilities"])
    runner.invoke(app, ["scan", str(repo), "--no-check-vulnerabilities"])

    history_dir = repo / ".aletheore" / "history"
    oldest = sorted(history_dir.glob("*.json"))[0]
    oldest.write_text("{not valid json")

    result = runner.invoke(app, ["query", "changes", "--path", str(repo)])

    assert result.exit_code == 1
    assert "unreadable" in result.output


def test_main_query_changes_rejects_a_snapshot_from_an_incompatible_schema_version(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")
    runner.invoke(app, ["scan", str(repo), "--no-check-vulnerabilities"])
    runner.invoke(app, ["scan", str(repo), "--no-check-vulnerabilities"])

    history_dir = repo / ".aletheore" / "history"
    oldest = sorted(history_dir.glob("*.json"))[0]
    stale = json.loads(oldest.read_text())
    stale["aletheore_version"] = "9.9.9"
    oldest.write_text(json.dumps(stale))

    result = runner.invoke(app, ["query", "changes", "--path", str(repo)])

    assert result.exit_code == 1
    assert "re-run" in result.output.lower()


def test_main_query_changes_shows_a_real_diff_between_two_scans(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")
    runner.invoke(app, ["scan", str(repo), "--no-check-vulnerabilities"])

    (repo / "second.py").write_text("y = 2\n")
    runner.invoke(app, ["scan", str(repo), "--no-check-vulnerabilities"])

    result = runner.invoke(app, ["query", "changes", "--path", str(repo)])

    assert result.exit_code == 0
    parsed = json.loads(result.output)
    assert parsed["aggregate_deltas"]["module_count"] == 1


def test_main_query_changes_full_flag_returns_raw_diff(tmp_path):
    repo = tmp_path
    (repo / "main.py").write_text("x = 1\n")
    runner.invoke(app, ["scan", str(repo), "--no-check-vulnerabilities"])
    runner.invoke(app, ["scan", str(repo), "--no-check-vulnerabilities"])

    result = runner.invoke(app, ["query", "changes", "--path", str(repo), "--full"])

    assert result.exit_code == 0
    parsed = json.loads(result.output)
    assert set(parsed.keys()) == {"added", "removed", "changed"}


# --- CLI discoverability: query kind listing, --path alias, healthcheck hint ---


def test_bare_query_lists_every_kind_grouped_instead_of_a_usage_error():
    """A bare `aletheore query` used to hit Typer's "Missing argument 'KIND'",
    which names none of the kinds - leaving 23 capabilities discoverable only
    through --help."""
    result = CliRunner().invoke(app, ["query"])

    assert result.exit_code == 0, result.output
    for group in QUERY_KIND_GROUPS:
        assert group in result.output
    for kind in QUERY_KIND_CHOICES:
        assert kind in result.output


def test_query_kind_groups_cover_every_dispatchable_kind():
    """The grouped listing is the only map of what `query` does, so a kind
    added to QUERY_FUNCTIONS without a group would vanish from it."""
    assert set(QUERY_FUNCTIONS) <= set(QUERY_KIND_CHOICES)


def test_query_help_kind_count_matches_the_real_number_of_kinds():
    # Regression: --help's kind count used to be a hardcoded "23" that
    # drifted the moment a 24th kind was added and nobody thought to grep
    # for the stale literal - it's computed from QUERY_KIND_CHOICES now, so
    # this can't go stale again, but pins the count is still self-consistent.
    result = runner.invoke(app, ["query", "--help"])

    assert result.exit_code == 0
    assert f"one of the {len(QUERY_KIND_CHOICES)} query kinds" in result.output


def test_unknown_query_kind_suggests_the_closest_match():
    result = CliRunner().invoke(app, ["query", "secret"])

    assert result.exit_code == 1
    assert "Did you mean" in result.output
    assert "secrets" in result.output


def test_unknown_query_kind_with_no_close_match_still_lists_the_kinds():
    result = CliRunner().invoke(app, ["query", "zzzzzzzz"])

    assert result.exit_code == 1
    assert "is not a valid query kind" in result.output
    assert "Structure" in result.output


def test_index_errors_go_to_stderr_not_stdout(tmp_path):
    missing = runner.invoke(app, ["index", str(tmp_path)])
    assert missing.exit_code == 1
    assert missing.stdout == ""
    assert "error:" in missing.stderr

    (tmp_path / "app.py").write_text("def greet():\n    return 'hi'\n")
    scan_result = runner.invoke(app, ["scan", str(tmp_path), "--no-check-vulnerabilities"])
    assert scan_result.exit_code == 0

    with patch("aletheore.search_index.build_index", side_effect=RuntimeError("boom")):
        failed = runner.invoke(app, ["index", str(tmp_path)])

    assert failed.exit_code == 1
    assert "boom" in failed.stderr
    assert "boom" not in failed.stdout


def test_query_schema_missing_evidence_error_goes_to_stderr(tmp_path):
    result = runner.invoke(app, ["query", "schema", "--path", str(tmp_path)])

    assert result.exit_code == 1
    assert result.stdout == ""
    assert "error:" in result.stderr


def test_query_changes_errors_go_to_stderr_while_no_prior_notice_stays_on_stdout(tmp_path):
    (tmp_path / "main.py").write_text("x = 1\n")
    runner.invoke(app, ["scan", str(tmp_path), "--no-check-vulnerabilities"])

    first = runner.invoke(app, ["query", "changes", "--path", str(tmp_path)])
    assert first.exit_code == 0
    assert "no prior snapshot" in first.stdout
    assert "no prior snapshot" not in first.stderr

    runner.invoke(app, ["scan", str(tmp_path), "--no-check-vulnerabilities"])
    oldest = sorted((tmp_path / ".aletheore" / "history").glob("*.json"))[0]
    oldest.write_text("{not valid json")

    corrupt = runner.invoke(app, ["query", "changes", "--path", str(tmp_path)])
    assert corrupt.exit_code == 1
    assert corrupt.stdout == ""
    assert "unreadable" in corrupt.stderr


def test_query_unknown_kind_and_subcommand_errors_go_to_stderr(tmp_path):
    from aletheore.search_index import IndexNotFoundError

    unknown = runner.invoke(app, ["query", "secret", "--path", str(tmp_path)])
    assert unknown.exit_code == 1
    assert unknown.stdout == ""
    assert "not a valid query kind" in unknown.stderr
    assert "Did you mean" in unknown.stderr

    search_missing = runner.invoke(app, ["query", "search-codebase", "--path", str(tmp_path)])
    assert search_missing.exit_code == 1
    assert search_missing.stdout == ""
    assert "search-codebase" in search_missing.stderr

    with patch("aletheore.search_index.search_index", side_effect=IndexNotFoundError("no index")):
        search_no_index = runner.invoke(
            app, ["query", "search-codebase", "auth", "--path", str(tmp_path)]
        )
    assert search_no_index.exit_code == 1
    assert search_no_index.stdout == ""
    assert "no index" in search_no_index.stderr

    ast_no_target = runner.invoke(
        app, ["query", "ast-pattern", "--language", "python", "--path", str(tmp_path)]
    )
    assert ast_no_target.exit_code == 1
    assert ast_no_target.stdout == ""
    assert "requires a tree-sitter query" in ast_no_target.stderr

    ast_no_lang = runner.invoke(
        app, ["query", "ast-pattern", "(function_definition) @f", "--path", str(tmp_path)]
    )
    assert ast_no_lang.exit_code == 1
    assert ast_no_lang.stdout == ""
    assert "--language" in ast_no_lang.stderr

    ast_unknown_lang = runner.invoke(
        app, ["query", "ast-pattern", "(anything)", "--language", "cobol", "--path", str(tmp_path)]
    )
    assert ast_unknown_lang.exit_code == 1
    assert ast_unknown_lang.stdout == ""
    assert "unknown language" in ast_unknown_lang.stderr.lower()

    (tmp_path / "app.py").write_text("def f():\n    pass\n")
    ast_invalid = runner.invoke(
        app,
        [
            "query",
            "ast-pattern",
            "(this_node_type_does_not_exist)",
            "--language",
            "python",
            "--path",
            str(tmp_path),
        ],
    )
    assert ast_invalid.exit_code == 1
    assert ast_invalid.stdout == ""
    assert "invalid tree-sitter query" in ast_invalid.stderr.lower()

    answer_no_target = runner.invoke(app, ["query", "answer", "--path", str(tmp_path)])
    assert answer_no_target.exit_code == 1
    assert answer_no_target.stdout == ""
    assert "requires a natural-language question" in answer_no_target.stderr

    with patch("aletheore.cli.select_adapter", side_effect=NoAdapterAvailableError("no agent")):
        answer_no_agent = runner.invoke(
            app, ["query", "answer", "how does auth work", "--path", str(tmp_path)]
        )
    assert answer_no_agent.exit_code == 1
    assert answer_no_agent.stdout == ""
    assert "no agent" in answer_no_agent.stderr


def test_every_path_taking_command_accepts_the_path_option():
    """`--path` worked on `query` alone, so a user who learned it there got
    "No such option '--path'" from the other eight - reproduced live against
    `aletheore dashboard --path .`.

    Checks the registered click params directly rather than grepping rendered
    `--help` text: rich wraps long option names across lines (and inserts ANSI
    resets between characters) once the render width is narrow enough, which
    made a substring check on the rendered text flaky under CI's terminal
    width rather than the local one.
    """
    command_group = typer.main.get_command(app)
    for name in (
        "scan", "audit", "init", "index", "mcp", "mcp-install", "dashboard", "healthcheck", "query",
    ):
        command = command_group.commands[name]
        opts = {opt for param in command.params for opt in getattr(param, "opts", [])}
        assert "--path" in opts, f"{name} does not accept --path"


def test_resolve_path_prefers_the_option_but_keeps_the_positional_default():
    assert _resolve_path(".", None) == "."
    assert _resolve_path(".", "/somewhere") == "/somewhere"
    # An explicit empty value must not silently select the working directory.
    with pytest.raises(typer.Exit):
        _resolve_path(".", "")


def test_healthcheck_without_base_url_explains_what_a_base_url_is():
    result = CliRunner().invoke(app, ["healthcheck", "."])

    assert result.exit_code == 1
    assert "running" in result.output
    assert "http://localhost:8000" in result.output


# --- aletheore mcp: background watching is on by default, with an off switch ---


def _run_mcp_command(tmp_path, monkeypatch, *, watch: bool = True, env: str | None = None):
    """Runs _mcp with build_server stubbed, returning the kwargs it was given."""
    from aletheore.cli import _mcp

    if env is None:
        monkeypatch.delenv("ALETHEORE_MCP_WATCH", raising=False)
    else:
        monkeypatch.setenv("ALETHEORE_MCP_WATCH", env)
    fake_server = MagicMock()
    with patch("aletheore.mcp_server.build_server", return_value=fake_server) as build:
        _mcp(str(tmp_path), None, watch=watch)
    assert fake_server.run.called
    return build.call_args.kwargs


def test_mcp_passes_the_profile_through_to_the_server(tmp_path, monkeypatch):
    from aletheore.cli import _mcp

    monkeypatch.delenv("ALETHEORE_MCP_WATCH", raising=False)
    fake_server = MagicMock()
    with patch("aletheore.mcp_server.build_server", return_value=fake_server) as build:
        _mcp(str(tmp_path), None, watch=False, profile="nav")
    assert build.call_args.kwargs["profile"] == "nav"


def test_mcp_command_rejects_an_unknown_profile(tmp_path):
    result = CliRunner().invoke(app, ["mcp", str(tmp_path), "--profile", "turbo"])

    assert result.exit_code == 2 and "unknown profile" in result.output


def test_mcp_nav_profile_warns_that_watching_is_off(tmp_path, monkeypatch):
    # Real audit finding (Flash Review): --profile nav silently disabled
    # background watching (`watch=not no_watch and profile == "full"`) with
    # no indication - --no-watch's own help text describes watching as the
    # default, and nothing said choosing nav also turns it off.
    monkeypatch.delenv("ALETHEORE_MCP_WATCH", raising=False)
    fake_server = MagicMock()
    with patch("aletheore.mcp_server.build_server", return_value=fake_server):
        result = CliRunner().invoke(app, ["mcp", str(tmp_path), "--profile", "nav"])

    assert "does not watch for file changes" in result.output


def test_mcp_nav_profile_with_explicit_no_watch_does_not_warn(tmp_path, monkeypatch):
    # The note only earns its place when nav is the reason watching is off -
    # a caller who already passed --no-watch asked for that themselves.
    monkeypatch.delenv("ALETHEORE_MCP_WATCH", raising=False)
    fake_server = MagicMock()
    with patch("aletheore.mcp_server.build_server", return_value=fake_server):
        result = CliRunner().invoke(app, ["mcp", str(tmp_path), "--profile", "nav", "--no-watch"])

    assert "does not watch for file changes" not in result.output


def test_mcp_watches_by_default(tmp_path, monkeypatch):
    assert _run_mcp_command(tmp_path, monkeypatch)["watch"] is True


def test_mcp_no_watch_flag_turns_watching_off(tmp_path, monkeypatch):
    assert _run_mcp_command(tmp_path, monkeypatch, watch=False)["watch"] is False


@pytest.mark.parametrize("value", ["0", "false", "OFF", "no"])
def test_mcp_watch_env_var_turns_watching_off(tmp_path, monkeypatch, value):
    assert _run_mcp_command(tmp_path, monkeypatch, env=value)["watch"] is False


@pytest.mark.parametrize("value", ["1", "true", "", "disable"])
def test_mcp_watch_env_var_other_values_leave_the_default_on(tmp_path, monkeypatch, value):
    assert _run_mcp_command(tmp_path, monkeypatch, env=value)["watch"] is True


def test_main_mcp_no_watch_flag_reaches_the_mcp_flow(tmp_path):
    with patch("aletheore.cli._mcp", return_value=0) as mock_mcp:
        result = runner.invoke(app, ["mcp", str(tmp_path), "--no-watch"])

    assert result.exit_code == 0
    mock_mcp.assert_called_once_with(str(tmp_path), None, watch=False, profile="full")


def test_the_mcp_command_documents_no_watch():
    # Inspect the option itself, not the rendered --help: rich wraps and colours
    # that text differently on every terminal and CI runner, which splits the
    # flag across ANSI codes.
    command = typer.main.get_command(app).commands["mcp"]
    option = next(param for param in command.params if "--no-watch" in getattr(param, "opts", []))

    assert option.is_flag
    assert "ALETHEORE_MCP_WATCH" in option.help


def test_config_crash_reporting_shows_current_state_when_enabled(monkeypatch):
    monkeypatch.setenv("ALETHEORE_CRASH_REPORTING", "1")

    result = runner.invoke(app, ["config", "crash-reporting"])

    assert result.exit_code == 0
    assert "Crash reporting: on" in result.output


def test_config_crash_reporting_shows_current_state_when_disabled(monkeypatch):
    monkeypatch.setenv("ALETHEORE_CRASH_REPORTING", "0")

    result = runner.invoke(app, ["config", "crash-reporting"])

    assert result.exit_code == 0
    assert "Crash reporting: off" in result.output


def test_config_crash_reporting_off_persists_the_preference(monkeypatch):
    monkeypatch.delenv("ALETHEORE_CRASH_REPORTING", raising=False)

    result = runner.invoke(app, ["config", "crash-reporting", "off"])

    assert result.exit_code == 0
    assert "turned off" in result.output
    assert is_crash_reporting_enabled() is False


def test_config_crash_reporting_on_persists_the_preference(monkeypatch):
    monkeypatch.delenv("ALETHEORE_CRASH_REPORTING", raising=False)
    set_crash_reporting_enabled(False)

    result = runner.invoke(app, ["config", "crash-reporting", "on"])

    assert result.exit_code == 0
    assert "turned on" in result.output
    assert is_crash_reporting_enabled() is True


def test_config_crash_reporting_rejects_an_invalid_value(monkeypatch):
    monkeypatch.delenv("ALETHEORE_CRASH_REPORTING", raising=False)

    result = runner.invoke(app, ["config", "crash-reporting", "maybe"])

    assert result.exit_code == 1
    assert "expected 'on' or 'off'" in result.output


def test_status_shows_crash_reporting_on(monkeypatch):
    monkeypatch.setenv("ALETHEORE_CRASH_REPORTING", "1")
    monkeypatch.delenv("ALETHEORE_API_TOKEN", raising=False)

    result = runner.invoke(app, ["status"])

    assert "Crash reporting: on" in result.output


def test_status_shows_crash_reporting_off(monkeypatch):
    monkeypatch.setenv("ALETHEORE_CRASH_REPORTING", "0")
    monkeypatch.delenv("ALETHEORE_API_TOKEN", raising=False)

    result = runner.invoke(app, ["status"])

    assert "Crash reporting: off" in result.output


def test_audit_exits_cleanly_when_consent_prompt_has_no_stdin(tmp_path):
    (tmp_path / "main.py").write_text("x = 1\n")
    fake_adapter = MagicMock()
    fake_adapter.name = "openai"
    fake_adapter.requires_consent = True

    with patch("aletheore.cli.select_adapter", return_value=fake_adapter):
        result = runner.invoke(app, ["audit", str(tmp_path)], input="")

    # Closed stdin is treated as "no": nothing is sent, and no EOFError escapes.
    assert result.exit_code == 0
    assert "no data was sent" in result.output
    assert not isinstance(result.exception, EOFError)
    fake_adapter.invoke.assert_not_called()


def test_login_exits_cleanly_on_network_error():
    import httpx

    with patch("aletheore.device_auth.request_device_code") as mock_request_code:
        mock_request_code.side_effect = httpx.ConnectError("boom")

        result = runner.invoke(app, ["login"])

    assert result.exit_code == 1
    assert "boom" in result.output


def test_managed_audit_reports_network_error_instead_of_traceback(tmp_path):
    import httpx

    (tmp_path / "main.py").write_text("x = 1\n")
    with patch("aletheore.cli.get_api_key", return_value="fake-token"), patch(
        "aletheore.cli.run_managed_audit_request", side_effect=httpx.ConnectError("down")
    ):
        result = runner.invoke(app, ["audit", str(tmp_path), "--managed"])

    assert result.exit_code == 1
    assert "Evidence is still available" in result.output


def test_skill_hub_list_shows_curated_skill():
    result = runner.invoke(app, ["skill-hub", "list"])
    assert result.exit_code == 0
    assert "code-review/security-focused" in result.stdout


def test_hallbook_is_the_named_group_and_skill_hub_stays_a_hidden_alias():
    # The feature was renamed from "skill-hub" to "hallbook". The old name must
    # keep working for existing scripts, but --help should show only one name.
    new = runner.invoke(app, ["hallbook", "list"])
    old = runner.invoke(app, ["skill-hub", "list"])
    assert new.exit_code == 0
    assert old.exit_code == 0
    assert new.stdout == old.stdout
    help_out = runner.invoke(app, ["--help"]).output
    assert "hallbook" in help_out
    assert "skill-hub" not in help_out


def test_skill_hub_get_prints_content():
    result = runner.invoke(app, ["skill-hub", "get", "code-review/security-focused"])
    assert result.exit_code == 0
    assert "security" in result.stdout.lower()


def test_skill_hub_get_output_is_byte_identical_to_the_skill_body():
    # Real bug: `console.print(skill.content)` ran the body through Rich's
    # markup parser and line wrapper, which silently deleted bracketed text
    # like the "[borkweb/skills]" attribution link in this exact skill and
    # hard-wrapped every line past 80 columns. The output must be the raw
    # SKILL.md body, unchanged.
    import re

    skill_path = skill_hub.bundled_skills_dir() / "code-review" / "security-focused" / "SKILL.md"
    body = re.match(r"\A---\n.*?\n---\n(.*)\Z", skill_path.read_text(encoding="utf-8"), re.DOTALL).group(1)
    assert "[borkweb/skills]" in body  # guard: the test case still exercises the bug

    result = runner.invoke(app, ["skill-hub", "get", "code-review/security-focused"])

    assert result.exit_code == 0
    assert result.stdout == body


def test_skill_hub_get_does_not_crash_on_markup_shaped_content(tmp_path, monkeypatch):
    monkeypatch.setattr(skill_hub, "custom_skills_dir", lambda: tmp_path)
    (tmp_path / "weird.md").write_text("close tag with no opener: [/bold] and [red]x\n", encoding="utf-8")

    result = runner.invoke(app, ["skill-hub", "get", "custom/weird"])

    assert result.exit_code == 0
    assert result.stdout == "close tag with no opener: [/bold] and [red]x\n"


def test_skill_hub_list_prints_titles_without_markup_interpretation(monkeypatch):
    fake = [skill_hub.SkillMeta(skill_id="custom/x", category="custom", title="[/bold] [vendor/repo] title", description="")]
    monkeypatch.setattr(skill_hub, "list_skills", lambda category=None: fake)

    result = runner.invoke(app, ["skill-hub", "list"])

    assert result.exit_code == 0
    assert "custom/x  [/bold] [vendor/repo] title" in result.stdout


def test_skill_hub_get_unknown_id_nonzero_exit():
    result = runner.invoke(app, ["skill-hub", "get", "custom/nope"])
    assert result.exit_code != 0


def test_skill_hub_add_then_get(tmp_path, monkeypatch):
    monkeypatch.setattr(skill_hub, "custom_skills_dir", lambda: tmp_path)
    skill_file = tmp_path / "input.md"
    skill_file.write_text("my steps")
    result = runner.invoke(app, ["skill-hub", "add", "my-review", str(skill_file)])
    assert result.exit_code == 0
    result = runner.invoke(app, ["skill-hub", "get", "custom/my-review"])
    assert "my steps" in result.stdout


def test_skill_hub_add_rejects_unsafe_name(tmp_path):
    skill_file = tmp_path / "input.md"
    skill_file.write_text("x")
    result = runner.invoke(app, ["skill-hub", "add", "../escape", str(skill_file)])
    assert result.exit_code != 0


def test_skill_hub_remove_deletes_and_reports(tmp_path, monkeypatch):
    from aletheore import skill_hub_sync

    monkeypatch.setattr(skill_hub, "custom_skills_dir", lambda: tmp_path)
    monkeypatch.setattr(skill_hub_sync, "delete_custom_skill_best_effort", lambda name, **kw: None)
    skill_file = tmp_path / "input.md"
    skill_file.write_text("x")
    runner.invoke(app, ["skill-hub", "add", "my-review", str(skill_file)])
    result = runner.invoke(app, ["skill-hub", "remove", "my-review"])
    assert result.exit_code == 0
    assert skill_hub.read_custom_skill_file("my-review") is None


def test_skill_hub_remove_unknown_name_clean_message_not_crash(tmp_path, monkeypatch):
    from aletheore import skill_hub_sync

    monkeypatch.setattr(skill_hub, "custom_skills_dir", lambda: tmp_path)
    monkeypatch.setattr(skill_hub_sync, "delete_custom_skill_best_effort", lambda name, **kw: None)
    result = runner.invoke(app, ["skill-hub", "remove", "never-existed"])
    assert result.exit_code == 0  # not an error - "already gone" is a fine outcome for a delete


def test_skill_hub_remove_rejects_unsafe_name(tmp_path):
    result = runner.invoke(app, ["skill-hub", "remove", "../escape"])
    assert result.exit_code != 0


def test_login_prints_sync_disclosure_when_personal_token_saved(tmp_path, monkeypatch):
    import aletheore.credentials as credentials
    from aletheore import skill_hub_sync

    creds_path = tmp_path / "creds.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)
    monkeypatch.setattr(skill_hub_sync, "pull_merge_custom_skills", lambda **kw: None)

    result = _invoke_login_with_mocks(
        resolve_return={"installation_id": 7, "account_login": "acme"},
    )

    assert result.exit_code == 0, result.output
    assert "sync to your Aletheore account" in result.output
    saved = json.loads(creds_path.read_text())
    assert saved["aletheore-personal"] == "personal-token-value"


def test_login_does_not_print_sync_disclosure_when_personal_token_mint_fails(tmp_path, monkeypatch):
    import aletheore.credentials as credentials
    from aletheore import skill_hub_sync

    creds_path = tmp_path / "creds.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)
    monkeypatch.setattr(skill_hub_sync, "pull_merge_custom_skills", lambda **kw: None)

    result = _invoke_login_with_mocks(
        mint_personal_side_effect=httpx.ConnectError("skill hub down"),
        resolve_return={"installation_id": 7, "account_login": "acme"},
    )

    assert result.exit_code == 0, result.output
    assert "hallbook personal login unavailable" in result.output.lower()
    assert "sync to your Aletheore account" not in result.output


def test_hallbook_categories_lists_shelves_with_counts():
    result = runner.invoke(app, ["hallbook", "categories"])
    assert result.exit_code == 0
    assert "Quality (" in result.stdout
    assert "  debugging  " in result.stdout


def test_hallbook_search_finds_a_skill_and_accepts_unquoted_words():
    result = runner.invoke(app, ["hallbook", "search", "flaky", "test", "debugging", "--limit", "5"])
    assert result.exit_code == 0
    assert "debugging/systematic-debugging" in result.stdout


def test_hallbook_search_with_no_match_says_so_and_exits_cleanly():
    result = runner.invoke(app, ["hallbook", "search", "zzzzqqqq"])
    assert result.exit_code == 0
    assert "No skills matched" in result.stdout


def _fake_width(monkeypatch, columns):
    import os
    import shutil

    monkeypatch.setattr(shutil, "get_terminal_size", lambda fallback=(100, 24): os.terminal_size((columns, 24)))


@pytest.mark.parametrize("columns", [60, 100, 150, 200])
def test_hallbook_search_never_wraps_or_leaves_stray_dots_at_any_width(monkeypatch, columns):
    _fake_width(monkeypatch, columns)
    long = "Use when a very long description keeps going and going " * 8 + "and ends... with dots..."
    metas = [skill_hub.SkillMeta(f"testing/skill-{i}", "testing", f"Skill Number {i}", long) for i in range(5)]
    monkeypatch.setattr(skill_hub, "search_skills", lambda *a, **k: metas)
    result = runner.invoke(app, ["hallbook", "search", "anything"])
    lines = result.stdout.splitlines()
    assert result.exit_code == 0 and len(lines) == 10  # exactly two lines per hit
    assert all(len(line) <= columns for line in lines)
    assert not any(".." in line for line in lines)
    assert "\x1b[" not in result.stdout  # no colour codes
    for first, second in zip(lines[0::2], lines[1::2]):
        assert first.startswith("testing/skill-") and "  Skill Number" in first  # id and title share a line
        assert second.startswith("    Use when") and second.endswith("…")


def test_hallbook_search_without_a_terminal_uses_a_hundred_columns(monkeypatch):
    monkeypatch.delenv("COLUMNS", raising=False)
    long = "word " * 100
    monkeypatch.setattr(skill_hub, "search_skills",
                        lambda *a, **k: [skill_hub.SkillMeta("testing/x", "testing", "X", long)])
    lines = runner.invoke(app, ["hallbook", "search", "xx"]).stdout.splitlines()
    assert max(len(line) for line in lines) <= 100 and lines[1].endswith("…")


def test_hallbook_search_keeps_a_short_description_whole_and_skips_an_empty_one(monkeypatch):
    _fake_width(monkeypatch, 80)
    metas = [skill_hub.SkillMeta("a/one", "a", "One", "Short and sweet."), skill_hub.SkillMeta("a/two", "a", "Two", "")]
    monkeypatch.setattr(skill_hub, "search_skills", lambda *a, **k: metas)
    assert runner.invoke(app, ["hallbook", "search", "xx"]).stdout.splitlines() == [
        "a/one  One", "    Short and sweet.", "a/two  Two"]


def test_hallbook_list_is_one_whole_line_per_skill_when_piped():
    result = runner.invoke(app, ["hallbook", "list", "--category", "debugging"])
    assert result.exit_code == 0
    assert "debugging/systematic-debugging  Systematic Debugging" in result.stdout.splitlines()


def test_hallbook_files_and_get_file_round_trip():
    listing = runner.invoke(app, ["hallbook", "files", "debugging/systematic-debugging"])
    assert listing.exit_code == 0
    assert "condition-based-waiting.md" in listing.stdout
    content = runner.invoke(
        app, ["hallbook", "get-file", "debugging/systematic-debugging", "condition-based-waiting.md"]
    )
    assert content.exit_code == 0
    assert len(content.stdout) > 100


def test_hallbook_get_file_refuses_path_escapes_and_unknown_skills():
    escape = runner.invoke(app, ["hallbook", "get-file", "debugging/systematic-debugging", "../../../etc/passwd"])
    assert escape.exit_code == 1
    assert "invalid file path" in escape.output
    unknown = runner.invoke(app, ["hallbook", "get-file", "nope/nothing", "x.md"])
    assert unknown.exit_code == 1
    assert runner.invoke(app, ["hallbook", "files", "nope/nothing"]).exit_code == 1


def test_hallbook_snippet_prints_the_agent_instruction_and_names_real_tools():
    result = runner.invoke(app, ["hallbook", "snippet"])
    assert result.exit_code == 0
    assert result.stdout == skill_hub.AGENT_INSTRUCTION_SNIPPET
    for tool in ("aletheore_search_skills", "aletheore_get_skill", "aletheore_get_skill_file"):
        assert tool in result.stdout


def test_hallbook_suggest_reads_json_stdin_and_prints_the_hint(monkeypatch, tmp_path):
    query = "Rewrite this blog post intro to feel more human and less stiff."
    payload = json.dumps({"prompt": query, "session_id": "s", "cwd": "."})
    monkeypatch.setattr(skill_hub, "user_home", lambda: tmp_path)

    result = runner.invoke(app, ["hallbook", "suggest"], input=payload)

    assert result.exit_code == 0
    assert result.stdout.startswith("Hallbook skill that fits this task: ")
    assert "documentation/avoid-ai-writing" in result.stdout


def test_hallbook_suggest_exits_zero_and_prints_nothing_on_broken_input():
    result = runner.invoke(app, ["hallbook", "suggest"], input="{not json")

    assert result.exit_code == 0
    assert result.stdout == ""


def test_hallbook_hook_prints_valid_settings_json_with_the_hook_module():
    result = runner.invoke(app, ["hallbook", "hook"])

    assert result.exit_code == 0
    settings = json.loads(result.stdout)
    hook = settings["hooks"]["UserPromptSubmit"][0]["hooks"][0]
    assert hook["type"] == "command"
    assert sys.executable in hook["command"]
    assert hook["args"] == ["-X", "utf8", "-P", "-m", "aletheore.hallbook_hook", "--mode", "hint"]
    assert hook["command"] == sys.executable


def test_logout_all_devices_keeps_the_token_when_the_revoke_fails(tmp_path, monkeypatch):
    import aletheore.credentials as credentials

    creds_path = tmp_path / "credentials.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)
    monkeypatch.delenv("ALETHEORE_PERSONAL_TOKEN", raising=False)
    credentials.save_api_token("aletheore-personal", "tok2", creds_path)

    def failing_revoke(token, **kwargs):
        raise httpx.ConnectError("down")

    with patch("aletheore.device_auth.revoke_personal_token", failing_revoke):
        result = runner.invoke(app, ["logout", "--all-devices"])

    # The user asked to revoke everywhere: deleting the only local token would
    # leave nothing to retry with and the other tokens would stay valid.
    assert result.exit_code == 1
    assert credentials.has_api_key(
        "ALETHEORE_PERSONAL_TOKEN", "aletheore-personal", credentials_path=creds_path
    )
    assert "retry" in result.stdout.lower()


def test_plain_logout_warning_does_not_claim_the_token_expires(tmp_path, monkeypatch):
    import aletheore.credentials as credentials

    creds_path = tmp_path / "credentials.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)
    monkeypatch.delenv("ALETHEORE_PERSONAL_TOKEN", raising=False)
    credentials.save_api_token("aletheore-personal", "tok2", creds_path)

    def failing_revoke(token, **kwargs):
        raise httpx.ConnectError("down")

    with patch("aletheore.device_auth.revoke_personal_token", failing_revoke):
        result = runner.invoke(app, ["logout"])

    assert result.exit_code == 0
    assert "until it expires" not in result.stdout
    assert "no expiry" in result.stdout


def test_importing_the_cli_never_exits_even_for_the_hook_command(monkeypatch):
    # The prompt-hook fast path lives in the console-script launcher, not at
    # import time, so importing aletheore.cli must not read argv or exit.
    import importlib
    import sys

    import aletheore.cli as cli_module

    monkeypatch.setattr(sys, "argv", ["aletheore", "hallbook", "suggest"])
    importlib.reload(cli_module)  # would raise SystemExit if the old import-time hook were back


@pytest.mark.parametrize("alias", ["hallbook", "skill-hub"])
def test_launcher_runs_the_hook_without_importing_the_cli(monkeypatch, alias):
    import sys

    from aletheore import _launcher

    seen = {}

    def fake_hook_main(argv):
        seen["argv"] = argv
        return 0

    monkeypatch.setattr(sys, "argv", ["aletheore", alias, "suggest", "--mode", "hint"])
    monkeypatch.setattr("aletheore.hallbook_hook.main", fake_hook_main)
    with pytest.raises(SystemExit) as excinfo:
        _launcher.main()
    assert excinfo.value.code == 0
    assert seen["argv"] == ["--mode", "hint"]


def test_launcher_hands_everything_else_to_the_cli(monkeypatch):
    import sys

    from aletheore import _launcher

    called = []
    monkeypatch.setattr(sys, "argv", ["aletheore", "status"])
    monkeypatch.setattr("aletheore.cli.main", lambda: called.append(True))
    _launcher.main()
    assert called == [True]


def test_logout_all_devices_treats_an_already_revoked_token_as_done(tmp_path, monkeypatch):
    import aletheore.credentials as credentials

    creds_path = tmp_path / "credentials.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)
    monkeypatch.delenv("ALETHEORE_PERSONAL_TOKEN", raising=False)
    credentials.save_api_token("aletheore-personal", "dead-token", creds_path)

    def revoked(token, **kwargs):
        request = httpx.Request("DELETE", "https://app.aletheore.com/v1/personal-tokens/all")
        raise httpx.HTTPStatusError("401", request=request, response=httpx.Response(401, request=request))

    with patch("aletheore.device_auth.revoke_personal_token", revoked):
        result = runner.invoke(app, ["logout", "--all-devices"])

    assert result.exit_code == 0
    assert not credentials.has_api_key("ALETHEORE_PERSONAL_TOKEN", "aletheore-personal", credentials_path=creds_path)


def test_logout_all_devices_with_only_a_managed_audit_token_says_it_was_left_alone(tmp_path, monkeypatch):
    import aletheore.credentials as credentials

    creds_path = tmp_path / "credentials.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)
    monkeypatch.delenv("ALETHEORE_PERSONAL_TOKEN", raising=False)
    credentials.save_api_token("aletheore-managed-audit", "tok1", creds_path)

    result = runner.invoke(app, ["logout", "--all-devices"])

    assert "nothing to revoke" in result.stdout.lower()
    assert "left as it is" in result.stdout
    assert credentials.has_api_key("UNUSED_ENV", "aletheore-managed-audit", credentials_path=creds_path)


def test_dashboard_without_a_scan_says_so_and_does_not_start(tmp_path, capsys):
    from aletheore.cli import _dashboard

    with patch("aletheore.cli.webbrowser.open") as mock_open, patch("aletheore.dashboard.build_app") as mock_build:
        exit_code = _dashboard(str(tmp_path), 8420)

    out = " ".join(capsys.readouterr().out.split())
    assert exit_code == 1
    assert "No scan found" in out and "aletheore scan" in out
    mock_build.assert_not_called()
    mock_open.assert_not_called()


def test_dashboard_with_a_scan_does_not_ask(tmp_path):
    from aletheore.cli import _dashboard

    (tmp_path / ".aletheore").mkdir()
    (tmp_path / ".aletheore" / "air.json").write_text("{}")
    with patch("aletheore.cli._offer_scan_before_dashboard") as mock_offer, patch(
        "aletheore.dashboard.build_app", side_effect=RuntimeError("stop here")
    ):
        with pytest.raises(RuntimeError, match="stop here"):
            _dashboard(str(tmp_path), 8420)

    mock_offer.assert_not_called()


def test_dashboard_can_skip_opening_browser_for_headless_runs(tmp_path, monkeypatch):
    from aletheore.cli import _dashboard

    (tmp_path / ".aletheore").mkdir()
    (tmp_path / ".aletheore" / "air.json").write_text("{}")
    monkeypatch.setenv("ALETHEORE_NO_BROWSER", "1")
    server = MagicMock()

    with patch("aletheore.cli._port_is_available", return_value=True), patch(
        "aletheore.cli._offer_scan_before_dashboard"
    ), patch("aletheore.dashboard.build_app"), patch(
        "aletheore.cli.threading.Timer"
    ) as timer, patch("aletheore.cli.uvicorn.Server", return_value=server):
        assert _dashboard(str(tmp_path), 8420) == 0

    timer.assert_not_called()


def test_offer_scan_in_a_terminal_scans_when_the_answer_is_yes(tmp_path):
    from aletheore import cli

    with patch("aletheore.ui.is_interactive", return_value=True), patch(
        "aletheore.cli.typer.confirm", return_value=True
    ), patch("aletheore.cli._scan", return_value=(0, {}, tmp_path)) as mock_scan:
        assert cli._offer_scan_before_dashboard(tmp_path) is True

    mock_scan.assert_called_once()
    assert mock_scan.call_args.args[0] == str(tmp_path)


def test_offer_scan_in_a_terminal_does_nothing_when_the_answer_is_no(tmp_path, capsys):
    from aletheore import cli

    with patch("aletheore.ui.is_interactive", return_value=True), patch(
        "aletheore.cli.typer.confirm", return_value=False
    ), patch("aletheore.cli._scan") as mock_scan:
        assert cli._offer_scan_before_dashboard(tmp_path) is False

    mock_scan.assert_not_called()
    assert "aletheore scan" in " ".join(capsys.readouterr().out.split())


def test_offer_scan_reports_failure_when_the_scan_fails(tmp_path):
    from aletheore import cli

    with patch("aletheore.ui.is_interactive", return_value=True), patch(
        "aletheore.cli.typer.confirm", return_value=True
    ), patch("aletheore.cli._scan", return_value=(1, {}, tmp_path)):
        assert cli._offer_scan_before_dashboard(tmp_path) is False


def test_offer_scan_lets_ctrl_c_abort_but_treats_closed_input_as_no(tmp_path):
    import click

    from aletheore import cli

    with patch("aletheore.ui.is_interactive", return_value=True), patch(
        "aletheore.cli.typer.confirm", side_effect=click.Abort()
    ), patch("aletheore.cli._scan") as mock_scan:
        with pytest.raises(click.Abort):
            cli._offer_scan_before_dashboard(tmp_path)
    mock_scan.assert_not_called()

    with patch("aletheore.ui.is_interactive", return_value=True), patch(
        "aletheore.cli.typer.confirm", side_effect=EOFError()
    ), patch("aletheore.cli._scan") as mock_scan:
        assert cli._offer_scan_before_dashboard(tmp_path) is False
    mock_scan.assert_not_called()


def _status_error(status, body=None, content=None):
    request = httpx.Request("POST", "https://app.aletheore.com/v1/cli-tokens")
    response = httpx.Response(status, json=body, content=content, request=request)
    return httpx.HTTPStatusError(f"Client error '{status}'", request=request, response=response)


def _logout_with_managed_token(tmp_path, monkeypatch, revoke):
    import aletheore.credentials as credentials

    creds_path = tmp_path / "credentials.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)
    monkeypatch.delenv("ALETHEORE_PERSONAL_TOKEN", raising=False)
    monkeypatch.delenv("ALETHEORE_API_TOKEN", raising=False)
    credentials.save_api_token("aletheore-managed-audit", "managed-secret", creds_path)
    with patch("aletheore.device_auth.revoke_managed_audit_token", revoke):
        result = runner.invoke(app, ["logout"])
    cleared = not credentials.has_api_key(
        "UNUSED_ENV", "aletheore-managed-audit", credentials_path=creds_path
    )
    return result, cleared


def test_logout_revokes_the_managed_audit_token_on_the_server(tmp_path, monkeypatch):
    calls = []
    result, cleared = _logout_with_managed_token(tmp_path, monkeypatch, lambda token, **kw: calls.append(token))

    assert result.exit_code == 0
    assert calls == ["managed-secret"]
    assert cleared
    assert "couldn't revoke" not in result.output
    assert "managed-secret" not in result.output


def test_logout_clears_locally_and_points_to_dashboard_when_server_revoke_fails(tmp_path, monkeypatch):
    def failing(token, **kw):
        raise httpx.ConnectError("down")

    result, cleared = _logout_with_managed_token(tmp_path, monkeypatch, failing)

    assert result.exit_code == 0
    assert cleared
    assert "couldn't revoke the CLI token on the server" in result.output
    assert "dashboard" in result.output
    assert "managed-secret" not in result.output


def test_logout_clears_locally_when_server_revoke_returns_500(tmp_path, monkeypatch):
    def failing(token, **kw):
        raise _status_error(500)

    result, cleared = _logout_with_managed_token(tmp_path, monkeypatch, failing)

    assert result.exit_code == 0
    assert cleared
    assert "HTTP 500" in result.output
    assert "dashboard" in result.output


def test_logout_treats_401_from_server_revoke_as_already_done(tmp_path, monkeypatch):
    def already_revoked(token, **kw):
        raise _status_error(401, {"detail": "invalid or revoked token"})

    result, cleared = _logout_with_managed_token(tmp_path, monkeypatch, already_revoked)

    assert result.exit_code == 0
    assert cleared
    assert "couldn't revoke" not in result.output


def test_logout_does_not_call_managed_revoke_without_a_saved_managed_token(tmp_path, monkeypatch):
    import aletheore.credentials as credentials

    creds_path = tmp_path / "credentials.json"
    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", creds_path)
    monkeypatch.delenv("ALETHEORE_PERSONAL_TOKEN", raising=False)
    monkeypatch.setenv("ALETHEORE_API_TOKEN", "env-token-not-ours-to-revoke")
    calls = []

    with patch("aletheore.device_auth.revoke_managed_audit_token", lambda t, **kw: calls.append(t)):
        result = runner.invoke(app, ["logout"])

    assert result.exit_code == 0
    assert calls == []


def _login_mint_raises(error):
    with patch("aletheore.device_auth.request_device_code") as mock_request_code, \
         patch("aletheore.device_auth.poll_for_access_token") as mock_poll, \
         patch("aletheore.device_auth.mint_personal_token") as mock_mint_personal, \
         patch("aletheore.device_auth.resolve_installation") as mock_resolve, \
         patch("aletheore.device_auth.mint_cli_token") as mock_mint:
        mock_request_code.return_value = MagicMock(
            verification_uri="https://github.com/login/device", user_code="ABCD-1234"
        )
        mock_poll.return_value = "gho_faketoken"
        mock_mint_personal.return_value = "personal-token-value"
        mock_resolve.return_value = {"installation_id": 7, "account_login": "acme"}
        mock_mint.side_effect = error
        return runner.invoke(app, ["login"])


def test_login_409_shows_server_detail_and_dashboard_hint(tmp_path, monkeypatch):
    import aletheore.credentials as credentials
    from aletheore.device_auth import DASHBOARD_URL

    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", tmp_path / "creds.json")
    result = _login_mint_raises(_status_error(409, {"detail": "token limit reached (3)"}))
    output = " ".join(result.output.split())

    assert result.exit_code == 1
    assert "token limit reached (3)" in output
    assert "limit of active CLI tokens" in output
    assert f"dashboard at {DASHBOARD_URL}" in output
    assert "aletheore login" in output
    assert "check your connection" not in output
    assert "HTTPStatusError" not in output


def test_login_402_shows_the_servers_plan_requirement(tmp_path, monkeypatch):
    import aletheore.credentials as credentials

    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", tmp_path / "creds.json")
    result = _login_mint_raises(_status_error(402, {"detail": "this feature requires the AIR plan"}))
    output = " ".join(result.output.split())

    assert result.exit_code == 1
    assert "this feature requires the AIR plan" in output
    assert "check your connection" not in output


def test_login_http_error_without_json_detail_does_not_blame_the_connection(tmp_path, monkeypatch):
    import aletheore.credentials as credentials

    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", tmp_path / "creds.json")
    result = _login_mint_raises(_status_error(502, content=b"<html>bad gateway</html>"))
    output = " ".join(result.output.split())

    assert result.exit_code == 1
    assert "HTTP 502" in output
    assert "check your connection" not in output


def test_login_connection_error_still_shows_the_connection_hint(tmp_path, monkeypatch):
    import aletheore.credentials as credentials

    monkeypatch.setattr(credentials, "DEFAULT_CREDENTIALS_PATH", tmp_path / "creds.json")
    result = _login_mint_raises(httpx.ConnectError("boom"))
    output = " ".join(result.output.split())

    assert result.exit_code == 1
    assert "check your connection and retry" in output


def test_hallbook_search_adds_a_dim_third_line_for_needs_and_alternates(monkeypatch):
    _fake_width(monkeypatch, 100)
    metas = [
        skill_hub.SkillMeta("a/one", "a", "One", "Short.", requires=["node", "git"], alternates=["a/uno"]),
        skill_hub.SkillMeta("a/two", "a", "Two", "Plain."),
    ]
    monkeypatch.setattr(skill_hub, "search_skills", lambda *a, **k: metas)
    assert runner.invoke(app, ["hallbook", "search", "xx"]).stdout.splitlines() == [
        "a/one  One", "    Short.", "    needs: node, git; also: a/uno", "a/two  Two", "    Plain."]


def test_hallbook_search_leaves_the_third_line_out_on_a_narrow_terminal(monkeypatch):
    _fake_width(monkeypatch, 60)
    metas = [skill_hub.SkillMeta("a/one", "a", "One", "Short.", requires=["node"], alternates=["a/uno"])]
    monkeypatch.setattr(skill_hub, "search_skills", lambda *a, **k: metas)
    assert runner.invoke(app, ["hallbook", "search", "xx"]).stdout.splitlines() == ["a/one  One", "    Short."]


def test_hallbook_search_third_line_never_exceeds_the_width(monkeypatch):
    _fake_width(monkeypatch, 80)
    metas = [skill_hub.SkillMeta("a/one", "a", "One", "", requires=[f"tool-{i}" for i in range(30)])]
    monkeypatch.setattr(skill_hub, "search_skills", lambda *a, **k: metas)
    lines = runner.invoke(app, ["hallbook", "search", "xx"]).stdout.splitlines()
    assert len(lines) == 2 and len(lines[1]) <= 80 and lines[1].startswith("    needs: tool-0")
