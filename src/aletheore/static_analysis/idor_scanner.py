"""Low-confidence IDOR review hints for route-bound object lookups."""

from __future__ import annotations

import re
from pathlib import Path

from aletheore.safe_io import read_text_or_none
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION
from aletheore.static_analysis.openapi_contract_scanner import (
    _MAX_HANDLER_BYTES,
    _PATH_PARAMETER,
    _handler_body,
)

_MAX_SOURCE_BYTES = 512_000
_MAX_ENDPOINTS = 500
_FETCH = re.compile(
    r"(?:\.|::)?(?:findById|getById|find_by_id|get_by_id|find_or_404|"
    r"get_object_or_404|findOrFail|findOne|find_one|lookupById|lookup_by_id|"
    r"lookup_user_by_id|get_user_by_id|getReferenceById|FindAsync|FindById|"
    r"First|find|\.get)\s*\("
)


def _route_parameters(path: str) -> tuple[str, ...]:
    names = []
    for match in _PATH_PARAMETER.finditer(path):
        name = next((part for part in match.groups() if part), "")
        if ":" in name:
            name = name.rsplit(":", 1)[-1]
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            names.append(name)
    return tuple(names)


def _identifier_aliases(name: str) -> set[str]:
    """Return spelling variants for common snake/camel route parameter names."""
    parts = [part for part in re.split(r"[^A-Za-z0-9]+|_+", name) if part]
    if not parts:
        return set()
    normalized = "".join(parts).lower()
    camel = parts[0].lower() + "".join(part[:1].upper() + part[1:] for part in parts[1:])
    pascal = camel[:1].upper() + camel[1:]
    return {name, camel, pascal, normalized}


def _lookup_variables(body: str, parameter: str) -> set[str]:
    aliases = {value.lower() for value in _identifier_aliases(parameter)}
    return {
        token for token in re.findall(r"\b[A-Za-z_$][A-Za-z0-9_$]*\b", body)
        if re.sub(r"[^A-Za-z0-9]", "", token).lower() in aliases
    }


def _fetch_uses_variable(body: str, variable: str) -> re.Match[str] | None:
    escaped = re.escape(variable)
    for match in _FETCH.finditer(body):
        if match.group(0).lower().endswith(".get("):
            receiver = body[max(0, match.start() - 48):match.start()]
            if not re.search(r"\b(?:objects|query|repo|repository|db|session|model)\s*$", receiver, re.I):
                continue
        end = body.find(")", match.end())
        if end < 0 or end - match.end() > 512:
            end = min(len(body), match.end() + 512)
        arguments = body[match.end():end]
        if re.search(rf"\b{escaped}\b", arguments):
            return match
    return None


def check_idor_hints(repo_path: Path, endpoints: list[dict]) -> dict:
    """Find route-parameter object lookups for ownership review.

    The static check cannot prove an owner test is missing. Even when a route
    has shared authorization or the handler performs an owner check, findings
    ask reviewers to verify that check against the fetched object.
    """
    root = Path(repo_path).resolve()
    findings: list[dict] = []
    skipped: list[str] = []
    for endpoint in endpoints[:_MAX_ENDPOINTS]:
        if endpoint.get("unresolved"):
            continue
        path = endpoint.get("path")
        file_name = endpoint.get("file")
        if not isinstance(path, str) or not isinstance(file_name, str):
            continue
        parameters = _route_parameters(path)
        if not parameters:
            continue
        candidate_path = root / file_name
        if candidate_path.is_symlink():
            skipped.append(f"{file_name}: IDOR handler path is a symlink")
            continue
        source_path = candidate_path.resolve()
        if not source_path.is_relative_to(root):
            skipped.append(f"{file_name}: IDOR handler path is outside the repository or symlinked")
            continue
        language_info = LANGUAGE_BY_EXTENSION.get(source_path.suffix.lower())
        if language_info is None:
            skipped.append(f"{file_name}: IDOR handler language is not supported")
            continue
        language = language_info[0]
        try:
            if source_path.stat().st_size > _MAX_SOURCE_BYTES:
                skipped.append(f"{file_name}: IDOR source exceeds the {_MAX_SOURCE_BYTES}-byte limit")
                continue
        except OSError:
            skipped.append(f"{file_name}: could not stat IDOR handler source")
            continue
        text = read_text_or_none(
            source_path, encoding="utf-8", errors="strict", max_bytes=_MAX_SOURCE_BYTES
        )
        if text is None:
            skipped.append(f"{file_name}: IDOR handler source could not be read")
            continue
        body = _handler_body(language, text, endpoint.get("handler"))
        if body is None:
            skipped.append(f"{file_name}: handler body could not be isolated for ownership review")
            continue
        if len(body) > _MAX_HANDLER_BYTES:
            skipped.append(f"{file_name}: IDOR handler body exceeds its size limit")
            continue
        candidate = None
        for parameter in parameters:
            for variable in _lookup_variables(body, parameter):
                match = _fetch_uses_variable(body, variable)
                if match is not None:
                    candidate = match
                    break
            if candidate is not None:
                break
        if candidate is None:
            continue
        body_offset = text.find(body)
        line = endpoint.get("line", 1)
        if body_offset >= 0:
            line = text.count("\n", 0, body_offset + candidate.start()) + 1
        findings.append({
            "tool": "idor_hints",
            "rule_id": "route-parameter-object-lookup-owner-check",
            "severity": "minor",
            "type": "security",
            "path": file_name,
            "line": line,
            "message": (
                f"Mapped route {str(endpoint.get('method') or 'ANY').upper()} {path} uses a route "
                "parameter to fetch an object. Verify that access to this specific object is "
                "authorized for the requesting user or tenant; this hint cannot determine "
                "whether an owner check exists."
            ),
            "hint": True,
        })
        if len(findings) >= _MAX_ENDPOINTS:
            skipped.append(f"IDOR hints reached their {_MAX_ENDPOINTS}-finding cap")
            break
    if len(endpoints) > _MAX_ENDPOINTS:
        skipped.append(f"IDOR review was capped at {_MAX_ENDPOINTS} mapped routes")
    return {"checked": True, "findings": findings, "tools_skipped": skipped[:100]}
