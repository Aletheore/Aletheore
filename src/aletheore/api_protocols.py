"""Extract GraphQL and gRPC contract operations without executing generators or services."""
from __future__ import annotations

import re
import json

_TOKEN = re.compile(r'(?P<space>\s+)|(?P<comment>\#[^\n]*|//[^\n]*|/\*[\s\S]*?(?:\*/|\Z))|(?P<block>"""[\s\S]*?""")|(?P<string>"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')|(?P<name>[_A-Za-z][_0-9A-Za-z]*)|(?P<punct>[!$():=@\[\]{}|&;.,])|(?P<other>.)')


def _tokens(text: str) -> list[tuple[str, int]]:
    result = []
    line = 1
    for match in _TOKEN.finditer(text):
        value = match.group()
        kind = match.lastgroup
        if kind not in {"space", "comment", "block", "string"}:
            result.append((value, line))
        line += value.count("\n")
    return result


def _matching(tokens: list[tuple[str, int]], start: int, left: str, right: str) -> int | None:
    depth = 0
    for index in range(start, len(tokens)):
        value = tokens[index][0]
        if value == left:
            depth += 1
        elif value == right:
            depth -= 1
            if depth == 0:
                return index
    return None


def extract_graphql_operations(text: str, rel_path: str) -> list[dict]:
    tokens = _tokens(text)
    if len(tokens) > 500_000:
        return []
    roots = {"Query": "QUERY", "Mutation": "MUTATION", "Subscription": "SUBSCRIPTION"}
    # Respect schema blocks that rename GraphQL's conventional root types.
    brace_depth = 0
    for i in range(len(tokens) - 1):
        tok = tokens[i][0]
        if tok == "{":
            brace_depth += 1
            continue
        if tok == "}":
            brace_depth = max(0, brace_depth - 1)
            continue
        if brace_depth != 0 or tok != "schema" or tokens[i + 1][0] not in {"{", "@"}:
            continue
        opening = None
        cursor = i + 1
        while cursor < min(i + 80, len(tokens)):
            cand = tokens[cursor][0]
            if cand == "{":
                opening = cursor
                break
            if cand == "(":
                end_args = _matching(tokens, cursor, "(", ")")
                cursor = (end_args if end_args is not None else cursor) + 1
                continue
            if cand in {"type", "input", "interface", "enum", "union", "scalar", "directive", "extend"}:
                break
            cursor += 1
        closing = _matching(tokens, opening, "{", "}") if opening is not None else None
        if closing is None:
            continue
        roots = {}
        j = opening + 1
        while j + 2 < closing:
            operation, colon, type_name = (tokens[j][0], tokens[j + 1][0], tokens[j + 2][0])
            if operation in {"query", "mutation", "subscription"} and colon == ":":
                roots[type_name] = operation.upper()
            j += 1

    operations = []
    for index in range(len(tokens) - 2):
        if tokens[index][0] != "type" or tokens[index + 1][0] not in roots:
            continue
        type_name, method = tokens[index + 1][0], roots[tokens[index + 1][0]]
        opening = next((j for j in range(index + 2, min(index + 80, len(tokens))) if tokens[j][0] == "{"), None)
        closing = _matching(tokens, opening, "{", "}") if opening is not None else None
        if closing is None:
            continue
        depth = 1
        cursor = opening + 1
        while cursor < closing:
            value = tokens[cursor][0]
            if value == "{":
                depth += 1
                cursor += 1
                continue
            if value == "}":
                depth -= 1
                cursor += 1
                continue
            if value == "(" and depth == 1:
                # a directive's arguments (`@deprecated(reason: "..")`, `@tag(name: "..")`) look like `name:` fields
                end_args = _matching(tokens, cursor, "(", ")")
                cursor = (end_args if end_args is not None else cursor) + 1
                continue
            if depth != 1 or not re.fullmatch(r"[_A-Za-z][_0-9A-Za-z]*", value) or (cursor > 0 and tokens[cursor - 1][0] == "@"):
                cursor += 1
                continue
            name = value
            after = cursor + 1
            if after < closing and tokens[after][0] == "(":
                end_args = _matching(tokens, after, "(", ")")
                if end_args is None:
                    cursor += 1
                    continue
                after = end_args + 1
            if after < closing and tokens[after][0] == ":":
                operations.append({
                    "method": None, "path": "", "protocol": "graphql",
                    "operation": method.lower(), "field": name,
                    "framework": "graphql_schema", "file": rel_path, "line": tokens[cursor][1],
                    "handler": name, "operationId": f"{type_name}.{name}",
                    "evidence_type": "contract", "confidence": "matched",
                })
                if len(operations) >= 50_000:
                    break
                cursor = after + 1
            else:
                cursor += 1
    unique = {}
    for operation in operations:
        unique.setdefault((operation["operation"], operation["field"], operation["file"]), operation)
    return list(unique.values())


def extract_proto_rpc_operations(text: str, rel_path: str) -> list[dict]:
    tokens = _tokens(text)
    if len(tokens) > 500_000:
        return []
    go_package_match = re.search(r'(?m)\boption\s+go_package\s*=\s*"([^"\r\n]+)"\s*;', text)
    go_package = go_package_match.group(1) if go_package_match else None
    java_package_match = re.search(r'(?m)\boption\s+java_package\s*=\s*"([^"\r\n]+)"\s*;', text)
    java_package = java_package_match.group(1) if java_package_match else None
    csharp_namespace_match = re.search(r'(?m)\boption\s+csharp_namespace\s*=\s*"([^"\r\n]+)"\s*;', text)
    csharp_namespace = csharp_namespace_match.group(1) if csharp_namespace_match else None
    php_namespace_match = re.search(r'(?m)\boption\s+php_namespace\s*=\s*"([^"\r\n]+)"\s*;', text)
    php_namespace = php_namespace_match.group(1).replace('\\\\', '\\') if php_namespace_match else None
    package = ""
    for index in range(len(tokens) - 2):
        if tokens[index][0] == "package":
            names = []
            cursor = index + 1
            while cursor < len(tokens) and tokens[cursor][0] != ";":
                if tokens[cursor][0] != ".":
                    names.append(tokens[cursor][0])
                cursor += 1
            package = ".".join(names)
            break
    operations = []
    for index in range(len(tokens) - 2):
        if tokens[index][0] != "service":
            continue
        service = tokens[index + 1][0]
        opening = next((j for j in range(index + 2, min(index + 20, len(tokens))) if tokens[j][0] == "{"), None)
        closing = _matching(tokens, opening, "{", "}") if opening is not None else None
        if closing is None:
            continue
        depth = 1
        cursor = opening + 1
        while cursor < closing:
            value = tokens[cursor][0]
            if value == "{":
                depth += 1
            elif value == "}":
                depth -= 1
            elif depth == 1 and value == "rpc" and cursor + 1 < closing:
                rpc = tokens[cursor + 1][0]
                qualified = f"{package}.{service}" if package else service
                operations.append({
                    "method": "RPC", "path": f"/{qualified}/{rpc}", "protocol": "rpc",
                    "framework": "protobuf", "file": rel_path, "line": tokens[cursor + 1][1],
                    "handler": f"{qualified}.{rpc}", "operationId": f"{qualified}.{rpc}",
                    "service": qualified, "evidence_type": "contract", "confidence": "matched",
                    **({"go_package": go_package} if go_package else {}),
                    **({"java_package": java_package} if java_package else {}),
                    **({"csharp_namespace": csharp_namespace} if csharp_namespace else {}),
                    **({"php_namespace": php_namespace} if php_namespace else {}),
                })
                if len(operations) >= 50_000:
                    return operations
            cursor += 1
    return operations


def is_pact_file(rel_path: str) -> bool:
    parts = [part.casefold() for part in rel_path.replace("\\", "/").split("/")]
    name = parts[-1]
    if not name.endswith(".json") or len(name) > 255:
        return False
    # Pact writes to `pacts/` by default, but teams commit them under `pact/` or name the file after the tool
    # (`web-api.pact.json`, `pact-consumer.json`); the content check in extract_pact_interactions decides.
    return bool({"pacts", "pact"} & set(parts[:-1])) or "pact" in name


def extract_pact_interactions(text: str, rel_path: str) -> list[dict]:
    try:
        document = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(document, dict) or not isinstance(document.get("interactions"), list):
        return []
    consumer = document.get("consumer") or {}
    provider = document.get("provider") or {}
    provider_name = provider.get("name") if isinstance(provider, dict) else None
    consumer_name = consumer.get("name") if isinstance(consumer, dict) else None
    operations = []
    for interaction in document["interactions"]:
        if not isinstance(interaction, dict):
            continue
        request = interaction.get("request") or {}
        method = request.get("method") if isinstance(request, dict) else None
        path = request.get("path") if isinstance(request, dict) else None
        if not isinstance(method, str) or not isinstance(path, str) or not path.startswith("/"):
            continue
        method = method.upper()
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE"}:
            continue
        description = interaction.get("description")
        operations.append({
            "method": method, "path": path.split("?", 1)[0], "protocol": "pact",
            "framework": "pact", "file": rel_path, "line": 1,
            "handler": str(description or "consumer interaction")[:500],
            "operationId": str(description)[:500] if description else None,
            "service": str(provider_name)[:200] if provider_name else "unknown provider",
            "consumer": str(consumer_name)[:200] if consumer_name else "unknown consumer",
            "evidence_type": "contract", "confidence": "matched",
        })
    return operations[:50_000]
