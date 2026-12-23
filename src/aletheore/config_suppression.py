"""Measure what a repository's own .aletheore.json hides from the scan.

The config file lives in the scanned tree, so on a pull request its author
controls it. Hiding findings is a legitimate use (vendored code, generated
files), so it is never refused, but it must never be silent: this module turns
the config into numbers, and a warning when the effect is broad.
"""

from __future__ import annotations

import os
from pathlib import Path

from aletheore.repo_config import is_ignored
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION

# Checks whose removal blinds the security part of the scan.
SECURITY_CHECKS = ("static_analysis", "secrets_history", "vulnerabilities")
CATCH_ALL_PATTERNS = {"*", "**", "**/*", "/**", ".", "./", "/", "*/", "**/"}
BROAD_SHARE = 0.25
_MAX_FILES_WALKED = 200_000
_SKIP_DIRS = {".git"}


def _source_files(repo_path: Path) -> list[str]:
    """Repo-relative POSIX paths of recognised source files (bounded walk, no symlink following)."""
    found: list[str] = []
    walked = 0
    for current, dirs, files in os.walk(repo_path, followlinks=False):
        dirs[:] = [name for name in dirs if name not in _SKIP_DIRS]
        for name in files:
            walked += 1
            if walked > _MAX_FILES_WALKED:
                return found
            if os.path.splitext(name)[1].lower() in LANGUAGE_BY_EXTENSION:
                relative = os.path.relpath(os.path.join(current, name), repo_path)
                found.append(relative.replace(os.sep, "/"))
    return found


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
            matched = {path for path in sources if is_ignored(path, [pattern])}
            ignored_any |= matched
            result["ignored_paths"].append({"pattern": pattern, "source_files": len(matched)})
        result["ignored_source_files"] = len(ignored_any)
        if sources:
            result["ignored_share"] = round(len(ignored_any) / len(sources), 3)
        catch_all = [p for p in patterns if p.strip() in CATCH_ALL_PATTERNS]
        if catch_all or (sources and result["ignored_share"] >= BROAD_SHARE):
            warnings.append(
                f".aletheore.json ignored_paths hides {len(ignored_any)} of {len(sources)} source files "
                f"({round(100 * result['ignored_share'])}%) from every check; findings in them are not reported"
            )
    blinded = [check for check in disabled if check in SECURITY_CHECKS]
    if blinded:
        warnings.append(
            f".aletheore.json disabled_checks turns off security checks by default: {', '.join(blinded)}"
        )
    return result
