"""Compare literal event producers and consumers within a repository."""

from __future__ import annotations

import os
import re
from pathlib import Path

from aletheore.safe_io import read_text_or_none
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION, _rel
from aletheore.scope_filter import is_test_path
from aletheore.static_analysis._exclusions import excluded_dir_names

_MAX_FILES = 5_000
_MAX_DIRECTORIES = 20_000
_MAX_FILE_BYTES = 256_000
_MAX_TOTAL_BYTES = 32 * 1024 * 1024
_MAX_FINDINGS = 1_000
_EVENT_NAME = r"([A-Za-z][A-Za-z0-9_.:/-]{0,127})"
_PRODUCER = re.compile(
    rf"\b(?:publish|emit|produce|sendEvent|publishEvent|dispatchEvent|send_message|sendMessage)"
    rf"\s*\(\s*['\"]{_EVENT_NAME}['\"]",
    re.IGNORECASE,
)
_CONSUMER = re.compile(
    rf"\b(?:subscribe|consume|onEvent|registerHandler|addListener|addEventListener|on)"
    rf"\s*\(\s*['\"]{_EVENT_NAME}['\"]",
    re.IGNORECASE,
)


def _source_files(root: Path) -> tuple[list[Path], list[str]]:
    files: list[Path] = []
    skipped: list[str] = []
    excluded = set(excluded_dir_names(root))
    total_bytes = 0
    directories = 0
    for current, dirs, names in os.walk(root, followlinks=False):
        directories += 1
        if directories > _MAX_DIRECTORIES:
            skipped.append(f"event-contract scan reached its {_MAX_DIRECTORIES}-directory cap")
            break
        here = Path(current)
        dirs[:] = sorted(
            name for name in dirs
            if name not in excluded and not (here / name).is_symlink()
        )
        for name in sorted(names):
            path = here / name
            if path.is_symlink() or path.suffix.lower() not in LANGUAGE_BY_EXTENSION:
                continue
            relative = _rel(root, path)
            if relative is None or is_test_path(relative):
                continue
            try:
                size = path.stat().st_size
            except OSError:
                skipped.append(f"{relative}: could not stat source")
                continue
            if size > _MAX_FILE_BYTES:
                skipped.append(f"{relative}: exceeds event-contract source size limit")
                continue
            if len(files) >= _MAX_FILES or total_bytes + size > _MAX_TOTAL_BYTES:
                skipped.append("event-contract scan reached its file or byte inventory cap")
                return files, skipped[:100]
            files.append(path)
            total_bytes += size
    return files, skipped[:100]


def check_event_contracts(repo_path: Path) -> dict:
    """Report literal local event names with no producer or consumer counterpart.

    Messaging frameworks, topic aliases and dynamic names are not inferred;
    results are low-confidence review hints.
    """
    root = Path(repo_path).resolve()
    files, skipped = _source_files(root)
    producers: dict[str, list[tuple[str, int]]] = {}
    consumers: dict[str, list[tuple[str, int]]] = {}
    for path in files:
        relative = _rel(root, path)
        if relative is None:
            continue
        text = read_text_or_none(path, encoding="utf-8", errors="strict", max_bytes=_MAX_FILE_BYTES)
        if text is None:
            skipped.append(f"{relative}: could not read UTF-8 source")
            continue
        for pattern, destination in ((_PRODUCER, producers), (_CONSUMER, consumers)):
            for match in pattern.finditer(text):
                event_name = match.group(1)
                destination.setdefault(event_name, []).append(
                    (relative, text.count("\n", 0, match.start()) + 1)
                )

    findings: list[dict] = []
    for event_name, occurrences in sorted(producers.items()):
        if event_name in consumers:
            continue
        for relative, line in occurrences[:5]:
            findings.append({
                "tool": "event_contracts",
                "rule_id": "event-producer-without-consumer",
                "severity": "minor",
                "type": "bug",
                "path": relative,
                "line": line,
                "message": f"Event {event_name!r} is produced locally but no literal consumer was found.",
                "hint": True,
            })
    for event_name, occurrences in sorted(consumers.items()):
        if event_name in producers:
            continue
        for relative, line in occurrences[:5]:
            findings.append({
                "tool": "event_contracts",
                "rule_id": "event-consumer-without-producer",
                "severity": "minor",
                "type": "bug",
                "path": relative,
                "line": line,
                "message": f"Event {event_name!r} is consumed locally but no literal producer was found.",
                "hint": True,
            })
    if len(findings) > _MAX_FINDINGS:
        findings = findings[:_MAX_FINDINGS]
        skipped.append(f"event-contract findings reached their {_MAX_FINDINGS}-finding cap")
    return {"checked": True, "findings": findings, "tools_skipped": skipped[:100]}
