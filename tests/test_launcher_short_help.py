from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import pytest


def _load_launcher():
    path = Path(__file__).resolve().parents[1] / "src" / "aletheore" / "_launcher.py"
    spec = importlib.util.spec_from_file_location("aletheore_launcher_test", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("group", ["hallbook", "skill-hub"])
@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_suggest_help_routes_to_cli(monkeypatch, group: str, flag: str) -> None:
    launcher = _load_launcher()
    called: list[str] = []

    hook_mod = types.ModuleType("aletheore.hallbook_hook")
    hook_mod.main = lambda args: (called.append("hook"), 0)[1]
    cli_mod = types.ModuleType("aletheore.cli")
    cli_mod.main = lambda: called.append("cli")

    monkeypatch.setitem(sys.modules, "aletheore.hallbook_hook", hook_mod)
    monkeypatch.setitem(sys.modules, "aletheore.cli", cli_mod)
    monkeypatch.setattr(sys, "argv", ["aletheore", group, "suggest", flag])

    launcher.main()
    assert called == ["cli"]


@pytest.mark.parametrize("group", ["hallbook", "skill-hub"])
def test_suggest_without_help_routes_to_hook(monkeypatch, group: str) -> None:
    launcher = _load_launcher()
    called: list[tuple[str, list[str]]] = []

    hook_mod = types.ModuleType("aletheore.hallbook_hook")
    hook_mod.main = lambda args: (called.append(("hook", list(args))), 0)[1]
    cli_mod = types.ModuleType("aletheore.cli")
    cli_mod.main = lambda: called.append(("cli", []))

    monkeypatch.setitem(sys.modules, "aletheore.hallbook_hook", hook_mod)
    monkeypatch.setitem(sys.modules, "aletheore.cli", cli_mod)
    monkeypatch.setattr(sys, "argv", ["aletheore", group, "suggest", "--mode", "hint"])

    with pytest.raises(SystemExit) as exc:
        launcher.main()
    assert exc.value.code == 0
    assert called == [("hook", ["--mode", "hint"])]


@pytest.mark.parametrize("group", ["hallbook", "skill-hub"])
@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_suggest_help_prints_usage(group: str, flag: str) -> None:
    # The real CLI, not a stub: it has to accept the flag the launcher sends it.
    from typer.testing import CliRunner

    from aletheore.cli import app

    result = CliRunner().invoke(app, [group, "suggest", flag])

    assert result.exit_code == 0, result.output
    assert "--mode" in result.output
