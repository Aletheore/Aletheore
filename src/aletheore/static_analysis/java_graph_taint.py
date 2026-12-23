"""Cross-file Java request-to-response checks backed by Aletheore call edges."""

from __future__ import annotations

from pathlib import Path

import tree_sitter_java
from tree_sitter import Language, Node, Parser

from aletheore.call_edges import build_call_graph
from .java_constant_branch import (
    _assignment_pairs,
    _ancestors,
    _children,
    _dead_assignments,
    _eval_constant,
    _helper_returns_html_sanitized_value,
    _helper_returns_safe_literal_list_value,
    _helper_returns_safe_literal_map_value,
    _identifier,
    _is_tainted_expression,
    _method_parameters,
    _text,
    _UNKNOWN,
    _walk,
)

_JAVA_WRITER_METHODS = {"print", "println", "write", "append", "printf", "format"}
_JAVA_HTML_SANITIZERS = {"forHtml", "htmlEscape", "escapeHtml", "escapeHtml4", "encodeForHTML"}


def java_graph_xss_findings(repo_path: Path) -> list[dict]:
    """Return Java XSS candidates where an exact local call edge carries a wrapper source.

    The wrapper must return a direct servlet request source. The caller-side
    flow is limited to local assignments and the response writer sinks already
    used by the Java XSS rule. Unresolved and inferred call edges are ignored.
    """
    root = Path(repo_path).resolve()
    try:
        graph = build_call_graph(root, languages=["java"])
    except Exception:  # noqa: BLE001 - an unavailable graph must not fail static analysis
        return []

    parser = Parser(Language(tree_sitter_java.language()))
    parsed: dict[str, tuple[bytes, Node] | None] = {}

    def parsed_file(relative: str) -> tuple[bytes, Node] | None:
        if relative not in parsed:
            candidate = root / relative
            try:
                source = candidate.read_bytes()
                tree = parser.parse(source)
                parsed[relative] = None if tree.root_node.has_error else (source, tree.root_node)
            except (OSError, ValueError):
                parsed[relative] = None
        return parsed[relative]

    def containing_method(source: bytes, tree: Node, line: int, start_line: int | None = None) -> Node | None:
        candidates = [
            node for node in _walk(tree)
            if node.type == "method_declaration"
            and node.start_point.row + 1 <= line <= node.end_point.row + 1
            and (start_line is None or node.start_point.row + 1 == start_line)
        ]
        return min(candidates, key=lambda item: item.end_byte - item.start_byte) if candidates else None

    def source_return(method: Node, source: bytes) -> bool:
        method_text = _text(source, method)
        cookie_source = "getCookies(" in method_text and "getValue(" in method_text
        local_sources: set[str] = set()
        for node in _walk(method):
            if node.type == "variable_declarator":
                value = node.child_by_field_name("value")
                name = _identifier(node.child_by_field_name("name"))
                if name and value is not None and _is_tainted_expression(value, local_sources, source, cookie_source):
                    local_sources.add(name)
        returns = [node for node in _walk(method) if node.type == "return_statement" and node.named_children]
        return any(
            _return_expression_is_unsanitized(node.named_children[0], method, source, local_sources, cookie_source)
            for node in returns
        )

    def _return_expression_is_unsanitized(
        expression: Node,
        method: Node,
        source: bytes,
        local_sources: set[str],
        cookie_source: bool,
    ) -> bool:
        sanitizer_calls = [
            node for node in _walk(expression)
            if node.type == "method_invocation"
            and _identifier(node.child_by_field_name("name")) in _JAVA_HTML_SANITIZERS
        ]
        if sanitizer_calls and sanitizer_calls[0] == expression:
            return False
        returned_name = _identifier(expression)
        if returned_name:
            prior_assignments = [
                value for name, value in _assignment_pairs(method)
                if name == returned_name and value.start_byte < expression.start_byte
            ]
            if prior_assignments:
                last = max(prior_assignments, key=lambda value: value.start_byte)
                if last.type == "method_invocation" and _identifier(last.child_by_field_name("name")) in _JAVA_HTML_SANITIZERS:
                    return False
        return _is_tainted_expression(expression, local_sources, source, cookie_source)

    def assignment_target(method: Node, call: Node) -> str | None:
        matches: list[tuple[int, str]] = []
        for node in _walk(method):
            if node.type == "variable_declarator":
                expression = node.child_by_field_name("value")
                target = _identifier(node.child_by_field_name("name"))
            elif node.type == "assignment_expression":
                expression = node.child_by_field_name("right")
                target = _identifier(node.child_by_field_name("left"))
            else:
                continue
            if (
                expression is not None and target is not None
                and expression.start_byte <= call.start_byte <= call.end_byte <= expression.end_byte
            ):
                matches.append((expression.end_byte - expression.start_byte, target))
        return min(matches)[1] if matches else None

    def writer_names(method: Node, source: bytes) -> set[str]:
        names: set[str] = set()
        for node in _walk(method):
            if node.type != "variable_declarator":
                continue
            name = _identifier(node.child_by_field_name("name"))
            value = node.child_by_field_name("value")
            if name and value is not None and "getWriter(" in _text(source, value):
                names.add(name)
        return names

    findings: dict[tuple[str, int], dict] = {}
    target_kinds: dict[tuple[str, int], str] = {}

    def target_kind(file_name: str, definition_line: int) -> str:
        key = (file_name, definition_line)
        if key in target_kinds:
            return target_kinds[key]
        data = parsed_file(file_name)
        method = containing_method(*data, definition_line, definition_line) if data is not None else None
        if method is None or data is None:
            target_kinds[key] = "unknown"
            return "unknown"
        source, _tree = data
        if source_return(method, source):
            target_kinds[key] = "source"
            return "source"
        parameters = _method_parameters(method) or []
        if parameters and _helper_returns_html_sanitized_value(method, source, set(parameters)):
            target_kinds[key] = "sanitizer"
            return "sanitizer"
        if parameters and _helper_returns_independent_value(method, source, set(parameters)):
            target_kinds[key] = "safe"
            return "safe"
        target_kinds[key] = "unknown"
        return "unknown"

    def _helper_returns_independent_value(method: Node, source: bytes, parameters: set[str]) -> bool:
        if _helper_returns_safe_literal_list_value(method, source, parameters):
            return True
        if _helper_returns_safe_literal_map_value(method, source, parameters):
            return True
        cookie_source = "getCookies(" in _text(source, method) and "getValue(" in _text(source, method)
        dead = _dead_assignments(method, source, cookie_source, parameters)
        returns = [node for node in _walk(method) if node.type == "return_statement" and node.named_children]
        if len(returns) != 1:
            return False
        returned = _identifier(returns[0].named_children[0])
        if returned is None:
            return False
        return any(
            name == returned
            and branch_line < returns[0].start_point.row + 1
            and not any(
                assigned_name == returned
                and branch_end < assigned_expression.start_byte < returns[0].start_byte
                for assigned_name, assigned_expression in _assignment_pairs(method)
            )
            for name, branch_end, branch_line in dead
        )

    sanitizer_call_sites = {
        (edge.caller_file, edge.caller, edge.line)
        for edge in graph.edges
        if edge.confidence in {"resolved", "exact"}
        and target_kind(edge.callee_file, edge.callee_line) in {"sanitizer", "safe"}
    }
    for edge in graph.edges:
        if edge.confidence not in {"resolved", "exact"}:
            continue
        target_key = (edge.callee_file, edge.callee_line)
        if target_kind(*target_key) != "source":
            continue

        caller_data = parsed_file(edge.caller_file)
        if caller_data is None:
            continue
        source, tree = caller_data
        method = containing_method(source, tree, edge.line)
        if method is None:
            continue
        call_name = edge.callee.rsplit(".", 1)[-1]
        candidates = [
            node for node in _walk(method)
            if node.type == "method_invocation"
            and (name_node := node.child_by_field_name("name")) is not None
            and name_node.start_point.row + 1 == edge.line
            and _identifier(name_node) == call_name
        ]
        if len(candidates) > 1:
            # Several calls of the same name on one line: the edge's column
            # says which one it is, and without a match the flow is unknown.
            candidates = [
                node for node in candidates
                if node.child_by_field_name("name").start_point.column == edge.col
            ]
        if len(candidates) != 1:
            continue
        source_call = candidates[0]
        target_name = assignment_target(method, source_call)
        if target_name is None:
            continue

        def is_sanitizer_call(node: Node, caller_file: str = edge.caller_file, caller_name: str = edge.caller) -> bool:
            if node.type != "method_invocation":
                return False
            if _identifier(node.child_by_field_name("name")) in _JAVA_HTML_SANITIZERS:
                return True
            return (caller_file, caller_name, node.start_point.row + 1) in sanitizer_call_sites

        def unsanitized_identifiers(expression: Node, is_sanitizer_call=is_sanitizer_call) -> set[str]:
            # Names read outside every sanitizer call. A sanitizer that covers
            # only part of the value (escapeHtml(s) + s) leaves the rest raw.
            names: set[str] = set()
            stack = [expression]
            while stack:
                current = stack.pop()
                if is_sanitizer_call(current):
                    continue
                if current.type == "identifier":
                    names.add(current.text.decode("utf-8", errors="replace"))
                stack.extend(current.named_children)
            return names

        tainted = {target_name}
        list_names = {
            _identifier(node.child_by_field_name("name"))
            for node in _walk(method)
            if node.type == "variable_declarator"
            and (value := node.child_by_field_name("value")) is not None
            and any(kind in _text(source, value) for kind in ("ArrayList", "LinkedList"))
            and _identifier(node.child_by_field_name("name")) is not None
        }
        list_values: dict[str, list[str]] = {name: [] for name in list_names if name}
        writers = writer_names(method, source)
        # Walk assignments, list changes and sinks in source order from the
        # end of the source call, so each sink sees the taint that holds where
        # it runs.
        events = sorted(
            (
                node for node in _walk(method)
                if node.start_byte > source_call.end_byte
                and (
                    node.type in {"assignment_expression", "variable_declarator"}
                    or (
                        node.type == "method_invocation"
                        and _identifier(node.child_by_field_name("name")) in {"add", "remove", "clear"}
                        and _identifier(node.child_by_field_name("object")) in list_values
                    )
                    or (
                        node.type == "method_invocation"
                        and _identifier(node.child_by_field_name("name")) in _JAVA_WRITER_METHODS
                    )
                )
            ),
            key=lambda node: node.start_byte,
        )
        sinks: list[Node] = []
        for event in events:
            if event.type == "method_invocation" and _identifier(event.child_by_field_name("name")) in _JAVA_WRITER_METHODS:
                receiver_node = event.child_by_field_name("object")
                receiver_text = _text(source, receiver_node) if receiver_node is not None else ""
                if "getWriter(" not in receiver_text and _identifier(receiver_node) not in writers:
                    continue
                arguments = event.child_by_field_name("arguments")
                if arguments is not None and unsanitized_identifiers(arguments) & tainted:
                    sinks.append(event)
                continue
            conditional = any(parent.type in {
                "if_statement", "switch_statement", "switch_expression", "for_statement", "while_statement", "do_statement", "try_statement",
            } for parent in _ancestors(event) if parent is not method)
            if event.type == "method_invocation":
                receiver = _identifier(event.child_by_field_name("object"))
                method_name = _identifier(event.child_by_field_name("name"))
                arguments = event.child_by_field_name("arguments")
                args = _children(arguments) if arguments is not None else []
                if receiver not in list_values:
                    continue
                if method_name == "clear":
                    if not conditional:
                        list_values[receiver].clear()
                    continue
                if method_name == "add" and args:
                    if len(args) == 1:
                        insertion_index, item = len(list_values[receiver]), args[0]
                    elif len(args) == 2:
                        index = _eval_constant(args[0], source, {})
                        if not isinstance(index, int) or not 0 <= index <= len(list_values[receiver]):
                            list_values[receiver].append("unknown")
                            continue
                        insertion_index, item = index, args[1]
                    else:
                        list_values[receiver].append("unknown")
                        continue
                    status = "tainted" if unsanitized_identifiers(item) & tainted else (
                        "safe" if _eval_constant(item, source, {}) is not _UNKNOWN else "unknown"
                    )
                    list_values[receiver].insert(insertion_index, status)
                elif method_name == "remove" and args and not conditional:
                    index = _eval_constant(args[0], source, {})
                    if isinstance(index, int) and 0 <= index < len(list_values[receiver]):
                        list_values[receiver].pop(index)
                continue

            is_declaration = event.type == "variable_declarator"
            left = _identifier(event.child_by_field_name("name" if is_declaration else "left"))
            right = event.child_by_field_name("value" if is_declaration else "right")
            if not left or right is None:
                continue
            if (list_get := next((
                call for call in _walk(right)
                if call.type == "method_invocation"
                and _identifier(call.child_by_field_name("name")) == "get"
                and _identifier(call.child_by_field_name("object")) in list_values
            ), None)) is not None:
                receiver = _identifier(list_get.child_by_field_name("object"))
                arguments = list_get.child_by_field_name("arguments")
                args = _children(arguments) if arguments is not None else []
                index = _eval_constant(args[0], source, {}) if args else None
                values = list_values[receiver]
                status = values[index] if isinstance(index, int) and 0 <= index < len(values) else (
                    "tainted" if "tainted" in values else "unknown"
                )
                if status == "tainted" or unsanitized_identifiers(right) & tainted:
                    tainted.add(left)
                elif status == "safe" and not conditional:
                    tainted.discard(left)
            elif unsanitized_identifiers(right) & tainted:
                tainted.add(left)
            elif not conditional:
                tainted.discard(left)

        for node in sinks:
            relative = edge.caller_file.replace("\\", "/")
            key = (relative, node.start_point.row + 1)
            findings[key] = {
                "check_id": "java-xss-taint",
                "path": str(root / relative),
                "start": {"line": node.start_point.row + 1, "col": node.start_point.column + 1},
                "end": {"line": node.end_point.row + 1, "col": node.end_point.column + 1},
                "extra": {
                    "severity": "WARNING",
                    "message": "Request data returned by a local helper reaches a raw response writer.",
                    "metadata": {"category": "security", "confidence": "MEDIUM", "cwe": "CWE-79", "hint": True},
                },
            }
    return list(findings.values())
