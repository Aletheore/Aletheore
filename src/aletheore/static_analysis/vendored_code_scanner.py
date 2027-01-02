"""Find unusually large vendored or minified source blobs in a repository."""

from __future__ import annotations

import os
import re
from pathlib import Path

from aletheore.repo_config import is_ignored, load_repo_config
from aletheore.static_analysis._exclusions import excluded_dir_names

_MAX_FILES = 50_000
_MAX_SAMPLE_BYTES = 64 * 1024
_MIN_BLOB_BYTES = 256 * 1024
_VENDORED_DIRS = {"vendor", "vendors", "third_party", "third-party", "thirdparty", "external", "externals", "pods", "carthage"}
_TEXT_SUFFIXES = {
    ".c", ".cc", ".cpp", ".cs", ".css", ".cxx", ".go", ".h", ".hpp", ".html",
    ".java", ".js", ".json", ".jsx", ".kt", ".kts", ".m", ".mm", ".php", ".py",
    ".rb", ".rs", ".scss", ".sh", ".sql", ".swift", ".ts", ".tsx", ".vue", ".xml",
}
_MINIFIED_NAME = re.compile(r"(?:\.min\.(?:js|css)|\.bundle\.(?:js|css)|\.minified\.(?:js|css))$", re.I)


def _looks_minified(sample: bytes) -> bool:
    text = sample.decode("utf-8", errors="ignore")
    if not text:
        return False
    lines = text.splitlines()
    longest = max(map(len, lines), default=0)
    compact = sum(1 for line in lines if len(line) >= 4_000)
    punctuation = sum(text.count(char) for char in "{}();=,[]")
    return (longest >= 20_000 or compact >= 4) and punctuation >= max(100, len(text) // 100)


def check_vendored_code(repo_path: Path) -> dict:
    """Report large source files in vendor trees and strongly minified bundles.

    File size and path are review signals only: generated first-party assets can
    look the same, and small vendored files are intentionally outside this check.
    """
    root = Path(repo_path).resolve()
    config = load_repo_config(root)
    ignored = config["ignored_paths"]
    excluded = set(excluded_dir_names(root))
    findings = []
    files_seen = 0
    truncated = False
    for current, dirs, names in os.walk(root, followlinks=False):
        current_path = Path(current)
        dirs[:] = sorted(
            name for name in dirs
            if name not in excluded
            and not (current_path / name).is_symlink()
            and not is_ignored((current_path / name).relative_to(root).as_posix(), ignored)
        )
        for name in sorted(names):
            path = current_path / name
            if path.is_symlink() or path.suffix.lower() not in _TEXT_SUFFIXES:
                continue
            relative = path.relative_to(root).as_posix()
            if is_ignored(relative, ignored):
                continue
            files_seen += 1
            if files_seen > _MAX_FILES:
                truncated = True
                break
            try:
                size = path.stat().st_size
            except OSError:
                continue
            if size < _MIN_BLOB_BYTES:
                continue
            in_vendor_tree = bool(_VENDORED_DIRS.intersection(part.lower() for part in path.relative_to(root).parts[:-1]))
            named_minified = bool(_MINIFIED_NAME.search(name))
            if not in_vendor_tree and not named_minified:
                try:
                    with path.open("rb") as source:
                        minified = _looks_minified(source.read(_MAX_SAMPLE_BYTES))
                except OSError:
                    continue
                if not minified:
                    continue
            kind = "a vendor directory" if in_vendor_tree else "a minified or bundled asset"
            findings.append({
                "tool": "vendored_code",
                "rule_id": "large-vendored-or-minified-code",
                "severity": "minor",
                "type": "code_smell",
                "path": relative,
                "line": 1,
                "hint": True,
                "message": (
                    f"This {size:,}-byte source file is in {kind}. Confirm its provenance, license, "
                    "and whether a maintained source or package dependency should replace the committed blob."
                ),
            })
        if truncated:
            break
    result = {"checked": True, "reason": None, "findings": findings}
    if truncated:
        result["note"] = f"File scan capped at {_MAX_FILES:,} source files; vendored-code coverage is partial."
    return result
