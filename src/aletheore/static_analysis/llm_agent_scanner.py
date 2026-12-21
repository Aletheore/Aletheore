"""LLM and agent app scanner.

Follows model output and agent tool arguments into shells, interpreters,
SQL, raw HTML and file paths, and flags agents configured to run
model-written code on the host. Python only for now; see
docs/llm-agent-scanner.md for the scope, what each rule claims and the
measured precision.

Standalone on purpose: it returns the same {"checked", "reason",
"findings"} shape as the other check_* scanners in this package, so wiring
it into _SCANNERS in static_analysis/__init__.py is a one-line change, but
that file is not touched here. Run it on its own with:

    python -m aletheore.static_analysis.llm_agent_scanner PATH [--json] [--hints] [--include-tests]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from aletheore.static_analysis._exclusions import excluded_dir_names
from aletheore.static_analysis.llm_agent_python import (
    RawFinding,
    _is_test_path,
    analyze_python_repo,
)

TOOL_NAME = "llm_agent"

RULES: dict[str, dict[str, str]] = {
    "llm-output-to-shell": {
        "severity": "critical",
        "title": "Model-chosen command runs in a shell or as a program",
    },
    "llm-output-to-code-exec": {
        "severity": "critical",
        "title": "Model-written code runs with eval/exec",
    },
    "llm-output-to-sql": {
        "severity": "major",
        "title": "Model-written text is run as SQL",
    },
    "llm-output-to-html": {
        "severity": "major",
        "title": "Model-written text is rendered as raw HTML or a template",
    },
    "llm-output-to-file-write": {
        "severity": "major",
        "title": "Model-chosen path is written or deleted",
    },
    "agent-unsandboxed-code-execution": {
        "severity": "major",
        "title": "Agent is configured to run model-written code on the host",
    },
    # Hints: true flows whose impact depends on context we can't see.
    "llm-output-to-command-args": {
        "severity": "minor",
        "title": "Model-chosen arguments are passed to a fixed program",
    },
    "llm-output-to-url": {
        "severity": "minor",
        "title": "Model-chosen URL is fetched",
    },
}

_MAX_FILE_BYTES = 1_000_000
# A committed virtualenv holds the frameworks' own source (langchain's
# ShellTool, ...), not the app's.
_VENDORED_DIRS = frozenset({"site-packages", "dist-packages", "env", "virtualenv", "third_party", "vendor"})


def _origin_text(finding: RawFinding) -> str:
    parts = []
    for origin in finding.origins[:3]:
        if origin.kind == "model":
            parts.append(f"model output from {origin.detail} (line {origin.line})")
        else:
            parts.append(f"tool argument {origin.detail}")
    return "; ".join(parts)


def _message(finding: RawFinding) -> str:
    title = RULES[finding.rule_id]["title"]
    if finding.rule_id == "agent-unsandboxed-code-execution":
        return f"{title}: {finding.sink}."
    return f"{title}: {_origin_text(finding)} reaches {finding.sink} with no check in between."


def _to_finding(finding: RawFinding, rel_path: str) -> dict:
    out = {
        "tool": TOOL_NAME,
        "rule_id": finding.rule_id,
        "severity": RULES[finding.rule_id]["severity"],
        "type": "vulnerability",
        "path": rel_path,
        "line": finding.line,
        "message": _message(finding),
        "confidence": finding.confidence,
        "sink": finding.sink,
        "function": finding.function,
        "sources": [
            {"kind": o.kind, "line": o.line, "detail": o.detail} for o in finding.origins
        ],
    }
    if finding.via:
        out["via_lines"] = sorted(set(finding.via))
    return out


def iter_python_files(repo_path: Path, include_tests: bool = False):
    excluded = set(excluded_dir_names(repo_path))
    for root, dirs, files in os.walk(repo_path):
        dirs[:] = [d for d in dirs if d not in excluded and d not in _VENDORED_DIRS and not d.startswith(".")]
        for name in files:
            if not name.endswith(".py"):
                continue
            path = Path(root) / name
            rel = path.relative_to(repo_path).as_posix()
            if not include_tests and _is_test_path(rel):
                continue
            yield path, rel


def scan_repo(repo_path: Path, include_hints: bool = True, include_tests: bool = False) -> list[dict]:
    files: list[tuple[str, str]] = []
    for path, rel in iter_python_files(repo_path, include_tests=include_tests):
        try:
            if path.stat().st_size > _MAX_FILE_BYTES:
                continue
            files.append((rel, path.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            continue
    findings: list[dict] = []
    for rel, raws in sorted(analyze_python_repo(files).items()):
        for raw in raws:
            if raw.confidence == "hint" and not include_hints:
                continue
            findings.append(_to_finding(raw, rel))
    return findings


def check_llm_agent(repo_path: Path, include_hints: bool = True) -> dict:
    """Same result shape as the other scanners in this package."""
    repo_path = Path(repo_path)
    try:
        findings = scan_repo(repo_path, include_hints=include_hints)
    except Exception as exc:  # noqa: BLE001 - one bad file must not abort a scan
        return {"checked": False, "reason": f"llm_agent scanner failed: {type(exc).__name__}: {exc}", "findings": []}
    from aletheore.static_analysis._exclusions import filter_findings

    return {"checked": True, "reason": None, "findings": filter_findings(findings, repo_path)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m aletheore.static_analysis.llm_agent_scanner", description=__doc__.split("\n\n")[0])
    parser.add_argument("path", type=Path)
    parser.add_argument("--json", action="store_true", help="print findings as JSON")
    parser.add_argument("--hints", action="store_true", help="include low-confidence hints")
    parser.add_argument("--include-tests", action="store_true", help="scan test files too")
    args = parser.parse_args(argv)
    if not args.path.is_dir():
        parser.error(f"{args.path} is not a directory")
    findings = scan_repo(args.path, include_hints=args.hints, include_tests=args.include_tests)
    if args.json:
        json.dump(findings, sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 0
    for f in findings:
        tag = "" if f["confidence"] == "high" else " [hint]"
        print(f"{f['path']}:{f['line']}: {f['rule_id']}{tag}: {f['message']}")
    print(f"{len(findings)} finding(s)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
