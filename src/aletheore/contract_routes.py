"""Routes read from an API contract file instead of from code: OpenAPI 3 / Swagger 2 documents (`openapi.yaml`, `swagger.json`, ...).

A contract states the paths and methods an API exposes, whatever framework serves it (Connexion, FastAPI exports, Spring/Swashbuckle
output). The endpoints are labelled `openapi` and say they come from the contract: the contract is what the service is meant to
serve, and may list more or fewer routes than the code registers.
"""

from __future__ import annotations

import json
import posixpath
import re
from urllib.parse import unquote, urlsplit

_NAME = re.compile(r"^(openapi|swagger)[\w.\-]*\.(jsonc?|ya?ml)$", re.I)
_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
_MAX_BYTES = 4_000_000
_MAX_ENTRIES = 20_000


def is_contract_file(file_name: str) -> bool:
    return bool(_NAME.match(file_name))


def _server_bases(*levels: dict) -> list[str]:
    """Operation servers override path servers, which override document servers."""
    servers = next((level['servers'] for level in levels if isinstance(level.get('servers'), list)), [])
    if not servers:
        return ['']
    bases = []
    for server in servers:
        if not isinstance(server, dict) or not isinstance(server.get('url'), str):
            continue
        variables = server.get('variables')
        variables = variables if isinstance(variables, dict) else {}

        def default(match):
            definition = variables.get(match.group(1))
            value = definition.get('default') if isinstance(definition, dict) else None
            return value if isinstance(value, str) else match.group(0)

        url = re.sub(r'\{([^{}]+)\}', default, server['url'])
        try:
            parsed = urlsplit(url)
        except ValueError:
            continue
        if parsed.scheme and parsed.scheme.lower() not in {'http', 'https'}:
            continue
        if parsed.scheme and not parsed.netloc:
            continue
        # Only route paths are stored; no server credentials or origins.
        base = '/' + parsed.path.strip('/') if parsed.path.strip('/') else ''
        if base not in bases:
            bases.append(base)
    return bases or ['']


def _local_path_item(document: dict, item: dict, rel_path: str, loader=None) -> tuple[dict, bool, list[str]]:
    """Resolve same-document JSON pointers; never fetch an external reference."""
    layers, seen, references = [], set(), set()
    while '$ref' in item:
        ref = item['$ref']
        layers.append({key: value for key, value in item.items() if key != '$ref'})
        if not isinstance(ref, str) or len(seen) >= 32:
            break
        try:
            parsed = urlsplit(ref)
        except ValueError:
            break
        if parsed.scheme or parsed.netloc or parsed.query:
            break
        if parsed.path:
            target_path = posixpath.normpath(posixpath.join(posixpath.dirname(rel_path), unquote(parsed.path)))
            if loader is None or target_path.startswith(('/', '../')) or target_path == '..':
                break
            document = loader(target_path)
            if not isinstance(document, dict):
                break
            rel_path = target_path
            references.add(target_path)
        key = (rel_path, parsed.fragment)
        if key in seen or (parsed.fragment and not parsed.fragment.startswith('/')):
            break
        seen.add(key)
        target = document
        for token in unquote(parsed.fragment[1:]).split('/') if parsed.fragment else []:
            key = token.replace('~1', '/').replace('~0', '~')
            if not isinstance(target, dict) or key not in target:
                target = None
                break
            target = target[key]
        if not isinstance(target, dict):
            break
        item = target
    else:
        result = dict(item)
        for layer in reversed(layers):
            result.update(layer)
        return result, False, sorted(references)
    result = {}
    for layer in reversed(layers):
        result.update(layer)
    return result, True, sorted(references)


def parse_contract_document(text: str, rel_path: str):
    if len(text) > _MAX_BYTES:
        return None
    try:
        if rel_path.lower().endswith((".json", ".jsonc")):
            try:
                document = json.loads(text)
            except json.JSONDecodeError:
                # Some checked-in contracts use JSONC comments and trailing
                # commas, including URLs containing comment-like characters.
                from aletheore.scanner.js_resolve import _strip_jsonc
                document = json.loads(_strip_jsonc(text))
        else:
            import yaml

            document = yaml.safe_load(text)
    except Exception:  # noqa: BLE001 - an unreadable document is not an error for the scan
        return None
    return document


def _schema_refs(value) -> list[str]:
    refs, seen, stack = set(), set(), [(value, 0)]
    while stack and len(seen) < 5000:
        current, depth = stack.pop()
        if depth > 32 or not isinstance(current, (dict, list)) or id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, dict):
            ref = current.get("$ref")
            if isinstance(ref, str):
                refs.add(ref[:512])
            stack.extend((child, depth + 1) for child in current.values())
        else:
            stack.extend((child, depth + 1) for child in current)
    return sorted(refs)


def extract_openapi_routes(text: str, rel_path: str, loader=None) -> list[dict]:
    """Paths x methods of an OpenAPI 3 or Swagger 2 document, with declared server paths."""
    document = parse_contract_document(text, rel_path)
    if not isinstance(document, dict) or not isinstance(document.get("paths"), dict):
        return []
    if "openapi" not in document and "swagger" not in document:
        return []
    entries: list[dict] = []
    for path, item in document["paths"].items():
        if len(entries) >= _MAX_ENTRIES:  # a 4 MB document of aliases can name millions of operations
            break
        if not isinstance(path, str) or not isinstance(item, dict) or not path.startswith("/"):
            continue
        item, unresolved_ref, references = _local_path_item(document, item, rel_path, loader)
        if unresolved_ref:
            entries.append({'method': 'UNKNOWN', 'path': path, 'framework': 'openapi', 'file': rel_path, 'line': 1,
                            'handler': 'unknown', 'unresolved': True,
                            'note': 'API contract path reference could not be resolved locally', 'contract_reference_files': references})
        for method in _METHODS:
            operation = item.get(method)
            if operation is None and method not in item:
                continue
            handler = operation.get("operationId") if isinstance(operation, dict) else None
            operation = operation if isinstance(operation, dict) else {}
            request_refs = _schema_refs(operation.get("requestBody"))
            response_refs = _schema_refs(operation.get("responses"))
            bases = [document['basePath'].rstrip('/')] if isinstance(document.get('basePath'), str) else _server_bases(operation if isinstance(operation, dict) else {}, item, document)
            for base in bases:
                entries.append({"method": method.upper(), "path": base + path, "framework": "openapi", "file": rel_path, "line": 1,
                            "handler": handler if isinstance(handler, str) else "unknown", "operationId": handler if isinstance(handler, str) else None,
                            "request_schema_refs": request_refs, "response_schema_refs": response_refs,
                            "unresolved": False,
                            "note": "from the API contract, not from code: the service may register more or fewer routes",
                            **({'contract_reference_files': references} if references else {})})
    return entries
