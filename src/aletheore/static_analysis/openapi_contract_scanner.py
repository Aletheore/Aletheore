"""Compare mapped implementation routes with local OpenAPI operation paths."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from aletheore.endpoint_clients import (
    _COMPILED_CALLS,
    _METHODS as _CLIENT_METHODS,
    _route_pattern,
    _service_root,
)
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION, _iter_source_files, _rel
from aletheore.scope_filter import is_test_path
from aletheore.static_analysis._exclusions import excluded_dir_names
from aletheore.safe_io import read_text_or_none
from aletheore import safe_yaml

_MAX_SPEC_FILES = 1_000
_MAX_DIRECTORIES = 20_000
_MAX_SPEC_BYTES = 1_000_000
_MAX_TOTAL_BYTES = 16 * 1024 * 1024
_MAX_YAML_NODES = 100_000
_MAX_YAML_DEPTH = 80
_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE"}
_SPEC_NAME = re.compile(r"(?:openapi|swagger|api[-_.]spec|.*\.openapi)\.(?:json|ya?ml)$", re.I)
_PATH_PARAMETER = re.compile(r"\{([^/{}]+)\}|<([^/<>]+)>|:([A-Za-z_][A-Za-z0-9_]*)")
_MAX_CLIENT_FILES = 4_000
_MAX_CLIENT_BYTES = 512_000
_MAX_CLIENT_FINDINGS = 1_000
_MAX_HANDLER_BYTES = 128_000
_BODY_CHUNK_PATTERNS = {
    "python": (re.compile(r"\b(?:json|data)\s*=\s*(\{[^{}]{0,4096}\})"),),
    "javascript": (
        re.compile(r"\bbody\s*:\s*JSON\.stringify\s*\((\{[^{}]{0,4096}\})"),
        re.compile(r",\s*(\{[^{}]{0,4096}\})"),
    ),
    "typescript": (
        re.compile(r"\bbody\s*:\s*JSON\.stringify\s*\((\{[^{}]{0,4096}\})"),
        re.compile(r",\s*(\{[^{}]{0,4096}\})"),
    ),
    "go": (re.compile(r"json\.Marshal\s*\([^)]*?(\{[^{}]{0,4096}\})"),),
    "rust": (re.compile(r"serde_json::json!\s*\((\{[^{}]{0,4096}\})"),),
    "java": (re.compile(r"Map\.of\s*\(([^()]{1,4096})\)"),),
    "kotlin": (re.compile(r"mapOf\s*\(([^()]{1,4096})\)"),),
    "ruby": (
        re.compile(r"\b(?:body|payload)\s*:\s*(\{[^{}]{0,4096}\})"),
        re.compile(r",\s*(\{[^{}]{0,4096}\})"),
    ),
    "php": (
        re.compile(r"\b(?:json|body|data)\s*:\s*(\[[^\[\]]{0,4096}\])"),
        re.compile(r",\s*(\[[^\[\]]{0,4096}\])"),
    ),
    "c": (re.compile(r"CURLOPT_POSTFIELDS\s*,\s*['\"]((?:\\.|[^'\"]){1,4096})['\"]"),),
    "cpp": (re.compile(r"cpr::Payload\s*\{\s*\{([^{}]{1,4096})\}\s*\}"),),
    "csharp": (re.compile(r"(?:JsonContent\.Create\s*\(\s*)?new\s*\{([^{}]{1,4096})\}"),),
    "swift": (
        re.compile(r"JSONEncoder\s*\(\s*\)\s*\.encode\s*\(\s*(\[[^\[\]]{1,4096}\])"),
    ),
}
_BODY_FIELD = re.compile(
    r"['\"]([A-Za-z_][A-Za-z0-9_.-]{0,127})['\"]\s*(?::|=>|,|\bto\b)"
    r"|\b([A-Za-z_][A-Za-z0-9_]*)\s*(?::|=)"
)
_RESPONSE_VARIABLE = {
    "python": re.compile(r"(?:^|[;\n])\s*([A-Za-z_]\w*)\s*=\s*(?:await\s+)?[^;\n]*$"),
    "javascript": re.compile(r"(?:^|[;\n{}])\s*(?:const|let|var)\s+([A-Za-z_$]\w*)\s*=\s*(?:await\s+)?[^;\n]*$"),
    "typescript": re.compile(r"(?:^|[;\n{}])\s*(?:const|let|var)\s+([A-Za-z_$]\w*)\s*=\s*(?:await\s+)?[^;\n]*$"),
    "go": re.compile(r"(?:^|[;\n{}])\s*([A-Za-z_]\w*)\s*(?:,\s*\w+\s*)?:=\s*[^;\n]*$"),
    "rust": re.compile(r"(?:^|[;\n{}])\s*let\s+(?:mut\s+)?([A-Za-z_]\w*)\s*=\s*[^;\n]*$"),
    "java": re.compile(r"(?:^|[;\n{}])\s*(?:var|[A-Z]\w*(?:<[^>]+>)?)\s+([A-Za-z_]\w*)\s*=\s*(?:await\s+)?[^;\n]*$"),
    "kotlin": re.compile(r"(?:^|[;\n{}])\s*(?:val|var)\s+([A-Za-z_]\w*)\s*=\s*[^;\n]*$"),
    "ruby": re.compile(r"(?:^|[;\n])\s*([A-Za-z_]\w*)\s*=\s*[^;\n]*$"),
    "php": re.compile(r"(?:^|[;\n{}])\s*(?:<\?php\s*)?(\$[A-Za-z_]\w*)\s*=\s*[^;\n]*$"),
    "c": re.compile(r"(?:^|[;\n{}])\s*(?:auto|[A-Za-z_]\w*(?:\s*\*)?)\s+([A-Za-z_]\w*)\s*=\s*[^;\n]*$"),
    "cpp": re.compile(r"(?:^|[;\n{}])\s*(?:auto|[A-Za-z_]\w*(?:\s*\*)?)\s+([A-Za-z_]\w*)\s*=\s*[^;\n]*$"),
    "csharp": re.compile(r"(?:^|[;\n{}])\s*(?:var|[A-Z]\w*(?:<[^>]+>)?)\s+([A-Za-z_]\w*)\s*=\s*(?:await\s+)?[^;\n]*$"),
    "swift": re.compile(r"(?:^|[;\n{}])\s*(?:let|var)\s+([A-Za-z_]\w*)\s*=\s*[^;\n]*$"),
}
_RESPONSE_ACCESS_PATTERNS = {
    "python": (r"\.([A-Za-z_]\w*)\b", r"\[\s*['\"]([A-Za-z_][A-Za-z0-9_.-]*)['\"]\s*\]"),
    "javascript": (r"\.([A-Za-z_$]\w*)\b", r"\[\s*['\"]([A-Za-z_][A-Za-z0-9_.-]*)['\"]\s*\]"),
    "typescript": (r"\.([A-Za-z_$]\w*)\b", r"\[\s*['\"]([A-Za-z_][A-Za-z0-9_.-]*)['\"]\s*\]"),
    "go": (r"\.([A-Z][A-Za-z0-9_]*)\b", r"\[\s*['\"]([A-Za-z_][A-Za-z0-9_.-]*)['\"]\s*\]"),
    "rust": (r"\.([A-Za-z_]\w*)\b", r"\[\s*['\"]([A-Za-z_][A-Za-z0-9_.-]*)['\"]\s*\]"),
    "java": (r"\.get([A-Z][A-Za-z0-9_]*)\s*\(\)", r"\.([a-z][A-Za-z0-9_]*)\s*\(\)"),
    "kotlin": (r"\.([A-Za-z_]\w*)\b", r"\[\s*['\"]([A-Za-z_][A-Za-z0-9_.-]*)['\"]\s*\]"),
    "ruby": (r"\.([A-Za-z_]\w*)\b", r"\[\s*['\"]([A-Za-z_][A-Za-z0-9_.-]*)['\"]\s*\]"),
    "php": (r"\[\s*['\"]([A-Za-z_][A-Za-z0-9_.-]*)['\"]\s*\]", r"->\s*([A-Za-z_]\w*)\b"),
    "c": (r"cJSON_(?:GetObjectItem|object_get)\s*\([^;]*['\"]([A-Za-z_][A-Za-z0-9_.-]*)['\"]", r"\[\s*['\"]([A-Za-z_][A-Za-z0-9_.-]*)['\"]\s*\]"),
    "cpp": (r"\[\s*['\"]([A-Za-z_][A-Za-z0-9_.-]*)['\"]\s*\]", r"\.at\(\s*['\"]([A-Za-z_][A-Za-z0-9_.-]*)['\"]\s*\)"),
    "csharp": (r"\.([A-Z][A-Za-z0-9_]*)\b", r"\[\s*['\"]([A-Za-z_][A-Za-z0-9_.-]*)['\"]\s*\]"),
    "swift": (r"\.([A-Za-z_]\w*)\b", r"\[\s*['\"]([A-Za-z_][A-Za-z0-9_.-]*)['\"]\s*\]"),
}
_HANDLER_DECLARATIONS = {
    "python": r"(?m)^\s*(?:async\s+)?def\s+{name}\s*\(",
    "javascript": r"(?m)^\s*(?:export\s+)?(?:async\s+)?function\s+{name}\s*\(|^\s*(?:export\s+)?(?:const|let|var)\s+{name}\s*=",
    "typescript": r"(?m)^\s*(?:export\s+)?(?:async\s+)?function\s+{name}\s*\(|^\s*(?:export\s+)?(?:const|let|var)\s+{name}\s*=",
    "go": r"(?m)^\s*func\s+(?:\([^)]*\)\s*)?{name}\s*\(",
    "rust": r"(?m)^\s*(?:pub\s+)?(?:async\s+)?fn\s+{name}\s*\(",
    "java": r"(?m)^\s*(?:public|protected|private|static|final|synchronized|\w+)\s+(?:[\w<>?,.\[\] ]+\s+)?{name}\s*\(",
    "kotlin": r"(?m)^\s*(?:public|private|protected|internal|suspend|override|open|inline|\s)*fun\s+{name}\s*\(",
    "ruby": r"(?m)^\s*def\s+(?:self\.)?{name}\b",
    "php": r"(?m)^\s*(?:public\s+|private\s+|protected\s+|static\s+)*function\s+{name}\s*\(",
    "c": r"(?m)^\s*(?:[\w:*&]+\s+)+{name}\s*\([^;{}]*\)\s*\{",
    "cpp": r"(?m)^\s*(?:[\w:*&]+\s+)+{name}\s*\([^;{}]*\)\s*\{",
    "csharp": r"(?m)^\s*(?:public|private|protected|internal|static|async|virtual|override|\w+)\s+(?:[\w<>?,.\[\] ]+\s+)?{name}\s*\(",
    "swift": r"(?m)^\s*(?:public\s+|private\s+|internal\s+|static\s+|async\s+|throws\s+)*func\s+{name}\s*\(",
}
_HANDLER_READ_PATTERNS = {
    "python": (r"\b(?:request|req|body|payload|data|params)\s*(?:\.json\(\))?\s*\.get\(\s*['\"]([A-Za-z_]\w*)['\"]", r"\b(?:request|req|body|payload|data|params)\s*(?:\.json\(\))?\s*\[\s*['\"]([A-Za-z_]\w*)['\"]\s*\]", r"\b(?:request|req|body|payload|data)\.([A-Za-z_]\w*)"),
    "javascript": (r"\b(?:request|req)\.body\.([A-Za-z_$]\w*)", r"\b(?:request|req|body|payload)\s*\[\s*['\"]([A-Za-z_]\w*)['\"]\s*\]", r"\bbody\.([A-Za-z_$]\w*)"),
    "typescript": (r"\b(?:request|req)\.body\.([A-Za-z_$]\w*)", r"\b(?:request|req|body|payload)\s*\[\s*['\"]([A-Za-z_]\w*)['\"]\s*\]", r"\bbody\.([A-Za-z_$]\w*)"),
    "go": (r"\b(?:body|request|payload)\.([A-Z][A-Za-z0-9_]*)", r"\b(?:body|request|payload)\.(?:Get|GetString)\(\s*['\"]([A-Za-z_]\w*)['\"]"),
    "rust": (r"\b(?:body|request|payload)\.([A-Za-z_]\w*)", r"\b(?:body|request|payload)\s*\[\s*['\"]([A-Za-z_]\w*)['\"]\s*\]", r"\b(?:body|request|payload)\.get\(\s*['\"]([A-Za-z_]\w*)['\"]"),
    "java": (r"\b(?:request|body|payload)\.get([A-Z][A-Za-z0-9_]*)\s*\(", r"\b(?:request|body|payload)\.(?:getParameter|getHeader)\(\s*['\"]([A-Za-z_]\w*)['\"]"),
    "kotlin": (r"\b(?:request|body|payload)\.get([A-Z][A-Za-z0-9_]*)\s*\(", r"\b(?:request|body|payload)\.(?:getParameter|getHeader)\(\s*['\"]([A-Za-z_]\w*)['\"]", r"\bbody\.([A-Za-z_]\w*)"),
    "ruby": (r"\b(?:params|request|body)\s*\[\s*:(\w+)\s*\]", r"\b(?:params|request|body)\s*\[\s*['\"]([A-Za-z_]\w*)['\"]\s*\]", r"\b(?:request|body|payload)\.([A-Za-z_]\w*)"),
    "php": (r"\$request->(?:input|get|query)\(\s*['\"]([A-Za-z_]\w*)['\"]", r"\$(?:request|body|payload|data)\s*\[\s*['\"]([A-Za-z_]\w*)['\"]\s*\]", r"\$request->([A-Za-z_]\w*)"),
    "c": (r"cJSON_(?:GetObjectItem|object_get)\s*\([^,]+,\s*['\"]([A-Za-z_]\w*)['\"]",),
    "cpp": (r"(?:body|request|payload)\s*\[\s*['\"]([A-Za-z_]\w*)['\"]\s*\]", r"(?:body|request|payload)\.at\(\s*['\"]([A-Za-z_]\w*)['\"]"),
    "csharp": (r"\b(?:request|body|payload)\.([A-Z][A-Za-z0-9_]*)", r"\b(?:request|body|payload)\.(?:TryGetProperty|GetProperty)\(\s*['\"]([A-Za-z_]\w*)['\"]"),
    "swift": (r"\b(?:request|body|payload)\.([A-Za-z_]\w*)", r"\b(?:request|body|payload)\s*\[\s*['\"]([A-Za-z_]\w*)['\"]\s*\]"),
}
_RETURN_OBJECT = re.compile(r"\breturn\b[^;\n{}]{0,512}(?:\{([^{}]{1,4096})\}|\[([^\[\]]{1,4096})\])", re.S)
_RETURN_NAMED_ARGS = re.compile(r"\breturn\s+[A-Za-z_]\w*\s*\(([^()]{1,4096})\)")
_RESPONSE_KEY_WRITES = (
    re.compile(r"(?:cJSON_Add(?:String|Number|Bool|Item)ToObject|json_object_object_add)\s*\([^,]+,\s*['\"]([A-Za-z_]\w*)['\"]"),
    re.compile(r"\b(?:response|result|data)\s*\[\s*['\"]([A-Za-z_]\w*)['\"]\s*\]\s*="),
    re.compile(r"\breturn\s*\[([^\[\]]{1,4096})\]", re.S),
)


def _normalize_path(path: str) -> str:
    path = re.sub(r"\{[^/{}]+\}|<[^/<>]+>|:[A-Za-z_][A-Za-z0-9_]*", "{}", path.strip())
    return path.rstrip("/") or "/"


def _path_parameters(path: str) -> frozenset[str]:
    return frozenset(
        next(group for group in match.groups() if group)
        for match in _PATH_PARAMETER.finditer(path)
    )


def _resolve_local_schema(document: dict, schema: object) -> dict | None:
    if not isinstance(schema, dict):
        return None
    current = schema
    visited: set[str] = set()
    for _ in range(16):
        reference = current.get("$ref")
        if not isinstance(reference, str):
            return current
        if not reference.startswith("#/") or reference in visited:
            return None
        visited.add(reference)
        target: object = document
        try:
            for component in reference[2:].split("/"):
                component = component.replace("~1", "/").replace("~0", "~")
                target = target[component]
        except (KeyError, TypeError):
            return None
        if not isinstance(target, dict):
            return None
        current = target
    return None


def _request_shape(
    document: dict, path_item: dict, operation: dict
) -> tuple[frozenset[str] | None, frozenset[str], bool]:
    schema: object = None
    request_body = operation.get("requestBody")
    if isinstance(request_body, dict):
        request_body = _resolve_local_schema(document, request_body)
        content = request_body.get("content") if request_body else None
        if isinstance(content, dict):
            media = content.get("application/json")
            if not isinstance(media, dict):
                media = next((value for value in content.values() if isinstance(value, dict)), None)
            schema = media.get("schema") if isinstance(media, dict) else None
    if schema is None:
        path_parameters = path_item.get("parameters", [])
        operation_parameters = operation.get("parameters", [])
        path_parameters = path_parameters if isinstance(path_parameters, list) else []
        operation_parameters = operation_parameters if isinstance(operation_parameters, list) else []
        for parameter in [*path_parameters, *operation_parameters]:
            if isinstance(parameter, dict) and parameter.get("in") == "body":
                schema = parameter.get("schema")
                break
    schema = _resolve_local_schema(document, schema)
    if schema is None or not isinstance(schema.get("properties"), dict):
        return None, frozenset(), False
    properties = frozenset(key for key in schema["properties"] if isinstance(key, str))
    required_value = schema.get("required", [])
    required = (
        frozenset(key for key in required_value if isinstance(key, str))
        if isinstance(required_value, list) else frozenset()
    )
    return properties, required, schema.get("additionalProperties") is False


def _response_properties(document: dict, operation: dict) -> frozenset[str] | None:
    responses = operation.get("responses")
    if not isinstance(responses, dict):
        return None
    properties: set[str] = set()
    found_schema = False
    for status, response in responses.items():
        if not (str(status).startswith("2") or str(status).upper() == "2XX") or not isinstance(response, dict):
            continue
        response = _resolve_local_schema(document, response)
        if response is None:
            continue
        schema: object = response.get("schema")
        content = response.get("content")
        if isinstance(content, dict):
            media = content.get("application/json")
            if not isinstance(media, dict):
                media = next((value for value in content.values() if isinstance(value, dict)), None)
            if isinstance(media, dict):
                schema = media.get("schema")
        schema = _resolve_local_schema(document, schema)
        if schema is not None and isinstance(schema.get("properties"), dict):
            found_schema = True
            properties.update(key for key in schema["properties"] if isinstance(key, str))
    return frozenset(properties) if found_schema else None


def _read_response_fields(language: str, variable: str | None, text: str) -> frozenset[str]:
    patterns = _RESPONSE_ACCESS_PATTERNS.get(language, ())
    if language == "c":
        prefix = None
    elif not variable:
        return frozenset()
    else:
        prefix = re.escape(variable) + r"(?:\?\.)?(?:\.json\(\))?(?:\.(?:data|body))?"
    fields = set()
    for pattern in patterns:
        expression = pattern if prefix is None else prefix + pattern
        for match in re.finditer(expression, text):
            field = next((group for group in match.groups() if group), None)
            if field:
                if language in {"go", "java", "csharp"}:
                    field = field[:1].lower() + field[1:]
                if field not in {"data", "body"}:
                    fields.add(field)
    return frozenset(fields)


def _assigned_response_variable(language: str, text: str, call_start: int) -> str | None:
    pattern = _RESPONSE_VARIABLE.get(language)
    if pattern is None:
        return None
    prefix = text[max(0, call_start - 256):call_start]
    match = pattern.search(prefix)
    return match.group(1) if match else None


def _handler_body(
    language: str,
    text: str,
    handler: object,
    *,
    max_bytes: int | None = _MAX_HANDLER_BYTES,
) -> str | None:
    """Return a named handler body, optionally bounded for a narrow caller."""
    if not isinstance(handler, str) or not handler or any(token in handler for token in ("<", "...", "lambda", "=>")):
        return None
    name = re.split(r"[.:#]", handler.strip())[-1]
    if not re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", name):
        return None
    declaration = _HANDLER_DECLARATIONS.get(language)
    match = re.search(declaration.replace("{name}", re.escape(name)), text) if declaration else None
    if not match:
        return None
    start = match.start()
    if language == "python":
        line_start = text.rfind("\n", 0, start) + 1
        indent = len(text[line_start:start])
        body_start = text.find("\n", match.end())
        if body_start < 0:
            return text[start:] if max_bytes is None else text[start:start + max_bytes]
        lines = text[body_start + 1:].splitlines(keepends=True)
        collected = []
        body_bytes = 0
        for line in lines:
            if line.strip() and len(line) - len(line.lstrip()) <= indent:
                break
            collected.append(line)
            body_bytes += len(line)
            if max_bytes is not None and body_bytes >= max_bytes:
                break
        return "".join(collected)
    if language == "ruby":
        tail = text[match.end():] if max_bytes is None else text[match.end():match.end() + max_bytes]
        end_match = re.search(r"(?m)^\s*end\b", tail)
        return tail[:end_match.start()] if end_match else None
    opening = match.end() - 1 if text[match.end() - 1:match.end()] == "{" else text.find("{", match.end(), match.end() + 2048)
    if opening < 0:
        return None
    depth = 0
    limit = len(text) if max_bytes is None else min(len(text), opening + max_bytes)
    for index in range(opening, limit):
        char = text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[opening + 1:index]
    return None


def _handler_request_fields(language: str, handler_body: str | None) -> frozenset[str]:
    if not handler_body:
        return frozenset()
    fields = set()
    for pattern in _HANDLER_READ_PATTERNS.get(language, ()):
        for match in re.finditer(pattern, handler_body):
            field = match.group(1)
            if language in {"go", "java", "kotlin", "csharp"}:
                field = field[:1].lower() + field[1:]
            if field in {"json", "body", "data", "status", "headers", "input", "get", "query"}:
                continue
            fields.add(field)
    return frozenset(fields)


def _handler_return_fields(handler_body: str | None) -> frozenset[str]:
    if not handler_body:
        return frozenset()
    fields = set()
    for match in _RETURN_OBJECT.finditer(handler_body):
        fields.update(
            group for field_match in _BODY_FIELD.finditer(next((value for value in match.groups() if value), ""))
            for group in field_match.groups() if group
        )
    for match in _RETURN_NAMED_ARGS.finditer(handler_body):
        fields.update(
            field_match.group(1)
            for field_match in re.finditer(r"\b([A-Za-z_]\w*)\s*=", match.group(1))
        )
    for pattern in _RESPONSE_KEY_WRITES:
        for match in pattern.finditer(handler_body):
            if pattern is _RESPONSE_KEY_WRITES[2]:
                fields.update(
                    field_match.group(1)
                    for field_match in re.finditer(r"['\"]([A-Za-z_]\w*)['\"]\s*:", match.group(1))
                )
            else:
                fields.add(match.group(1))
    return frozenset(fields)


def _literal_body_fields(language: str, context: str) -> frozenset[str] | None:
    for pattern in _BODY_CHUNK_PATTERNS.get(language, ()):
        match = pattern.search(context)
        if not match:
            continue
        chunk = match.group(1)
        if language == "c":
            try:
                decoded = json.loads(f'"{chunk}"')
                value = json.loads(decoded)
            except (json.JSONDecodeError, TypeError):
                continue
            if isinstance(value, dict):
                return frozenset(key for key in value if isinstance(key, str))
            continue
        fields = {
            group for field_match in _BODY_FIELD.finditer(chunk)
            for group in field_match.groups() if group
        }
        if fields:
            return frozenset(fields)
    return None


def _infer_client_method(language: str, method: str, context: str) -> str:
    if method != "ANY":
        return method
    patterns = {
        "javascript": r"\bmethod\s*:\s*['\"](GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)['\"]",
        "typescript": r"\bmethod\s*:\s*['\"](GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)['\"]",
        "java": r"\.(GET|POST|PUT|DELETE)\s*\(|\.method\s*\(\s*['\"](GET|POST|PUT|PATCH|DELETE)['\"]",
        "c": r"CURLOPT_CUSTOMREQUEST\s*,\s*['\"](GET|POST|PUT|PATCH|DELETE)['\"]",
        "php": r"CURLOPT_CUSTOMREQUEST\s*,\s*['\"](GET|POST|PUT|PATCH|DELETE)['\"]",
        "swift": r"\bhttpMethod\s*=\s*['\"](GET|POST|PUT|PATCH|DELETE)['\"]",
    }
    pattern = patterns.get(language)
    if pattern:
        match = re.search(pattern, context, re.I)
        if match:
            return next(group for group in match.groups() if group).upper()
    if language in {"c", "php"} and re.search(r"CURLOPT_POST\s*,\s*(?:1|true)", context, re.I):
        return "POST"
    if language in {"c", "php"} and "CURLOPT_URL" in context:
        return "GET"
    if language == "swift" and "URL(string" in context:
        return "GET"
    return method


def _inventory(repo: Path) -> tuple[list[Path], list[str]]:
    excluded = excluded_dir_names(repo)
    files = []
    skipped = []
    total_bytes = 0
    directories_seen = 0

    def on_walk_error(error: OSError) -> None:
        filename = error.filename
        try:
            relative = Path(filename).relative_to(repo).as_posix() if filename else "<unknown>"
        except ValueError:
            relative = Path(filename).name if filename else "<unknown>"
        skipped.append(f"{relative}: directory traversal failed ({type(error).__name__})")

    walk = iter(os.walk(repo, followlinks=False, onerror=on_walk_error))
    while True:
        try:
            current, dirs, names = next(walk)
        except StopIteration:
            break
        except RecursionError:
            # Python 3.11's os.walk descends recursively. A repository can exceed Python's
            # recursion limit before the filesystem reports its path-length limit.
            skipped.append("<unknown>: directory traversal failed (RecursionError)")
            break
        directories_seen += 1
        if directories_seen > _MAX_DIRECTORIES:
            skipped.append(f"OpenAPI inventory reached its {_MAX_DIRECTORIES}-directory cap")
            break
        safe_dirs = []
        for name in dirs:
            if name in excluded:
                continue
            directory = Path(current) / name
            try:
                is_symlink = directory.is_symlink()
            except OSError as exc:
                skipped.append(
                    f"{directory.relative_to(repo).as_posix()}: "
                    f"could not inspect directory ({type(exc).__name__})"
                )
                continue
            if not is_symlink:
                safe_dirs.append(name)
        dirs[:] = safe_dirs
        for name in sorted(names):
            path = Path(current) / name
            if not _SPEC_NAME.fullmatch(name):
                continue
            try:
                if path.is_symlink():
                    continue
                size = path.stat().st_size
            except OSError:
                skipped.append(f"{path.relative_to(repo).as_posix()}: could not inspect API specification")
                continue
            if size > _MAX_SPEC_BYTES:
                skipped.append(f"{path.relative_to(repo).as_posix()}: API specification exceeds the file size limit")
                continue
            if len(files) >= _MAX_SPEC_FILES or total_bytes + size > _MAX_TOTAL_BYTES:
                skipped.append("OpenAPI inventory reached its file or total byte cap")
                return files, skipped[:100]
            files.append(path)
            total_bytes += size
    return files, skipped[:100]


def _yaml_budget(text: str) -> tuple[bool, str | None]:
    import yaml
    from yaml.nodes import MappingNode, SequenceNode

    try:
        root = safe_yaml.safe_compose(text, Loader=yaml.SafeLoader)
    except yaml.YAMLError as exc:
        return False, f"invalid YAML ({type(exc).__name__})"
    if root is None:
        return False, "empty API specification"
    stack = [(root, 1)]
    seen: set[int] = set()
    while stack:
        node, depth = stack.pop()
        if depth > _MAX_YAML_DEPTH:
            return False, f"YAML structure exceeds depth {_MAX_YAML_DEPTH}"
        identity = id(node)
        if identity in seen:
            continue
        seen.add(identity)
        if len(seen) > _MAX_YAML_NODES:
            return False, f"YAML structure exceeds {_MAX_YAML_NODES} nodes"
        if isinstance(node, MappingNode):
            stack.extend((child, depth + 1) for pair in node.value for child in pair)
        elif isinstance(node, SequenceNode):
            stack.extend((child, depth + 1) for child in node.value)
    return True, None


def _load_spec(path: Path, text: str) -> tuple[dict | None, str | None]:
    if path.suffix.lower() == ".json":
        try:
            payload = json.loads(text)
        except (json.JSONDecodeError, RecursionError):
            return None, "invalid JSON"
    else:
        okay, reason = _yaml_budget(text)
        if not okay:
            return None, reason
        try:
            import yaml

            payload = safe_yaml.safe_load(text)
        except (yaml.YAMLError, RecursionError):
            return None, "YAML could not be safely loaded"
    if not isinstance(payload, dict) or not isinstance(payload.get("paths"), dict):
        return None, "document has no OpenAPI/Swagger paths mapping"
    if not ("openapi" in payload or "swagger" in payload):
        return None, "document does not declare an OpenAPI or Swagger version"
    return payload, None


def _check_client_request_shapes(
    repo: Path,
    specs: dict[str, dict],
    endpoints: list[dict],
    service_cache: dict[Path, str],
) -> tuple[list[dict], list[str]]:
    route_targets = []
    handler_skipped: list[str] = []
    for endpoint in endpoints[:500]:
        if endpoint.get("unresolved"):
            continue
        file_name = endpoint.get("file")
        route_path = endpoint.get("path")
        method = str(endpoint.get("method") or "").upper()
        if not isinstance(file_name, str) or not isinstance(route_path, str):
            continue
        if method not in _CLIENT_METHODS:
            continue
        matcher = _route_pattern(route_path)
        if matcher is None:
            continue
        server_path = (repo / file_name).resolve()
        if not server_path.is_relative_to(repo):
            continue
        service = _service_root(repo, server_path, service_cache)
        for operation_key, operation in specs.get(service, {}).items():
            operation_method, normalized_path = operation_key
            if method not in {"ANY", operation_method} or normalized_path != _normalize_path(route_path):
                continue
            properties = operation[3]
            if properties is None:
                continue
            server_language_info = LANGUAGE_BY_EXTENSION.get(server_path.suffix.lower())
            server_language = server_language_info[0] if server_language_info else ""
            server_text = read_text_or_none(
                server_path, encoding="utf-8", errors="strict", max_bytes=_MAX_CLIENT_BYTES
            ) if server_language else None
            handler_body = _handler_body(server_language, server_text, endpoint.get("handler")) if server_text else None
            if handler_body is None and len(handler_skipped) < 100:
                reason = f"{file_name}: handler request body could not be isolated for {method} {route_path}"
                if reason not in handler_skipped:
                    handler_skipped.append(reason)
            handler_reads = _handler_request_fields(server_language, handler_body)
            handler_returns = _handler_return_fields(handler_body)
            route_targets.append((service, operation_key, matcher, operation, endpoint, handler_reads, handler_returns))
    if not route_targets:
        return [], []

    findings: list[dict] = []
    skipped: list[str] = handler_skipped[:100]
    source_count = 0
    for source_path in _iter_source_files(repo):
        if source_count >= _MAX_CLIENT_FILES:
            skipped.append(f"OpenAPI client-shape scan reached its {_MAX_CLIENT_FILES}-file cap")
            break
        source_count += 1
        if source_path.is_symlink():
            continue
        language_info = LANGUAGE_BY_EXTENSION.get(source_path.suffix.lower())
        if language_info is None:
            continue
        language = language_info[0]
        calls = _COMPILED_CALLS.get(language, ())
        if not calls:
            continue
        relative = _rel(repo, source_path)
        if relative is None or is_test_path(relative):
            continue
        try:
            if source_path.stat().st_size > _MAX_CLIENT_BYTES:
                skipped.append(f"{relative}: exceeds the OpenAPI client-shape source size limit")
                continue
        except OSError:
            skipped.append(f"{relative}: could not stat client source")
            continue
        text = read_text_or_none(
            source_path, encoding="utf-8", errors="strict", max_bytes=_MAX_CLIENT_BYTES
        )
        if text is None:
            skipped.append(f"{relative}: could not read client source as UTF-8")
            continue

        for pattern, method_spec, url_group in calls:
            for match in pattern.finditer(text):
                method = (
                    match.group(method_spec).upper()
                    if isinstance(method_spec, int) else method_spec.upper()
                )
                raw_url = match.group(url_group)
                if any(marker in raw_url for marker in ("{", "}", "${", "#{")):
                    continue
                parsed = urlsplit(raw_url)
                client_path = parsed.path if parsed.scheme else raw_url.split("?", 1)[0].split("#", 1)[0]
                if not client_path.startswith("/"):
                    continue
                context_start = max(0, match.start() - 256)
                context_end = min(len(text), match.end() + 4_096)
                if language not in {"c", "php", "swift"}:
                    semicolon = text.find(";", match.end(), context_end)
                    if semicolon >= 0:
                        context_end = semicolon + 1
                    else:
                        next_line = text.find("\n", match.end(), context_end)
                        if next_line >= 0:
                            context_end = next_line
                context = text[context_start:context_end]
                method = _infer_client_method(language, method, context)
                if method not in _METHODS:
                    continue
                matching_targets = [
                    (service, operation_key, operation, endpoint, handler_reads)
                    for service, operation_key, route_match, operation, endpoint, handler_reads, _handler_returns in route_targets
                    if operation_key[0] == method and route_match.fullmatch(client_path)
                ]
                if len(matching_targets) != 1:
                    continue
                fields = _literal_body_fields(language, text[match.end():context_end])
                if fields is None:
                    reason = f"{relative}: literal body shape not found for {method} {client_path}"
                    if reason not in skipped and len(skipped) < 100:
                        skipped.append(reason)
                    continue
                _service, operation_key, operation, endpoint, handler_reads = matching_targets[0]
                spec_file, _spec_line, _params, properties, required, closed, _response_properties = operation
                missing_required = required - fields
                undocumented = fields - properties if closed else frozenset()
                unread = fields - handler_reads if handler_reads else frozenset()
                omitted_handler_reads = handler_reads - fields if handler_reads else frozenset()
                if missing_required:
                    findings.append({
                        "tool": "openapi_contracts",
                        "rule_id": "api-client-required-request-field-omitted",
                        "severity": "minor",
                        "type": "bug",
                        "path": relative,
                        "line": text.count("\n", 0, match.start()) + 1,
                        "message": (
                            f"Literal client payload for {method} {operation_key[1]} omits OpenAPI-required "
                            f"request field(s) {', '.join(sorted(missing_required))} ({spec_file})."
                        ),
                        "hint": True,
                    })
                if undocumented:
                    findings.append({
                        "tool": "openapi_contracts",
                        "rule_id": "api-client-undocumented-request-field",
                        "severity": "minor",
                        "type": "bug",
                        "path": relative,
                        "line": text.count("\n", 0, match.start()) + 1,
                        "message": (
                            f"Literal client payload for {method} {operation_key[1]} includes field(s) "
                            f"{', '.join(sorted(undocumented))} excluded by the OpenAPI request schema "
                            f"({spec_file})."
                        ),
                        "hint": True,
                    })
                if unread:
                    findings.append({
                        "tool": "openapi_contracts",
                        "rule_id": "api-client-field-not-read-by-handler",
                        "severity": "minor",
                        "type": "bug",
                        "path": relative,
                        "line": text.count("\n", 0, match.start()) + 1,
                        "message": (
                            f"Literal client payload for {method} {operation_key[1]} sends field(s) "
                            f"{', '.join(sorted(unread))} not found in mapped handler "
                            f"{endpoint.get('handler', '<unknown>')}'s recognized request reads."
                        ),
                        "hint": True,
                    })
                if omitted_handler_reads:
                    findings.append({
                        "tool": "openapi_contracts",
                        "rule_id": "api-client-omits-handler-read-field",
                        "severity": "minor",
                        "type": "bug",
                        "path": relative,
                        "line": text.count("\n", 0, match.start()) + 1,
                        "message": (
                            f"Literal client payload for {method} {operation_key[1]} omits field(s) "
                            f"{', '.join(sorted(omitted_handler_reads))} read by mapped handler "
                            f"{endpoint.get('handler', '<unknown>')}; optional reads and conditional logic "
                            "cannot be distinguished statically."
                        ),
                        "hint": True,
                    })
                if len(findings) >= _MAX_CLIENT_FINDINGS:
                    skipped.append(f"OpenAPI client-shape findings reached their {_MAX_CLIENT_FINDINGS} limit")
                    return findings, skipped[:100]
    return findings, skipped[:100]


def _check_client_response_shapes(
    repo: Path,
    specs: dict[str, dict],
    endpoints: list[dict],
    service_cache: dict[Path, str],
) -> tuple[list[dict], list[str]]:
    route_targets = []
    handler_skipped: list[str] = []
    for endpoint in endpoints[:500]:
        if endpoint.get("unresolved"):
            continue
        file_name = endpoint.get("file")
        route_path = endpoint.get("path")
        method = str(endpoint.get("method") or "").upper()
        if not isinstance(file_name, str) or not isinstance(route_path, str):
            continue
        if method not in _CLIENT_METHODS:
            continue
        matcher = _route_pattern(route_path)
        if matcher is None:
            continue
        server_path = (repo / file_name).resolve()
        if not server_path.is_relative_to(repo):
            continue
        service = _service_root(repo, server_path, service_cache)
        for operation_key, operation in specs.get(service, {}).items():
            operation_method, normalized_path = operation_key
            if method not in {"ANY", operation_method} or normalized_path != _normalize_path(route_path):
                continue
            properties = operation[6]
            if properties is not None:
                server_language_info = LANGUAGE_BY_EXTENSION.get(server_path.suffix.lower())
                server_language = server_language_info[0] if server_language_info else ""
                server_text = read_text_or_none(
                    server_path, encoding="utf-8", errors="strict", max_bytes=_MAX_CLIENT_BYTES
                ) if server_language else None
                handler_body = _handler_body(server_language, server_text, endpoint.get("handler")) if server_text else None
                if handler_body is None and len(handler_skipped) < 100:
                    reason = f"{file_name}: handler response body could not be isolated for {method} {route_path}"
                    if reason not in handler_skipped:
                        handler_skipped.append(reason)
                handler_returns = _handler_return_fields(handler_body)
                route_targets.append((operation_key, matcher, operation, endpoint, handler_returns))
    if not route_targets:
        return [], []

    findings: list[dict] = []
    skipped: list[str] = handler_skipped[:100]
    source_count = 0
    for source_path in _iter_source_files(repo):
        if source_count >= _MAX_CLIENT_FILES:
            skipped.append(f"OpenAPI response-shape scan reached its {_MAX_CLIENT_FILES}-file cap")
            break
        source_count += 1
        if source_path.is_symlink():
            continue
        language_info = LANGUAGE_BY_EXTENSION.get(source_path.suffix.lower())
        if language_info is None:
            continue
        language = language_info[0]
        calls = _COMPILED_CALLS.get(language, ())
        if not calls:
            continue
        relative = _rel(repo, source_path)
        if relative is None or is_test_path(relative):
            continue
        try:
            if source_path.stat().st_size > _MAX_CLIENT_BYTES:
                skipped.append(f"{relative}: exceeds the OpenAPI response-shape source size limit")
                continue
        except OSError:
            skipped.append(f"{relative}: could not stat client source")
            continue
        text = read_text_or_none(
            source_path, encoding="utf-8", errors="strict", max_bytes=_MAX_CLIENT_BYTES
        )
        if text is None:
            skipped.append(f"{relative}: could not read client source as UTF-8")
            continue

        for pattern, method_spec, url_group in calls:
            for match in pattern.finditer(text):
                method = match.group(method_spec).upper() if isinstance(method_spec, int) else method_spec.upper()
                raw_url = match.group(url_group)
                if any(marker in raw_url for marker in ("{", "}", "${", "#{")):
                    continue
                parsed = urlsplit(raw_url)
                client_path = parsed.path if parsed.scheme else raw_url.split("?", 1)[0].split("#", 1)[0]
                if not client_path.startswith("/"):
                    continue
                context_start = max(0, match.start() - 256)
                context_end = min(len(text), match.end() + 2_048)
                method = _infer_client_method(language, method, text[context_start:context_end])
                if method not in _METHODS:
                    continue
                matches = [
                    (operation_key, operation, endpoint, handler_returns)
                    for operation_key, route_match, operation, endpoint, handler_returns in route_targets
                    if operation_key[0] == method and route_match.fullmatch(client_path)
                ]
                if len(matches) != 1:
                    continue
                operation_key, operation, endpoint, handler_returns = matches[0]
                properties = operation[6]
                variable = _assigned_response_variable(language, text, match.start())
                if variable is None and language != "c":
                    reason = f"{relative}: response variable could not be inferred for {method} {client_path}"
                    if reason not in skipped and len(skipped) < 100:
                        skipped.append(reason)
                    continue
                tail = text[match.end():context_end]
                if "\n\n" in tail:
                    tail = tail.split("\n\n", 1)[0]
                accessed = _read_response_fields(language, variable, tail)
                undocumented = accessed - properties
                absent_from_handler = accessed - handler_returns if handler_returns else frozenset()
                if not undocumented and not absent_from_handler:
                    continue
                line = text.count("\n", 0, match.start()) + 1
                if undocumented:
                    findings.append({
                        "tool": "openapi_contracts",
                        "rule_id": "api-client-reads-undocumented-response-field",
                        "severity": "minor",
                        "type": "bug",
                        "path": relative,
                        "line": line,
                        "message": (
                            f"Client response handling for {method} {operation_key[1]} reads field(s) "
                            f"{', '.join(sorted(undocumented))} absent from the OpenAPI success response schema."
                        ),
                        "hint": True,
                    })
                if absent_from_handler:
                    findings.append({
                        "tool": "openapi_contracts",
                        "rule_id": "api-client-reads-field-not-returned-by-handler",
                        "severity": "minor",
                        "type": "bug",
                        "path": relative,
                        "line": line,
                        "message": (
                            f"Client response handling for {method} {operation_key[1]} reads field(s) "
                            f"{', '.join(sorted(absent_from_handler))} not found in mapped handler "
                            f"{endpoint.get('handler', '<unknown>')}'s recognized response object."
                        ),
                        "hint": True,
                    })
                if len(findings) >= _MAX_CLIENT_FINDINGS:
                    skipped.append(f"OpenAPI response-shape findings reached their {_MAX_CLIENT_FINDINGS} limit")
                    return findings, skipped[:100]
    return findings, skipped[:100]


def check_openapi_contracts(repo_path: Path, endpoints: list[dict]) -> dict:
    """Report route operations missing on either side when a service has a local spec.

    Paths are normalized to ignore parameter names (`/users/{id}` vs
    `/users/{user_id}`); findings remain review hints because prefixes and
    server URL rewrites can make otherwise valid service-local specs differ.
    """
    repo = Path(repo_path).resolve()
    spec_files, tools_skipped = _inventory(repo)
    service_cache: dict[Path, str] = {}
    specs: dict[
        str,
        dict[tuple[str, str], tuple[str, int, frozenset[str], frozenset[str] | None, frozenset[str], bool, frozenset[str] | None]],
    ] = {}
    for path in spec_files:
        rel = path.relative_to(repo).as_posix()
        text = read_text_or_none(path, encoding="utf-8", errors="strict", max_bytes=_MAX_SPEC_BYTES)
        if text is None:
            tools_skipped.append(f"{rel}: could not read UTF-8 API specification")
            continue
        payload, reason = _load_spec(path, text)
        if reason:
            tools_skipped.append(f"{rel}: {reason}")
            continue
        service = _service_root(repo, path.resolve(), service_cache)
        operations = specs.setdefault(service, {})
        for raw_path, path_item in payload["paths"].items():
            if not isinstance(raw_path, str) or not isinstance(path_item, dict):
                continue
            normalized = _normalize_path(raw_path)
            for method, operation in path_item.items():
                method = str(method).upper()
                if method not in _METHODS or not isinstance(operation, dict):
                    continue
                line = text.count("\n", 0, text.find(raw_path)) + 1 if raw_path in text else 1
                request_properties, request_required, request_closed = _request_shape(
                    payload, path_item, operation
                )
                response_properties = _response_properties(payload, operation)
                responses = operation.get("responses")
                has_success_response = isinstance(responses, dict) and any(
                    (str(status).startswith("2") or str(status).upper() == "2XX")
                    for status in responses
                )
                if has_success_response and response_properties is None and len(tools_skipped) < 100:
                    tools_skipped.append(
                        f"{rel}: {method} {normalized} success response schema is unresolved or lacks inline object properties"
                    )
                body_parameters = any(
                    isinstance(parameter, dict) and parameter.get("in") == "body"
                    for parameters in (path_item.get("parameters", []), operation.get("parameters", []))
                    if isinstance(parameters, list)
                    for parameter in parameters
                )
                if request_properties is None and ("requestBody" in operation or body_parameters):
                    if len(tools_skipped) < 100:
                        tools_skipped.append(
                            f"{rel}: {method} {normalized} request schema is unresolved or lacks inline object properties"
                        )
                operations.setdefault(
                    (method, normalized),
                    (
                        rel, line, _path_parameters(raw_path), request_properties,
                        request_required, request_closed, response_properties,
                    ),
                )

    endpoints_by_service: dict[str, dict[tuple[str, str], dict]] = {}
    for endpoint in endpoints:
        endpoint_method = str(endpoint.get("method") or "").upper()
        if endpoint.get("unresolved") or endpoint_method not in _METHODS | {"ANY"}:
            continue
        file_name = endpoint.get("file")
        path = endpoint.get("path")
        if not isinstance(file_name, str) or not isinstance(path, str):
            continue
        source_path = (repo / file_name).resolve()
        if not source_path.is_relative_to(repo):
            continue
        service = _service_root(repo, source_path, service_cache)
        method = str(endpoint["method"]).upper()
        normalized = _normalize_path(path)
        service_endpoints = endpoints_by_service.setdefault(service, {})
        if method == "ANY":
            # Framework catch-all methods provide implementation evidence for any
            # operation declared at that same route path.
            matching_methods = {
                operation_method for operation_method, operation_path in specs.get(service, {})
                if operation_path == normalized
            } or {"ANY"}
            for operation_method in matching_methods:
                service_endpoints[(operation_method, normalized)] = endpoint
        else:
            service_endpoints[(method, normalized)] = endpoint

    findings = []
    for service, operations in specs.items():
        implementation = endpoints_by_service.get(service, {})
        for key, (spec_file, spec_line, spec_parameters, _properties, _required, _closed, _responses) in operations.items():
            if key not in implementation:
                findings.append({
                    "tool": "openapi_contracts",
                    "rule_id": "openapi-route-unimplemented",
                    "severity": "minor",
                    "type": "bug",
                    "path": spec_file,
                    "line": spec_line,
                    "message": f"OpenAPI operation {key[0]} {key[1]} has no matching mapped implementation route in service {service}.",
                    "hint": True,
                })
            endpoint = implementation.get(key)
            if endpoint is not None:
                implementation_parameters = _path_parameters(endpoint["path"])
                if spec_parameters != implementation_parameters:
                    findings.append({
                        "tool": "openapi_contracts",
                        "rule_id": "openapi-path-parameter-name-drift",
                        "severity": "minor",
                        "type": "bug",
                        "path": endpoint["file"],
                        "line": endpoint.get("line", 1),
                        "message": (
                            f"Mapped route parameter names {sorted(implementation_parameters)} differ from "
                            f"OpenAPI names {sorted(spec_parameters)} for {key[0]} {key[1]}; "
                            "check generated client and documentation parameter identifiers."
                        ),
                        "hint": True,
                    })
        for key, endpoint in implementation.items():
            if key[0] == "ANY":
                if not any(operation_path == key[1] for operation_method, operation_path in operations):
                    findings.append({
                        "tool": "openapi_contracts",
                        "rule_id": "openapi-route-undocumented",
                        "severity": "minor",
                        "type": "bug",
                        "path": endpoint["file"],
                        "line": endpoint.get("line", 1),
                        "message": f"Mapped route {key[0]} {key[1]} is not declared in a local OpenAPI specification for service {service}.",
                        "hint": True,
                    })
                continue
            if key not in operations:
                findings.append({
                    "tool": "openapi_contracts",
                    "rule_id": "openapi-route-undocumented",
                    "severity": "minor",
                    "type": "bug",
                    "path": endpoint["file"],
                    "line": endpoint.get("line", 1),
                    "message": f"Mapped route {key[0]} {key[1]} is not declared in a local OpenAPI specification for service {service}.",
                    "hint": True,
                })

    client_findings, client_skipped = _check_client_request_shapes(
        repo, specs, endpoints, service_cache
    )
    findings.extend(client_findings)
    tools_skipped.extend(client_skipped)
    response_findings, response_skipped = _check_client_response_shapes(
        repo, specs, endpoints, service_cache
    )
    findings.extend(response_findings)
    tools_skipped.extend(response_skipped)
    unique = {(item["rule_id"], item["path"], item["line"], item["message"]): item for item in findings}
    return {"checked": True, "findings": list(unique.values()), "tools_skipped": tools_skipped}
