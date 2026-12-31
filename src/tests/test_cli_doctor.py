import json
import os
import re
import shutil
import subprocess
import urllib.request
from pathlib import Path

import pytest
from typer.testing import CliRunner

from aletheore import cli

runner = CliRunner()


@pytest.fixture
def only_installed(monkeypatch):
    """git, claude, gemini and semgrep are "installed"; nothing else is, whatever this machine has."""
    installed = {"git", "claude", "gemini", "semgrep", "joern"}
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: f"/fake/bin/{name}" if name in installed else None)

    def _forbidden(*args, **kwargs):
        raise AssertionError("doctor must only locate tools: no subprocess, no network")

    monkeypatch.setattr(subprocess, "Popen", _forbidden)
    monkeypatch.setattr(urllib.request, "urlopen", _forbidden)


def test_doctor_reports_found_and_missing_tools(only_installed):
    result = runner.invoke(cli.app, ["doctor"])

    assert result.exit_code == 0, result.output
    lines = {line.split()[0]: line for line in result.output.splitlines() if line.startswith("  ")}
    assert lines["claude"].split() == ["claude", "found", os.path.abspath("/fake/bin/claude")]
    assert lines["gemini-cli"].split() == ["gemini-cli", "found", os.path.abspath("/fake/bin/gemini")]
    assert lines["codex"].split() == ["codex", "not", "found"]
    assert lines["semgrep"].split() == ["semgrep", "found", os.path.abspath("/fake/bin/semgrep")]
    assert "not found - install: " in lines["trivy"]
    assert "Semantic index" in result.output
    assert "not found - install: see https://ollama.com/download" in lines["ollama"]


def test_doctor_json_shape(only_installed):
    result = runner.invoke(cli.app, ["doctor", "--json"])

    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert set(report) == {"python", "git", "agents", "scanners", "semantic_index"}
    assert report["semantic_index"] == {
        "name": "ollama", "found": False, "path": None,
        "install_hint": "see https://ollama.com/download",
    }
    assert report["python"]["found"] is True
    assert report["git"] == {"name": "git", "found": True, "path": os.path.abspath("/fake/bin/git")}
    assert [a["name"] for a in report["agents"]] == [
        "claude", "opencode", "codex", "mistral-vibe", "grok-build", "amp-cli", "cursor-agent", "goose", "gemini-cli",
    ]
    scanners = {s["name"]: s for s in report["scanners"]}
    assert scanners["semgrep"] == {"name": "semgrep", "found": True, "path": os.path.abspath("/fake/bin/semgrep")}
    assert scanners["trivy"]["found"] is False
    assert scanners["trivy"]["path"] is None
    assert scanners["trivy"]["install_hint"]
    # check_joern needs gosrc2cpg as well as joern, so joern alone is not enough.
    assert scanners["joern"]["found"] is False


@pytest.mark.parametrize("as_json", [False, True])
def test_doctor_reports_installed_ollama(only_installed, monkeypatch, as_json):
    which = shutil.which
    monkeypatch.setattr(
        shutil, "which",
        lambda name, *a, **k: "/fake/bin/ollama" if name == "ollama" else which(name, *a, **k),
    )
    result = runner.invoke(cli.app, ["doctor", "--json"] if as_json else ["doctor"])

    assert result.exit_code == 0, result.output
    path = os.path.abspath("/fake/bin/ollama")
    if as_json:
        assert json.loads(result.output)["semantic_index"] == {
            "name": "ollama", "found": True, "path": path,
        }
    else:
        lines = {line.split()[0]: line for line in result.output.splitlines() if line.startswith("  ")}
        assert lines["ollama"].split() == ["ollama", "found", path]
        assert "Semantic index" in result.output


def test_doctor_exits_zero_when_nothing_is_installed(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda *a, **k: None)

    result = runner.invoke(cli.app, ["doctor", "--json"])

    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert report["git"] == {"name": "git", "found": False, "path": None}
    assert not any(item["found"] for item in report["agents"] + report["scanners"])
    assert report["semantic_index"]["found"] is False


def test_doctor_covers_every_executable_the_scanners_look_up():
    scanner_dir = Path(cli.__file__).parent / "static_analysis"
    looked_up = {
        name
        for source in scanner_dir.glob("*_scanner.py")
        for name in re.findall(r'shutil\.which\("([^"]+)"\)', source.read_text(encoding="utf-8"))
    }
    listed = {name for _, executables, _ in cli._DOCTOR_SCANNERS for name in executables}
    assert listed == looked_up
