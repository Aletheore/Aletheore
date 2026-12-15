"""Extract GraphQL and gRPC contract operations without executing generators or services."""
from __future__ import annotations

import re

_TOKEN = re.compile(r'(?P<space>\s+)|(?P<comment>\#[^\n]*|//[^\n]*|/\*[\s\S]*?\*/)|(?P<block>"""[\s\S]*?""")|(?P<string>"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')|(?P<name>[_A-Za-z][_0-9A-Za-z]*)|(?P<punct>[!$():=@\[\]{}|&;.,])|(?P<other>.)')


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
    for i in range(len(tokens) - 1):
        if tokens[i][0] != "schema":
            continue
        opening = next((j for j in range(i + 1, min(i + 8, len(tokens))) if tokens[j][0] == "{"), None)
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
                    "method": method, "path": f"/{type_name}/{name}", "protocol": "graphql",
                    "framework": "graphql_schema", "file": rel_path, "line": tokens[cursor][1],
                    "handler": f"{type_name}.{name}", "operationId": f"{type_name}.{name}",
                    "evidence_type": "contract", "confidence": "matched",
                })
                if len(operations) >= 50_000:
                    break
                cursor = after + 1
            else:
                cursor += 1
    unique = {}
    for operation in operations:
        unique.setdefault((operation["method"], operation["path"], operation["file"]), operation)
    return list(unique.values())


def extract_proto_rpc_operations(text: str, rel_path: str) -> list[dict]:
    tokens = _tokens(text)
    if len(tokens) > 500_000:
        return []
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
                })
                if len(operations) >= 50_000:
                    return operations
            cursor += 1
    return operations
