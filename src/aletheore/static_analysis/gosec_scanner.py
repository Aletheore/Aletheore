import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from aletheore.subprocess_utils import command_argv
from aletheore.static_analysis._exclusions import excluded_dir_names, file_census, filter_findings

# Real bug found by an independent benchmark run the same night: a flat
# 180s (this package's original default) timed out on every real
# full-scan pass against a genuinely monorepo-scale Go repo
# (grafana/grafana) - the same gap already found and fixed for Bearer,
# then Semgrep. gosec's own real bottleneck is likely module/dependency
# graph resolution (it type-checks via go/importer), not raw file count,
# so file count is a weaker proxy here than it is for Semgrep/Bearer -
# no better one is available without more real data, so this uses the
# same conservative base+per-file+ceiling shape rather than leaving the
# flat timeout that's already confirmed insufficient.
GOSEC_BASE_TIMEOUT_SECONDS = 60
GOSEC_PER_FILE_SECONDS = 0.05
GOSEC_MAX_TIMEOUT_SECONDS = 1800

_SEVERITY_MAP = {"HIGH": "critical", "MEDIUM": "major", "LOW": "minor"}

# gosec's own "line" field is a string, and can be a "start-end" range for a
# multi-line issue (confirmed against gosec's own source: fmt.Sprintf("%d-%d",
# ...) for ranges) rather than always a bare integer - real-tested tonight
# only produced a bare "9", but the range shape is documented gosec
# behavior, not a hypothetical. Taking the first number covers both.
_FIRST_INT_RE = re.compile(r"\d+")


def _first_line_number(raw: object) -> int:
    if isinstance(raw, bool) or raw is None:
        return 0
    if isinstance(raw, int):
        return raw if raw >= 0 else 0
    if not isinstance(raw, str):
        return 0
    match = _FIRST_INT_RE.search(raw)
    return int(match.group()) if match else 0


def _scaled_timeout(file_count: int) -> int:
    return min(GOSEC_MAX_TIMEOUT_SECONDS, int(GOSEC_BASE_TIMEOUT_SECONDS + file_count * GOSEC_PER_FILE_SECONDS))


def check_gosec(repo_path: Path, timeout: int | None = None) -> dict:
    # One walk answering both "is there any .go source" and "how many real
    # files total" (for the timeout below) - has_real_file + count_real_files
    # used to be two separate full-tree walks here.
    has_go, file_count = file_census(repo_path, "*.go")
    if not has_go:
        return {"checked": True, "reason": None, "findings": [], "not_applicable": "no Go source files"}

    binary = shutil.which("gosec")
    if binary is None:
        return {"checked": False, "reason": "gosec not installed", "findings": []}
    # Resolve to an absolute path before the subprocess below switches its
    # cwd to repo_path - shutil.which() can return a path relative to a
    # relative PATH entry, which a scanned (untrusted) repo could otherwise
    # shadow with its own same-named executable (Strix security review,
    # 2026-10-15).
    binary = os.path.abspath(binary)

    if timeout is None:
        timeout = _scaled_timeout(file_count)

    # Keep JSON output enabled for clean scans too. gosec's -quiet flag exits
    # successfully without a report when there are no issues, which makes
    # hosted scan consumers mistake a clean run for a skipped scanner.
    cmd = [binary, "-fmt=json"]
    # Real-verified live: repeated -exclude-dir=<bare name> flags correctly
    # keep gosec from ever walking into (not just from reporting on) a
    # nested duplicate tree like .claude/worktrees/<id>/ - unlike bandit's
    # -x, a bare name works here without needing a "./name/*" glob form.
    for name in excluded_dir_names(repo_path):
        cmd.append(f"-exclude-dir={name}")
    cmd.append("./...")

    try:
        # gosec exits non-zero (confirmed live: exit 1) whenever it finds
        # any issue - the JSON on stdout is authoritative for 0/1; any
        # other code is treated as a real failure, not partial output.
        result = subprocess.run(command_argv(*cmd, cwd=repo_path),  # nosec B603 - absolute tool, validated argv; unsupported batch launchers rejected
                                 capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=repo_path)
    except subprocess.TimeoutExpired:
        return {"checked": False, "reason": f"gosec timed out after {timeout}s", "findings": []}
    except OSError as exc:
        return {"checked": False, "reason": f"gosec failed to run: {exc}", "findings": []}

    if result.returncode not in (0, 1):
        return {
            "checked": False,
            "reason": f"gosec exited {result.returncode}: {(result.stderr or result.stdout)[-500:]}",
            "findings": [],
        }

    # With -quiet, gosec 2.x exits zero without JSON for a clean repository.
    # Exit 1 with empty output is still an execution failure (finding reports
    # use JSON even when issues are present).
    if not result.stdout.strip():
        if result.returncode == 0 and not result.stderr.strip():
            return {"checked": True, "reason": None, "findings": []}
        return {
            "checked": False,
            "reason": f"gosec exited {result.returncode} without any output: {(result.stderr or '')[-500:]}",
            "findings": [],
        }

    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        return {
            "checked": False,
            "reason": f"gosec produced unparseable output: {(result.stderr or '')[:300]}",
            "findings": [],
        }

    if not isinstance(payload, dict):
        return {
            "checked": False,
            "reason": f"gosec produced a non-object report: {type(payload).__name__}",
            "findings": [],
        }

    issues = payload.get("Issues")
    if issues is None:
        issues = []
    if not isinstance(issues, list):
        return {"checked": False, "reason": "gosec produced a report whose issue list is not a list", "findings": []}

    findings = []
    for item in issues:
        if not isinstance(item, dict):
            continue
        raw_file = item.get("file", "")
        if not isinstance(raw_file, str):
            raw_file = ""
        # gosec's "file" is an absolute path (confirmed live) - relativize
        # so paths line up with every other tool's `path` field and with
        # the diff-scoping this evidence feeds elsewhere in the pipeline.
        # Real bug found on Windows CI (same pattern, same fix, as
        # semgrep_scanner.py's identical helper): str(Path(...)) renders
        # with the OS's native separator - a backslash-joined path on
        # Windows - while every other path in this codebase's evidence
        # uses .as_posix() specifically so paths are comparable and
        # joinable regardless of the scanning host's OS.
        try:
            rel_path = Path(raw_file).resolve().relative_to(repo_path.resolve()).as_posix()
        except (ValueError, OSError, RuntimeError):
            rel_path = raw_file
        findings.append(
            {
                "tool": "gosec",
                "rule_id": item.get("rule_id", ""),
                "severity": _SEVERITY_MAP.get(item.get("severity", ""), "minor"),
                "type": "vulnerability",
                "path": rel_path,
                "line": _first_line_number(item.get("line", "")),
                "message": (item.get("details") or "").strip(),
            }
        )
    return {"checked": True, "reason": None, "findings": filter_findings(findings, repo_path)}
