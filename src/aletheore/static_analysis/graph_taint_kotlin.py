"""Bounded Aletheore-native Kotlin cross-file SQL candidates."""

from __future__ import annotations

import ast as python_ast
import re
from pathlib import Path

from aletheore.call_edges.model import CallEdge, CallGraph
from aletheore.call_edges.kotlin import _parse_kotlin
from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import _iter_source_files
from aletheore.static_analysis.graph_taint import (
    trusted_call_edges,
    _taint_binding_name,
    _Function,
    _MAX_AST_NODES_PER_FILE,
    _MAX_CALL_EDGES,
    _MAX_FLOW_STATES,
    _MAX_PYTHON_FILES,
    _SQL_LITERAL,
    _contains_identifier_base,
    _route_parameter_names, _route_endpoint_index,
    _route_functions,
    _text,
    _walk,
)
from aletheore.static_analysis.graph_guard_facts import attach_inferred, guard_annotation
from aletheore.static_analysis.graph_taint_flow import (
    Binding, ClassModel, Flow, LanguageAdapter, conditional_write_may_skip, fx_contains, fx_event, fx_flows, fx_steps,
    make_base_of, make_path_of, use_fx, constructor_suffix, pick_constructor,
)
from aletheore.static_analysis.graph_taint_models import (
    is_framework_handler_parameter_source, is_header_log_sanitizer, is_html_sanitizer,
    is_ldap_filter_sanitizer,
    is_path_containment_guard, is_sensitive_request_source, is_structured_json_source,
    request_source_text,
)

_contains_identifier = fx_contains(_contains_identifier_base)
_KOTLIN_SQL_SINKS = {"execSQL", "rawQuery", "query", "executeQuery", "executeUpdate", "prepareStatement", "exec", "createQuery"}
_KOTLIN_SPRING_JDBC_SQL_SINKS = {
    "queryForObject", "queryForList", "queryForMap", "queryForRowSet", "queryForLong", "queryForInt",
    "update", "batchUpdate",
}
_KOTLIN_SPRING_JDBC_RECEIVER_TYPES = {"JdbcOperations", "JdbcTemplate", "NamedParameterJdbcTemplate"}
_KOTLIN_HTTP_METHODS = {"get", "post", "put", "patch", "delete"}
_KOTLIN_NOSQL_QUERY_METHODS = {
    "find", "findone", "countdocuments", "distinct", "updateone", "updatemany",
    "replaceone", "deleteone", "deletemany", "findoneandupdate", "findoneandreplace",
    "findoneanddelete", "aggregate",
}


def _kotlin_functions(repo_path: Path):
    indexed: dict[tuple[str, str], list[_Function]] = {}
    skipped: list[dict] = []
    class_index: dict[str, list[str]] = {}
    files_seen = 0
    for path in _iter_source_files(repo_path):
        if path.suffix != ".kt":
            continue
        files_seen += 1
        relative = path.relative_to(repo_path).as_posix()
        if files_seen > _MAX_PYTHON_FILES:
            skipped.append({"reason": f"Kotlin graph-taint pass reached its {_MAX_PYTHON_FILES}-file limit"})
            break
        source = read_bytes_or_none(path)
        if source is None:
            skipped.append({"path": relative, "reason": "Kotlin file was unreadable"})
            continue
        source, root = _parse_kotlin(source)
        if sum(1 for _ in _walk(root)) > _MAX_AST_NODES_PER_FILE:
            skipped.append({"path": relative, "reason": f"Kotlin AST exceeded its {_MAX_AST_NODES_PER_FILE}-node graph-taint limit"})
            continue
        for node in _walk(root):
            if node.type == "class_declaration":
                _kotlin_index_class(node, source, class_index)
        for node in _walk(root):
            if node.type not in {"function_declaration", "secondary_constructor"}:
                continue
            if node.has_error:
                skipped.append({"path": relative, "line": node.start_point[0] + 1, "reason": "Kotlin function did not parse cleanly for graph-taint analysis"})
                continue
            name = node.child_by_field_name("name")
            secondary = node.type == "secondary_constructor"
            if name is None and not secondary:
                continue
            owner = node.parent
            while owner is not None and owner.type not in {"class_declaration", "object_declaration", "source_file"}:
                owner = owner.parent
            if secondary:
                owner_name = owner.child_by_field_name("name") if owner is not None else None
                if owner_name is None:
                    continue
                kinds = [
                    next((_text(source, item) for item in parameter.named_children if item.type == "user_type"), None)
                    for child in node.children if child.type == "function_value_parameters"
                    for parameter in child.named_children
                ]
                function_name = f"{_text(source, owner_name)}.{_text(source, owner_name)}" + constructor_suffix(kinds)
            else:
                function_name = _text(source, name)
            if not secondary and owner is not None and owner.type in {"class_declaration", "object_declaration"}:
                owner_name = owner.child_by_field_name("name")
                if owner_name is not None:
                    function_name = f"{_text(source, owner_name)}.{function_name}"
            params = next((child for child in node.children if child.type == "function_value_parameters"), None)
            parameters = []
            if params is not None:
                for parameter in params.named_children:
                    ident = next((item for item in parameter.children if item.type == "identifier"), None)
                    if ident is not None:
                        parameters.append(_text(source, ident))
            body = next((child for child in node.children if child.type == ("block" if secondary else "function_body")), None)
            scoped = tuple(_walk(body)) if body is not None else ()
            fn = _Function(
                relative, function_name, node.start_point[0] + 1, node, source, tuple(parameters),
                tuple(sorted((item for item in scoped if item.type in {"property_declaration", "assignment"}), key=lambda item: item.start_byte)),
                tuple(sorted((item for item in (*scoped, *_kotlin_delegation(node)) if item.type in {"call_expression", "constructor_delegation_call"}), key=lambda item: item.start_byte)),
            )
            object.__setattr__(fn, "class_index", class_index)  # shared per-load class table
            indexed.setdefault(fn.key, []).append(fn)
    return indexed, skipped


def _kotlin_is_source(node, source: bytes) -> bool:
    return request_source_text("kotlin", _text(source, node))


def _kotlin_sensitive_request_source(node, source: bytes) -> bool:
    return is_sensitive_request_source("kotlin", _text(source, node))


def _kotlin_sensitive_names_at(
    function: _Function, seeds: set[str], before_byte: int | None = None, fx=None,
) -> set[str]:
    """Track sensitive request fields and full Ktor/Spring request bodies."""
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left = assignment.child_by_field_name("left") or assignment.child_by_field_name("name")
        right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        name = _text(function.source, left)
        if fx_flows(
            fx, right, function.source, names,
            _kotlin_sensitive_request_source, _contains_identifier_base,
        ):
            names.add(name)
        elif not _kotlin_compound(assignment, function.source):
            names.discard(name)
    return names


def _kotlin_sensitive_log_sink(function: _Function, call, names: set[str]) -> bool:
    if call.type != "call_expression":
        return False
    function_node = call.child_by_field_name("function") or (call.named_children[0] if call.named_children else None)
    qualified = _text(function.source, function_node)
    method = _kotlin_call_name(call, function.source).casefold()
    receiver = qualified.rsplit(".", 1)[0].rstrip("?").casefold() if "." in qualified else ""
    if method not in {"trace", "debug", "info", "warn", "warning", "error", "severe", "log"} or not re.search(
        r"(?:^|\.)(?:logger|logging|log)$", receiver,
    ):
        return False
    args = _kotlin_arguments(call)
    values = args[1:] if method == "log" and len(args) > 1 else args
    return any(
        _kotlin_sensitive_request_source(value, function.source)
        or _contains_identifier(value, function.source, names)
        for value in values
    )


def _kotlin_call_name(call, source: bytes) -> str:
    function = call.child_by_field_name("function") or (call.named_children[0] if call.named_children else None)
    if function is None:
        return ""
    for item in reversed(list(_walk(function))):
        if item.type == "identifier":
            return _text(source, item)
    return _text(source, function).rsplit(".", 1)[-1]


def _kotlin_arguments(call):
    args = call.child_by_field_name("arguments") or next((item for item in call.named_children if item.type == "value_arguments"), None)
    return list(args.named_children) if args is not None else []


def _kotlin_flows(fx, node, source: bytes, names: set[str]) -> bool:
    if fx is None:
        return _kotlin_is_source(node, source) or _contains_identifier_base(node, source, names)
    return fx.flows(node, names)


def _kotlin_compound(assignment, source: bytes) -> bool:
    """True for ``x += y`` style updates, which can only add taint to ``x``."""
    left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
    if left is None or right is None:
        return False
    return source[left.end_byte:right.start_byte].decode("utf-8", errors="replace").strip() != "="


def _kotlin_tainted_names_at(
    function: _Function, seeds: set[str], before_byte: int | None = None, fx=None,
    preserve_conditional: bool = False,
) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left = assignment.child_by_field_name("left") or assignment.child_by_field_name("name")
        right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value")
        if left is None or right is None:
            continue
        name = _taint_binding_name(left, function.source)
        if name is None:
            continue
        name = _text(function.source, left)
        if _kotlin_compound(assignment, function.source):
            if _kotlin_flows(fx, right, function.source, names):
                names.add(name)
            continue
        if _kotlin_flows(fx, right, function.source, names):
            names.add(name)
        elif not (preserve_conditional and name in names and conditional_write_may_skip(assignment, function.node)):
            names.discard(name)
    return names


def _kotlin_is_html_sanitized(node, source: bytes) -> bool:
    if node.type != "call_expression":
        return False
    function = node.child_by_field_name("function") or (node.named_children[0] if node.named_children else None)
    return function is not None and is_html_sanitizer("kotlin", _text(source, function))


def _kotlin_html_tainted_names_at(function: _Function, seeds: set[str], before_byte: int | None = None, fx=None) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left = assignment.child_by_field_name("left") or assignment.child_by_field_name("name")
        right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value")
        if left is None or right is None:
            continue
        name = _taint_binding_name(left, function.source)
        if name is None:
            continue
        name = _text(function.source, left)
        if _kotlin_compound(assignment, function.source):
            if _kotlin_flows(fx, right, function.source, names):
                names.add(name)
            continue
        if _kotlin_is_html_sanitized(right, function.source):
            names.discard(name)
        elif _kotlin_ldap_expression_has_taint(right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _kotlin_is_xss_sink(function: _Function, call, tainted: set[str]) -> bool:
    function_node = call.child_by_field_name("function") or (call.named_children[0] if call.named_children else None)
    qualified = _text(function.source, function_node).casefold()
    if "webview" not in qualified or _kotlin_call_name(call, function.source) not in {"loadData", "loadDataWithBaseURL"}:
        return False
    args = _kotlin_arguments(call)
    if not args or _kotlin_is_html_sanitized(args[0], function.source):
        return False
    return _kotlin_is_source(args[0], function.source) or _contains_identifier(args[0], function.source, tainted)


def _kotlin_header_log_sanitized(node, source: bytes) -> bool:
    current = node
    controls: set[str] = set()
    while current.type == "value_argument" and current.named_children:
        current = current.named_children[-1]
    while current.type == "call_expression":
        function = current.child_by_field_name("function") or (current.named_children[0] if current.named_children else None)
        name = _kotlin_call_name(current, source)
        args = _kotlin_arguments(current)
        if function is None or name.casefold() != "replace" or len(args) != 2:
            return False
        if not is_header_log_sanitizer("kotlin", name):
            return False
        try:
            control = python_ast.literal_eval(_text(source, args[0].named_children[-1] if args[0].type == "value_argument" else args[0]))
            replacement = python_ast.literal_eval(_text(source, args[1].named_children[-1] if args[1].type == "value_argument" else args[1]))
        except (RecursionError, SyntaxError, ValueError):
            return False
        if control not in {"\r", "\n", "\\r", "\\n"} or replacement != "":
            return False
        controls.add(control)
        current = function.child_by_field_name("receiver") or (function.named_children[0] if function.named_children else None)
        if current is None:
            return False
    return controls in ({"\r", "\n"}, {"\\r", "\\n"})


def _kotlin_header_log_sink(function: _Function, call, tainted: set[str]) -> str | None:
    function_node = call.child_by_field_name("function") or (call.named_children[0] if call.named_children else None)
    qualified = _text(function.source, function_node)
    method = _kotlin_call_name(call, function.source).casefold()
    receiver = qualified.rsplit(".", 1)[0].casefold() if "." in qualified else ""
    args = _kotlin_arguments(call)
    if method in {"trace", "debug", "info", "warn", "warning", "error", "severe", "log"} and re.search(r"(?:^|\.)(?:logger|logging|log)$", receiver):
        values = args[1:2] if method == "log" and len(args) > 1 else args[:1]
        kind = "log"
    elif method in {"set", "append", "add", "header"} and (receiver.endswith(".headers") or receiver.endswith(".response.headers")) and len(args) > 1:
        values, kind = args[-1:], "header"
    else:
        return None
    return kind if any(
        not _kotlin_header_log_sanitized(value, function.source)
        and (_kotlin_is_source(value, function.source) or _contains_identifier(value, function.source, tainted))
        for value in values
    ) else None


_KOTLIN_ORIGIN_SOURCE = re.compile(
    r"\b(?:call\s*\.\s*request\s*\.\s*headers\s*\[\s*['\"]Origin['\"]\s*\]|request\s*\.\s*(?:getHeader\s*\(\s*['\"]Origin['\"]\s*\)|headers\s*\[\s*['\"]Origin['\"]\s*\]))",
    re.IGNORECASE,
)


def _kotlin_is_origin_source(node, source: bytes) -> bool:
    expression = node.named_children[-1] if node.type == "value_argument" and node.named_children else node
    return bool(_KOTLIN_ORIGIN_SOURCE.search(_text(source, expression)))


def _kotlin_cors_reflection_sink(function: _Function, call, origin_names: set[str], origin_fx=None) -> bool:
    """Match Origin aliases and credentials on one Ktor/servlet response."""
    if call.type != "call_expression":
        return False
    function_node = call.child_by_field_name("function") or (call.named_children[0] if call.named_children else None)
    qualified = _text(function.source, function_node)
    receiver = qualified.rsplit(".", 1)[0].replace(" ", "").casefold() if "." in qualified else ""
    method = _kotlin_call_name(call, function.source).casefold()
    if method not in {"header", "setheader", "addheader", "set", "append", "add"}:
        return False
    if not (receiver.endswith(".response") or receiver.endswith(".response.headers") or receiver.endswith(".headers")):
        return False

    def argument_text(argument) -> str:
        expression = argument.named_children[-1] if argument.type == "value_argument" and argument.named_children else argument
        return _text(function.source, expression)

    args = _kotlin_arguments(call)
    if len(args) < 2:
        return False
    try:
        header_name = python_ast.literal_eval(argument_text(args[0]))
    except (RecursionError, SyntaxError, ValueError):
        return False
    if not isinstance(header_name, str) or header_name.casefold() != "access-control-allow-origin":
        return False
    origin_argument = args[-1].named_children[-1] if args[-1].type == "value_argument" and args[-1].named_children else args[-1]
    if not re.search(
        r"\b(?:call\s*\.\s*request\s*\.\s*headers\s*\[\s*['\"]Origin['\"]\s*\]|request\s*\.\s*(?:getHeader\s*\(\s*['\"]Origin['\"]\s*\)|headers\s*\[\s*['\"]Origin['\"]\s*\]))",
        argument_text(args[-1]),
        re.IGNORECASE,
    ) and not _contains_identifier_base(
        origin_argument, function.source, origin_names,
    ) and not (origin_fx is not None and origin_fx.flows(origin_argument, origin_names)):
        return False
    for other in function.calls:
        if other == call or other.type != "call_expression":
            continue
        other_function = other.child_by_field_name("function") or (other.named_children[0] if other.named_children else None)
        other_qualified = _text(function.source, other_function)
        other_receiver = other_qualified.rsplit(".", 1)[0].replace(" ", "").casefold() if "." in other_qualified else ""
        if other_receiver != receiver or _kotlin_call_name(other, function.source).casefold() not in {"header", "setheader", "addheader", "set", "append", "add"}:
            continue
        other_args = _kotlin_arguments(other)
        if len(other_args) < 2:
            continue
        try:
            other_name = python_ast.literal_eval(argument_text(other_args[0]))
        except (RecursionError, SyntaxError, ValueError):
            continue
        credential_text = argument_text(other_args[-1]).strip()
        try:
            credential_value = python_ast.literal_eval(credential_text)
        except (RecursionError, SyntaxError, ValueError):
            credential_value = None
        if (
            isinstance(other_name, str)
            and other_name.casefold() == "access-control-allow-credentials"
            and (credential_text.casefold() == "true" or credential_value is True or isinstance(credential_value, str) and credential_value.casefold() == "true")
        ):
            return True
    return False


def _kotlin_path_tainted_names_at(function: _Function, seeds: set[str], before_byte: int, fx=None) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left = assignment.child_by_field_name("left") or assignment.child_by_field_name("name")
        right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value")
        if left is None or right is None:
            continue
        name = _taint_binding_name(left, function.source)
        if name is None:
            continue
        name = _text(function.source, left)
        if _kotlin_compound(assignment, function.source):
            if _kotlin_flows(fx, right, function.source, names):
                names.add(name)
            continue
        if _kotlin_is_path_sanitizer(right, function.source):
            names.discard(name)
        elif _kotlin_flows(fx, right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _kotlin_assignment_name_value(statement, source: bytes):
    if statement.type == "property_declaration":
        declaration = next((item for item in statement.named_children if item.type == "variable_declaration"), None)
        name = next((item for item in declaration.named_children if item.type == "identifier"), None) if declaration is not None else None
        value = next((
            item for item in reversed(statement.named_children)
            if item is not declaration and item.type not in {"modifiers", "user_type"}
        ), None)
        return (_text(source, name) if name is not None else None), value
    if statement.type == "assignment":
        left = statement.child_by_field_name("left") or (statement.named_children[0] if statement.named_children else None)
        right = statement.child_by_field_name("right") or (statement.named_children[-1] if len(statement.named_children) > 1 else None)
        return (_text(source, left) if left is not None and left.type == "identifier" else None), right
    return None, None


def _kotlin_declares_path(function: _Function, name: str) -> bool:
    parameters = next((item for item in function.node.children if item.type == "function_value_parameters"), None)
    if parameters is not None:
        for parameter in parameters.named_children:
            identifiers = [item for item in _walk(parameter) if item.type == "identifier"]
            types = [item for item in _walk(parameter) if item.type == "user_type"]
            if identifiers and _text(function.source, identifiers[0]) == name and types:
                if _text(function.source, types[-1]).rsplit(".", 1)[-1] == "Path":
                    return True
    for statement in function.assignments:
        if statement.type != "property_declaration":
            continue
        declaration = next((item for item in statement.named_children if item.type == "variable_declaration"), None)
        if declaration is None:
            continue
        identifiers = [item for item in _walk(declaration) if item.type == "identifier"]
        types = [item for item in _walk(declaration) if item.type == "user_type"]
        if identifiers and _text(function.source, identifiers[0]) == name and types:
            if _text(function.source, types[-1]).rsplit(".", 1)[-1] == "Path":
                return True
    return False


def _kotlin_path_has_containment_guard(function: _Function, candidate_name: str, sink, tainted: set[str]) -> bool:
    def terminal_exit(branch) -> bool:
        if branch is None:
            return False
        if branch.type in {"throw_expression", "return_expression"}:
            return True
        if branch.type == "block" and branch.named_children:
            return terminal_exit(branch.named_children[-1])
        return False

    def within(node, ancestor) -> bool:
        current = node
        while current is not None:
            if current.start_byte == ancestor.start_byte and current.end_byte == ancestor.end_byte:
                return True
            current = current.parent
        return False

    definitions = []
    for statement in function.assignments:
        name, value = _kotlin_assignment_name_value(statement, function.source)
        if name == candidate_name and value is not None:
            definitions.append((statement.start_byte, value))
    for control in _walk_kotlin_scope(function.node):
        if control.type != "if_expression" or control.start_byte >= sink.start_byte:
            continue
        children = control.named_children
        if len(children) < 2:
            continue
        condition, consequence = children[0], children[1]
        condition_text = re.sub(r"\s+", "", _text(function.source, condition))
        match = re.fullmatch(r"(!?)([A-Za-z_$][\w$]*)\.startsWith\(([A-Za-z_$][\w$]*)\)", condition_text)
        if match is None or not is_path_containment_guard("kotlin", "startsWith"):
            continue
        negated, checked_name, root_name = match.groups()
        if checked_name != candidate_name or root_name in tainted or not _kotlin_declares_path(function, root_name):
            continue
        alternative = children[2] if len(children) > 2 else None
        if negated:
            if not terminal_exit(consequence):
                continue
            container = control.parent
            if (
                container is None
                or container.type != "block"
                or not container.start_byte <= sink.start_byte < container.end_byte
                or control.end_byte >= sink.start_byte
            ):
                continue
        else:
            if not terminal_exit(alternative) or not within(sink, consequence):
                continue
        prior = [(offset, value) for offset, value in definitions if offset < control.start_byte]
        if not prior:
            continue
        definition_start, value = max(prior, key=lambda item: item[0])
        if value.type != "call_expression" or _kotlin_call_name(value, function.source) != "normalize":
            continue
        resolve_calls = [
            item for item in _walk(value)
            if item.type == "call_expression" and _kotlin_call_name(item, function.source) == "resolve"
        ]
        if not resolve_calls:
            continue
        resolve_function = resolve_calls[0].child_by_field_name("function") or resolve_calls[0].named_children[0]
        receiver = resolve_function.named_children[0] if resolve_function.type == "navigation_expression" and resolve_function.named_children else None
        if receiver is None or receiver.type != "identifier" or _text(function.source, receiver) != root_name:
            continue
        resolve_arguments = _kotlin_arguments(resolve_calls[0])
        if not resolve_arguments or _kotlin_is_source(receiver, function.source):
            continue
        changed = False
        for statement in function.assignments:
            if statement.start_byte <= definition_start or statement.start_byte >= sink.start_byte:
                continue
            name, _value = _kotlin_assignment_name_value(statement, function.source)
            if name in {candidate_name, root_name}:
                changed = True
                break
        if not changed:
            return True
    return False


def _kotlin_path_expr_is_tainted(function: _Function, path, tainted: set[str], sink) -> bool:
    for node in _walk(path):
        if node.type == "identifier":
            name = _text(function.source, node)
            if name in tainted and not _kotlin_path_has_containment_guard(function, name, sink, tainted):
                return True
    return False


def _kotlin_is_path_sink(function: _Function, call, tainted: set[str]) -> bool:
    function_node = call.child_by_field_name("function") or (call.named_children[0] if call.named_children else None)
    qualified = _text(function.source, function_node).casefold()
    name = _kotlin_call_name(call, function.source)
    if "files." in qualified and name in {
        "readString", "readAllBytes", "newInputStream", "newOutputStream", "write",
        "delete", "deleteIfExists", "exists", "isRegularFile", "isDirectory", "move", "copy",
    }:
        args = _kotlin_arguments(call)
        if not args:
            return False
        if name == "move":
            paths = args[:2]
        elif name == "copy":
            paths = args[1:2]
            source_path = args[0]
            source_text = re.sub(r"\s+", "", _text(function.source, source_path))
            source_is_path = bool(re.match(
                r"(?:java\.nio\.file\.)?(?:Path\.of|Paths\.get)\(", source_text,
            ))
            if source_path.type == "identifier":
                source_name = re.escape(_text(function.source, source_path))
                source_is_path = source_is_path or bool(re.search(
                    rf"\b(?:val|var|fun\s+\w+\s*\([^)]*)\s*{source_name}\s*:\s*(?:java\.nio\.file\.)?Path\b",
                    function.source.decode("utf-8", errors="replace"),
                ))
            if source_is_path:
                paths.insert(0, source_path)
        else:
            paths = args[:1]
        return any(
            not _kotlin_is_path_sanitizer(path, function.source)
            and (_kotlin_is_source(path, function.source) or _kotlin_path_expr_is_tainted(function, path, tainted, call))
            for path in paths
        )
    if name in {"readText", "readBytes", "writeText", "writeBytes", "delete", "deleteRecursively", "exists"}:
        return function_node is not None and _contains_identifier(function_node, function.source, tainted)
    return False


def _kotlin_is_open_redirect_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _kotlin_call_name(call, function.source).casefold() != "sendredirect":
        return False
    args = _kotlin_arguments(call)
    if not args:
        return False
    target = args[0]
    if target.type == "value_argument" and target.named_children:
        target = target.named_children[-1]
    return _kotlin_is_source(target, function.source) or _contains_identifier(target, function.source, tainted)


def _kotlin_edge_call(function: _Function, edge: CallEdge):
    possible = []
    for call in function.calls:
        if call.start_point[0] + 1 != edge.line or _kotlin_call_name(call, function.source) != edge.callee.rsplit(".", 1)[-1]:
            continue
        fn = call.child_by_field_name("function") or (call.named_children[0] if call.named_children else None)
        leaf = next((item for item in reversed(list(_walk(fn))) if item.type == "identifier"), None) if fn is not None else None
        if edge.col and leaf is not None and leaf.start_point[1] != edge.col:
            continue
        possible.append(call)
    return possible[0] if len(possible) == 1 else None


def _kotlin_is_sql_sink(function: _Function, call, tainted: set[str]) -> bool:
    method = _kotlin_call_name(call, function.source)
    if method in _KOTLIN_SPRING_JDBC_SQL_SINKS:
        function_expression = call.named_children[0] if call.named_children else None
        qualified = _text(function.source, function_expression)
        receiver = qualified.rsplit(".", 1)[0].rsplit(".", 1)[-1] if "." in qualified else ""
        receiver_type = _kotlin_declared_types(function).get(receiver, "").rsplit(".", 1)[-1]
        if receiver_type not in _KOTLIN_SPRING_JDBC_RECEIVER_TYPES:
            return False
    elif method not in _KOTLIN_SQL_SINKS:
        return False
    args = _kotlin_arguments(call)
    if not args or not _contains_identifier(args[0], function.source, tainted):
        return False
    if method in _KOTLIN_SPRING_JDBC_SQL_SINKS:
        # The typed Spring APIs take the SQL statement in argument zero. The
        # route graph can prove that argument tainted across files even when
        # the literal query text was constructed in a caller and is not
        # present in this helper's source.
        return True
    assignments: dict[str, object] = {}
    for statement in function.assignments:
        if statement.start_byte >= call.start_byte:
            break
        name, value = _kotlin_assignment_name_value(statement, function.source)
        if name is not None:
            assignments[name] = value

    pending = [args[0]]
    seen: set[str] = set()
    while pending:
        node = pending.pop()
        for item in _walk(node):
            if item.type in {"string_literal", "line_string_literal", "multiline_string_literal", "string_content"} \
                    and _SQL_LITERAL.search(_text(function.source, item)):
                return True
            if item.type != "identifier":
                continue
            name = _text(function.source, item)
            value = assignments.get(name)
            if name not in seen and value is not None:
                seen.add(name)
                pending.append(value)
    return False


def _kotlin_is_jndi_sink(function: _Function, call, tainted: set[str]) -> bool:
    """Detect request-derived JNDI names passed to a naming context lookup."""
    method = _kotlin_call_name(call, function.source).casefold()
    if method not in {"lookup", "lookuplink", "dolookup"}:
        return False
    function_node = call.child_by_field_name("function") or (call.named_children[0] if call.named_children else None)
    if function_node is None:
        return False
    qualified = _text(function.source, function_node).casefold()
    receiver = qualified.rsplit(".", 1)[0] if "." in qualified else ""
    receiver_name = receiver.rsplit(".", 1)[-1]
    if method == "dolookup":
        if receiver_name != "initialcontext":
            return False
    else:
        typed_context = bool(re.search(
            rf"(?i)\b(?:val|var)\s+{re.escape(receiver_name)}\s*:\s*(?:[A-Za-z_]\w*\.)*(?:Context|InitialContext|DirContext)\b",
            function.source.decode("utf-8", errors="replace"),
        ))
        if not typed_context and not any(name in receiver for name in ("context", "initialcontext", "dircontext")):
            return False
    arguments = _kotlin_arguments(call)
    if not arguments:
        return False
    value = arguments[0].named_children[-1] if arguments[0].type == "value_argument" and arguments[0].named_children else arguments[0]
    return _kotlin_is_source(value, function.source) or _contains_identifier(value, function.source, tainted)


def _kotlin_is_ldap_sanitized(node, source: bytes) -> bool:
    if node is None or node.type != "call_expression":
        return False
    function_node = node.child_by_field_name("function") or (node.named_children[0] if node.named_children else None)
    return function_node is not None and is_ldap_filter_sanitizer("kotlin", _text(source, function_node))


def _kotlin_ldap_expression_has_taint(node, source: bytes, tainted: set[str]) -> bool:
    if _kotlin_is_source(node, source) or _contains_identifier(node, source, tainted):
        return True
    expression = _text(source, node)
    return any(
        re.search(rf"\$(?:{re.escape(name)}\b|\{{\s*{re.escape(name)}\b)", expression)
        for name in tainted
    )


def _kotlin_ldap_tainted_names_at(
    function: _Function, seeds: set[str], before_byte: int | None = None, fx=None,
) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left = assignment.child_by_field_name("left") or assignment.child_by_field_name("name")
        right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        if _kotlin_is_ldap_sanitized(right, function.source):
            names.discard(name)
        elif _kotlin_flows(fx, right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _kotlin_is_ldap_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _kotlin_call_name(call, function.source).casefold() != "search":
        return False
    function_node = call.child_by_field_name("function") or (call.named_children[0] if call.named_children else None)
    if function_node is None:
        return False
    qualified = _text(function.source, function_node).casefold()
    receiver = qualified.rsplit(".", 1)[0] if "." in qualified else ""
    receiver_name = receiver.rsplit(".", 1)[-1]
    typed_context = bool(re.search(
        rf"(?i)\b(?:val|var)\s+{re.escape(receiver_name)}\s*:\s*(?:[A-Za-z_]\w*\.)*(?:DirContext|LdapContext)\b",
        function.source.decode("utf-8", errors="replace"),
    ))
    if not typed_context and not any(name in receiver for name in ("dircontext", "ldapcontext", "ldaptemplate")):
        return False
    arguments = _kotlin_arguments(call)
    if len(arguments) < 2:
        return False
    expression = arguments[1].named_children[-1] if arguments[1].type == "value_argument" and arguments[1].named_children else arguments[1]
    return not _kotlin_is_ldap_sanitized(expression, function.source) and _kotlin_ldap_expression_has_taint(
        expression, function.source, tainted,
    )


def _kotlin_is_structured_source_text(text: str) -> bool:
    if is_structured_json_source("kotlin", text):
        return True
    return bool(re.search(
        r"(?is)@(?:org\.springframework\.web\.bind\.annotation\.)?RequestBody\b[^\n]*\b(?:Map|JsonObject|Document|BsonDocument)\s*<",
        text,
    ))


def _kotlin_is_structured_source(node, source: bytes) -> bool:
    return _kotlin_is_structured_source_text(_text(source, node))


def _kotlin_structured_names_at(
    function: _Function, seeds: set[str], before_byte: int | None = None, fx=None,
) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left, right = _kotlin_assignment_name_value(assignment, function.source)
        if left is None or right is None:
            continue
        if fx.flows(right, names) if fx is not None else (
            _kotlin_is_structured_source(right, function.source)
            or _contains_identifier_base(right, function.source, names)
        ):
            names.add(left)
        else:
            names.discard(left)
    return names


def _kotlin_is_nosql_sink(function: _Function, call, structured_names: set[str]) -> bool:
    method = _kotlin_call_name(call, function.source).casefold()
    if method not in _KOTLIN_NOSQL_QUERY_METHODS:
        return False
    function_node = call.child_by_field_name("function") or (call.named_children[0] if call.named_children else None)
    if function_node is None:
        return False
    qualified = _text(function.source, function_node).casefold()
    receiver = qualified.rsplit(".", 1)[0] if "." in qualified else ""
    receiver_name = receiver.rsplit(".", 1)[-1]
    typed_collection = bool(re.search(
        rf"(?i)\b(?:val|var)\s+{re.escape(receiver_name)}\s*:\s*(?:[A-Za-z_]\w*\.)*(?:Reactive)?MongoCollection\b",
        function.source.decode("utf-8", errors="replace"),
    ))
    if not typed_collection:
        return False
    arguments = _kotlin_arguments(call)
    query_indexes = {0, 1} if method in {
        "updateone", "updatemany", "replaceone", "findoneandupdate", "findoneandreplace",
    } else {0}
    if method == "distinct":
        query_indexes = {1}
    for index in query_indexes:
        if index >= len(arguments):
            continue
        query = arguments[index]
        query = query.named_children[-1] if query.type == "value_argument" and query.named_children else query
        if _kotlin_is_structured_source(query, function.source) or _contains_identifier(query, function.source, structured_names):
            return True
    return False


def _kotlin_is_xxe_sink(function: _Function, call, tainted: set[str]) -> bool:
    """Match request XML parsed by a typed StAX factory with entities and DTDs enabled."""
    if _kotlin_call_name(call, function.source) not in {"createXMLStreamReader", "createXMLEventReader"}:
        return False
    arguments = _kotlin_arguments(call)
    if not arguments or not (_kotlin_is_source(arguments[0], function.source) or _contains_identifier(arguments[0], function.source, tainted)):
        return False
    call_text = _text(function.source, call)
    function_text = call_text.split("(", 1)[0].strip()
    receiver, separator, _method = function_text.rpartition(".")
    if not separator or not re.fullmatch(r"[A-Za-z_]\w*", receiver):
        return False

    source_text = function.source.decode("utf-8", errors="replace")
    imported = re.search(
        r"(?m)^\s*import\s+javax\.xml\.stream\.XMLInputFactory(?:\s+as\s+([A-Za-z_]\w*))?\s*$",
        source_text,
    )
    factory_type = imported.group(1) if imported and imported.group(1) else "XMLInputFactory"
    wildcard_imported = re.search(r"(?m)^\s*import\s+javax\.xml\.stream\.\*\s*$", source_text) is not None
    latest_factory = None
    latest_factory_offset = -1
    for assignment in function.assignments:
        if assignment.start_byte >= call.start_byte:
            break
        left = assignment.child_by_field_name("left") or assignment.child_by_field_name("name")
        right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value")
        if assignment.type == "property_declaration":
            declaration = next((item for item in assignment.named_children if item.type == "variable_declaration"), None)
            left = next((item for item in declaration.named_children if item.type == "identifier"), None) if declaration is not None else None
            right = next((item for item in assignment.named_children if item.type == "call_expression"), None)
        if left is None or _text(function.source, left).strip() != receiver:
            continue
        latest_factory = _text(function.source, right).strip() if right is not None else ""
        latest_factory_offset = assignment.start_byte

    constructor = re.compile(
        rf"(?:javax\.xml\.stream\.)?{re.escape(factory_type)}\.(?:newFactory|newInstance)\s*\("
    )
    if latest_factory is None or not (
        constructor.search(latest_factory)
        and (imported is not None or wildcard_imported or "javax.xml.stream.XMLInputFactory" in latest_factory)
    ):
        return False

    states: dict[str, bool] = {}
    for candidate in function.calls:
        if candidate.start_byte <= latest_factory_offset or candidate.start_byte >= call.start_byte:
            continue
        if _kotlin_call_name(candidate, function.source) != "setProperty":
            continue
        candidate_text = _text(function.source, candidate).split("(", 1)[0].strip()
        if candidate_text != f"{receiver}.setProperty":
            continue
        options = _kotlin_arguments(candidate)
        if len(options) < 2:
            continue
        property_name = _text(function.source, options[0]).casefold()
        property_value = _text(function.source, options[1]).strip().casefold()
        if "is_supporting_external_entities" in property_name or "issupportingexternalentities" in property_name:
            states["external"] = property_value == "true"
        elif "support_dtd" in property_name or "supportdtd" in property_name:
            states["dtd"] = property_value == "true"
    return states.get("external", False) and states.get("dtd", False)


def _kotlin_is_ssrf_sink(function: _Function, call, tainted: set[str]) -> bool:
    function_node = call.child_by_field_name("function") or (call.named_children[0] if call.named_children else None)
    qualified = _text(function.source, function_node).casefold()
    if _kotlin_call_name(call, function.source).casefold() not in _KOTLIN_HTTP_METHODS or "client" not in qualified:
        return False
    args = _kotlin_arguments(call)
    return bool(args) and _contains_identifier(args[0], function.source, tainted)


def _kotlin_is_command_sink(function: _Function, call, tainted: set[str]) -> bool:
    name = _kotlin_call_name(call, function.source).casefold()
    invocation = _text(function.source, call)
    function_node = call.child_by_field_name("function") or (call.named_children[0] if call.named_children else None)
    called = _text(function.source, function_node).casefold()
    process_builder = name == "start" and "processbuilder" in called
    runtime_exec = name == "exec" and "runtime" in called
    if not (process_builder or runtime_exec):
        return False
    shell = re.search(r"\b(?:sh|bash|zsh|cmd|powershell)(?:\.exe)?\b", invocation, re.IGNORECASE)
    mode = re.search(r'"[^\"]*(?:-c|/c|-command)[^\"]*"', invocation, re.IGNORECASE)
    return shell is not None and mode is not None and _contains_identifier(call, function.source, tainted)


# -- return-value and alias flow adapter ---------------------------------------

_KOTLIN_SCOPE_BOUNDARIES = {
    "function_declaration", "lambda_literal", "anonymous_function", "class_declaration", "object_declaration",
    "object_literal", "secondary_constructor",
}
_KOTLIN_MUTATORS = frozenset({
    "add", "addAll", "put", "putAll", "append", "appendLine", "plusAssign", "push", "offer", "set",
    "setAttribute", "addFirst", "addLast", "insert", "putIfAbsent",
})
def _kotlin_index_class(node, source: bytes, index: dict[str, list[str]]) -> None:
    """Record a class's primary-constructor property parameters, in order."""
    name = node.child_by_field_name("name")
    primary = next((child for child in node.children if child.type == "primary_constructor"), None)
    if name is None or primary is None:
        return
    params = next((child for child in primary.named_children if child.type == "class_parameters"), None)
    fields: list[str] = []
    for parameter in params.named_children if params is not None else ():
        ident = next((item for item in parameter.children if item.type == "identifier"), None)
        text = _text(source, parameter).lstrip()
        if ident is not None:
            fields.append(_text(source, ident) if re.match(r"(?:(?:private|public|protected|internal)\s+)?(?:val|var)\b", text) else "")
    index[_text(source, name)] = fields


def _kotlin_class_of(function: _Function):
    owner = function.node.parent
    while owner is not None and owner.type not in {"class_declaration", "object_declaration"}:
        owner = owner.parent
    return owner


def _kotlin_implicit_fields(function: _Function) -> frozenset[str]:
    owner = _kotlin_class_of(function)
    if owner is None or owner.type != "class_declaration":
        return frozenset()
    source = function.source
    fields: set[str] = set()
    primary = next((child for child in owner.children if child.type == "primary_constructor"), None)
    params = next((child for child in primary.named_children if child.type == "class_parameters"), None) if primary else None
    for parameter in params.named_children if params is not None else ():
        ident = next((item for item in parameter.children if item.type == "identifier"), None)
        if ident is not None and re.match(r"(?:(?:private|public|protected|internal)\s+)?(?:val|var)\b", _text(source, parameter).lstrip()):
            fields.add(_text(source, ident))
    body = next((child for child in owner.children if child.type == "class_body"), None)
    for member in body.named_children if body is not None else ():
        if member.type == "property_declaration":
            declared = next((c for c in member.named_children if c.type == "variable_declaration"), None)
            ident = next((c for c in declared.named_children if c.type == "identifier"), None) if declared is not None else None
            if ident is not None:
                fields.add(_text(source, ident))
    shadowed = set(function.parameters)
    function_body = _kotlin_function_body(function)
    for node in _walk(function_body) if function_body is not None else ():
        if node.type == "variable_declaration":
            ident = next((c for c in node.named_children if c.type == "identifier"), None)
            if ident is not None:
                shadowed.add(_text(source, ident))
    return frozenset(fields - shadowed)


def _kotlin_declared_types(function: _Function) -> dict[str, str]:
    source = function.source
    found: dict[str, str] = {}
    params = next((child for child in function.node.children if child.type == "function_value_parameters"), None)
    for parameter in params.named_children if params is not None else ():
        ident = next((item for item in parameter.children if item.type == "identifier"), None)
        kind = next((item for item in parameter.named_children if item.type == "user_type"), None)
        if ident is not None and kind is not None:
            found[_text(source, ident)] = _text(source, kind)
    for node in _walk(function.node):
        if node.type == "property_declaration":
            declared = next((c for c in node.named_children if c.type == "variable_declaration"), None)
            if declared is None:
                continue
            ident = next((c for c in declared.named_children if c.type == "identifier"), None)
            kind = next((c for c in declared.named_children if c.type == "user_type"), None)
            if ident is not None and kind is not None:
                found[_text(source, ident)] = _text(source, kind)
    owner = function.node.parent
    while owner is not None and owner.type != "class_body":
        owner = owner.parent
    for member in owner.named_children if owner is not None else ():
        if member.type != "property_declaration":
            continue
        declared = next((child for child in member.named_children if child.type == "variable_declaration"), None)
        ident = next((child for child in declared.named_children if child.type == "identifier"), None) if declared else None
        kind = next((child for child in declared.named_children if child.type == "user_type"), None) if declared else None
        if ident is not None and kind is not None:
            found[_text(source, ident)] = _text(source, kind)
    return found


def _kotlin_delegation(node):
    return [child for child in node.children if child.type == "constructor_delegation_call"] if node.type == "secondary_constructor" else []


def _kotlin_constructor_target(call, function, by_key):
    if call.type == "constructor_delegation_call":
        owner = function.name.split(".", 1)[0]
        arguments, _labelled = _kotlin_adapter_arguments(call)
        return pick_constructor(by_key, owner, arguments, function.source, _kotlin_declared_types(function))
    if call.type != "call_expression" or not call.named_children or call.named_children[0].type != "identifier":
        return None
    name = _text(function.source, call.named_children[0])
    arguments, _labelled = _kotlin_adapter_arguments(call)
    return pick_constructor(by_key, name, arguments, function.source, _kotlin_declared_types(function))


def _kotlin_constructed_variable(call, source: bytes):
    if call.type == "constructor_delegation_call":
        return "this" if source[call.start_byte:call.start_byte + 4] == b"this" else None
    parent = call.parent
    if parent is None:
        return None
    if parent.type == "property_declaration":
        declared = next((c for c in parent.named_children if c.type == "variable_declaration"), None)
        ident = next((c for c in declared.named_children if c.type == "identifier"), None) if declared is not None else None
        return _text(source, ident) if ident is not None else None
    if parent.type == "assignment" and parent.child_by_field_name("right") == call:
        left = parent.child_by_field_name("left")
        return _kotlin_path(left, source) if left is not None else None
    return None


def _kotlin_constructor_fields(call, function) -> dict:
    if call.type != "call_expression":
        return {}
    callee = call.named_children[0] if call.named_children else None
    index = getattr(function, "class_index", None)
    if callee is None or callee.type != "identifier" or not index:
        return {}
    fields = index.get(_text(function.source, callee))
    if not fields:
        return {}
    positional, keywords = _kotlin_adapter_arguments(call)
    found = {}
    for position, field in enumerate(fields):
        if not field:
            continue
        argument = keywords.get(field) or (positional[position] if position < len(positional) else None)
        if argument is not None:
            found[field] = argument
    return found


_kotlin_path = make_path_of({"navigation_expression"}, {"identifier", "this_expression"})
_kotlin_base = make_base_of(
    {"identifier", "this_expression"},
    {"navigation_expression": None, "call_expression": None, "indexing_expression": None,
     "parenthesized_expression": None, "as_expression": None, "postfix_expression": None},
)


def _walk_kotlin_scope(node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        if current is not node and current.type in _KOTLIN_SCOPE_BOUNDARIES:
            continue
        stack.extend(reversed(current.named_children))


def _kotlin_call_parts(call, source: bytes):
    if call.type == "constructor_delegation_call":
        return "this", None
    if call.type != "call_expression":
        return "", None
    function = call.child_by_field_name("function") or (call.named_children[0] if call.named_children else None)
    if function is None:
        return "", None
    if function.type == "navigation_expression" and function.named_children:
        return _kotlin_call_name(call, source), function.named_children[0]
    return _kotlin_call_name(call, source), None


def _kotlin_function_body(function: _Function):
    kind = "block" if function.node.type == "secondary_constructor" else "function_body"
    return next((child for child in function.node.children if child.type == kind), None)


def _kotlin_return_expressions(function: _Function):
    if function.node.type == "secondary_constructor":
        return []
    body = _kotlin_function_body(function)
    if body is None or not body.named_children:
        return None
    first = body.named_children[0]
    if first.type != "block":
        return [first]
    return [
        node.named_children[0] for node in _walk_kotlin_scope(first)
        if node.type == "return_expression" and node.named_children
    ]


def _kotlin_declared_names(node, source: bytes) -> list[str]:
    if node.type == "identifier":
        return [_text(source, node)]
    if node.type in {"variable_declaration", "multi_variable_declaration"}:
        names: list[str] = []
        for child in node.named_children:
            if child.type == "identifier":
                names.append(_text(source, child))
                break
            if child.type in {"variable_declaration", "multi_variable_declaration"}:
                names.extend(_kotlin_declared_names(child, source))
        return names
    return []


def _kotlin_store_targets(left, source: bytes) -> list[tuple[str, bool]]:
    if left.type == "identifier":
        return [(_text(source, left), False)]
    if left.type == "navigation_expression":
        path = _kotlin_path(left, source)
        if path is not None:
            return [(path, True)]
    base = _kotlin_base(left, source)
    return [(base, False)] if base else []


def _kotlin_bindings(function: _Function) -> list[Binding]:
    body = _kotlin_function_body(function)
    if body is None:
        return []
    source = function.source
    found: list[Binding] = []
    for node in _walk_kotlin_scope(body):
        kind = node.type
        if kind == "property_declaration":
            declared = next((c for c in node.named_children if c.type in {"variable_declaration", "multi_variable_declaration"}), None)
            value = next((c for c in reversed(node.named_children) if c is not declared and c.type not in {"modifiers", "type_constraints", "property_delegate"}), None)
            delegate = next((c for c in node.named_children if c.type == "property_delegate"), None)
            value = value if value is not None else (delegate.named_children[0] if delegate is not None and delegate.named_children else None)
            if declared is None or value is None or value is declared:
                continue
            names = _kotlin_declared_names(declared, source)
            if names:
                found.append(Binding(node.start_byte, tuple(names), (value,), strong=declared.type == "variable_declaration"))
        elif kind == "assignment":
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            if left is None or right is None:
                continue
            compound = _kotlin_compound(node, source)
            if left.type == "identifier" and not compound:
                continue
            targets = _kotlin_store_targets(left, source)
            if targets:
                found.append(Binding(
                    node.start_byte, tuple(name for name, _ in targets), (right,),
                    strong=not compound and all(strong for _, strong in targets),
                ))
        elif kind == "for_statement":
            declared = next((c for c in node.named_children if c.type in {"variable_declaration", "multi_variable_declaration"}), None)
            iterable = next((c for c in node.named_children if c is not declared and c.type != "block"), None)
            if declared is not None and iterable is not None:
                names = _kotlin_declared_names(declared, source)
                if names:
                    found.append(Binding(node.start_byte, tuple(names), (iterable,)))
    return found


def _kotlin_resolve(edge: CallEdge, by_key: dict):
    target = by_key.get((edge.callee_file, edge.callee))
    if target is None:
        matches = [item for (path, name), item in by_key.items() if path == edge.callee_file and name.rsplit(".", 1)[-1] == edge.callee.rsplit(".", 1)[-1]]
        target = matches[0] if len(matches) == 1 else None
    return target


def _kotlin_adapter_arguments(call):
    """Positional argument expressions and ``name = value`` labels, wrappers removed."""
    positional, labelled = [], {}
    for argument in _kotlin_arguments(call):
        if argument.type != "value_argument" or not argument.named_children:
            positional.append(argument)
            continue
        value = argument.named_children[-1]
        label = argument.named_children[0] if len(argument.named_children) > 1 and argument.named_children[0].type == "identifier" else None
        if label is not None:
            labelled[label.text.decode("utf-8", errors="replace")] = value
        else:
            positional.append(value)
    return positional, labelled


_KOTLIN_ADAPTER = LanguageAdapter(
    language="kotlin",
    walk_scope=_walk_kotlin_scope,
    return_expressions=_kotlin_return_expressions,
    arguments=lambda call, source: _kotlin_adapter_arguments(call),
    edge_call=lambda function, edge: _kotlin_edge_call(function, edge),
    bindings=_kotlin_bindings,
    call_parts=_kotlin_call_parts,
    path_types=frozenset({"navigation_expression"}),
    identifier_types=frozenset({"identifier", "this_expression"}),
    mutators=_KOTLIN_MUTATORS,
    state_pattern=re.compile(r"\bthis\b"),
    this_names=frozenset({"this"}),
    state_reads=True,
    implicit_fields=_kotlin_implicit_fields,
    constructed_variable=_kotlin_constructed_variable,
    constructor_target=_kotlin_constructor_target,
    constructor_fields=_kotlin_constructor_fields,
    path_of=_kotlin_path,
    base_of=_kotlin_base,
    resolve_target=_kotlin_resolve,
)


def _kotlin_path_clean(node, source: bytes) -> bool:
    return _kotlin_is_path_sanitizer(node, source)


def _kotlin_is_path_sanitizer(node, source: bytes) -> bool:
    """A basename does not prove path containment for `.` or `..`."""
    return False

def _kotlin_models() -> dict[str, ClassModel]:
    return {
        "general": ClassModel("general", _kotlin_tainted_names_at, _kotlin_is_source, _contains_identifier_base, lambda node, source: False),
        "sensitive": ClassModel(
            "sensitive", _kotlin_sensitive_names_at, _kotlin_sensitive_request_source,
            _contains_identifier_base, lambda _node, _source: False,
        ),
        "html": ClassModel("html", _kotlin_html_tainted_names_at, _kotlin_is_source, _contains_identifier_base, _kotlin_is_html_sanitized),
        "path": ClassModel("path", _kotlin_path_tainted_names_at, _kotlin_is_source, _contains_identifier_base, _kotlin_path_clean),
        "ldap": ClassModel("ldap", _kotlin_ldap_tainted_names_at, _kotlin_is_source, _contains_identifier_base, _kotlin_is_ldap_sanitized),
        "structured": ClassModel("structured", _kotlin_structured_names_at, _kotlin_is_structured_source, _contains_identifier_base, lambda _node, _source: False),
    }


def find_kotlin_graph_sql_candidates(repo_path: Path, call_graph: CallGraph | None, endpoints: list[dict]) -> tuple[list[dict], list[dict]]:
    if call_graph is None:
        return [], [{"reason": "Aletheore call graph is unavailable for Kotlin graph-taint analysis"}]
    if "kotlin" in set(getattr(call_graph, "failed_languages", ())):
        return [], [{"reason": "Aletheore Kotlin call-graph extraction failed"}]
    edges = trusted_call_edges(call_graph)
    if len(edges) > _MAX_CALL_EDGES:
        return [], [{"reason": f"Kotlin graph-taint pass exceeded its {_MAX_CALL_EDGES}-edge limit"}]
    functions, skipped = _kotlin_functions(repo_path)
    unique = {key: values[0] for key, values in functions.items() if len(values) == 1}
    outgoing: dict[tuple[str, str], list[CallEdge]] = {}
    for edge in edges:
        outgoing.setdefault((edge.caller_file, edge.caller), []).append(edge)
    models = _kotlin_models()
    origin_model = ClassModel(
        "request_origin", _kotlin_tainted_names_at, _kotlin_is_origin_source,
        _contains_identifier_base, lambda _node, _source: False,
    )
    models[origin_model.name] = origin_model
    flow = Flow(_KOTLIN_ADAPTER, unique, outgoing, models)
    attach_inferred(flow, call_graph)
    findings: list[dict] = []
    seen = set()
    states_seen = set()
    route_endpoints = _route_endpoint_index(endpoints)
    for root in _route_functions(functions, endpoints):
        body = next((child for child in root.node.children if child.type == "function_body"), None)
        sources = [node for node in _walk(body) if node.type in {"call_expression", "navigation_expression", "identifier"} and _kotlin_is_source(node, root.source)] if body is not None else []
        sensitive_sources = [
            node for node in _walk(body)
            if node.type in {"call_expression", "navigation_expression", "identifier"}
            and _kotlin_sensitive_request_source(node, root.source)
        ] if body is not None else []
        route_params = _route_parameter_names(root, route_endpoints)
        annotated = set()
        sensitive_parameter_names: set[str] = set()
        structured_parameter_names: set[str] = set()
        sensitive_parameter_lines: list[int] = []
        params = next((child for child in root.node.children if child.type == "function_value_parameters"), None)
        frameworks = {
            endpoint["framework"] for endpoint in route_endpoints.get(root.path, [])
            if isinstance(endpoint, dict) and endpoint.get("file") == root.path
            and isinstance(endpoint.get("handler"), str)
            and endpoint["handler"].rsplit(".", 1)[-1] == root.name.rsplit(".", 1)[-1]
            and isinstance(endpoint.get("framework"), str)
        }
        if params is not None:
            parameter_modifiers = ""
            for parameter in params.named_children:
                if parameter.type == "parameter_modifiers":
                    parameter_modifiers = _text(root.source, parameter)
                    continue
                ident = next((item for item in parameter.children if item.type == "identifier"), None)
                parameter_text = f"{parameter_modifiers} {_text(root.source, parameter)}".strip()
                parameter_modifiers = ""
                if ident is not None and (
                    request_source_text("kotlin", parameter_text)
                    or any(
                        is_framework_handler_parameter_source("kotlin", parameter_text, framework)
                        for framework in frameworks
                    )
                ):
                    annotated.add(_text(root.source, ident))
                if ident is not None and is_sensitive_request_source("kotlin", parameter_text):
                    sensitive_parameter_names.add(_text(root.source, ident))
                    sensitive_parameter_lines.append(parameter.start_point[0] + 1)
                if ident is not None and _kotlin_is_structured_source_text(parameter_text):
                    structured_parameter_names.add(_text(root.source, ident))
        seeds = route_params | annotated | sensitive_parameter_names
        returned_sources = flow.returned_sources(root)
        if not sources and not seeds and not returned_sources:
            continue
        source_line = min((node.start_point[0] + 1 for node in sources), default=root.line)
        sensitive_source_line = min(
            [node.start_point[0] + 1 for node in sensitive_sources] + sensitive_parameter_lines,
            default=root.line,
        )
        flow_source_file = root.path
        if not sources and not seeds and returned_sources:
            flow_source_file = returned_sources[0].source_file or root.path
            source_line = returned_sources[0].source_line or root.line
        root_origin_names = _kotlin_tainted_names_at(
            root, set(), None, flow.effects(root, origin_model), preserve_conditional=True,
        )
        structured_root_names = _kotlin_structured_names_at(
            root, set(structured_parameter_names), None, flow.effects(root, models["structured"]),
        )
        pending: list[tuple[_Function, frozenset[str], frozenset[str], frozenset[str], frozenset[str], frozenset[str], frozenset[str], tuple[dict, ...]]] = [
            (root, frozenset(seeds), frozenset(seeds), frozenset(seeds), frozenset(structured_root_names), frozenset(root_origin_names), frozenset(sensitive_parameter_names), flow.returned_source_hops(root, flow_source_file))
        ]
        while pending and len(states_seen) < _MAX_FLOW_STATES:
            current, seed_names, html_seed_names, path_seed_names, structured_seed_names, origin_names, sensitive_seed_names, hops = pending.pop()
            fx = {name: flow.effects(current, model) for name, model in models.items()}
            state = (current.key, seed_names, html_seed_names, path_seed_names, structured_seed_names, origin_names, sensitive_seed_names, root.path, source_line)
            if state in states_seen:
                continue
            states_seen.add(state)
            cross_file = flow_source_file != root.path or current.path != root.path or any(hop["file"] != root.path for hop in hops)
            if cross_file or current.key == root.key:
                for sink in current.calls:
                    cors_flow = _kotlin_cors_reflection_sink(
                        current, sink, set(origin_names), fx["request_origin"],
                    )
                    tainted = _kotlin_tainted_names_at(current, set(seed_names), sink.start_byte, fx["general"])
                    sensitive_names = _kotlin_sensitive_names_at(
                        current, set(sensitive_seed_names), sink.start_byte, fx["sensitive"],
                    )
                    html_tainted = _kotlin_html_tainted_names_at(current, set(html_seed_names), sink.start_byte, fx["html"])
                    ldap_tainted = _kotlin_ldap_tainted_names_at(current, set(seed_names), sink.start_byte, fx["ldap"])
                    structured_names = _kotlin_structured_names_at(
                        current, set(structured_seed_names), sink.start_byte, fx["structured"],
                    )
                    with use_fx(fx["general"]):
                        sql_flow = (cross_file or current.key == root.key) and _kotlin_is_sql_sink(current, sink, tainted)
                        jndi_flow = cross_file and _kotlin_is_jndi_sink(current, sink, tainted)
                        ldap_flow = cross_file and _kotlin_is_ldap_sink(current, sink, ldap_tainted)
                        nosql_flow = (cross_file or current.key == root.key) and _kotlin_is_nosql_sink(
                            current, sink, structured_names,
                        )
                        ssrf_flow = cross_file and _kotlin_is_ssrf_sink(current, sink, tainted)
                        command_flow = (cross_file or current.key == root.key) and _kotlin_is_command_sink(
                            current, sink, tainted,
                        )
                    path_tainted = _kotlin_path_tainted_names_at(current, set(path_seed_names), sink.start_byte, fx["path"])
                    with use_fx(fx["path"]):
                        path_flow = (cross_file or current.key == root.key) and _kotlin_is_path_sink(
                            current, sink, path_tainted,
                        )
                    with use_fx(fx["html"]):
                        xss_flow = cross_file and _kotlin_is_xss_sink(current, sink, html_tainted)
                    redirect_flow = (cross_file or current.key == root.key) and _kotlin_is_open_redirect_sink(
                        current, sink, tainted,
                    )
                    xxe_flow = cross_file and _kotlin_is_xxe_sink(current, sink, tainted)
                    header_log_flow = _kotlin_header_log_sink(current, sink, tainted) if cross_file else None
                    with use_fx(fx["sensitive"]):
                        sensitive_log_flow = _kotlin_sensitive_log_sink(current, sink, sensitive_names)
                    if not sql_flow and not jndi_flow and not ldap_flow and not nosql_flow and not ssrf_flow and not command_flow and not path_flow and not xss_flow and not redirect_flow and not xxe_flow and not header_log_flow and not cors_flow and not sensitive_log_flow:
                        continue
                    line = sink.start_point[0] + 1
                    cors_value = _kotlin_arguments(sink)[-1] if cors_flow else None
                    if cors_value is not None and cors_value.type == "value_argument" and cors_value.named_children:
                        cors_value = cors_value.named_children[-1]
                    candidate_source_file = current.path if cors_flow else flow_source_file
                    candidate_source_line = cors_value.start_point[0] + 1 if cors_value is not None else source_line
                    if sensitive_log_flow:
                        candidate_source_file = root.path
                        candidate_source_line = sensitive_source_line
                    rule_id = (
                        "kotlin-graph-sensitive-data-in-logs" if sensitive_log_flow else
                        "kotlin-graph-cors-origin-reflection" if cors_flow else
                        "kotlin-graph-cross-file-ssrf" if ssrf_flow else
                        ("kotlin-graph-cross-file-command-injection" if cross_file else "kotlin-graph-route-command-injection") if command_flow else
                        ("kotlin-graph-cross-file-path-traversal" if cross_file else "kotlin-graph-route-path-traversal") if path_flow else
                        "kotlin-graph-cross-file-reflected-xss" if xss_flow else
                        ("kotlin-graph-cross-file-open-redirect" if cross_file else "kotlin-graph-route-open-redirect") if redirect_flow else
                        "kotlin-graph-cross-file-xxe" if xxe_flow else
                        "kotlin-graph-cross-file-jndi-injection" if jndi_flow else
                        "kotlin-graph-cross-file-ldap-injection" if ldap_flow else
                        ("kotlin-graph-cross-file-nosql-injection" if cross_file else "kotlin-graph-route-nosql-injection") if nosql_flow else
                        "kotlin-graph-cross-file-header-log-injection" if header_log_flow else
                        ("kotlin-graph-cross-file-sql-injection" if cross_file else "kotlin-graph-route-sql-injection")
                    )
                    identity = (current.path, line, root.path, source_line, rule_id)
                    if identity in seen:
                        continue
                    seen.add(identity)
                    guard = guard_annotation(
                        "kotlin", flow, root, hops, current, sink,
                        set(tainted | sensitive_names | html_tainted | path_tainted | structured_names), rule_id,
                    )
                    findings.append({
                        "tool": "aletheore_graph", "rule_id": rule_id,
                        "rule_name": (
                            "Sensitive request data may reach a Kotlin logger through Aletheore's resolved call graph"
                            if sensitive_log_flow else
                            "Request Origin may be reflected into Access-Control-Allow-Origin while credentials are enabled"
                            if cors_flow else
                            "Request input may reach an outbound HTTP URL through a resolved cross-file call path"
                            if ssrf_flow else "Request input may reach shell execution through a resolved cross-file call path"
                            if command_flow else "Request input may reach a filesystem operation through a resolved cross-file call path"
                            if path_flow else "Request input may reach a browser HTML rendering sink through a resolved cross-file call path"
                            if xss_flow else "Request input may reach an HTTP redirect destination through the native Kotlin graph"
                            if redirect_flow else "Request input may reach a StAX factory with external entities enabled through a resolved cross-file call path"
                            if xxe_flow else "Request input may reach a JNDI lookup name through the native Kotlin graph"
                            if jndi_flow else "Request input may reach an LDAP search filter through Aletheore's native Kotlin graph"
                            if ldap_flow else "Structured request input may reach a MongoDB query through Aletheore's native Kotlin graph"
                            if nosql_flow else "Request input may reach dynamic SQL through Aletheore's native Kotlin graph"
                            if not header_log_flow else "Request input may reach an HTTP response header or log message through a resolved cross-file call path"
                        ),
                        "severity": "info", "type": "vulnerability", "category": "security",
                        "cwe": ["CWE-532" if sensitive_log_flow else "CWE-942" if cors_flow else "CWE-918" if ssrf_flow else "CWE-78" if command_flow else "CWE-22" if path_flow else "CWE-79" if xss_flow else "CWE-601" if redirect_flow else "CWE-611" if xxe_flow else "CWE-90" if jndi_flow or ldap_flow else "CWE-943" if nosql_flow else "CWE-113" if header_log_flow == "header" else "CWE-117" if header_log_flow else "CWE-89"],
                        "confidence": "LOW", "hint": True, "evidence_type": "internal_graph_taint_candidate",
                        "request_input_flow": True, "path": current.path, "line": line,
                        "column": sink.start_point[1] + 1,
                        "message": (
                            "Sensitive request data reaches a Kotlin logger through Aletheore's resolved call graph; redact credentials and avoid logging request bodies."
                            if sensitive_log_flow else
                            "Request-derived Origin is reflected into Access-Control-Allow-Origin while Access-Control-Allow-Credentials is enabled; validate Origin against an explicit allowlist and return only an approved origin."
                            if cors_flow else
                            "Request-derived Kotlin input reaches an outbound HTTP URL through Aletheore's resolved cross-file call graph; validate the destination against an explicit allowlist."
                            if ssrf_flow else "Request-derived Kotlin input reaches shell execution through Aletheore's resolved cross-file call graph; avoid shell interpreters or validate arguments."
                            if command_flow else "Request-derived Kotlin input reaches a filesystem operation through Aletheore's resolved cross-file call graph; constrain it to an approved base directory."
                            if path_flow else "Request-derived Kotlin input reaches WebView.loadData or loadDataWithBaseURL through Aletheore's resolved cross-file call graph; HTML-escape or sanitize the value first."
                            if xss_flow else "Request-derived Kotlin input reaches an HTTP redirect destination through Aletheore's graph; validate it against a local-path or explicit origin allowlist."
                            if redirect_flow else "Request-derived Kotlin XML reaches a StAX factory with external entities and DTD support enabled; disable both properties before creating the XML reader."
                            if xxe_flow else "Request-derived Kotlin input reaches a JNDI lookup name through Aletheore's native graph; resolve only server-owned names or allowlisted identifiers."
                            if jndi_flow else "Request-derived Kotlin input reaches an LDAP search filter through Aletheore's native graph; escape assertion values and keep filter structure server-controlled."
                            if ldap_flow else "Structured request-controlled JSON reaches a MongoDB query operation through Aletheore's native graph; construct filters from server-owned operators and validated scalar fields."
                            if nosql_flow else "Request-derived Kotlin input reaches dynamic SQL through Aletheore's native graph; bind values as SQL parameters."
                            if not header_log_flow else "Request-derived Kotlin input reaches an HTTP header or log message through Aletheore's resolved cross-file call graph; remove both carriage returns and line feeds before emitting it."
                        ),
                        "flow_source": {"file": candidate_source_file, "line": candidate_source_line},
                        "flow_hops": [] if cors_flow else list(hops),
                    })
                    findings[-1]["guard"] = guard
            for edge in outgoing.get(current.key, ()):
                target = _kotlin_resolve(edge, unique)
                if target is None or target.line != edge.callee_line:
                    continue
                call = _kotlin_edge_call(current, edge)
                if call is None:
                    continue
                tainted = _kotlin_tainted_names_at(current, set(seed_names), call.start_byte, fx["general"])
                sensitive_names = _kotlin_sensitive_names_at(
                    current, set(sensitive_seed_names), call.start_byte, fx["sensitive"],
                )
                html_tainted = _kotlin_html_tainted_names_at(current, set(html_seed_names), call.start_byte, fx["html"])
                structured_names = _kotlin_structured_names_at(
                    current, set(structured_seed_names), call.start_byte, fx["structured"],
                )
                path_tainted = _kotlin_path_tainted_names_at(current, set(path_seed_names), call.start_byte, fx["path"])
                origin_tainted = _kotlin_tainted_names_at(
                    current, set(origin_names), call.start_byte, fx["request_origin"], preserve_conditional=True,
                )
                transferred = flow.transfer(current, call, target, tainted, models["general"])
                sensitive_transferred = flow.transfer(
                    current, call, target, sensitive_names, models["sensitive"],
                )
                html_transferred = flow.transfer(current, call, target, html_tainted, models["html"])
                structured_transferred = flow.transfer(
                    current, call, target, structured_names, models["structured"],
                )
                path_transferred = flow.transfer(current, call, target, path_tainted, models["path"])
                origin_transferred = flow.transfer(current, call, target, origin_tainted, origin_model)
                if transferred or html_transferred or structured_transferred or path_transferred or origin_transferred or sensitive_transferred:
                    pending.append((target, frozenset(transferred), frozenset(html_transferred), frozenset(path_transferred), frozenset(structured_transferred), frozenset(origin_transferred), frozenset(sensitive_transferred), (*hops, {"file": current.path, "line": edge.line, "callee": edge.callee})))
        if len(states_seen) >= _MAX_FLOW_STATES:
            skipped.append({"reason": f"Kotlin graph-taint pass reached its {_MAX_FLOW_STATES}-state limit"})
            break
    return findings, skipped

