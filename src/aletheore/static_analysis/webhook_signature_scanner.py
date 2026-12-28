"""Low-confidence webhook signature checks over mapped route handlers."""

from __future__ import annotations

import re
from pathlib import Path

from tree_sitter import Parser

from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION
from aletheore.static_analysis.openapi_contract_scanner import _HANDLER_DECLARATIONS
from aletheore.static_analysis.openapi_contract_scanner import _handler_body
from aletheore.safe_io import read_text_or_none

_SIGNATURE_INPUT = re.compile(
    r"signature|x[-_]hub[-_]signature|stripe[-_]signature|webhook[-_]secret|signing[-_]secret",
    re.IGNORECASE,
)
_SIGNATURE_MIDDLEWARE_NAME = re.compile(
    r"(?:verify|validate|check|authenticate|hmac)\w*(?:signature|webhook|stripe)|"
    r"(?:signature|webhook|stripe)\w*(?:verify|validate|check|hmac)",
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
_AUTH_SIGNAL = re.compile(
    r"login_required|require_?auth|auth_?required|authenticate|authorize|"
    r"isAuthenticated|checkAuth|verify_?(?:token|jwt)|validate_?(?:token|jwt)|"
    r"\b(?:RolesAllowed|Secured|PreAuthorize|RequireAuthorization)\b|authMiddleware|protect|"
    r"\b(?:JwtAuthGuard|AuthGuard|RolesGuard|RoleGuard|PermissionsGuard|PermissionGuard|"
    r"AccessTokenGuard|SessionGuard)\b|\bAuthGuard\s*\(",
    re.IGNORECASE,
)
_AUTH_DEPENDENCY = re.compile(
    r"\b(?:Depends|Security)\s*\(\s*(?:[A-Za-z_]\w*\.)?"
    r"(?:get_current_(?:user|active_user)|current_user|require_?(?:auth|user)|"
    r"authenticate(?:_user)?|verify_(?:token|jwt))\b",
    re.IGNORECASE,
)
_BARE_AUTH_CALLBACK = re.compile(r"\b(?:auth|authentication)\b", re.IGNORECASE)
_AUTH_HANDLER_NODES = frozenset({
    "function_definition", "function_declaration", "method_definition", "method_declaration",
    "constructor_declaration", "function_item", "method", "singleton_method",
})
_AUTH_CLASS_NODES = frozenset({
    "class_declaration", "class_definition", "object_declaration", "struct_declaration",
    "interface_declaration", "record_declaration", "record_struct_declaration",
})
# Languages whose single quotes delimit strings. Elsewhere a single quote
# starts a one-character literal, a Rust lifetime (``&'a str``) or a C++ digit
# separator (``1'000'000``), none of which may swallow the code that follows.
_SINGLE_QUOTE_STRING_LANGUAGES = frozenset({"python", "ruby", "php", "javascript", "typescript"})
_SINGLE_QUOTE_STRING = r"'(?:\\.|[^'\\])*'"
_CHARACTER_LITERAL_BODY = r"(?:\\[^'\r\n]{1,10}|[^'\\\r\n])"
_CHARACTER_LITERAL = (
    rf"(?:\b(?:u8|[LuUbB])'{_CHARACTER_LITERAL_BODY}'|"
    rf"(?<![0-9A-Za-z_])'{_CHARACTER_LITERAL_BODY}')"
)
# Rust raw strings end only at a quote followed by as many hashes as opened them.
_RUST_RAW_STRING = r"(?<![0-9A-Za-z_])b?r(?P<hashes>\#{0,255})\".*?\"(?P=hashes)"
_AUTH_NON_CODE_TEMPLATE = r"""{raw}
    (?P<triple>\"\"\".*?\"\"\"|'''.*?''')|
    (?P<quoted>@\"(?:\"\"|[^\"])*\"|\"(?:\\.|[^\"\\])*\"|{single}|`(?:\\.|[^`\\])*`)|
    (?P<block>/\*.*?\*/|<!--.*?-->)|
    (?P<line>//[^\r\n]*|\#(?!\[)[^\r\n]*)"""
_AUTH_NON_CODE_CACHE: dict[str, re.Pattern[str]] = {}


def _auth_non_code_pattern(language: str) -> re.Pattern[str]:
    pattern = _AUTH_NON_CODE_CACHE.get(language)
    if pattern is None:
        raw = f"(?P<raw>{_RUST_RAW_STRING})|" if language == "rust" else ""
        single = _SINGLE_QUOTE_STRING if language in _SINGLE_QUOTE_STRING_LANGUAGES else _CHARACTER_LITERAL
        pattern = re.compile(
            _AUTH_NON_CODE_TEMPLATE.format(raw=raw, single=single),
            re.DOTALL | re.VERBOSE,
        )
        _AUTH_NON_CODE_CACHE[language] = pattern
    return pattern


def _code_only(text: str, language: str) -> str:
    """Mask comments and string literals before looking for auth signals.

    A comment such as ``// authenticate(request)`` or a log string containing
    ``require_auth`` is not an authorization check. Preserve line boundaries
    so callers can still use source locations from the original text.
    """
    return _auth_non_code_pattern(language).sub(
        lambda match: "".join("\n" if char in "\r\n" else " " for char in match.group()),
        text,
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
        text = read_text_or_none(source_path, encoding="utf-8", errors="strict")
        body = _handler_body(language, text, handler) if text is not None else None
        if body is None:
            skipped.append(f"{file_name}: webhook handler could not be isolated for signature review")
            continue
        verification = _VERIFICATION.get(language)
        if _SIGNATURE_INPUT.search(body) and verification and verification.search(body):
            continue
        middleware_candidate = (
            _route_registration_has_signature_middleware(
                _code_only(text, language), text, endpoint.get("line"), handler
            )
            if text is not None else None
        )
        message = (
            f"Mapped webhook route {str(endpoint.get('method') or 'ANY').upper()} {path} has no "
            "recognizable in-handler signature validation; review shared middleware or provider verification."
        )
        if middleware_candidate:
            message += f" Route-level callback {middleware_candidate!r} looks like a signature verifier; its implementation is unverified."
        findings.append({
            "tool": "webhook_signature_hints",
            "rule_id": "webhook-handler-signature-check-missing",
            "severity": "minor",
            "type": "security",
            "path": file_name,
            "line": endpoint.get("line", 1),
            "message": message,
            "hint": True,
            **({"signature_middleware_candidate": middleware_candidate} if middleware_candidate else {}),
        })
        if len(findings) >= 500:
            skipped.append("webhook signature hints reached their 500-finding cap")
            break
    if len(endpoints) > 500:
        skipped.append("webhook signature review was capped at 500 mapped routes")
    return {"checked": True, "findings": findings, "tools_skipped": skipped[:100]}


def _route_registration_has_signature_middleware(
    masked_source: str, source_text: str, line: object, handler: object
) -> str | None:
    """Recognize clearly named signature middleware on the mapped route itself.

    The callback name is only evidence that a route-level verifier may exist;
    ordinary handler names and generic webhook callbacks are not enough.
    """
    if not isinstance(line, int) or line < 1:
        return None
    offset = 0
    for _ in range(line - 1):
        newline = masked_source.find("\n", offset)
        if newline < 0:
            return None
        offset = newline + 1
    line_end = masked_source.find("\n", offset)
    line_end = len(masked_source) if line_end < 0 else line_end
    line_text = masked_source[offset:line_end]
    if not re.search(r"\.\s*(?:get|post|put|patch|delete|del|all|route)\s*\(", line_text, re.I):
        return None
    opening = masked_source.find("(", offset, line_end)
    if opening < 0:
        return None

    starts = [opening + 1]
    ends: list[int] = []
    depths = {"(": 1, "[": 0, "{": 0}
    closing = {")": "(", "]": "[", "}": "{",
    }
    for index in range(opening + 1, len(masked_source)):
        char = masked_source[index]
        if char in depths:
            depths[char] += 1
        elif char in closing:
            opener = closing[char]
            if depths[opener] == 0:
                return None
            depths[opener] -= 1
            if char == ")" and depths["("] == 0:
                ends.append(index)
                break
        elif char == "," and depths["("] == 1 and depths["["] == 0 and depths["{"] == 0:
            ends.append(index)
            starts.append(index + 1)
    if not ends or len(starts) < 3:
        return None
    spans = list(zip(starts, ends, strict=False))
    handler_name = re.split(r"[.:#]", handler.strip())[-1] if isinstance(handler, str) else ""
    for start, end in spans[1:]:  # First argument is the route path/options.
        raw_argument = source_text[start:end].strip()
        identifiers = re.findall(
            r"[A-Za-z_$][A-Za-z0-9_$]*", masked_source[start:end]
        )
        if handler_name and raw_argument in {handler, handler_name}:
            continue
        candidate = next((name for name in identifiers if _SIGNATURE_MIDDLEWARE_NAME.fullmatch(name)), None)
        if candidate:
            return candidate
    return None


def check_route_auth_siblings(repo_path: Path, endpoints: list[dict]) -> dict:
    """Hint when a route in a file lacks auth signals while a sibling has them."""
    root = Path(repo_path).resolve()
    groups: dict[tuple[str, str], list[tuple[dict, bool | None]]] = {}
    skipped: list[str] = []
    parsed_sources: dict[str, tuple[bytes, object] | None] = {}
    masked_sources: dict[str, str] = {}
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
        text = read_text_or_none(source_path, encoding="utf-8", errors="strict")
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
            code = _code_only(body, language)
            state = bool(_AUTH_SIGNAL.search(code))
            declaration = _handler_declaration(language, text, endpoint.get("handler"))
            if declaration:
                declaration_code = _code_only(declaration, language)
                if _AUTH_SIGNAL.search(declaration_code) or _AUTH_DEPENDENCY.search(declaration_code):
                    state = True
                if state is False:
                    parsed = parsed_sources.get(file_name)
                    if parsed is None and file_name not in parsed_sources:
                        try:
                            source = text.encode("utf-8")
                            parsed = (source, Parser(language_info[1]).parse(source).root_node)
                        except (RecursionError, ValueError, TypeError):
                            parsed = None
                            reason = f"{file_name}: class-level authorization could not be parsed"
                            if reason not in skipped and len(skipped) < 100:
                                skipped.append(reason)
                        parsed_sources[file_name] = parsed
                    if parsed is not None and _class_has_auth_signal(
                        language, text, endpoint.get("handler"), parsed[0], parsed[1]
                    ):
                        state = True
        if state is not True:
            masked = masked_sources.get(file_name)
            if masked is None:
                masked = _code_only(text, language)
                masked_sources[file_name] = masked
            if _route_registration_has_auth(masked, text, endpoint.get("line"), endpoint.get("path")):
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


def _class_has_auth_signal(language: str, text: str, handler: object, source: bytes, root) -> bool:
    """Recognize a class-level guard that applies to the mapped handler."""
    if not isinstance(handler, str) or not handler:
        return False
    name = re.split(r"[.:#]", handler.strip())[-1]
    if not re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", name):
        return False
    pattern = _HANDLER_DECLARATIONS.get(language)
    match = re.search(pattern.replace("{name}", re.escape(name)), text) if pattern else None
    if match is None:
        return False
    name_offset = match.start() + match.group(0).rfind(name)
    byte_offset = len(text[:name_offset].encode("utf-8"))
    function_types = _AUTH_HANDLER_NODES | {"function", "function_item"}
    candidates = []
    stack = [root]
    while stack:
        node = stack.pop()
        if node.start_byte <= byte_offset < node.end_byte:
            if node.type in function_types:
                candidates.append(node)
            stack.extend(reversed(node.named_children))
    if not candidates:
        return False
    function = min(candidates, key=lambda node: node.end_byte - node.start_byte)
    owner = function.parent
    while owner is not None and owner.type not in _AUTH_CLASS_NODES:
        owner = owner.parent
    if owner is None:
        return False
    body = next((child for child in owner.named_children if child.type in {"class_body", "block", "declaration_list"}), None)
    if body is None:
        return False
    declaration = source[owner.start_byte:body.start_byte].decode("utf-8", errors="ignore")
    return bool(_AUTH_SIGNAL.search(_code_only(declaration, language)))


def _route_registration_has_auth(
    masked_source: str, source_text: str, line: object, route_path: object
) -> bool:
    """Recognize auth middleware or dependencies attached to one route registration."""
    if not isinstance(line, int) or line < 1:
        return False
    offset = 0
    for _ in range(line - 1):
        newline = masked_source.find("\n", offset)
        if newline < 0:
            return False
        offset = newline + 1
    line_end = masked_source.find("\n", offset)
    line_end = len(masked_source) if line_end < 0 else line_end
    current_route = masked_source[offset:line_end]
    opening = masked_source.find("(", offset)
    if opening < 0:
        return False
    depth = 0
    for index in range(opening, len(masked_source)):
        char = masked_source[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                registration = masked_source[opening:index + 1]
                if (
                    _AUTH_SIGNAL.search(registration)
                    or _AUTH_DEPENDENCY.search(registration)
                    or _BARE_AUTH_CALLBACK.search(registration)
                ):
                    return True
                break
    route = re.match(
        r"\s*@?(?P<receiver>[A-Za-z_$][\w$]*(?:\s*\.\s*[A-Za-z_$][\w$]*)*)"
        r"\s*\.\s*(?:get|post|put|patch|delete|del|all|route)\s*\(",
        current_route,
        re.IGNORECASE,
    )
    if route is None:
        return False
    receiver = re.sub(r"\s+", "", route.group("receiver"))
    if re.fullmatch(r"[A-Za-z_$][\w$]*", receiver):
        router_pattern = re.compile(
            rf"\b{re.escape(receiver)}\s*=\s*(?:[A-Za-z_]\w*\.)?APIRouter\s*\(",
            re.IGNORECASE,
        )
        for constructor in router_pattern.finditer(masked_source, 0, offset):
            constructor_open = constructor.end() - 1
            constructor_depth = 0
            for index in range(constructor_open, offset):
                if masked_source[index] == "(":
                    constructor_depth += 1
                elif masked_source[index] == ")":
                    constructor_depth -= 1
                    if constructor_depth == 0:
                        constructor_args = masked_source[constructor_open:index + 1]
                        if _AUTH_DEPENDENCY.search(constructor_args) or _BARE_AUTH_CALLBACK.search(constructor_args):
                            return True
                        break
    use_pattern = re.compile(rf"\b{re.escape(receiver)}\s*\.\s*use\s*\(", re.IGNORECASE)
    for use in use_pattern.finditer(masked_source, 0, offset):
        use_open = use.end() - 1
        use_depth = 0
        arg_start = use_open + 1
        starts = [arg_start]
        ends = []
        for index in range(use_open, offset):
            if masked_source[index] == "(":
                use_depth += 1
            elif masked_source[index] == ")":
                use_depth -= 1
                if use_depth == 0:
                    ends.append(index)
                    break
            elif masked_source[index] == "," and use_depth == 1:
                ends.append(index)
                starts.append(index + 1)
        if ends:
            masked_args = [masked_source[start:end].strip() for start, end in zip(starts, ends, strict=False)]
            raw_args = [source_text[start:end].strip() for start, end in zip(starts, ends, strict=False)]
            path_match = re.fullmatch(r"(['\"])(.*?)\1", raw_args[0], re.DOTALL) if raw_args else None
            if path_match:
                prefix = path_match.group(2).rstrip("/") or "/"
                normalized_route = route_path.rstrip("/") or "/" if isinstance(route_path, str) else ""
                in_scope = bool(
                    normalized_route == prefix
                    or (prefix == "/" and normalized_route.startswith("/"))
                    or normalized_route.startswith(prefix + "/")
                )
                candidates = masked_args[1:] if in_scope else []
            else:
                candidates = masked_args
            if any(
                _AUTH_SIGNAL.search(arg)
                or _AUTH_DEPENDENCY.search(arg)
                or _BARE_AUTH_CALLBACK.search(arg)
                for arg in candidates
            ):
                return True
    return False


def _handler_declaration(language: str, text: str, handler: object) -> str | None:
    """Return only a bounded handler signature, avoiding auth matches elsewhere in the file."""
    if not isinstance(handler, str) or not handler:
        return None
    name = re.split(r"[.:#]", handler.strip())[-1]
    if not re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", name):
        return None
    pattern = _HANDLER_DECLARATIONS.get(language)
    match = re.search(pattern.replace("{name}", re.escape(name)), text) if pattern else None
    if not match:
        return None
    line_start = text.rfind("\n", 0, match.start()) + 1
    decorator_start = line_start
    lines = text[:line_start].splitlines(keepends=True)
    decorators = []
    for item in reversed(lines[-5:]):
        if not re.match(r"\s*@", item):
            break
        decorators.append(item)
        decorator_start -= len(item)
    limit = min(len(text), match.start() + 2048)
    if language == "python":
        end = text.find(":", match.end(), limit)
        return text[decorator_start:end + 1] if end >= 0 else None
    end_candidates = [position for marker in ("{", "\n") if (position := text.find(marker, match.end(), limit)) >= 0]
    end = min(end_candidates) if end_candidates else limit
    return text[decorator_start:end]
