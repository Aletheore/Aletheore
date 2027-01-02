"""Shared per-file cache adapter for Aletheore-owned source scanners."""

from __future__ import annotations

from pathlib import Path
from typing import Callable


def cached_findings(
    repo_path: Path,
    *,
    kind: str,
    module_file: str,
    jobs: list[tuple[Path, str]],
    analyze: Callable[[Path, str], tuple[list[dict], str | None]],
    failure_label: str,
    dependency_files: tuple[str, ...] = (),
) -> dict:
    """Return findings and skips for file jobs, reusing unchanged results.

    The cached value is only one file's findings and parse/skip reason. The
    scanner module, this adapter, the shared source enumerator and safe file
    reader all contribute to the cache version. Tree-sitter grammar versions
    are included because most native scanners parse source with those grammars.
    """
    from aletheore.file_cache import cached_per_file, code_version

    repo = Path(repo_path).resolve()
    dependency_root = Path(__file__).parents[1]
    per_file = cached_per_file(
        repo,
        kind,
        code_version(
            module_file,
            __file__,
            *dependency_files,
            str(dependency_root / "safe_io.py"),
            str(dependency_root / "scanner" / "graph.py"),
            parses=True,
        ),
        jobs,
        lambda missing: _compute(missing, analyze, failure_label),
    )

    findings: list[dict] = []
    skipped: list[str] = []
    for (_path, relative), result in zip(jobs, per_file):
        if not isinstance(result, dict):
            skipped.append(f"{relative}: cached {failure_label} result was malformed")
            continue
        file_findings = result.get("findings")
        if isinstance(file_findings, list):
            findings.extend(item for item in file_findings if isinstance(item, dict))
        else:
            skipped.append(f"{relative}: cached {failure_label} findings were malformed")
        reason = result.get("skip")
        if isinstance(reason, str) and reason:
            skipped.append(f"{relative}: {reason}")
    return {"checked": True, "reason": None, "findings": findings, "tools_skipped": skipped}


def _compute(
    jobs: list[tuple[Path, str]],
    analyze: Callable[[Path, str], tuple[list[dict], str | None]],
    failure_label: str,
) -> list[dict]:
    results = []
    for path, relative in jobs:
        try:
            findings, reason = analyze(path, relative)
            if not isinstance(findings, list):
                findings, reason = [], "scanner returned malformed findings"
            if reason is not None and not isinstance(reason, str):
                reason = "scanner returned a malformed skip reason"
        except Exception as exc:  # hostile source must not abort the complete scan
            findings = []
            reason = f"{failure_label} analysis failed ({type(exc).__name__})"
        results.append({"findings": findings, "skip": reason})
    return results
