"""Import bounded HTTP-template JSONL findings into an Aletheore DAST report.

This module consumes results from a separately authorized template scan. It
does not execute templates or make network requests.
"""

from __future__ import annotations

import json
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit

MAX_REPORT_BYTES = 32 * 1024 * 1024
MAX_REPORT_FINDINGS = 20_000
MAX_JSONL_RECORD_BYTES = 1 * 1024 * 1024
_SEVERITY = {
    "critical": "critical",
    "high": "major",
    "medium": "minor",
    "low": "minor",
    "info": "info",
    "unknown": "info",
}


def _clean_text(value: object, limit: int = 240) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = "".join(
        char for char in value
        if unicodedata.category(char) not in {"Cc", "Cf", "Cs"}
    ).strip()
    return cleaned[:limit]


def _origin(value: str, *, allow_query: bool = False) -> tuple[str, str, int]:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError("URL must be a nonempty string without surrounding whitespace")
    parsed = urlsplit(value)
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or (parsed.query and not allow_query)
        or parsed.fragment
    ):
        raise ValueError("base_url must be an HTTP(S) URL without credentials, query, or fragment")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("base_url contains an invalid port") from exc
    if parsed.netloc.rsplit("@", 1)[-1].endswith(":"):
        raise ValueError("base_url contains an empty port")
    if port is None:
        port = 443 if parsed.scheme.lower() == "https" else 80
    return parsed.scheme.lower(), parsed.hostname.lower().rstrip("."), port


def _in_scope(matched_at: object, base_url: str) -> tuple[str, str] | None:
    if not isinstance(matched_at, str) or len(matched_at) > 16_384:
        return None
    try:
        parsed = urlsplit(matched_at)
        origin = _origin(matched_at, allow_query=True)
        base = urlsplit(base_url)
    except ValueError:
        return None
    if origin != _origin(base_url):
        return None
    base_path = base.path.rstrip("/") or "/"
    path = parsed.path or "/"
    if base_path != "/" and path != base_path and not path.startswith(base_path + "/"):
        return None
    if any(ord(char) < 32 for char in path):
        return None
    return path[:4096], origin[1]


def import_nuclei_jsonl(report_path: Path, base_url: str) -> dict:
    """Parse a JSONL template report, retaining same-origin matches only.

    Request/response material, curl commands, extracted values, query strings,
    and template descriptions are intentionally omitted because they can
    contain credentials, payloads, or secrets.
    """
    _origin(base_url)
    path = Path(report_path)
    if not path.is_file():
        raise ValueError("template report is not a regular file")
    try:
        with path.open("rb") as source:
            raw = source.read(MAX_REPORT_BYTES + 1)
    except OSError as exc:
        raise ValueError(f"template report could not be read: {exc}") from exc
    if len(raw) > MAX_REPORT_BYTES:
        raise ValueError(f"template report exceeds the {MAX_REPORT_BYTES}-byte size limit")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("template report must be UTF-8 JSONL") from exc

    findings: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    ignored_out_of_scope = 0
    ignored_without_location = 0
    duplicates_ignored = 0
    records = 0
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        if len(line.encode("utf-8")) > MAX_JSONL_RECORD_BYTES:
            raise ValueError(f"template report record at line {line_number} exceeds the size limit")
        records += 1
        if records > MAX_REPORT_FINDINGS:
            raise ValueError(f"template report exceeds the {MAX_REPORT_FINDINGS}-record limit")
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid template JSONL at line {line_number}") from exc
        if not isinstance(item, dict):
            raise ValueError(f"template JSONL record at line {line_number} must be an object")
        location = _in_scope(item.get("matched-at") or item.get("matched_at"), base_url)
        if location is None:
            if item.get("matched-at") or item.get("matched_at"):
                ignored_out_of_scope += 1
            else:
                ignored_without_location += 1
            continue
        target_path, _ = location
        template_id = _clean_text(item.get("template-id") or item.get("template_id"), 160)
        if not template_id:
            ignored_without_location += 1
            continue
        info = item.get("info") if isinstance(item.get("info"), dict) else {}
        severity_raw = _clean_text(info.get("severity"), 32).lower()
        matcher = _clean_text(item.get("matcher-name"), 120)
        key = (template_id, target_path, matcher)
        if key in seen:
            duplicates_ignored += 1
            continue
        seen.add(key)
        name = _clean_text(info.get("name"), 180) or template_id
        message = f"External dynamic template {template_id!r} matched: {name}"
        if matcher:
            message += f" (matcher: {matcher})"
        finding = {
            "tool": "aletheore_dast",
            "rule_id": template_id,
            "severity": _SEVERITY.get(severity_raw, "info"),
            "type": "vulnerability",
            "path": target_path,
            "message": message[:600],
            "hint": True,
            "evidence_type": "external_scanner_match",
        }
        findings.append(finding)

    target_scheme, target_host, target_port = _origin(base_url)
    host_label = f"[{target_host}]" if ":" in target_host else target_host
    return {
        "findings": findings,
        "summary": {
            "source": "external JSONL template report",
            "records_read": records,
            "findings_imported": len(findings),
            "duplicates_ignored": duplicates_ignored,
            "out_of_scope_ignored": ignored_out_of_scope,
            "records_without_usable_location_or_template": ignored_without_location,
            "target_origin": f"{target_scheme}://{host_label}:{target_port}",
        },
    }
