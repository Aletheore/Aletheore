"""Run an optional, bounded HTTP template scan for an explicitly supplied URL.

The binary and templates are operator-installed. The adapter never performs
target discovery, sends credentials, follows redirects, enables fuzz/code
templates, or calls an out-of-band interaction service.
"""

from __future__ import annotations

import shutil
# The subprocess call below uses a fixed argument vector and shell=False.
import subprocess  # nosec B404 B603
import tempfile
from pathlib import Path

from aletheore.nuclei_import import MAX_REPORT_BYTES, _origin, import_nuclei_jsonl
from aletheore.subprocess_utils import command_argv

DEFAULT_SCAN_SECONDS = 90
MAX_SCAN_SECONDS = 300


def run_dynamic_template_scan(base_url: str, *, timeout: int = DEFAULT_SCAN_SECONDS) -> dict:
    """Run HTTP-only checks on one explicit base URL and normalize the report."""
    _origin(base_url)
    if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= MAX_SCAN_SECONDS:
        raise ValueError(f"timeout must be an integer from 1 to {MAX_SCAN_SECONDS} seconds")
    executable = shutil.which("nuclei")
    if executable is None:
        return {"checked": False, "reason": "optional template scanner is not installed", "findings": []}

    with tempfile.TemporaryDirectory(prefix="aletheore-dynamic-templates-") as temp:
        workdir = Path(temp)
        config = workdir / "empty-config.yaml"
        report = workdir / "findings.jsonl"
        config.write_text("{}\n", encoding="utf-8")
        command = [
            executable,
            "-target", base_url,
            "-type", "http",
            "-exclude-tags", "dos,intrusive,fuzz,bruteforce",
            "-rate-limit", "2",
            "-concurrency", "4",
            "-bulk-size", "1",
            "-timeout", "5",
            "-retries", "0",
            "-max-host-error", "5",
            "-disable-redirects",
            "-no-interactsh",
            "-disable-update-check",
            "-omit-raw",
            "-jsonl-export", str(report),
            "-config", str(config),
        ]
        try:
            # The executable and argv shape are fixed; base_url is intentional
            # scan data passed as an argument and is never shell-evaluated.
            completed = subprocess.run(  # nosec B603
                command_argv(*command, cwd=workdir),
                cwd=workdir,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=False,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {"checked": False, "reason": f"template scan timed out after {timeout}s", "findings": []}
        except OSError:
            return {"checked": False, "reason": "template scan could not be started", "findings": []}
        if completed.returncode != 0:
            return {"checked": False, "reason": f"template scan exited with code {completed.returncode}", "findings": []}
        try:
            if not report.is_file():
                raise ValueError("template scan did not create a report")
            if report.stat().st_size > MAX_REPORT_BYTES:
                raise ValueError("template scan report exceeded the size limit")
            normalized = import_nuclei_jsonl(report, base_url)
        except (OSError, ValueError) as exc:
            return {"checked": False, "reason": str(exc), "findings": []}

    summary = normalized["summary"]
    summary["source"] = "bounded HTTP template scan"
    summary.update(checked=True, reason=None)
    return {"checked": True, "reason": None, **normalized}
