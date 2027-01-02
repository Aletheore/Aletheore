"""Remove Go SSRF taint hits whose only apparent sink is an ordinary Get call."""

from __future__ import annotations

from pathlib import Path

from aletheore.safe_io import read_bytes_or_none


def _text(source: bytes, node) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _walk(node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.named_children))


def _function_for(node):
    current = node
    while current is not None:
        if current.type in {"function_declaration", "method_declaration", "func_literal"}:
            return current
        current = current.parent
    return None


_GO_SCOPES = {
    "block", "if_statement", "for_statement", "expression_switch_statement",
    "type_switch_statement", "select_statement", "case_clause",
}


def _scope_path(node) -> tuple[int, ...]:
    current = node
    scopes = []
    while current is not None:
        if current.type in _GO_SCOPES:
            scopes.append(current.start_byte)
        current = current.parent
    return tuple(reversed(scopes))


def _get_aliases(function, source: bytes, call) -> tuple[set[str], set[str]]:
    call_scope = _scope_path(call)
    visible: dict[str, tuple[int, int, str | None]] = {}
    for node in _walk(function):
        if node.start_byte >= call.start_byte:
            continue
        if node.type == "short_var_declaration":
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
        elif node.type == "var_spec":
            left = node.child_by_field_name("name")
            right = node.child_by_field_name("value")
        else:
            continue
        if left is None or right is None:
            continue
        targets = list(left.named_children) if left.type == "expression_list" else [left]
        values = list(right.named_children) if right.type == "expression_list" else [right]
        declaration_scope = _scope_path(node)
        if len(declaration_scope) > len(call_scope) or call_scope[:len(declaration_scope)] != declaration_scope:
            continue
        for index, target in enumerate(targets):
            if target.type != "identifier":
                continue
            value = values[index] if index < len(values) else (values[0] if len(values) == 1 else None)
            expression = _text(source, value).strip() if value is not None else ""
            kind = "query" if ".URL.Query()" in expression else "header" if expression.endswith(".Header") else None
            name = _text(source, target)
            current = visible.get(name)
            candidate = (len(declaration_scope), node.start_byte, kind)
            if current is None or candidate[:2] >= current[:2]:
                visible[name] = candidate
    query_names = {name for name, (_depth, _position, kind) in visible.items() if kind == "query"}
    header_names = {name for name, (_depth, _position, kind) in visible.items() if kind == "header"}
    return query_names, header_names


def _is_ordinary_get_receiver(receiver, source: bytes, function, call) -> bool:
    if receiver is None:
        return False
    text = _text(source, receiver).strip()
    if text.endswith(".URL.Query()") or text.endswith(".Header"):
        return True
    if receiver.type != "identifier" or function is None:
        return False
    queries, headers = _get_aliases(function, source, call)
    return text in queries or text in headers


def _go_line_has_http_sink(calls, source: bytes) -> bool:
    for call in calls:
        target = call.child_by_field_name("function")
        if target is None or target.type != "selector_expression":
            continue
        receiver = target.child_by_field_name("operand")
        name_node = target.child_by_field_name("field")
        if receiver is None or name_node is None:
            continue
        receiver_text = _text(source, receiver).strip()
        name = _text(source, name_node).strip()
        # Keep package-qualified standard-library calls. Method calls on client
        # variables stay candidates unless the receiver is one of the known
        # request-query or response-header accessor shapes below.
        if receiver.type == "identifier" and receiver_text == "http" and name in {"Get", "Post", "PostForm"}:
            return True
        if name == "Get" and not _is_ordinary_get_receiver(
            receiver, source, _function_for(call), call,
        ):
            return True
        if name == "Do":
            return True
    return False


def filter_go_ssrf_non_http_get_findings(results: list[dict], repo_path: Path) -> list[dict]:
    """Drop only Go SSRF hits explained by request-query/header ``Get`` calls.

    Semgrep's Go OSS taint mode cannot type-resolve the receiver in
    ``$CLIENT.Get``. That pattern also matches ``r.URL.Query().Get`` and
    ``resp.Header.Get``. This parser-backed filter removes a finding only when
    every call on its reported line is a recognized request-query or header
    accessor and there is no HTTP request sink on that line. Parse/read/path
    uncertainty preserves the original candidate.
    """
    from tree_sitter import Parser

    from aletheore.scanner.graph import GO_LANGUAGE

    root = repo_path.resolve()
    parsed: dict[Path, tuple[bytes, object, dict[int, list[object]]] | None] = {}
    filtered: list[dict] = []
    for item in results:
        if not isinstance(item, dict) or str(item.get("check_id") or "").rsplit(".", 1)[-1] != "ssrf-go-hint":
            filtered.append(item)
            continue
        raw_path = item.get("path")
        line = (item.get("start") or {}).get("line")
        if not isinstance(raw_path, str) or not isinstance(line, int) or line < 1:
            filtered.append(item)
            continue
        candidate = Path(raw_path)
        if not candidate.is_absolute():
            candidate = root / candidate
        try:
            candidate = candidate.resolve()
            candidate.relative_to(root)
        except (OSError, ValueError):
            filtered.append(item)
            continue
        if candidate.suffix.lower() != ".go":
            filtered.append(item)
            continue
        if candidate not in parsed:
            source = read_bytes_or_none(candidate)
            if source is None:
                parsed[candidate] = None
            else:
                tree = Parser(GO_LANGUAGE).parse(source)
                if tree.root_node.has_error:
                    parsed[candidate] = None
                else:
                    calls_by_line: dict[int, list[object]] = {}
                    for node in _walk(tree.root_node):
                        if node.type == "call_expression":
                            calls_by_line.setdefault(node.start_point.row + 1, []).append(node)
                    parsed[candidate] = (source, tree.root_node, calls_by_line)
        entry = parsed[candidate]
        if entry is None:
            filtered.append(item)
            continue
        source, _tree, calls_by_line = entry
        line_calls = calls_by_line.get(line, [])
        calls = []
        for node in line_calls:
            target = node.child_by_field_name("function")
            name = target.child_by_field_name("field") if target is not None and target.type == "selector_expression" else None
            if name is not None and _text(source, name).strip() == "Get":
                calls.append(node)
        if calls and not _go_line_has_http_sink(line_calls, source):
            # The remaining method calls are all provably ordinary Get
            # accessors. Other unresolved method shapes remain visible.
            if all(
                (target := call.child_by_field_name("function")) is not None
                and target.type == "selector_expression"
                and (name := target.child_by_field_name("field")) is not None
                and _text(source, name).strip() == "Get"
                and _is_ordinary_get_receiver(
                    target.child_by_field_name("operand"), source, _function_for(call), call,
                )
                for call in calls
            ):
                continue
        filtered.append(item)
    return filtered
