"""Optional, local-only Prowler IaC scan normalized from SARIF findings.

This adapter deliberately invokes only Prowler's ``iac`` provider. It never
uses a cloud provider or its credential chain, and writes reports only to a
temporary directory.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess  # nosec B404 B603 - fixed argv, shell=False
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlparse

from aletheore.subprocess_utils import command_argv
from aletheore.static_analysis._exclusions import count_real_files, filter_findings

BASE_TIMEOUT_SECONDS = 120
PER_FILE_TIMEOUT_SECONDS = 0.1
MAX_TIMEOUT_SECONDS = 1800
MAX_REPORT_BYTES = 64 * 1024 * 1024
MAX_FINDINGS = 50_000


def _timeout(repo_path: Path) -> int:
    return min(MAX_TIMEOUT_SECONDS, BASE_TIMEOUT_SECONDS + int(count_real_files(repo_path) * PER_FILE_TIMEOUT_SECONDS))


def _severity(result: dict, rules: dict[str, dict]) -> str:
    rule = rules.get(str(result.get("ruleId") or ""), {})
    properties = rule.get("properties") if isinstance(rule.get("properties"), dict) else {}
    raw_score = properties.get("security-severity")
    try:
        score = float(raw_score)
    except (TypeError, ValueError):
        score = None
    if score is not None:
        if score >= 9:
            return "critical"
        if score >= 7:
            return "major"
        if score >= 4:
            return "minor"
        return "info"
    level = str(result.get("level") or "").lower()
    return {"error": "major", "warning": "minor", "note": "info", "none": "info"}.get(level, "minor")


def _finding_path(uri: object, repo_path: Path) -> str | None:
    if not isinstance(uri, str) or not uri.strip():
        return None
    parsed = urlparse(uri)
    windows_path = len(uri) >= 3 and uri[1] == ":" and uri[2] in ("/", "\\")
    if os.name == "nt" and windows_path:
        parsed = urlparse("")
    elif os.name == "nt" and parsed.scheme == "file" and len(parsed.path) >= 3 and parsed.path[2] == ":":
        parsed = parsed._replace(path=parsed.path[1:])
    if parsed.scheme and parsed.scheme != "file":
        return None
    value = unquote(parsed.path) if parsed.scheme == "file" else unquote(uri)
    path = Path(value)
    candidates = [path] if path.is_absolute() else [repo_path / value.lstrip("/\\")]
    for candidate in candidates:
        try:
            return candidate.resolve().relative_to(repo_path.resolve()).as_posix()
        except (OSError, ValueError):
            continue
    return None


def _parse_sarif(document: object, repo_path: Path) -> list[dict]:
    if not isinstance(document, dict) or not isinstance(document.get("runs"), list):
        raise ValueError("report has no SARIF runs array")
    findings: list[dict] = []
    for run in document["runs"]:
        if not isinstance(run, dict):
            continue
        tool = run.get("tool") if isinstance(run.get("tool"), dict) else {}
        driver = tool.get("driver") if isinstance(tool.get("driver"), dict) else {}
        rules_value = driver.get("rules")
        rules = {
            str(rule.get("id")): rule
            for rule in rules_value if isinstance(rule, dict) and rule.get("id") is not None
        } if isinstance(rules_value, list) else {}
        results = run.get("results")
        if not isinstance(results, list):
            continue
        for result in results:
            if not isinstance(result, dict):
                continue
            rule_id = str(result.get("ruleId") or "unknown")
            locations = result.get("locations")
            if not isinstance(locations, list):
                continue
            for location in locations:
                if not isinstance(location, dict):
                    continue
                physical = location.get("physicalLocation")
                if not isinstance(physical, dict):
                    continue
                artifact = physical.get("artifactLocation")
                uri = artifact.get("uri") if isinstance(artifact, dict) else None
                path = _finding_path(uri, repo_path)
                if path is None:
                    continue
                region = physical.get("region")
                start_line = region.get("startLine") if isinstance(region, dict) else None
                line = start_line if isinstance(start_line, int) and start_line > 0 else 1
                title_value = rules.get(rule_id, {}).get("shortDescription")
                title = title_value.get("text") if isinstance(title_value, dict) else None
                # Provider messages may include the scanned value (for example,
                # a secret finding). Keep user-facing text to the rule title.
                detail = str(title or rule_id).strip()[:2000]
                findings.append({
                    "tool": "prowler_iac", "rule_id": rule_id,
                    "severity": _severity(result, rules), "type": "vulnerability",
                    "path": path, "line": line, "message": detail,
                })
                if len(findings) >= MAX_FINDINGS:
                    return findings
    return findings


def check_prowler_iac(repo_path: Path, timeout: int | None = None) -> dict:
    """Run Prowler's credential-free IaC provider as an explicit opt-in check."""
    prowler = shutil.which("prowler")
    if prowler is None:
        return {"checked": False, "reason": "Prowler is not installed", "findings": []}
    if not repo_path.is_dir():
        return {"checked": False, "reason": "repository path is not a directory", "findings": []}
    prowler = os.path.abspath(prowler)
    resolved_timeout = timeout if timeout is not None else _timeout(repo_path)
    with tempfile.TemporaryDirectory(prefix="aletheore-prowler-iac-") as temp:
        output_dir = Path(temp)
        command = [
            prowler, "iac", "--scan-path", str(repo_path.resolve()),
            "--output-formats", "sarif", "--output-directory", str(output_dir),
            "--output-filename", "aletheore-prowler-iac", "--no-banner",
        ]
        try:
            result = subprocess.run(  # nosec B603 - fixed subcommand and argv list, shell=False
                command_argv(*command, cwd=output_dir), capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=resolved_timeout + 10,
                cwd=output_dir,
            )
        except subprocess.TimeoutExpired:
            return {"checked": False, "reason": f"Prowler IaC scan timed out after {resolved_timeout}s", "findings": []}
        except OSError as exc:
            return {"checked": False, "reason": f"Prowler IaC scan failed to run: {exc}", "findings": []}
        # Prowler uses exit code 3 to indicate that checks ran and failed.
        if result.returncode not in (0, 3):
            detail = (result.stderr or result.stdout)[-500:]
            return {"checked": False, "reason": f"Prowler IaC scan exited with code {result.returncode}: {detail}", "findings": []}
        report_path = output_dir / "aletheore-prowler-iac.sarif"
        if not report_path.is_file():
            candidates = list(output_dir.glob("*.sarif"))
            report_path = candidates[0] if len(candidates) == 1 else report_path
        try:
            if not report_path.is_file():
                raise ValueError("SARIF report was not created")
            with report_path.open("rb") as source:
                report_bytes = source.read(MAX_REPORT_BYTES + 1)
            if len(report_bytes) > MAX_REPORT_BYTES:
                raise ValueError("SARIF report exceeded 64 MiB")
            document = json.loads(report_bytes.decode("utf-8"))
            findings = _parse_sarif(document, repo_path)
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
            return {"checked": False, "reason": f"Prowler IaC report could not be read: {exc}", "findings": []}
    return {"checked": True, "reason": None, "findings": filter_findings(findings, repo_path)}
