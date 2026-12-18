import json
import os
import stat

from aletheore.static_analysis import infrastructure_scanner as scanner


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
    fake = tmp_path / "bin" / "checkov"
    fake.parent.mkdir()
    fake.write_text("#!/bin/sh\nwhile [ $# -gt 0 ]; do case $1 in --output-file-path) shift; d=$1;; esac; shift; done\n"
                    f"printf '%s' '{json.dumps(report)}' > \"$d/results_json.json\"\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{fake.parent}{os.pathsep}{os.environ['PATH']}")
    result = scanner.check_infrastructure(repo)
    assert result["checked"] is True
    assert {f["rule_id"]: f["severity"] for f in result["findings"]} == {"CKV_AWS_41": "critical", "CKV_AWS_18": "minor"}
