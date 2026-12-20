"""Import a bounded JSON-OCSF cloud posture report without cloud API access.

Only failed checks are surfaced as review hints. Resource identifiers,
provider messages, descriptions, remediation text, and account metadata are
deliberately omitted because cloud reports can contain sensitive data.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

MAX_REPORT_BYTES = 64 * 1024 * 1024
MAX_RECORDS = 50_000
MAX_JSON_DEPTH = 256
_PROVIDERS = {
    "aws": "aws", "amazon web services": "aws",
    "azure": "azure", "microsoft azure": "azure",
    "gcp": "gcp", "google cloud": "gcp", "google cloud platform": "gcp",
    "kubernetes": "kubernetes",
}
_SEVERITIES = {"critical", "high", "medium", "low", "informational", "unknown"}
_STATUSES = {"FAIL", "PASS", "MANUAL", "MUTED"}
_CHECK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}$")
_RESOURCE_TYPE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/ -]{0,119}$")


def _check_json_depth(raw: bytes) -> None:
    """Reject deeply nested JSON before constructing attacker-controlled objects."""
    depth = 0
    in_string = False
    escaped = False
    for byte in raw:
        if in_string:
            if escaped:
                escaped = False
            elif byte == 0x5C:
                escaped = True
            elif byte == 0x22:
                in_string = False
            continue
        if byte == 0x22:
            in_string = True
        elif byte in (0x5B, 0x7B):  # [ or {
            depth += 1
            if depth > MAX_JSON_DEPTH:
                raise ValueError(f"cloud-posture report exceeds the {MAX_JSON_DEPTH}-level JSON nesting limit")
        elif byte in (0x5D, 0x7D):  # ] or }
            depth -= 1


def _provider(record: dict) -> str:
    cloud = record.get("cloud")
    raw = cloud.get("provider") if isinstance(cloud, dict) else None
    if isinstance(raw, dict):
        raw = raw.get("uid") or raw.get("name")
    if not isinstance(raw, str):
        return "unknown"
    return _PROVIDERS.get(raw.strip().lower(), "unknown")


def import_prowler_ocsf(report_path: Path) -> dict:
    """Normalize cloud-posture findings into a redacted Aletheore report."""
    path = Path(report_path)
    if not path.is_file():
        raise ValueError("cloud-posture report is not a regular file")
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_REPORT_BYTES + 1)
    except OSError as exc:
        raise ValueError(f"cloud-posture report could not be read: {exc}") from exc
    if len(raw) > MAX_REPORT_BYTES:
        raise ValueError(f"cloud-posture report exceeds the {MAX_REPORT_BYTES}-byte size limit")
    _check_json_depth(raw)
    try:
        document = json.loads(raw.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise ValueError("cloud-posture report must be UTF-8 JSON-OCSF") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"cloud-posture report is not valid JSON-OCSF: {exc.msg}") from exc
    except RecursionError as exc:
        raise ValueError("cloud-posture report exceeds the supported JSON nesting depth") from exc
    if not isinstance(document, list):
        raise ValueError("cloud-posture JSON-OCSF report must be an array")
    if len(document) > MAX_RECORDS:
        raise ValueError(f"cloud-posture report exceeds the {MAX_RECORDS}-record limit")

    findings: list[dict] = []
    providers: Counter[str] = Counter()
    statuses: Counter[str] = Counter()
    for index, record in enumerate(document, 1):
        if not isinstance(record, dict):
            raise ValueError(f"cloud-posture OCSF record {index} must be an object")
        metadata = record.get("metadata")
        product = metadata.get("product") if isinstance(metadata, dict) else None
        if not isinstance(product, dict) or str(product.get("uid", "")).lower() != "prowler":
            raise ValueError(f"cloud-posture record {index} is missing expected product metadata")
        check_id = metadata.get("event_code")
        if not isinstance(check_id, str) or not _CHECK_ID.fullmatch(check_id):
            raise ValueError(f"cloud-posture OCSF record {index} has an invalid check identifier")
        status_value = record.get("status_code")
        if not isinstance(status_value, str) or status_value.strip().upper() not in _STATUSES:
            raise ValueError(f"cloud-posture OCSF record {index} has an unsupported status_code")
        status = status_value.strip().upper()
        severity_value = record.get("severity")
        if not isinstance(severity_value, str) or severity_value.strip().lower() not in _SEVERITIES:
            raise ValueError(f"cloud-posture OCSF record {index} has an unsupported severity")
        provider = _provider(record)
        providers[provider] += 1
        statuses[status] += 1
        if status != "FAIL":
            continue
        resources = record.get("resources")
        resource_types = set()
        if isinstance(resources, list):
            for resource in resources:
                if isinstance(resource, dict):
                    resource_type = resource.get("type")
                    if isinstance(resource_type, str) and _RESOURCE_TYPE.fullmatch(resource_type):
                        resource_types.add(resource_type)
        findings.append({
            "tool": "aletheore_cloud_posture",
            "provider": provider,
            "check_id": check_id,
            "severity": severity_value.strip().lower(),
            "status": "FAIL",
            "resource_types": sorted(resource_types),
            "hint": True,
            "evidence_type": "external_cloud_posture",
        })

    return {
        "schema_version": 1,
        "source": "external cloud-posture JSON-OCSF import",
        "summary": {
            "records_total": len(document),
            "status_counts": dict(sorted(statuses.items())),
            "provider_record_counts": dict(sorted(providers.items())),
            "failed_checks_imported": len(findings),
        },
        "findings": findings,
    }
