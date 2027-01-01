import json
import os
from unittest.mock import MagicMock, patch

from aletheore.static_analysis.gosec_scanner import check_gosec


def _mock_run(returncode: int, stdout: str = "", stderr: str = "") -> MagicMock:
    result = MagicMock()
    result.returncode = returncode
    result.stdout = stdout
    result.stderr = stderr
    return result


def test_check_gosec_is_checked_true_with_no_findings_when_no_go_source(tmp_path):
    # Matches check_vulnerabilities' own "nothing to check" convention: no
    # Go source at all is a real, valid "checked, nothing found" result,
    # not a skip - and never invokes the binary at all.
    with patch("aletheore.static_analysis.gosec_scanner.shutil.which") as mock_which:
        result = check_gosec(tmp_path)

    mock_which.assert_not_called()
    assert result == {"checked": True, "reason": None, "findings": [], "not_applicable": "no Go source files"}


def test_check_gosec_reports_not_installed(tmp_path):
    (tmp_path / "main.go").write_text("package main\n")

    with patch("aletheore.static_analysis.gosec_scanner.shutil.which", return_value=None):
        result = check_gosec(tmp_path)

    assert result == {"checked": False, "reason": "gosec not installed", "findings": []}


def test_check_gosec_emits_and_accepts_json_for_clean_exit(tmp_path):
    (tmp_path / "main.go").write_text("package main\n")
    clean_report = json.dumps({"Issues": []})
    with patch("aletheore.static_analysis.gosec_scanner.shutil.which", return_value="/usr/bin/gosec"), \
         patch("aletheore.static_analysis.gosec_scanner.subprocess.run", return_value=_mock_run(0, stdout=clean_report)) as mock_run:
        result = check_gosec(tmp_path)

    assert result == {"checked": True, "reason": None, "findings": []}
    command = mock_run.call_args.args[0]
    assert "-fmt=json" in command
    assert "-quiet" not in command


def test_check_gosec_resolves_which_to_an_absolute_path(tmp_path):
    # Real gap found by an independent Strix pentest pass (2026-10-15):
    # shutil.which() can return a path relative to a relative PATH entry,
    # and the subprocess below switches cwd to repo_path - a scanned
    # (untrusted) repo could shadow a bare relative name with its own
    # same-named executable and have it run with this process's privileges.
    (tmp_path / "main.go").write_text("package main\n")
    mock_result = _mock_run(0, stdout=json.dumps({"Issues": []}))

    with patch("aletheore.static_analysis.gosec_scanner.shutil.which", return_value="relative/gosec"), \
         patch("aletheore.static_analysis.gosec_scanner.subprocess.run", return_value=mock_result) as mock_run:
        check_gosec(tmp_path)

    called_cmd = mock_run.call_args[0][0]
    assert os.path.isabs(called_cmd[0])
    assert called_cmd[0] != "relative/gosec"


def test_check_gosec_normalizes_a_real_finding_shape(tmp_path):
    (tmp_path / "main.go").write_text("package main\n")
    # Real shape confirmed live tonight - "file" is absolute, "line" is a
    # string.
    payload = {
        "Issues": [
            {
                "severity": "MEDIUM",
                "rule_id": "G204",
                "details": "Subprocess launched with variable",
                "file": str(tmp_path / "main.go"),
                "line": "9",
            }
        ]
    }
    mock_result = _mock_run(1, stdout=json.dumps(payload))

    with patch("aletheore.static_analysis.gosec_scanner.shutil.which", return_value="/usr/bin/gosec"), \
         patch("aletheore.static_analysis.gosec_scanner.subprocess.run", return_value=mock_result):
        result = check_gosec(tmp_path)

    assert result["checked"] is True
    assert result["findings"] == [
        {
            "tool": "gosec",
            "rule_id": "G204",
            "severity": "major",
            "type": "vulnerability",
            "path": "main.go",
            "line": 9,
            "message": "Subprocess launched with variable",
        }
    ]


def test_check_gosec_normalizes_path_to_forward_slashes_even_on_windows(tmp_path, monkeypatch):
    # Real bug found on Windows CI in semgrep_scanner.py's identical
    # pattern, audited into every scanner sharing it: str(Path(...))
    # renders with the OS's native separator - a backslash-joined path on
    # Windows - while every other path in this codebase's evidence uses
    # .as_posix(). Can't be reproduced by just running on this (POSIX)
    # machine - str(PosixPath(...)) already uses forward slashes here - so
    # this simulates Windows' real Path.relative_to() return shape
    # directly (a PureWindowsPath) rather than requiring an actual Windows
    # machine to prove the fix.
    from pathlib import Path, PureWindowsPath

    (tmp_path / "cmd").mkdir()
    (tmp_path / "cmd" / "main.go").write_text("package main\n")
    abs_path = tmp_path / "cmd" / "main.go"
    expected_target = abs_path.resolve()
    windows_relative = PureWindowsPath("cmd", "main.go")
    original_relative_to = Path.relative_to

    def patched_relative_to(self, other):
        if self == expected_target and other == tmp_path.resolve():
            return windows_relative
        return original_relative_to(self, other)

    monkeypatch.setattr(Path, "relative_to", patched_relative_to)

    payload = {
        "Issues": [
            {
                "severity": "MEDIUM",
                "rule_id": "G204",
                "details": "Subprocess launched with variable",
                "file": str(abs_path),
                "line": "9",
            }
        ]
    }
    mock_result = _mock_run(1, stdout=json.dumps(payload))

    with patch("aletheore.static_analysis.gosec_scanner.shutil.which", return_value="/usr/bin/gosec"), \
         patch("aletheore.static_analysis.gosec_scanner.subprocess.run", return_value=mock_result):
        result = check_gosec(tmp_path)

    assert result["findings"][0]["path"] == "cmd/main.go"
    assert "\\" not in result["findings"][0]["path"]


def test_check_gosec_parses_a_multi_line_range(tmp_path):
    # gosec's own "line" field can be a "start-end" range for a multi-line
    # issue - real documented behavior, not hypothetical. The first number
    # is taken as the finding's line.
    (tmp_path / "main.go").write_text("package main\n")
    payload = {"Issues": [{"severity": "LOW", "rule_id": "G101", "details": "d", "file": str(tmp_path / "main.go"), "line": "12-14"}]}
    mock_result = _mock_run(1, stdout=json.dumps(payload))

    with patch("aletheore.static_analysis.gosec_scanner.shutil.which", return_value="/usr/bin/gosec"), \
         patch("aletheore.static_analysis.gosec_scanner.subprocess.run", return_value=mock_result):
        result = check_gosec(tmp_path)

    assert result["findings"][0]["line"] == 12


def test_check_gosec_excludes_ignored_directories(tmp_path):
    (tmp_path / ".claude" / "worktrees").mkdir(parents=True)
    (tmp_path / ".claude" / "worktrees" / "dup.go").write_text("package main\n")
    (tmp_path / "main.go").write_text("package main\n")

    payload = {
        "Issues": [
            {"severity": "LOW", "rule_id": "G101", "details": "d", "file": str(tmp_path / ".claude" / "worktrees" / "dup.go"), "line": "1"},
            {"severity": "LOW", "rule_id": "G101", "details": "d", "file": str(tmp_path / "main.go"), "line": "1"},
        ]
    }
    mock_result = _mock_run(1, stdout=json.dumps(payload))

    with patch("aletheore.static_analysis.gosec_scanner.shutil.which", return_value="/usr/bin/gosec"), \
         patch("aletheore.static_analysis.gosec_scanner.subprocess.run", return_value=mock_result):
        result = check_gosec(tmp_path)

    assert [f["path"] for f in result["findings"]] == ["main.go"]


def test_check_gosec_does_not_report_a_crash_as_a_clean_scan(tmp_path):
    # Exit 1 is also gosec's "issues found" code, so a crash with empty stdout used to be parsed as {} and
    # reported as a clean scan. gosec prints a JSON report on every real run.
    (tmp_path / "main.go").write_text("package main\n")

    for returncode in (0, 1):
        mock_result = _mock_run(returncode, stdout="", stderr="panic: runtime error")

        with patch("aletheore.static_analysis.gosec_scanner.shutil.which", return_value="/usr/bin/gosec"), \
             patch("aletheore.static_analysis.gosec_scanner.subprocess.run", return_value=mock_result):
            result = check_gosec(tmp_path)

        assert result["checked"] is False
        assert result["findings"] == []
        assert "without any output" in result["reason"]
        assert "panic: runtime error" in result["reason"]


def test_check_gosec_rejects_non_object_report_and_handles_malformed_issues(tmp_path):
    (tmp_path / "main.go").write_text("package main\n")

    with patch("aletheore.static_analysis.gosec_scanner.shutil.which", return_value="/usr/bin/gosec"), \
         patch("aletheore.static_analysis.gosec_scanner.subprocess.run", return_value=_mock_run(0, stdout="[]")):
        bad = check_gosec(tmp_path)
    assert bad["checked"] is False
    assert "non-object report" in bad["reason"]

    null_issues = _mock_run(0, stdout=json.dumps({"Issues": None}))
    with patch("aletheore.static_analysis.gosec_scanner.shutil.which", return_value="/usr/bin/gosec"), \
         patch("aletheore.static_analysis.gosec_scanner.subprocess.run", return_value=null_issues):
        res_null = check_gosec(tmp_path)
    assert res_null["checked"] is True
    assert res_null["findings"] == []

    mixed = _mock_run(1, stdout=json.dumps({"Issues": [
        None,
        "bad",
        {"severity": "HIGH", "rule_id": "G101", "details": "d", "file": str(tmp_path / "main.go"), "line": 42},
        {"severity": "LOW", "rule_id": "G102", "details": "d2", "file": "bad\x00path", "line": True},
    ]}))
    with patch("aletheore.static_analysis.gosec_scanner.shutil.which", return_value="/usr/bin/gosec"), \
         patch("aletheore.static_analysis.gosec_scanner.subprocess.run", return_value=mixed):
        res_mixed = check_gosec(tmp_path)
    assert res_mixed["checked"] is True
    assert len(res_mixed["findings"]) == 2
    assert res_mixed["findings"][0]["line"] == 42
    assert res_mixed["findings"][1]["line"] == 0


def test_check_gosec_does_not_call_a_malformed_issue_list_a_clean_scan(tmp_path):
    (tmp_path / "main.go").write_text("package main\n")
    with patch("aletheore.static_analysis.gosec_scanner.shutil.which", return_value="/usr/bin/gosec"), \
         patch("aletheore.static_analysis.gosec_scanner.subprocess.run", return_value=_mock_run(0, stdout='{"Issues": "oops"}')):
        result = check_gosec(tmp_path)
    assert result["checked"] is False
