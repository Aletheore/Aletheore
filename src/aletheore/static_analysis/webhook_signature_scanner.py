"""Low-confidence webhook signature checks over mapped route handlers."""

from __future__ import annotations

import re
from pathlib import Path

from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION
from aletheore.static_analysis.openapi_contract_scanner import _handler_body
from aletheore.safe_io import read_text_or_none

_SIGNATURE_INPUT = re.compile(
    r"signature|x[-_]hub[-_]signature|stripe[-_]signature|webhook[-_]secret|signing[-_]secret",
    re.IGNORECASE,
)
_VERIFICATION = {
    "python": re.compile(r"hmac\.compare_digest|construct_event|verify_signature|validate_signature", re.I),
    "javascript": re.compile(r"timingSafeEqual|constructEvent|verifySignature|validateSignature", re.I),
    "typescript": re.compile(r"timingSafeEqual|constructEvent|verifySignature|validateSignature", re.I),
    "go": re.compile(r"hmac\.Equal|ValidatePayload|VerifySignature|ConstantTimeCompare", re.I),
    "rust": re.compile(r"verify_signature|verify\s*\(|Hmac::new_from_slice|subtle::ConstantTimeEq", re.I),
    "java": re.compile(r"MessageDigest\.isEqual|verifySignature|constructEvent|isValidSignature", re.I),
    "kotlin": re.compile(r"MessageDigest\.isEqual|verifySignature|constructEvent|isValidSignature", re.I),
    "ruby": re.compile(r"secure_compare|construct_event|verify_signature|valid_signature", re.I),
    "php": re.compile(r"hash_equals|hash_hmac|verifySignature|valid_signature", re.I),
    "c": re.compile(r"CRYPTO_memcmp|timingsafe_bcmp|HMAC\s*\(", re.I),
    "cpp": re.compile(r"CRYPTO_memcmp|timingsafe_bcmp|HMAC\s*\(", re.I),
    "csharp": re.compile(r"FixedTimeEquals|VerifySignature|ValidateSignature|IsValidSignature", re.I),
    "swift": re.compile(r"isValidSignature|HMAC<|constantTimeCompare|verifySignature", re.I),
}
_MAX_SOURCE_BYTES = 512_000
_AUTH_SIGNAL = re.compile(
    r"login_required|require_?auth|auth_?required|authenticate|authorize|"
    r"isAuthenticated|checkAuth|verify_?(?:token|jwt)|validate_?(?:token|jwt)|"
    r"RolesAllowed|PreAuthorize|RequireAuthorization|authMiddleware|protect",
    re.IGNORECASE,
)


def check_webhook_signatures(repo_path: Path, endpoints: list[dict]) -> dict:
    """Flag mapped webhook handlers with no recognizable signature check.

    This is a review hint, not proof that a route is unsafe: middleware,
    framework plugins and shared verification helpers can live elsewhere.
    """
    root = Path(repo_path).resolve()
    findings: list[dict] = []
    skipped: list[str] = []
    for endpoint in endpoints[:500]:
        if endpoint.get("unresolved"):
            continue
        path = endpoint.get("path")
        file_name = endpoint.get("file")
        handler = endpoint.get("handler")
        if not isinstance(path, str) or not isinstance(file_name, str):
            continue
        if not re.search(r"webhook|callback", f"{path} {handler or ''}", re.I):
            continue
        source_path = (root / file_name).resolve()
        if not source_path.is_relative_to(root) or source_path.is_symlink():
            skipped.append(f"{file_name}: webhook handler path is outside the repository or symlinked")
            continue
        language_info = LANGUAGE_BY_EXTENSION.get(source_path.suffix.lower())
        language = language_info[0] if language_info else ""
        if not language:
            skipped.append(f"{file_name}: webhook handler language is not supported")
            continue
        try:
            if source_path.stat().st_size > _MAX_SOURCE_BYTES:
                skipped.append(f"{file_name}: webhook handler source exceeds the {_MAX_SOURCE_BYTES}-byte limit")
                continue
        except OSError:
            skipped.append(f"{file_name}: could not stat webhook handler source")
            continue
        text = read_text_or_none(
            source_path, encoding="utf-8", errors="strict", max_bytes=_MAX_SOURCE_BYTES
        )
        body = _handler_body(language, text, handler) if text is not None else None
        if body is None:
            skipped.append(f"{file_name}: webhook handler could not be isolated for signature review")
            continue
        verification = _VERIFICATION.get(language)
        if _SIGNATURE_INPUT.search(body) and verification and verification.search(body):
            continue
        findings.append({
            "tool": "webhook_signature_hints",
            "rule_id": "webhook-handler-signature-check-missing",
            "severity": "minor",
            "type": "security",
            "path": file_name,
            "line": endpoint.get("line", 1),
            "message": (
                f"Mapped webhook route {str(endpoint.get('method') or 'ANY').upper()} {path} has no "
                "recognizable in-handler signature validation; check shared middleware or provider verification."
            ),
            "hint": True,
        })
        if len(findings) >= 500:
            skipped.append("webhook signature hints reached their 500-finding cap")
            break
    if len(endpoints) > 500:
        skipped.append("webhook signature review was capped at 500 mapped routes")
    return {"checked": True, "findings": findings, "tools_skipped": skipped[:100]}


def check_route_auth_siblings(repo_path: Path, endpoints: list[dict]) -> dict:
    """Hint when a route in a file lacks auth signals while a sibling has them."""
    root = Path(repo_path).resolve()
    groups: dict[tuple[str, str], list[tuple[dict, bool | None]]] = {}
    skipped: list[str] = []
    for endpoint in endpoints[:500]:
        if endpoint.get("unresolved"):
            continue
        file_name = endpoint.get("file")
        route_path = endpoint.get("path")
        if not isinstance(file_name, str) or not isinstance(route_path, str):
            continue
        source_path = (root / file_name).resolve()
        if not source_path.is_relative_to(root) or source_path.is_symlink():
            continue
        language_info = LANGUAGE_BY_EXTENSION.get(source_path.suffix.lower())
        if language_info is None:
            continue
        language = language_info[0]
        try:
            if source_path.stat().st_size > _MAX_SOURCE_BYTES:
                skipped.append(f"{file_name}: route-auth source exceeds the {_MAX_SOURCE_BYTES}-byte limit")
                continue
            text = read_text_or_none(
                source_path, encoding="utf-8", errors="strict", max_bytes=_MAX_SOURCE_BYTES
            )
        except OSError:
            text = None
        if text is None:
            skipped.append(f"{file_name}: route-auth source could not be read")
            continue
        body = _handler_body(language, text, endpoint.get("handler"))
        if body is None:
            state = None
            reason = f"{file_name}: handler body could not be isolated for route-auth comparison"
            if reason not in skipped and len(skipped) < 100:
                skipped.append(reason)
        else:
            state = bool(_AUTH_SIGNAL.search(body))
        lines = text.splitlines()
        line = endpoint.get("line", 1)
        if isinstance(line, int) and line > 0:
            route_context = "\n".join(lines[max(0, line - 5):line])
            if _AUTH_SIGNAL.search(route_context):
                state = True
        key = (str(Path(file_name).parent), str(endpoint.get("framework") or ""))
        groups.setdefault(key, []).append((endpoint, state))

    findings: list[dict] = []
    for siblings in groups.values():
        if not any(state is True for _, state in siblings):
            continue
        for endpoint, state in siblings:
            if state is not False:
                continue
            file_name = endpoint["file"]
            findings.append({
                "tool": "route_authorization_hints",
                "rule_id": "route-auth-missing-where-siblings-protect",
                "severity": "minor",
                "type": "security",
                "path": file_name,
                "line": endpoint.get("line", 1),
                "message": (
                    f"Mapped route {str(endpoint.get('method') or 'ANY').upper()} {endpoint.get('path')} "
                    "has no recognized authentication signal while a sibling route in this file does."
                ),
                "hint": True,
            })
            if len(findings) >= 500:
                skipped.append("route-auth sibling hints reached their 500-finding cap")
                return {"checked": True, "findings": findings, "tools_skipped": skipped[:100]}
    if len(endpoints) > 500:
        skipped.append("route-auth sibling review was capped at 500 mapped routes")
    return {"checked": True, "findings": findings, "tools_skipped": skipped[:100]}
