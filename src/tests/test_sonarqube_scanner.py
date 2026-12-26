import os
from unittest.mock import MagicMock, patch

from aletheore.static_analysis.sonarqube_scanner import _fetch_issues, check_sonarqube


def _mock_run(returncode: int = 0) -> MagicMock:
    result = MagicMock()
    result.returncode = returncode
    result.stdout = ""
    result.stderr = ""
    return result


def test_check_sonarqube_is_opt_in_and_silent_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("SONARQUBE_HOST_URL", raising=False)

    result = check_sonarqube(tmp_path)

    assert result["checked"] is False
    assert "SONARQUBE_HOST_URL" in result["reason"]


def test_check_sonarqube_reports_scanner_not_installed(tmp_path):
    with patch("aletheore.static_analysis.sonarqube_scanner.shutil.which", return_value=None):
        result = check_sonarqube(tmp_path, host_url="http://localhost:9000")

    assert result["checked"] is False
    assert "sonar-scanner CLI not installed" in result["reason"]


def test_check_sonarqube_resolves_which_to_an_absolute_path(tmp_path):
    # Real gap found by an independent Strix pentest pass (2026-10-15):
    # shutil.which() can return a path relative to a relative PATH entry,
    # and the subprocess below switches cwd to repo_path - a scanned
    # (untrusted) repo could shadow a bare relative name with its own
    # same-named executable and have it run with this process's privileges.
    with patch("aletheore.static_analysis.sonarqube_scanner.shutil.which", return_value="relative/sonar-scanner"), \
         patch("aletheore.static_analysis.sonarqube_scanner.subprocess.run", return_value=_mock_run(0)) as mock_run:
        check_sonarqube(tmp_path, host_url="http://localhost:9000")

    called_cmd = mock_run.call_args[0][0]
    assert os.path.isabs(called_cmd[0])
    assert called_cmd[0] != "relative/sonar-scanner"


def test_fetch_issues_url_encodes_a_project_key_containing_reserved_characters():
    # Real gap found via audit: project_key defaults to the scanned
    # directory's own name (_project_key), not something guaranteed
    # URL-safe - a raw `&` previously created a second, attacker-steered
    # componentKeys parameter instead of being treated as part of the
    # project key's value.
    with patch("aletheore.static_analysis.sonarqube_scanner._api_get", return_value={"issues": []}) as mock_get:
        _fetch_issues("http://localhost:9000", "proj&componentKeys=other-project", "token")

    called_path = mock_get.call_args[0][1]
    assert "componentKeys=proj%26componentKeys%3Dother-project" in called_path
    assert called_path.count("componentKeys=") == 1


def test_check_sonarqube_full_happy_path(tmp_path, monkeypatch):
    monkeypatch.setenv("SONARQUBE_PROJECT_KEY", "myproj")
    # Real shape confirmed live tonight against an actual local SonarQube
    # Community Edition server (Docker), a real project scan, and a real
    # generated user token - not assumed from API docs.
    scannerwork = tmp_path / ".scannerwork"
    scannerwork.mkdir()
    (scannerwork / "report-task.txt").write_text("ceTaskId=AB123\nceTaskUrl=http://x\n")

    with patch("aletheore.static_analysis.sonarqube_scanner.shutil.which", return_value="/usr/bin/sonar-scanner"), \
         patch("aletheore.static_analysis.sonarqube_scanner.subprocess.run", return_value=_mock_run(0)), \
         patch(
             "aletheore.static_analysis.sonarqube_scanner._api_get",
             side_effect=[
                 {"task": {"status": "SUCCESS"}},
                 {
                     "issues": [
                         {
                             "rule": "python:S3776",
                             "severity": "CRITICAL",
                             "type": "CODE_SMELL",
                             "component": "myproj:src/app.py",
                             "line": 41,
                             "message": "Refactor this function.",
                         }
                     ],
                     "paging": {"total": 1},
                 },
             ],
         ):
        result = check_sonarqube(tmp_path, host_url="http://localhost:9000")

    assert result["checked"] is True
    assert result["findings"] == [
        {
            "tool": "sonarqube",
            "rule_id": "python:S3776",
            "severity": "critical",
            "type": "code_smell",
            "path": "src/app.py",
            "line": 41,
            "message": "Refactor this function.",
        }
    ]


def test_check_sonarqube_reports_scanner_failure(tmp_path):
    with patch("aletheore.static_analysis.sonarqube_scanner.shutil.which", return_value="/usr/bin/sonar-scanner"), \
         patch("aletheore.static_analysis.sonarqube_scanner.subprocess.run", return_value=_mock_run(1)):
        result = check_sonarqube(tmp_path, host_url="http://localhost:9000")

    assert result["checked"] is False


def test_check_sonarqube_handles_invalid_json_null_fields_and_urlencodes_task_id(tmp_path):
    import json

    report = tmp_path / ".scannerwork" / "report-task.txt"
    report.parent.mkdir(parents=True)
    report.write_text("ceTaskId=abc&extra=1\nprojectKey=myproj\n")

    with patch("aletheore.static_analysis.sonarqube_scanner.shutil.which", return_value="/usr/bin/sonar-scanner"), \
         patch("aletheore.static_analysis.sonarqube_scanner.subprocess.run", return_value=_mock_run(0)), \
         patch(
             "aletheore.static_analysis.sonarqube_scanner._api_get",
             side_effect=json.JSONDecodeError("Expecting value", "<html>", 0),
         ):
        result = check_sonarqube(tmp_path, host_url="http://localhost:9000")
    assert result["checked"] is False

    seen_paths = []

    def fake_get(_host, path, _token, timeout):
        seen_paths.append(path)
        if path.startswith("/api/ce/task"):
            return {"task": {"status": "SUCCESS"}}
        return {"issues": [{"rule": "r1", "component": None, "line": None, "message": None}], "paging": None}

    with patch("aletheore.static_analysis.sonarqube_scanner.shutil.which", return_value="/usr/bin/sonar-scanner"), \
         patch("aletheore.static_analysis.sonarqube_scanner.subprocess.run", return_value=_mock_run(0)), \
         patch("aletheore.static_analysis.sonarqube_scanner._api_get", side_effect=fake_get):
        result = check_sonarqube(tmp_path, host_url="http://localhost:9000")

    assert seen_paths[0] == "/api/ce/task?id=abc%26extra%3D1"
    assert result["checked"] is True
    assert result["findings"][0]["path"] == ""
