"""Measure what a repository's own .aletheore.json hides from the scan.

The config file lives in the scanned tree, so on a pull request its author
controls it. Hiding findings is a legitimate use (vendored code, generated
files), so it is never refused, but it must never be silent: this module turns
the config into numbers, and a warning when the effect is broad.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from aletheore.repo_config import is_ignored
from aletheore.scanner.detect import _iter_source_files
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION

# Checks whose removal blinds the security part of the scan.
SECURITY_CHECKS = ("static_analysis", "secrets_history", "vulnerabilities")
CATCH_ALL_PATTERNS = {"*", "**", "**/*", "/**", ".", "./", "/", "*/", "**/"}
BROAD_SHARE = 0.25


def _pattern_label(patterns: list[str]) -> str:
    # Names the patterns so that swapping one for another is a change, even when the counts stay the same.
    digest = hashlib.sha256("\0".join(sorted(patterns)).encode("utf-8", "replace")).hexdigest()[:8]
    shown = ", ".join(sorted(patterns)[:5])
    return f"patterns: {shown[:200]}; set {digest}"


def _source_files(repo_path: Path) -> list[str]:
    """Repo-relative POSIX paths of the source files the scanner itself would read."""
    return [
        path.relative_to(repo_path).as_posix()
        for path in _iter_source_files(repo_path)
        if path.suffix.lower() in LANGUAGE_BY_EXTENSION
    ]


def describe_suppressions(repo_path: Path, config: dict) -> dict:
    """What `config` hides, as evidence plus human-readable warnings.

    Returns {"ignored_paths": [...], "disabled_checks": [...], "accepted_secrets": n,
    "source_files": n, "ignored_source_files": n, "ignored_share": f, "warnings": [...]}.
    """
    patterns = [p for p in config.get("ignored_paths") or [] if isinstance(p, str)]
    disabled = [c for c in config.get("disabled_checks") or [] if isinstance(c, str)]
    accepted = len(config.get("accepted_secrets") or [])
    result: dict = {
        "ignored_paths": [], "disabled_checks": disabled, "accepted_secrets": accepted,
        "source_files": 0, "ignored_source_files": 0, "ignored_share": 0.0, "warnings": [],
    }
    warnings: list[str] = result["warnings"]
    if patterns:
        sources = _source_files(repo_path)
        result["source_files"] = len(sources)
        ignored_any: set[str] = set()
        for pattern in patterns:
            try:
                matched = {path for path in sources if is_ignored(path, [pattern])}
            except RecursionError:
                # A hostile pattern must cost its measurement, never the scan.
                warnings.append(
                    f".aletheore.json ignored_paths has a pattern too deeply nested to apply; "
                    f"what it hides could not be measured ({_pattern_label([pattern])})"
                )
                continue
            ignored_any |= matched
            result["ignored_paths"].append({"pattern": pattern, "source_files": len(matched)})
        result["ignored_source_files"] = len(ignored_any)
        if sources:
            result["ignored_share"] = round(len(ignored_any) / len(sources), 3)
        catch_all = [p for p in patterns if p.strip() in CATCH_ALL_PATTERNS]
        if catch_all or (sources and result["ignored_share"] >= BROAD_SHARE):
            warnings.append(
                f".aletheore.json ignored_paths hides {len(ignored_any)} of {len(sources)} source files "
                f"({round(100 * result['ignored_share'])}%) from every check; findings in them are not reported "
                f"({_pattern_label(patterns)})"
            )
    blinded = [check for check in disabled if check in SECURITY_CHECKS]
    if blinded:
        warnings.append(
            f".aletheore.json disabled_checks turns off security checks by default: {', '.join(blinded)}"
        )
    return result
