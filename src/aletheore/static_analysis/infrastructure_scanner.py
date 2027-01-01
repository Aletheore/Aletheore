"""Optional, local-only infrastructure policy scan normalized as Aletheore findings."""
from __future__ import annotations

import json
import os
import shutil
import subprocess  # nosec B404 B603 - fixed argv built by Aletheore, no shell
import tempfile
import time
from pathlib import Path

from aletheore.static_analysis._exclusions import count_real_files, excluded_dir_names, filter_findings

BASE_TIMEOUT_SECONDS = 120
PER_FILE_TIMEOUT_SECONDS = 0.1
MAX_TIMEOUT_SECONDS = 1800
MAX_REPORT_BYTES = 64 * 1024 * 1024
MAX_FINDINGS = 50_000


# The open-source policy engine reports no severity, so every finding would read "minor". These check ids are the
# ones whose failure is an exposure, a credential or a privilege boundary rather than a hygiene gap; they get a
# severity of their own. Everything else keeps "minor". Ids come from the engine's own catalog (CKV_*).
_CRITICAL_CHECKS = frozenset({
    "CKV_AWS_41", "CKV_AWS_45", "CKV_AWS_46",                      # hard-coded keys and secrets
    "CKV_AWS_24", "CKV_AWS_25", "CKV_AWS_17", "CKV_AWS_20", "CKV_AWS_38",   # world-open SSH/RDP, public RDS, public-read S3, open EKS API
    "CKV_ALI_1", "CKV_ALI_9", "CKV_AZURE_59", "CKV_AZURE_190", "CKV2_AZURE_47",
    "CKV_GCP_28", "CKV_GCP_15", "CKV_GCP_60", "CKV_OCI_10",       # public buckets and databases on other clouds
    "CKV_K8S_16",                                                  # privileged container
})
_MAJOR_CHECKS = frozenset({
    "CKV_AWS_16", "CKV_AWS_3", "CKV_AWS_5", "CKV_AWS_44", "CKV_AWS_96", "CKV_AWS_58", "CKV2_AWS_2",    # data not encrypted at rest
    "CKV_AWS_286", "CKV_AWS_355", "CKV_AWS_356", "CKV_AWS_39", "CKV_AWS_130", "CKV_AWS_260",
    "CKV2_AWS_6", "CKV_AWS_53", "CKV_AWS_54", "CKV_AWS_55", "CKV_AWS_56",                 # IAM wildcards, public endpoints, S3 public access block
    "CKV_AZURE_113", "CKV_AZURE_53", "CKV_AZURE_68", "CKV_AZURE_189", "CKV_AZURE_149",
    "CKV_AZURE_52", "CKV_AZURE_54", "CKV_AZURE_15", "CKV_AZURE_44", "CKV_AZURE_147",
    "CKV_GCP_18", "CKV_GCP_40", "CKV_GCP_114",
    "CKV_K8S_17", "CKV_K8S_18", "CKV_K8S_19", "CKV_K8S_20", "CKV_K8S_23", "CKV_K8S_25", "CKV_K8S_49", "CKV2_K8S_5",
    "CKV_DOCKER_8",
})


def _severity(row: dict) -> str:
    raw = str(row.get("severity") or "UNKNOWN").upper()
    mapped = {"BLOCKER": "blocker", "CRITICAL": "critical", "HIGH": "major", "MEDIUM": "major",
              "LOW": "minor", "INFO": "info"}.get(raw)
    if mapped is not None:
        return mapped
    check_id = str(row.get("check_id") or "")
    return "critical" if check_id in _CRITICAL_CHECKS else "major" if check_id in _MAJOR_CHECKS else "minor"


def _timeout(repo: Path) -> int:
    return min(MAX_TIMEOUT_SECONDS, BASE_TIMEOUT_SECONDS + int(count_real_files(repo) * PER_FILE_TIMEOUT_SECONDS))


def _finding_path(row: dict, repo: Path) -> str | None:
    repo_resolved = repo.resolve()
    for field in ("file_abs_path", "file_path", "repo_file_path"):
        value = row.get(field)
        if not isinstance(value, str) or not value:
            continue
        path = Path(value)
        if field == "file_abs_path":
            # file_abs_path is always an OS path, never Checkov's `/main.tf` convention.
            if not path.is_absolute():
                continue
            try:
                return path.resolve().relative_to(repo_resolved).as_posix()
            except (ValueError, OSError):
                return None
        candidates = [path] if path.is_absolute() else []
        # Checkov commonly renders its repo-relative file_path with a leading
        # slash (e.g. /main.tf), so try that interpretation after containment.
        # On Windows "/main.tf" is not absolute (no drive), and joining it onto
        # the repo would jump to the drive root, so always strip the slash.
        if not (path.is_absolute() and path.exists()):
            candidates.append(repo / value.lstrip("/\\"))
        for candidate in candidates:
            try:
                return candidate.resolve().relative_to(repo_resolved).as_posix()
            except (ValueError, OSError):
                continue
    return None


def _reports(document: object) -> list[dict]:
    if isinstance(document, dict):
        return [document]
    if isinstance(document, list):
        return [report for report in document if isinstance(report, dict)]
    return []


def _check_checkov(repo_path: Path, timeout: int | None = None) -> dict:
    binary = shutil.which("checkov")
    if binary is None:
        return {"checked": False, "reason": "infrastructure scanner not installed", "findings": []}
    binary = os.path.abspath(binary)
    repo_path = repo_path.resolve()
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
        failed = (results.get("failed_checks") or []) if isinstance(results, dict) else []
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
            severity = _severity(row)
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


def check_infrastructure(repo_path: Path, timeout: int | None = None) -> dict:
    """Run the opt-in local IaC policy engines and report each unavailable tool."""
    from aletheore.static_analysis.prowler_scanner import check_prowler_iac

    budget = timeout if timeout is not None else _timeout(repo_path)
    deadline = time.monotonic() + max(1, budget)
    checkov_result = _check_checkov(repo_path, max(1, int(deadline - time.monotonic())))
    prowler_remaining = int(deadline - time.monotonic())
    if prowler_remaining > 10:
        # The adapter reserves ten seconds for subprocess startup/cleanup;
        # both engines share one repository-scaled wall-clock budget.
        prowler_result = check_prowler_iac(repo_path, prowler_remaining - 10)
    else:
        prowler_result = {
            "checked": False,
            "reason": "shared infrastructure scan time budget exhausted",
            "findings": [],
        }
    results = [("Checkov", checkov_result), ("Prowler IaC", prowler_result)]
    available = [result for _name, result in results if result.get("checked")]
    skipped = [f"{name}: {result.get('reason') or 'not available'}" for name, result in results if not result.get("checked")]
    if not available:
        return {
            "checked": False,
            "reason": "; ".join(skipped) or "no local IaC scanner is available",
            "findings": [],
        }
    findings = [finding for result in available for finding in result.get("findings", [])]
    return {
        "checked": True,
        "reason": None,
        "findings": filter_findings(findings, repo_path),
        "tools_skipped": skipped,
    }
