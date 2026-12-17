"""Optional, local-only infrastructure policy scan normalized as Aletheore findings."""
from __future__ import annotations

import json
import os
import shutil
import subprocess  # nosec B404 B603 - fixed argv built by Aletheore, no shell
import tempfile
from pathlib import Path

from aletheore.static_analysis._exclusions import count_real_files, excluded_dir_names, filter_findings

BASE_TIMEOUT_SECONDS = 120
PER_FILE_TIMEOUT_SECONDS = 0.1
MAX_TIMEOUT_SECONDS = 1800
MAX_REPORT_BYTES = 64 * 1024 * 1024
MAX_FINDINGS = 50_000


def _timeout(repo: Path) -> int:
    return min(MAX_TIMEOUT_SECONDS, BASE_TIMEOUT_SECONDS + int(count_real_files(repo) * PER_FILE_TIMEOUT_SECONDS))


def _finding_path(row: dict, repo: Path) -> str | None:
    for value in (row.get("file_abs_path"), row.get("file_path"), row.get("repo_file_path")):
        if not isinstance(value, str) or not value:
            continue
        path = Path(value)
        candidates = [path] if path.is_absolute() else [repo / path]
        # Checkov commonly renders its repo-relative file_path with a leading
        # slash (e.g. /main.tf), so try that interpretation after containment.
        if path.is_absolute():
            candidates.append(repo / value.lstrip("/\\"))
        for candidate in candidates:
            try:
                return candidate.resolve().relative_to(repo.resolve()).as_posix()
            except (ValueError, OSError):
                continue
    return None


def _reports(document: object) -> list[dict]:
    if isinstance(document, dict):
        return [document]
    if isinstance(document, list):
        return [report for report in document if isinstance(report, dict)]
    return []


def check_infrastructure(repo_path: Path, timeout: int | None = None) -> dict:
    binary = shutil.which("checkov")
    if binary is None:
        return {"checked": False, "reason": "infrastructure scanner not installed", "findings": []}
    binary = os.path.abspath(binary)
    resolved_timeout = timeout if timeout is not None else _timeout(repo_path)

    with tempfile.TemporaryDirectory(prefix="aletheore-iac-") as temp:
        temp_path = Path(temp)
        output_dir = temp_path / "report"
        output_dir.mkdir()
        command = [
            binary, "--directory", str(repo_path), "--output", "json", "--output-file-path", str(output_dir),
            "--quiet", "--soft-fail", "--skip-download", "--skip-framework", "secrets", "sca_package",
            "sca_image", "terraform_plan",
        ]
        for name in excluded_dir_names(repo_path):
            command.extend(["--skip-path", f"(^|/){name}(/|$)"])
        try:
            result = subprocess.run(  # nosec B404 B603 - fixed argv built by Aletheore, no shell
                command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=resolved_timeout, cwd=temp_path,
            )
        except subprocess.TimeoutExpired:
            return {"checked": False, "reason": f"infrastructure scan timed out after {resolved_timeout}s", "findings": []}
        except OSError as exc:
            return {"checked": False, "reason": f"infrastructure scan failed to run: {exc}", "findings": []}
        if result.returncode != 0:
            return {
                "checked": False,
                "reason": f"infrastructure scan exited with code {result.returncode}: {(result.stderr or result.stdout)[-500:]}",
                "findings": [],
            }
        report_path = output_dir / "results_json.json"
        try:
            if report_path.is_file():
                if report_path.stat().st_size > MAX_REPORT_BYTES:
                    return {"checked": False, "reason": "infrastructure report exceeded 64 MiB", "findings": []}
                document = json.loads(report_path.read_text(encoding="utf-8"))
            else:
                document = json.loads(result.stdout)
        except (OSError, UnicodeError, json.JSONDecodeError):
            return {
                "checked": False,
                "reason": f"infrastructure scan produced no valid JSON report: {(result.stderr or result.stdout)[-500:]}",
                "findings": [],
            }

    findings = []
    for report in _reports(document):
        results = report.get("results") or {}
        failed = results.get("failed_checks", []) if isinstance(results, dict) else []
        for row in failed:
            if not isinstance(row, dict):
                continue
            path = _finding_path(row, repo_path)
            if path is None:
                continue
            line_range = row.get("file_line_range")
            line = line_range[0] if isinstance(line_range, list) and line_range and isinstance(line_range[0], int) and line_range[0] > 0 else 1
            title = str(row.get("check_name") or row.get("check_id") or "Infrastructure policy check failed")
            resource = row.get("resource")
            message = f"{title}" + (f" (resource: {resource})" if isinstance(resource, str) and resource else "")
            raw_severity = str(row.get("severity") or "UNKNOWN").upper()
            severity = {
                "BLOCKER": "blocker", "CRITICAL": "critical", "HIGH": "major", "MEDIUM": "major",
                "LOW": "minor", "INFO": "info",
            }.get(raw_severity, "minor")
            findings.append({
                "tool": "infrastructure", "rule_id": str(row.get("check_id") or "unknown"),
                "severity": severity, "type": "vulnerability", "path": path, "line": line,
                "message": message[:2000],
            })
            if len(findings) >= MAX_FINDINGS:
                break
        if len(findings) >= MAX_FINDINGS:
            break

    return {"checked": True, "reason": None, "findings": filter_findings(findings, repo_path)}
