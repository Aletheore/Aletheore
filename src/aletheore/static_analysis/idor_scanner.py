"""Low-confidence IDOR review hints for route-bound object lookups."""

from __future__ import annotations

import re
from pathlib import Path

from aletheore.safe_io import read_text_or_none
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION
from aletheore.static_analysis.openapi_contract_scanner import (
    _PATH_PARAMETER,
    _handler_body,
)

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


_QUERY_ROOT = re.compile(r"\b(?:objects|query|repo|repository|db|session|model)\b", re.I)
_QUERY_FILTER = re.compile(r"\.(?:filter|where|filter_by)\s*\(", re.I)
_QUERY_CHAIN_SUFFIX = re.compile(
    r"(?:\s*\.\s*(?:order_by|select_related|prefetch_related|distinct|only|defer|using)"
    r"\s*\([^()]*\))*\s*$",
    re.I,
)


def _query_chain_filter_arguments(
    body: str, match: re.Match[str], language: str = "",
) -> list[str]:
    """Return filter arguments on a bounded ORM chain directly feeding `.get(...)`."""
    if not match.group(0).lower().endswith(".get("):
        return []
    prefix_start = max(0, match.start() - 1024)
    prefix = body[prefix_start:match.start()]
    if not _QUERY_ROOT.search(_mask_lookup_non_code(prefix, language)):
        return []
    results: list[str] = []
    for candidate in _QUERY_FILTER.finditer(prefix):
        opening = prefix_start + candidate.end() - 1
        masked = _mask_lookup_non_code(body[opening:match.start()], language)
        depth = 0
        closing = None
        for index, char in enumerate(masked):
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    closing = index
                    break
        if closing is None:
            continue
        suffix = body[opening + closing + 1:match.start()]
        if not _QUERY_CHAIN_SUFFIX.fullmatch(suffix):
            continue
        results.append(masked[1:closing])
    return results


def _fetch_uses_variable(body: str, variable: str, language: str = "") -> re.Match[str] | None:
    escaped = re.escape(variable)
    for match in _FETCH.finditer(body):
        if match.group(0).lower().endswith(".get("):
            receiver = body[max(0, match.start() - 48):match.start()]
            direct_receiver = re.search(
                r"\b(?:objects|query|repo|repository|db|session|model)\s*$", receiver, re.I,
            )
            if direct_receiver is None and not _query_chain_filter_arguments(body, match, language):
                continue
        # The route value may occur in a later argument, after a nested call
        # closes. Bound the scan, but balance the complete lookup call instead
        # of stopping at the first ')' inside an argument.
        opening = match.end() - 1
        masked = _mask_lookup_non_code(body[opening:opening + 2049], language)
        depth = 0
        end = None
        for index, char in enumerate(masked):
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    end = index
                    break
        # Keep literal route keys such as ``params["user_id"]`` searchable;
        # the mask is only for finding the balanced closing parenthesis.
        argument_end = end if end is not None else len(masked) - 1
        arguments = body[opening + 1:opening + 1 + argument_end]
        if re.search(rf"\b{escaped}\b", arguments):
            return match
    return None


_OWNER_BINDING = re.compile(
    r"\b(?:owner|user|tenant|account|organization|org|created_by|"
    r"owner_id|user_id|tenant_id|account_id|organization_id|org_id)"
    r"\s*(?:=|:)\s*",
    re.I,
)
_PRINCIPAL = re.compile(
    r"\b(?:current_user|currentUser|principal|authenticated_user|"
    r"authenticatedUser|request\s*\.\s*user|req\s*\.\s*user|"
    r"ctx\s*\.\s*user|auth\s*\.\s*user|session\s*\.\s*user|"
    r"current_tenant|currentTenant|request\s*\.\s*tenant|"
    r"req\s*\.\s*tenant)\b",
    re.I,
)
_OWNER_FALLBACK = re.compile(r"\?(?!\.)|\|\||&&|\?\?|\b(?:if|else|or)\b", re.I)


def _owner_scoped_lookup(body: str, match: re.Match[str], language: str = "") -> bool:
    """Recognize explicit owner/tenant constraints attached to the lookup.

    This deliberately requires both an ownership field and a current-principal
    expression in the same lookup arguments. Nearby comments or unrelated
    authorization checks do not make a lookup owner-scoped.
    """
    opening = body.find("(", match.start(), match.end() + 2)
    if opening < 0:
        return False
    masked = _mask_lookup_non_code(body[opening:opening + 2049], language)
    depth = 0
    for index, char in enumerate(masked):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                if _owner_bound_to_principal(masked[1:index]):
                    return True
                break
    return any(
        _owner_bound_to_principal(arguments)
        for arguments in _query_chain_filter_arguments(body, match, language)
    )


def _owner_bound_to_principal(arguments: str) -> bool:
    """Return whether an ownership field's own value names the current principal.

    ``fetch(id, owner=request_owner, requested_by=current_user)`` mentions both
    an ownership field and a principal, but the owner is not bound to that
    principal, so the lookup is still unscoped.
    """
    for binding in _OWNER_BINDING.finditer(arguments):
        value_end = _binding_value_end(arguments, binding.end())
        value = arguments[binding.end():value_end]
        if _PRINCIPAL.search(value) and not _OWNER_FALLBACK.search(value):
            return True
    return False


def _binding_value_end(arguments: str, start: int) -> int:
    """Find the next argument comma without splitting nested expressions."""
    depth = 0
    for index in range(start, len(arguments)):
        char = arguments[index]
        if char in "([{":
            depth += 1
        elif char in ")]}":
            if depth == 0:
                return index
            depth -= 1
        elif char == "," and depth == 0:
            return index
    return len(arguments)


def _mask_lookup_non_code(source: str, language: str) -> str:
    """Blank quoted literals and comments before recognizing lookup filters."""
    output = list(source)
    language = language.casefold()
    quote: str | None = None
    escaped = False
    line_comment = False
    block_comment = False
    regex_literal = False
    regex_class = False
    index = 0

    def regex_starts_here(offset: int) -> bool:
        previous = offset - 1
        while previous >= 0 and source[previous].isspace():
            previous -= 1
        if previous < 0 or source[previous] in "([{=,:;!?&|>":
            return True
        prefix = source[:previous + 1].rstrip()
        return re.search(r"\b(?:return|throw|case|yield|await)\s*$", prefix) is not None

    while index < len(source):
        char = source[index]
        following = source[index + 1] if index + 1 < len(source) else ""
        if regex_literal:
            output[index] = " " if char != "\n" else "\n"
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == "[":
                regex_class = True
            elif char == "]":
                regex_class = False
            elif char == "/" and not regex_class:
                regex_literal = False
            index += 1
            continue
        if line_comment:
            if char == "\n":
                line_comment = False
            else:
                output[index] = " "
        elif block_comment:
            if char == "*" and following == "/":
                output[index] = output[index + 1] = " "
                index += 1
                block_comment = False
            elif char != "\n":
                output[index] = " "
        elif quote is not None:
            if char != "\n":
                output[index] = " "
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif source.startswith(quote, index):
                for position in range(index, min(index + len(quote), len(source))):
                    if source[position] != "\n":
                        output[position] = " "
                index += len(quote) - 1
                quote = None
        elif char in "'\"`":
            if language == "python" and source.startswith(char * 3, index):
                quote = char * 3
                for position in range(index, min(index + 3, len(source))):
                    output[position] = " "
                index += 2
            else:
                output[index] = " "
                quote = char
        elif char == "/" and language in {"javascript", "typescript"} and regex_starts_here(index):
            output[index] = " "
            regex_literal = True
            regex_class = False
        elif char == "/" and following == "/" and language not in {"python", "ruby"}:
            output[index] = output[index + 1] = " "
            index += 1
            line_comment = True
        elif char == "/" and following == "*" and language not in {"python", "ruby"}:
            output[index] = output[index + 1] = " "
            index += 1
            block_comment = True
        elif char == "#" and language in {"python", "ruby", "php"}:
            output[index] = " "
            line_comment = True
        index += 1
    return "".join(output)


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
        text = read_text_or_none(source_path, encoding="utf-8", errors="strict")
        if text is None:
            skipped.append(f"{file_name}: IDOR handler source could not be read")
            continue
        body = _handler_body(language, text, endpoint.get("handler"))
        if body is None:
            skipped.append(f"{file_name}: handler body could not be isolated for ownership review")
            continue
        candidate = None
        for parameter in parameters:
            for variable in _lookup_variables(body, parameter):
                match = _fetch_uses_variable(body, variable, language)
                if match is not None and not _owner_scoped_lookup(body, match, language):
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
