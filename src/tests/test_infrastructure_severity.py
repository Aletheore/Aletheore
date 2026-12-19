import json
import subprocess
from types import SimpleNamespace
from pathlib import Path

from aletheore.static_analysis import infrastructure_scanner as scanner
from aletheore.static_analysis import prowler_scanner


def test_a_failed_exposure_or_secret_check_is_not_minor():
    assert scanner._severity({"check_id": "CKV_AWS_41", "severity": None}) == "critical"
    assert scanner._severity({"check_id": "CKV_K8S_16"}) == "critical"
    assert scanner._severity({"check_id": "CKV_AWS_96", "severity": None}) == "major"
    assert scanner._severity({"check_id": "CKV_AWS_18", "severity": None}) == "minor"
    assert scanner._severity({"check_id": "CKV_UNKNOWN_1"}) == "minor"


def test_a_severity_the_engine_reports_wins_over_the_curated_map():
    assert scanner._severity({"check_id": "CKV_AWS_41", "severity": "LOW"}) == "minor"
    assert scanner._severity({"check_id": "CKV_AWS_18", "severity": "HIGH"}) == "major"


def test_findings_carry_the_curated_severity(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.tf").write_text("resource \"x\" \"y\" {}\n")
    report = {"results": {"failed_checks": [
        {"check_id": "CKV_AWS_41", "check_name": "no hard coded keys", "file_path": "/main.tf", "file_line_range": [1, 3], "severity": None},
        {"check_id": "CKV_AWS_18", "check_name": "access logging", "file_path": "/main.tf", "file_line_range": [1, 3], "severity": None}]}}
    def fake_run(command, **kwargs):  # no shell script: a #!/bin/sh stub cannot run on Windows
        out = Path(command[command.index("--output-file-path") + 1])
        (out / "results_json.json").write_text(json.dumps(report), encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(scanner.shutil, "which", lambda name: str(tmp_path / "checkov"))
    monkeypatch.setattr(prowler_scanner, "shutil", SimpleNamespace(which=lambda name: None))
    monkeypatch.setattr(scanner.subprocess, "run", fake_run)
    result = scanner.check_infrastructure(repo)
    assert result["checked"] is True
    assert {f["rule_id"]: f["severity"] for f in result["findings"]} == {"CKV_AWS_41": "critical", "CKV_AWS_18": "minor"}
    assert result["tools_skipped"] == ["Prowler IaC: Prowler is not installed"]


def test_a_leading_slash_report_path_resolves_inside_the_repo(tmp_path):
    # Checkov writes /main.tf; on Windows that is not absolute, so it must not be joined onto the drive root.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.tf").write_text("x\n")
    assert scanner._finding_path({"file_path": "/main.tf"}, repo) == "main.tf"
    assert scanner._finding_path({"file_path": "\\main.tf"}, repo) == "main.tf"
    assert scanner._finding_path({"file_path": "mod/main.tf"}, repo) == "mod/main.tf"
    assert scanner._finding_path({"file_path": "../outside.tf"}, repo) is None
