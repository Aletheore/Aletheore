"""Routes read from an API contract file instead of from code: OpenAPI 3 / Swagger 2 documents (`openapi.yaml`, `swagger.json`, ...).

A contract states the paths and methods an API exposes, whatever framework serves it (Connexion, FastAPI exports, Spring/Swashbuckle
output). The endpoints are labelled `openapi` and say they come from the contract: the contract is what the service is meant to
serve, and may list more or fewer routes than the code registers.
"""

from __future__ import annotations

import json
import re

_NAME = re.compile(r"^(openapi|swagger)[\w.\-]*\.(json|ya?ml)$", re.I)
_METHODS = ("get", "put", "post", "delete", "options", "head", "patch")
_MAX_BYTES = 4_000_000


def is_contract_file(file_name: str) -> bool:
    return bool(_NAME.match(file_name))


def extract_openapi_routes(text: str, rel_path: str) -> list[dict]:
    """Paths x methods of an OpenAPI 3 or Swagger 2 document; the base path (`basePath`, or the path of `servers[0].url`) is prepended.
    A file that does not parse, or has no `paths` mapping, yields nothing."""
    if len(text) > _MAX_BYTES:
        return []
    try:
        if rel_path.lower().endswith(".json"):
            document = json.loads(text)
        else:
            import yaml

            document = yaml.safe_load(text)
    except Exception:  # noqa: BLE001 - an unreadable document is not an error for the scan
        return []
    if not isinstance(document, dict) or not isinstance(document.get("paths"), dict):
        return []
    if "openapi" not in document and "swagger" not in document:
        return []
    base = ""
    if isinstance(document.get("basePath"), str):
        base = document["basePath"]
    elif isinstance(document.get("servers"), list) and document["servers"] and isinstance(document["servers"][0], dict):
        url = document["servers"][0].get("url")
        if isinstance(url, str):
            match = re.match(r"^(?:[a-z][a-z0-9+.\-]*:)?//[^/]*(/.*)?$", url) or re.match(r"^(/.*)$", url)
            base = (match.group(1) or "") if match else ""
    base = base.rstrip("/")
    entries: list[dict] = []
    for path, item in document["paths"].items():
        if not isinstance(path, str) or not isinstance(item, dict) or not path.startswith("/"):
            continue
        for method in _METHODS:
            operation = item.get(method)
            if operation is None and method not in item:
                continue
            handler = operation.get("operationId") if isinstance(operation, dict) else None
            entries.append({"method": method.upper(), "path": base + path, "framework": "openapi", "file": rel_path, "line": 1,
                            "handler": handler if isinstance(handler, str) else "unknown", "unresolved": False,
                            "note": "from the API contract, not from code: the service may register more or fewer routes"})
    return entries
