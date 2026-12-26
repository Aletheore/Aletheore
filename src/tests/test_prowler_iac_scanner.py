import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

from aletheore.static_analysis import infrastructure_scanner, prowler_scanner


def _sarif(path: str = "infra/main.tf") -> dict:
    return {
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {"rules": [{
                "id": "AWS-0080",
                "shortDescription": {"text": "Storage is not encrypted"},
                "properties": {"security-severity": "8.0"},
            }]}},
            "results": [{
                "ruleId": "AWS-0080", "level": "error",
                "message": {"text": "sensitive-value-that-must-not-escape"},
                "locations": [{"physicalLocation": {
                    "artifactLocation": {"uri": path},
                    "region": {"startLine": 12},
                }}],
            }],
        }],
    }


def test_prowler_iac_parses_sarif_and_accepts_findings_exit_code(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "infra").mkdir(parents=True)
    (repo / "infra" / "main.tf").write_text('resource "x" "y" {}\n' * 12)
    monkeypatch.setattr(prowler_scanner.shutil, "which", lambda name: "/tools/prowler")
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["cwd"] = kwargs["cwd"]
        output = Path(command[command.index("--output-directory") + 1])
        (output / "aletheore-prowler-iac.sarif").write_text(json.dumps(_sarif()), encoding="utf-8")
        return subprocess.CompletedProcess(command, 3, "", "")

    monkeypatch.setattr(prowler_scanner.subprocess, "run", fake_run)
    result = prowler_scanner.check_prowler_iac(repo, timeout=17)

    assert result["checked"] is True
    assert result["findings"] == [{
        "tool": "prowler_iac", "rule_id": "AWS-0080", "severity": "major",
        "type": "vulnerability", "path": "infra/main.tf", "line": 12,
        "message": "Storage is not encrypted",
    }]
    assert captured["command"][1:3] == ["iac", "--scan-path"]
    assert str(repo.resolve()) in captured["command"]
    assert "--push-to-cloud" not in captured["command"]
    assert captured["command"][captured["command"].index("--output-formats") + 1] == "sarif"
    assert captured["cwd"] != repo


def test_prowler_iac_rejects_report_paths_outside_repository(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    document = _sarif(str((tmp_path / "secret.tf").resolve()))

    assert prowler_scanner._parse_sarif(document, repo) == []


def test_prowler_iac_rejects_malformed_report(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.setattr(prowler_scanner.shutil, "which", lambda name: "/tools/prowler")

    def fake_run(command, **kwargs):
        output = Path(command[command.index("--output-directory") + 1])
        (output / "aletheore-prowler-iac.sarif").write_text('{"runs": "bad"}', encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(prowler_scanner.subprocess, "run", fake_run)
    result = prowler_scanner.check_prowler_iac(repo)

    assert result["checked"] is False
    assert "SARIF runs array" in result["reason"]


def test_prowler_iac_reports_timeout(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.setattr(prowler_scanner.shutil, "which", lambda name: "/tools/prowler")
    monkeypatch.setattr(
        prowler_scanner.subprocess, "run",
        lambda *args, **kwargs: (_ for _ in ()).throw(subprocess.TimeoutExpired("prowler", 3)),
    )

    result = prowler_scanner.check_prowler_iac(repo, timeout=3)

    assert result["checked"] is False
    assert result["reason"] == "Prowler IaC scan timed out after 3s"


def test_infrastructure_opt_in_combines_checkov_and_prowler(tmp_path, monkeypatch):
    prowler_finding = {"tool": "prowler_iac", "rule_id": "AWS-0080", "path": "main.tf", "line": 1}
    monkeypatch.setattr(
        infrastructure_scanner, "_check_checkov",
        lambda repo, timeout=None: {"checked": False, "reason": "Checkov is not installed", "findings": []},
    )
    monkeypatch.setattr(
        prowler_scanner, "check_prowler_iac",
        lambda repo, timeout=None: {"checked": True, "reason": None, "findings": [prowler_finding]},
    )

    result = infrastructure_scanner.check_infrastructure(tmp_path)

    assert result["checked"] is True
    assert result["findings"] == [prowler_finding]
    assert result["tools_skipped"] == ["Checkov: Checkov is not installed"]


def test_prowler_iac_bounded_report_read(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.setattr(prowler_scanner.shutil, "which", lambda name: "/tools/prowler")
    monkeypatch.setattr(prowler_scanner, "MAX_REPORT_BYTES", 16)

    def fake_run(command, **kwargs):
        output = Path(command[command.index("--output-directory") + 1])
        (output / "aletheore-prowler-iac.sarif").write_bytes(b" " * 17)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(prowler_scanner.subprocess, "run", fake_run)
    result = prowler_scanner.check_prowler_iac(repo)

    assert result["checked"] is False
    assert "exceeded 64 MiB" in result["reason"]


def test_prowler_iac_skips_cleanly_when_cli_is_not_installed(tmp_path, monkeypatch):
    monkeypatch.setattr(prowler_scanner, "shutil", SimpleNamespace(which=lambda name: None))

    result = prowler_scanner.check_prowler_iac(tmp_path)

    assert result == {"checked": False, "reason": "Prowler is not installed", "findings": []}
