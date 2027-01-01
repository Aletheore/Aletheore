"""Bounded Aletheore-native JavaScript/TypeScript cross-file taint candidates."""

from __future__ import annotations

import ast as python_ast
import re
from pathlib import Path

from tree_sitter import Parser

from aletheore.call_edges.model import CallGraph, CallEdge
from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION, _iter_source_files
from aletheore.static_analysis.graph_taint import (
    trusted_call_edges,
    _Function,
    _MAX_AST_NODES_PER_FILE,
    _MAX_CALL_EDGES,
    _MAX_FLOW_STATES,
    _MAX_PYTHON_FILES,
    _redos_pattern_is_dangerous,
    _SQL_LITERAL,
    _SQL_SINKS,
    _call_arguments,
    _call_function_name,
    _contains_identifier_base,
    _edge_call,
    _route_parameter_names, _route_endpoint_index,
    _route_functions,
    _text,
    _walk,
)
from aletheore.static_analysis.graph_guard_facts import attach_inferred, guard_annotation
from aletheore.static_analysis.graph_taint_flow import (
    Binding, ClassModel, Flow, LanguageAdapter, Step, fx_contains, fx_event, fx_flows, fx_steps, make_base_of, make_path_of, use_fx,
)
from aletheore.static_analysis.graph_taint_models import (
    framework_destructured_parameter_paths,
    is_header_log_sanitizer,
    is_framework_handler_parameter_source,
    is_html_sanitizer,
    is_numeric_sanitizer,
    is_structured_json_source,
    is_sensitive_request_source,
    is_path_containment_guard,
    request_source_text,
)
from aletheore.static_analysis.source_normalization import (
    mask_typescript_type_star_exports,
    mask_typescript_variance_annotations,
)

_contains_identifier = fx_contains(_contains_identifier_base)
_JS_EXTENSIONS = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}
_HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}
_JS_LOG_METHODS = {"debug", "info", "warn", "error", "fatal", "trace", "log"}
_JS_HEADER_METHODS = {"setheader", "appendheader", "header", "set", "append"}
_JS_SQL_SINKS = _SQL_SINKS | {"$queryrawunsafe", "$executerawunsafe", "queryrawunsafe", "executerawunsafe"}
_JS_FUNCTIONS = {
    "function_declaration", "function_expression", "generator_function",
    "generator_function_declaration", "arrow_function", "method_definition",
}
def _walk_js_scope(node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        if current is not node and current.type in _JS_FUNCTIONS:
            continue
        stack.extend(reversed(current.named_children))


def _js_name(node, source: bytes) -> str:
    name = node.child_by_field_name("name")
    if name is not None:
        return _text(source, name)
    current = node.parent
    for _ in range(5):
        if current is None:
            break
        if current.type in {"variable_declarator", "assignment_expression"}:
            assigned = current.child_by_field_name("name") or current.child_by_field_name("left")
            if assigned is not None and assigned.type == "identifier":
                return _text(source, assigned)
        current = current.parent
    return "<anonymous>"


def _js_qualified_name(node, source: bytes) -> str:
    parts = [_js_name(node, source)]
    current = node.parent
    while current is not None:
        if current.type in {"class_declaration", "class", "function_declaration", "method_definition"}:
            name = current.child_by_field_name("name")
            if name is not None:
                parts.append(_text(source, name))
        current = current.parent
    return ".".join(reversed([part for part in parts if part]))


def _js_pattern_bindings(node, source: bytes) -> tuple[str, ...]:
    """Return bound identifiers from a JavaScript/TypeScript parameter pattern."""
    if node is None:
        return ()
    if node.type == "identifier":
        return (_text(source, node),)
    if node.type == "shorthand_property_identifier_pattern":
        return (_text(source, node),)
    if node.type == "pair_pattern":
        return _js_pattern_bindings(node.child_by_field_name("value"), source)
    if node.type == "object_assignment_pattern":
        return _js_pattern_bindings(node.child_by_field_name("left"), source)
    if node.type in {
        "object_pattern", "array_pattern", "rest_pattern", "assignment_pattern",
        "required_parameter", "optional_parameter", "typed_parameter",
    }:
        result: list[str] = []
        for child in node.named_children:
            result.extend(_js_pattern_bindings(child, source))
        return tuple(result)
    return ()


def _js_parameters(node, source: bytes) -> tuple[str, ...]:
    parameters = node.child_by_field_name("parameters")
    if parameters is None:
        parameter = node.child_by_field_name("parameter")
        if parameter is not None:
            return (_text(source, parameter),) if parameter.type == "identifier" else ()
        return ()
    names = []
    for item in parameters.named_children:
        pattern = (
            item.child_by_field_name("pattern") or item.child_by_field_name("name")
            if item.type in {"required_parameter", "optional_parameter", "rest_pattern", "typed_parameter"}
            else item
        )
        names.extend(_js_pattern_bindings(pattern, source))
    return tuple(names)


def _js_framework_parameter_sources(
    function: _Function, endpoints: list[dict] | dict[str, list[dict]],
) -> tuple[set[str], list[int]]:
    parameters = function.node.child_by_field_name("parameters")
    if parameters is None:
        return set(), []
    sources: set[str] = set()
    lines: list[int] = []
    route_entries = endpoints.get(function.path, []) if isinstance(endpoints, dict) else endpoints
    for endpoint in route_entries:
        if not isinstance(endpoint, dict) or endpoint.get("file") != function.path:
            continue
        handler = endpoint.get("handler")
        framework = endpoint.get("framework")
        if not isinstance(handler, str) or not isinstance(framework, str):
            continue
        if handler.rsplit(".", 1)[-1] != function.name.rsplit(".", 1)[-1]:
            continue
        for parameter in parameters.named_children:
            pattern = (
                parameter.child_by_field_name("pattern") or parameter.child_by_field_name("name")
                if parameter.type in {"required_parameter", "optional_parameter", "rest_pattern", "typed_parameter"}
                else parameter
            )
            parameter_text = _text(function.source, parameter)
            if pattern is not None and pattern.type == "object_pattern":
                source_names = _js_destructured_request_sources(pattern, function.source, framework)
                if source_names:
                    sources.update(source_names)
                    lines.append(parameter.start_point[0] + 1)
            elif pattern is not None and pattern.type == "identifier" and (
                request_source_text("javascript", parameter_text, framework)
                or is_framework_handler_parameter_source("javascript", parameter_text, framework)
            ):
                sources.add(_text(function.source, pattern))
                lines.append(parameter.start_point[0] + 1)
    return sources, lines


def _js_destructured_request_sources(pattern, source: bytes, framework: str) -> set[str]:
    """Seed only fields that are request input when a route parameter is destructured."""
    found: set[str] = set()

    def collect_path(node, path: tuple[str, ...]) -> None:
        if node is None:
            return
        if not path:
            found.update(_js_pattern_bindings(node, source))
            return
        if node.type != "object_pattern":
            return
        head, tail = path[0], path[1:]
        for property_node in node.named_children:
            if property_node.type == "pair_pattern":
                key_node = property_node.child_by_field_name("key")
                key = _text(source, key_node).strip("\"'")
                if key == head:
                    collect_path(property_node.child_by_field_name("value"), tail)
            elif property_node.type == "shorthand_property_identifier_pattern" and _text(source, property_node) == head:
                collect_path(property_node, tail)
            elif property_node.type == "object_assignment_pattern":
                left = property_node.child_by_field_name("left")
                if left is not None and _text(source, left) == head:
                    collect_path(left, tail)

    for path in framework_destructured_parameter_paths("javascript", framework):
        collect_path(pattern, path)
    return found


def _js_functions(repo_path: Path):
    indexed: dict[tuple[str, str], list[_Function]] = {}
    skipped: list[dict] = []
    parser_by_language = {}
    files_seen = 0
    for path in _iter_source_files(repo_path):
        if path.suffix not in _JS_EXTENSIONS:
            continue
        files_seen += 1
        relative = path.relative_to(repo_path).as_posix()
        if files_seen > _MAX_PYTHON_FILES:
            skipped.append({"reason": f"JavaScript/TypeScript graph-taint pass reached its {_MAX_PYTHON_FILES}-file limit"})
            break
        source = read_bytes_or_none(path)
        if source is None:
            skipped.append({"path": relative, "reason": "JavaScript/TypeScript file was unreadable"})
            continue
        language = LANGUAGE_BY_EXTENSION[path.suffix][1]
        parser = parser_by_language.setdefault(path.suffix, Parser(language))
        tree = parser.parse(source)
        if tree.root_node.has_error and path.suffix in {".ts", ".tsx", ".mts", ".cts"}:
            normalized_source = mask_typescript_variance_annotations(source)
            normalized_source = mask_typescript_type_star_exports(normalized_source)
            if normalized_source != source:
                normalized_tree = parser.parse(normalized_source)
                if not normalized_tree.root_node.has_error:
                    # The only changed bytes are non-runtime, type-only
                    # re-export declarations. Keep slicing nodes from the
                    # original source, whose byte offsets are identical.
                    tree = normalized_tree
        if tree.root_node.has_error:
            skipped.append({"path": relative, "reason": "JavaScript/TypeScript file did not parse cleanly for graph-taint analysis"})
            continue
        if sum(1 for _ in _walk(tree.root_node)) > _MAX_AST_NODES_PER_FILE:
            skipped.append({"path": relative, "reason": f"JavaScript/TypeScript AST exceeded its {_MAX_AST_NODES_PER_FILE}-node graph-taint limit"})
            continue
        for node in _walk(tree.root_node):
            if node.type not in _JS_FUNCTIONS:
                continue
            name = _js_qualified_name(node, source)
            body = node.child_by_field_name("body")
            scoped_nodes = tuple(_walk_js_scope(body)) if body is not None else ()
            function = _Function(
                relative, name, node.start_point[0] + 1, node, source,
                _js_parameters(node, source),
                tuple(sorted((item for item in scoped_nodes if item.type in {"variable_declarator", "assignment_expression"}), key=lambda item: item.start_byte)),
                tuple(sorted((item for item in scoped_nodes if item.type in {"call_expression", "new_expression"}), key=lambda item: item.start_byte)),
            )
            indexed.setdefault(function.key, []).append(function)
    return indexed, skipped


def _js_is_source(node, source: bytes) -> bool:
    text = _text(source, node)
    return (
        request_source_text("javascript", text)
        or request_source_text("javascript", text, "express")
        or request_source_text("javascript", text, "hono")
    )


def _js_is_browser_source(node, source: bytes) -> bool:
    return request_source_text("javascript", _text(source, node), "browser")


def _js_is_sanitized(node, source: bytes) -> bool:
    if node.type != "call_expression":
        return False
    function = node.child_by_field_name("function")
    name = _text(source, function).rsplit(".", 1)[-1]
    return is_numeric_sanitizer("javascript", name)


def _js_is_html_sanitized(node, source: bytes) -> bool:
    if node.type != "call_expression":
        return False
    function = node.child_by_field_name("function")
    qualified = _text(source, function).replace(" ", "").casefold()
    return is_html_sanitizer("javascript", qualified)


def _js_arguments(call, source: bytes) -> list:
    arguments = call.child_by_field_name("arguments")
    return list(arguments.named_children) if arguments is not None else []


def _js_header_log_sanitized(node, source: bytes) -> bool:
    """Prove a complete replaceAll chain removes both CR and LF from one value."""
    controls: set[str] = set()
    current = node
    while current.type == "call_expression":
        function = current.child_by_field_name("function")
        if function is None or function.type != "member_expression":
            return False
        method = function.child_by_field_name("property")
        receiver = function.child_by_field_name("object")
        if method is None or receiver is None or _text(source, method).casefold() != "replaceall":
            return False
        if not is_header_log_sanitizer("javascript", "replaceAll"):
            return False
        args = _js_arguments(current, source)
        if len(args) != 2 or any(argument.type != "string" for argument in args):
            return False
        try:
            control = python_ast.literal_eval(_text(source, args[0]))
            replacement = python_ast.literal_eval(_text(source, args[1]))
        except (RecursionError, SyntaxError, ValueError):
            return False
        if control not in {"\\r", "\\n", "\r", "\n"} or not isinstance(replacement, str):
            return False
        if "\\r" in replacement or "\\n" in replacement or "\r" in replacement or "\n" in replacement:
            return False
        controls.add(control)
        current = receiver
    return controls in ({"\\r", "\\n"}, {"\r", "\n"})


def _js_header_log_sink(function: _Function, call, tainted: set[str]) -> str | None:
    if call.type != "call_expression":
        return None
    method, receiver_node = _js_call_parts(call, function.source)
    method = method.casefold()
    receiver = _text(function.source, receiver_node).replace(" ", "").casefold()
    args = _js_arguments(call, function.source)
    if method in _JS_LOG_METHODS and re.search(r"(?:^|\.)(?:console|log|logger|logging)$", receiver):
        values = args[1:] if method == "log" and len(args) > 1 and receiver != "console" else args
        return "log" if any(
            not _js_header_log_sanitized(value, function.source)
            and (_js_is_source(value, function.source) or _contains_identifier(value, function.source, tainted))
            for value in values
        ) else None
    header_receiver = receiver.endswith(".headers") or receiver in {
        "res", "response", "reply", "c", "ctx", "context",
    }
    if method not in _JS_HEADER_METHODS or not args or not header_receiver:
        return None
    if method in {"setheader", "appendheader"} and not receiver.endswith(".headers") and receiver not in {"res", "response", "reply"}:
        return None
    if method in {"set", "append"} and not receiver.endswith(".headers") and receiver not in {"res", "reply"}:
        return None
    if method == "header" and not receiver.endswith(".headers") and receiver not in {"res", "response", "reply", "c", "ctx", "context"}:
        return None
    value = args[-1]
    return "header" if (
        not _js_header_log_sanitized(value, function.source)
        and (_js_is_source(value, function.source) or _contains_identifier(value, function.source, tainted))
    ) else None


def _js_sensitive_request_source(node, source: bytes) -> bool:
    return is_sensitive_request_source("javascript", _text(source, node))


def _js_sensitive_names_at(
    function: _Function, seeds: set[str], before_byte: int | None = None, fx=None,
) -> set[str]:
    """Track only request fields with sensitive names and complete request bodies."""
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        if isinstance(assignment, Step):
            continue
        if assignment.type == "variable_declarator":
            left = assignment.child_by_field_name("name")
            right = assignment.child_by_field_name("value")
        else:
            left = assignment.child_by_field_name("left")
            right = assignment.child_by_field_name("right")
        if left is None or right is None or left.type != "identifier":
            continue
        name = _text(function.source, left)
        if fx_flows(fx, right, function.source, names, _js_sensitive_request_source, _contains_identifier_base):
            names.add(name)
        else:
            names.discard(name)
    return names


def _js_sensitive_log_sink(function: _Function, call, sensitive_names: set[str]) -> bool:
    if call.type != "call_expression":
        return False
    method, receiver_node = _js_call_parts(call, function.source)
    receiver = _text(function.source, receiver_node).replace(" ", "").casefold()
    if method.casefold() not in _JS_LOG_METHODS or not re.search(
        r"(?:^|\.)(?:console|log|logger|logging)$", receiver,
    ):
        return False
    args = _js_arguments(call, function.source)
    values = args[1:] if method.casefold() == "log" and len(args) > 1 and receiver != "console" else args
    return any(
        _js_sensitive_request_source(value, function.source)
        or _contains_identifier(value, function.source, sensitive_names)
        for value in values
    )


_JS_ORIGIN_SOURCE = re.compile(
        r"\b(?:req|request|ctx|context|c|event)\s*(?:\.\s*(?:headers\s*\.\s*origin|header\s*\(\s*['\"]origin['\"]\s*\)|get\s*\(\s*['\"]origin['\"]\s*\))|\[\s*['\"]origin['\"]\s*\])",
        re.IGNORECASE,
)


def _js_is_origin_source(node, source: bytes) -> bool:
    return bool(_JS_ORIGIN_SOURCE.search(_text(source, node)))


def _js_origin_names_at(function: _Function, seeds: set[str], before_byte: int | None, fx=None) -> set[str]:
    """Resolve Origin aliases and graph-transferred values up to a sink."""
    names = set(seeds)
    conditional_nodes = {
        "if_statement", "else_clause", "switch_statement", "switch_case", "for_statement",
        "for_in_statement", "while_statement", "do_statement", "try_statement", "catch_clause",
    }
    for assignment, left, right in _js_assignments(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if left is None or right is None or left.type != "identifier":
            continue
        target = _text(function.source, left)
        parent = assignment.parent
        conditional = False
        while parent is not None and parent != function.node:
            if parent.type in conditional_nodes:
                conditional = True
                break
            parent = parent.parent
        flows = _js_is_origin_source(right, function.source) or (
            fx.flows(right, names) if fx is not None else _contains_identifier_base(right, function.source, names)
        )
        if flows or conditional and target in names:
            names.add(target)
        else:
            names.discard(target)
    return names


def _js_cors_reflection_sink(function: _Function, call, origin_names: set[str], origin_fx=None) -> bool:
    """Recognize request Origin reflected into ACAO, including graph aliases.

    Keep this deliberately narrow: a tainted value must reach the specific
    Access-Control-Allow-Origin header, and the same function must enable
    credentials. Generic response-header writes stay in the header injection
    check and do not become CORS findings.
    """
    if call.type != "call_expression":
        return False
    method, receiver_node = _js_call_parts(call, function.source)
    receiver = _text(function.source, receiver_node).replace(" ", "").casefold()
    method = method.casefold()
    args = _js_arguments(call, function.source)
    if method not in _JS_HEADER_METHODS or len(args) < 2:
        return False
    if not (receiver.endswith(".headers") or receiver in {"res", "response", "reply", "c", "ctx", "context"}):
        return False
    try:
        header_name = python_ast.literal_eval(_text(function.source, args[0]))
    except (RecursionError, SyntaxError, ValueError):
        return False
    if not isinstance(header_name, str) or header_name.casefold() != "access-control-allow-origin":
        return False
    local_origin_names = _js_origin_names_at(function, origin_names, call.start_byte)
    if not _js_is_origin_source(args[-1], function.source) and not _contains_identifier_base(
        args[-1], function.source, local_origin_names,
    ) and not (origin_fx is not None and origin_fx.flows(args[-1], origin_names)):
        return False
    for other in function.calls:
        if other == call:
            continue
        other_method, other_receiver = _js_call_parts(other, function.source)
        other_receiver_text = _text(function.source, other_receiver).replace(" ", "").casefold()
        other_args = _js_arguments(other, function.source)
        if other_method.casefold() not in _JS_HEADER_METHODS or len(other_args) < 2:
            continue
        if other_receiver_text != receiver:
            continue
        if not (other_receiver_text.endswith(".headers") or other_receiver_text in {"res", "response", "reply", "c", "ctx", "context"}):
            continue
        try:
            other_name = python_ast.literal_eval(_text(function.source, other_args[0]))
        except (RecursionError, SyntaxError, ValueError):
            continue
        if not isinstance(other_name, str) or other_name.casefold() != "access-control-allow-credentials":
            continue
        credential_value = other_args[-1]
        if credential_value.type == "true":
            return True
        try:
            if str(python_ast.literal_eval(_text(function.source, credential_value))).casefold() == "true":
                return True
        except (RecursionError, SyntaxError, ValueError):
            pass
    return False


def _js_regex_pattern_text(function: _Function, node, before_byte: int) -> str | None:
    """Resolve only literal JavaScript regexes and local literal RegExp constructors."""
    if node is None:
        return None
    if node.type == "regex":
        raw = _text(function.source, node)
        if len(raw) < 2 or not raw.startswith("/"):
            return None
        escaped = False
        in_class = False
        closing = None
        for index in range(1, len(raw)):
            character = raw[index]
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == "[":
                in_class = True
            elif character == "]":
                in_class = False
            elif character == "/" and not in_class:
                closing = index
        return raw[1:closing] if closing is not None else None
    if node.type in {"call_expression", "new_expression"}:
        function_node = node.child_by_field_name("function") or node.child_by_field_name("constructor")
        if function_node is None or _text(function.source, function_node).casefold() != "regexp":
            return None
        args = _js_arguments(node, function.source)
        if not args or args[0].type != "string":
            return None
        try:
            value = python_ast.literal_eval(_text(function.source, args[0]))
        except (RecursionError, SyntaxError, ValueError):
            return None
        return value if isinstance(value, str) else None
    if node.type != "identifier":
        return None
    name = _text(function.source, node)
    pattern = None
    for assignment, left, right in _js_assignments(function):
        if assignment.start_byte >= before_byte:
            break
        if left is None or left.type != "identifier" or _text(function.source, left) != name:
            continue
        pattern = _js_regex_pattern_text(function, right, assignment.start_byte) if right.type in {
            "regex", "call_expression", "new_expression",
        } else None
    return pattern


def _js_redos_sink(function: _Function, call, tainted: set[str]) -> bool:
    """Find request input tested by a statically dangerous regex literal."""
    if call.type != "call_expression":
        return False
    method, receiver = _js_call_parts(call, function.source)
    args = _js_arguments(call, function.source)
    pattern = value = None
    if method.casefold() in {"test", "exec"} and receiver is not None and args:
        pattern, value = receiver, args[0]
    elif method.casefold() in {"match", "matchall", "search", "replace", "replaceall", "split"} and receiver is not None and args:
        pattern, value = args[0], receiver
    if pattern is None or value is None:
        return False
    if not (_js_is_source(value, function.source) or _contains_identifier(value, function.source, tainted)):
        return False
    text = _js_regex_pattern_text(function, pattern, call.start_byte)
    return text is not None and _redos_pattern_is_dangerous(text)

def _js_flows(fx, node, source: bytes, names: set[str]) -> bool:
    if fx is None:
        return _js_is_source(node, source) or _contains_identifier_base(node, source, names)
    return fx.flows(node, names)


def _js_assignments(function: _Function, fx=None):
    for assignment in fx_steps(function, fx):
        if isinstance(assignment, Step):
            yield assignment, None, None
            continue
        if assignment.type == "variable_declarator":
            left, right = assignment.child_by_field_name("name"), assignment.child_by_field_name("value")
        else:
            left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        if left is not None and right is not None and left.type in {"identifier", "member_expression"}:
            yield assignment, left, right


def _js_tainted_names_at(function: _Function, seeds: set[str], before_byte: int | None = None, fx=None) -> set[str]:
    names = set(seeds)
    for assignment, left, right in _js_assignments(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if left is None:
            fx_event(assignment, names, fx)
            continue
        name = _text(function.source, left)
        if _js_is_sanitized(right, function.source):
            names.discard(name)
        elif _js_flows(fx, right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _js_html_tainted_names_at(
    function: _Function,
    seeds: set[str],
    before_byte: int | None = None,
    fx=None,
) -> set[str]:
    names = set(seeds)
    for assignment, left, right in _js_assignments(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if left is None:
            fx_event(assignment, names, fx)
            continue
        name = _text(function.source, left)
        if _js_is_html_sanitized(right, function.source):
            names.discard(name)
        elif _js_flows(fx, right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _js_react_html_value(body, source: bytes):
    """Return only a top-level React `__html` property value, or None when absent."""
    if body is None or body.type != "object":
        return None
    values = []
    for pair in body.named_children:
        if pair.type != "pair":
            continue
        key = pair.child_by_field_name("key")
        value = pair.child_by_field_name("value")
        if key is not None and value is not None and _text(source, key).strip("'\" ").casefold() == "__html":
            values.append(value)
    return values[-1] if values else None


def _js_xss_sink(function: _Function, call, tainted: set[str]) -> bool:
    if call.type == "jsx_attribute":
        children = call.named_children
        if not children or _text(function.source, children[0]).casefold() != "dangerouslysetinnerhtml":
            return False
        value = next((child for child in children[1:] if child.type == "jsx_expression"), None)
        body = value.named_children[0] if value is not None and value.named_children else value
        if body is not None and body.type == "object":
            body = _js_react_html_value(body, function.source)
        return body is not None and not _js_is_html_sanitized(body, function.source) and (
            _js_is_source(body, function.source) or _contains_identifier(body, function.source, tainted)
        )
    if call.type == "assignment_expression":
        left = call.child_by_field_name("left")
        body = call.child_by_field_name("right")
        target = _text(function.source, left).casefold()
        if left is None or body is None or not any(
            target.endswith("." + property_name)
            for property_name in ("innerhtml", "outerhtml", "dangerouslysetinnerhtml")
        ):
            return False
        if target.endswith(".dangerouslysetinnerhtml"):
            body = _js_react_html_value(body, function.source)
        return not _js_is_html_sanitized(body, function.source) and (
            _js_is_source(body, function.source) or _contains_identifier(body, function.source, tainted)
        )
    qualified = _text(function.source, call.child_by_field_name("function")).casefold()
    name = qualified.rsplit(".", 1)[-1]
    is_express_html = qualified in {"res.send", "response.send"}
    is_dom_html = name in {"write", "writeln", "insertadjacenthtml"} and (
        qualified.startswith("document.") or name == "insertadjacenthtml"
    )
    if not is_express_html and not is_dom_html:
        return False
    positional, keywords = _call_arguments(call, function.source)
    body_index = 1 if name == "insertadjacenthtml" else 0
    body = positional[body_index] if len(positional) > body_index else keywords.get("body")
    return body is not None and not _js_is_html_sanitized(body, function.source) and (
        _js_is_source(body, function.source) or _contains_identifier(body, function.source, tainted)
    )


def _js_sql_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _call_function_name(call, function.source).casefold() not in _JS_SQL_SINKS:
        return False
    positional, _keywords = _call_arguments(call, function.source)
    if not positional:
        return False
    query = positional[0]
    if _js_is_sanitized(query, function.source):
        return False
    if not (_js_is_source(query, function.source) or _contains_identifier(query, function.source, tainted)):
        return False
    if any(node.type in {"string", "template_string", "string_fragment"} and _SQL_LITERAL.search(_text(function.source, node)) for node in _walk(query)):
        return True
    for _assignment, left, right in _js_assignments(function):
        if left.start_byte >= call.start_byte or _text(function.source, left) not in tainted:
            continue
        if any(node.type in {"string", "template_string", "string_fragment"} and _SQL_LITERAL.search(_text(function.source, node)) for node in _walk(right)):
            return True
    return False


def _js_xxe_sink(function: _Function, call, tainted: set[str]) -> bool:
    """Match request XML passed to libxmljs with entity substitution enabled."""
    method, receiver_node = _js_call_parts(call, function.source)
    if method not in {"parseXml", "parseXmlString"} or receiver_node is None or receiver_node.type != "identifier":
        return False
    arguments = _js_arguments(call, function.source)
    if len(arguments) < 2:
        return False
    xml_input, options = arguments[0], arguments[1]
    if not (_js_is_source(xml_input, function.source) or _contains_identifier(xml_input, function.source, tainted)):
        return False
    if options.type != "object":
        return False
    if not re.search(r"(?:^|[,\{])\s*noent\s*:\s*true\s*(?:[,}]|$)", _text(function.source, options)):
        return False
    receiver = _text(function.source, receiver_node)
    source_text = function.source.decode("utf-8", errors="replace")
    imported = re.search(
        rf"\b(?:import\s+(?:\*\s+as\s+|))({re.escape(receiver)})\s+from\s*['\"]libxmljs['\"]"
        rf"|\b(?:const|let|var)\s+({re.escape(receiver)})\s*=\s*require\(\s*['\"]libxmljs['\"]\s*\)",
        source_text,
    )
    if imported is None or receiver in function.parameters:
        return False
    return not any(
        left is not None and left.type == "identifier" and _text(function.source, left) == receiver
        for assignment, left, _right in _js_assignments(function)
        if assignment.start_byte < call.start_byte
    )


def _js_ssrf_sink(function: _Function, call, tainted: set[str]) -> bool:
    function_node = call.child_by_field_name("function")
    qualified = _text(function.source, function_node).casefold()
    name = qualified.rsplit(".", 1)[-1]
    if name == "fetch":
        url_index = 0
    elif name in {"request", "fetch"} and "undici." in qualified:
        url_index = 0
    elif name in _HTTP_METHODS and any(prefix in qualified for prefix in ("axios.", "http.", "https.")):
        url_index = 0
    else:
        return False
    positional, keywords = _call_arguments(call, function.source)
    url = positional[url_index] if len(positional) > url_index else keywords.get("url")
    return url is not None and not _js_is_sanitized(url, function.source) and (
        _js_is_source(url, function.source) or _contains_identifier(url, function.source, tainted)
    )


def _js_command_injection_sink(function: _Function, call, tainted: set[str]) -> bool:
    """Recognize tainted commands passed to Node shell APIs or shell-enabled spawn."""
    qualified = _text(function.source, call.child_by_field_name("function")).casefold()
    name = qualified.rsplit(".", 1)[-1]
    positional, keywords = _call_arguments(call, function.source)
    if name in {"exec", "execsync"} and any(
        prefix in qualified for prefix in ("child_process.", "util.promisify(")
    ):
        command = positional[0] if positional else keywords.get("command")
        shell_enabled = True
    elif name in {"spawn", "spawnsync"} and "child_process." in qualified:
        command = positional[0] if positional else keywords.get("command")
        options = positional[2] if len(positional) > 2 else keywords.get("options")
        shell_enabled = options is not None and any(
            node.type == "pair" and _text(function.source, node).replace(" ", "").casefold() in {"shell:true", "shell:!0"}
            for node in _walk(options)
        )
    else:
        return False
    return shell_enabled and command is not None and not _js_is_sanitized(command, function.source) and (
        _js_is_source(command, function.source) or _contains_identifier(command, function.source, tainted)
    )


def _js_path_tainted_names_at(function: _Function, seeds: set[str], before_byte: int, fx=None) -> set[str]:
    names = set(seeds)
    for assignment, left, right in _js_assignments(function, fx):
        if assignment.start_byte >= before_byte:
            break
        if left is None:
            fx_event(assignment, names, fx)
            continue
        name = _text(function.source, left)
        if right.type == "call_expression":
            if _js_is_path_sanitizer(right, function.source):
                names.discard(name)
                continue
        if _js_flows(fx, right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _js_path_traversal_sink(function: _Function, call, tainted: set[str]) -> bool:
    qualified = _text(function.source, call.child_by_field_name("function")).casefold()
    name = qualified.rsplit(".", 1)[-1]
    filesystem_sinks = {
        "readfile", "readfilesync", "writefile", "writefilesync", "appendfile",
        "appendfilesync", "unlink", "unlinksync", "readdir", "readdirsync",
        "createreadstream", "createwritestream", "stat", "statsync", "access", "accesssync",
        "rm", "rmsync", "mkdir", "mkdirsync", "rmdir", "rmdirsync",
        "rename", "renamesync", "copyfile", "copyfilesync", "cp", "cpsync",
    }
    module_qualified = any(
        prefix in qualified for prefix in ("fs.", "filesystem.", "file.", "readfile", "writefile")
    )
    if module_qualified and name not in filesystem_sinks:
        return False
    if not module_qualified and not _js_imported_filesystem_binding(function, call, filesystem_sinks):
        return False
    positional, keywords = _call_arguments(call, function.source)
    multi_path_operations = {
        "rename", "renamesync", "copyfile", "copyfilesync", "cp", "cpsync",
    }
    paths = positional[:2] if name in multi_path_operations else positional[:1]
    if not paths and (path := keywords.get("path")) is not None:
        paths.append(path)
    return any(
        not (path.type == "call_expression" and _js_is_path_sanitizer(path, function.source))
        and (_js_is_source(path, function.source) or _contains_identifier(path, function.source, tainted))
        and not _js_path_is_proven_contained(function, path, call, tainted)
        for path in paths
    )


def _js_imported_path_module(function: _Function, receiver: str) -> bool:
    """Require the Node path module binding and reject handler-local shadowing."""
    if receiver in function.parameters:
        return False
    root = function.node
    while root.parent is not None:
        root = root.parent
    modules = {"path", "node:path"}
    imported = False
    for statement in root.named_children:
        if statement.type == "import_statement":
            source_node = statement.child_by_field_name("source")
            if source_node is None:
                continue
            try:
                module_name = python_ast.literal_eval(_text(function.source, source_node))
            except (SyntaxError, ValueError):
                continue
            if module_name not in modules:
                continue
            clause = statement.child_by_field_name("import_clause")
            if clause is None:
                continue
            if clause.type == "identifier" and _text(function.source, clause) == receiver:
                imported = True
            for item in _walk(clause):
                if item.type == "namespace_import" and item.named_children:
                    imported = imported or _text(function.source, item.named_children[-1]) == receiver
        elif statement.type in {"lexical_declaration", "variable_declaration"}:
            for declarator in statement.named_children:
                if declarator.type != "variable_declarator":
                    continue
                name = declarator.child_by_field_name("name")
                value = declarator.child_by_field_name("value")
                if name is None or value is None or _text(function.source, name) != receiver:
                    continue
                if value.type != "call_expression":
                    continue
                required = value.child_by_field_name("function")
                arguments = _js_arguments(value, function.source)
                if required is None or _text(function.source, required) != "require" or len(arguments) != 1:
                    continue
                try:
                    module_name = python_ast.literal_eval(_text(function.source, arguments[0]))
                except (SyntaxError, ValueError):
                    continue
                if module_name in modules:
                    imported = True
    if not imported:
        return False
    return not any(
        left is not None and left.type == "identifier" and _text(function.source, left) == receiver
        for assignment, left, _right in _js_assignments(function)
        if assignment.start_byte < function.node.end_byte
    )


def _js_path_is_proven_contained(function: _Function, sink_path, sink, tainted: set[str]) -> bool:
    """Prove a lexical Node path.relative rejection guard dominates the file sink."""
    if sink_path.type != "identifier":
        return False
    candidate_name = _text(function.source, sink_path)
    if candidate_name not in tainted:
        return False

    def assignment_parts(assignment):
        if assignment.type == "variable_declarator":
            return assignment.child_by_field_name("name"), assignment.child_by_field_name("value")
        return assignment.child_by_field_name("left"), assignment.child_by_field_name("right")

    def statement_in_block(node, block):
        current = node
        while current is not None and current.parent != block:
            current = current.parent
        return current if current is not None and current.parent == block else None

    def terminal_exit(node) -> bool:
        if node is None:
            return False
        if node.type in {"return_statement", "throw_statement"}:
            return True
        return node.type == "statement_block" and bool(node.named_children) and terminal_exit(node.named_children[-1])

    assignments = list(_js_assignments(function))
    for candidate_assignment, left, right in assignments:
        if (
            left is None or left.type != "identifier" or _text(function.source, left) != candidate_name
            or right is None or right.type != "call_expression"
        ):
            continue
        candidate_start = candidate_assignment.start_byte
        method, receiver_node = _js_call_parts(right, function.source)
        if method != "resolve" or receiver_node is None or receiver_node.type != "identifier":
            continue
        path_module = _text(function.source, receiver_node)
        if not is_path_containment_guard("javascript", "resolve") or not _js_imported_path_module(function, path_module):
            continue
        resolve_args = _js_arguments(right, function.source)
        if len(resolve_args) < 2 or resolve_args[0].type != "identifier":
            continue
        root_name = _text(function.source, resolve_args[0])
        if root_name in tainted or _js_is_source(resolve_args[0], function.source):
            continue
        root_assignments = [
            (assignment, value) for assignment, name, value in assignments
            if name is not None and name.type == "identifier" and _text(function.source, name) == root_name
            and value is not None and assignment.start_byte < candidate_start
        ]
        if not root_assignments:
            continue
        root_assignment, root_value = max(root_assignments, key=lambda item: item[0].start_byte)
        if root_value.type != "string":
            continue
        if not any(
            _js_is_source(arg, function.source) or _contains_identifier(arg, function.source, tainted)
            for arg in resolve_args[1:]
        ):
            continue

        root_text = re.sub(r"\s+", "", _text(function.source, resolve_args[0]))
        relative_defs = []
        for assignment, name, value in assignments:
            if name is None or name.type != "identifier" or value is None or value.type != "call_expression":
                continue
            if assignment.start_byte <= candidate_assignment.end_byte or assignment.start_byte >= sink.start_byte:
                continue
            relative_name = _text(function.source, name)
            relative_method, relative_receiver = _js_call_parts(value, function.source)
            args = _js_arguments(value, function.source)
            if (
                relative_method == "relative" and relative_receiver is not None
                and relative_receiver.type == "identifier"
                and _text(function.source, relative_receiver) == path_module
                and is_path_containment_guard("javascript", "relative")
                and len(args) == 2
                and re.sub(r"\s+", "", _text(function.source, args[0])) == root_text
                and args[1].type == "identifier" and _text(function.source, args[1]) == candidate_name
            ):
                relative_defs.append((assignment, relative_name))
        for relative_assignment, relative_name in relative_defs:
            for control in _walk_js_scope(function.node.child_by_field_name("body")):
                if control.type != "if_statement" or control.start_byte <= relative_assignment.end_byte or control.start_byte >= sink.start_byte:
                    continue
                condition = control.child_by_field_name("condition")
                consequence = control.child_by_field_name("consequence")
                if condition is None or not terminal_exit(consequence):
                    continue
                condition_text = re.sub(r"\s+", "", _text(function.source, condition))
                if condition.type == "parenthesized_expression" and condition.named_children:
                    condition_text = re.sub(r"\s+", "", _text(function.source, condition.named_children[0]))
                start_guard = re.escape(relative_name) + r"\.startsWith\([\"']\.\.[\"']\)"
                absolute_guard = re.escape(path_module) + r"\.isAbsolute\(" + re.escape(relative_name) + r"\)"
                recognized_condition = (
                    is_path_containment_guard("javascript", "startsWith")
                    and is_path_containment_guard("javascript", "isAbsolute")
                    and (
                        re.fullmatch(start_guard + r"\|\|" + absolute_guard, condition_text)
                        or re.fullmatch(absolute_guard + r"\|\|" + start_guard, condition_text)
                    )
                )
                if not recognized_condition:
                    continue
                block = control.parent
                if (
                    block is None or block.type != "statement_block"
                    or not block.start_byte <= sink.start_byte < block.end_byte
                    or control.end_byte >= sink.start_byte
                ):
                    continue
                candidate_statement = statement_in_block(candidate_assignment, block)
                relative_statement = statement_in_block(relative_assignment, block)
                root_statement = statement_in_block(root_assignment, block)
                sink_statement = statement_in_block(sink, block)
                if (
                    candidate_statement is None or relative_statement is None or sink_statement is None
                    or root_statement is None
                    or candidate_statement.type not in {"lexical_declaration", "variable_declaration", "expression_statement"}
                    or relative_statement.type not in {"lexical_declaration", "variable_declaration", "expression_statement"}
                    or root_statement.type not in {"lexical_declaration", "variable_declaration", "expression_statement"}
                    or candidate_statement.end_byte > relative_assignment.start_byte
                    or relative_statement.end_byte > control.start_byte
                    or root_statement.end_byte > candidate_assignment.start_byte
                ):
                    continue
                changed = False
                for assignment, changed_left, _changed_right in assignments:
                    if assignment.start_byte <= candidate_start or assignment.start_byte >= sink.start_byte:
                        continue
                    if changed_left is not None and changed_left.type == "identifier":
                        changed_name = _text(function.source, changed_left)
                        if (
                            (changed_name == candidate_name)
                            or (changed_name == root_name and assignment.start_byte < control.start_byte)
                            or (
                                changed_name == relative_name
                                and relative_assignment.end_byte < assignment.start_byte < control.start_byte
                            )
                        ):
                            changed = True
                            break
                if not changed:
                    return True
    return False


def _js_imported_filesystem_binding(
    function: _Function, call, filesystem_sinks: set[str],
) -> bool:
    """Resolve explicitly imported ``fs`` functions without trusting name lookalikes."""
    callee = call.child_by_field_name("function")
    if callee is None:
        return False
    member_name = None
    if callee.type == "identifier":
        local_name = _text(function.source, callee)
    elif callee.type == "member_expression":
        receiver = callee.child_by_field_name("object")
        property_node = callee.child_by_field_name("property")
        if receiver is None or receiver.type != "identifier" or property_node is None:
            return False
        local_name = _text(function.source, receiver)
        member_name = _text(function.source, property_node).casefold()
        if member_name not in filesystem_sinks:
            return False
    else:
        return False
    root = function.node
    while root.parent is not None:
        root = root.parent
    named_imports: dict[str, set[str]] = {}
    namespace_imports: set[str] = set()
    fs_modules = {"fs", "node:fs", "fs/promises", "node:fs/promises"}

    for statement in root.named_children:
        if statement.type == "import_statement":
            source_node = statement.child_by_field_name("source")
            source_name = _text(function.source, source_node).strip("\\\"'") if source_node else ""
            if source_name not in fs_modules:
                continue
            for node in _walk(statement):
                if node.type == "namespace_import":
                    binding = node.named_children[-1] if node.named_children else None
                    if binding is not None:
                        namespace_imports.add(_text(function.source, binding))
                elif node.type == "import_specifier":
                    imported = node.child_by_field_name("name")
                    alias = node.child_by_field_name("alias")
                    if imported is None:
                        continue
                    binding = _text(function.source, alias or imported)
                    named_imports.setdefault(binding, set()).add(
                        _text(function.source, imported).casefold()
                    )
        elif statement.type in {"lexical_declaration", "variable_declaration"}:
            for declarator in statement.named_children:
                if declarator.type != "variable_declarator":
                    continue
                pattern = declarator.child_by_field_name("name")
                initializer = declarator.child_by_field_name("value")
                if pattern is None or initializer is None or initializer.type != "call_expression":
                    continue
                required = initializer.child_by_field_name("function")
                arguments = initializer.child_by_field_name("arguments")
                if required is None or _text(function.source, required) != "require" or arguments is None:
                    continue
                values = arguments.named_children
                if len(values) != 1 or _text(function.source, values[0]).strip("\\\"'") not in fs_modules:
                    continue
                if pattern.type == "identifier":
                    namespace_imports.add(_text(function.source, pattern))
                    continue
                if pattern.type != "object_pattern":
                    continue
                for item in pattern.named_children:
                    if item.type == "pair_pattern":
                        imported = item.child_by_field_name("key")
                        alias = item.child_by_field_name("value")
                    elif item.type == "shorthand_property_identifier_pattern":
                        imported = alias = item
                    else:
                        continue
                    if alias is not None and _text(function.source, alias) == local_name:
                        named_imports.setdefault(_text(function.source, alias), set()).add(
                            _text(function.source, imported).casefold()
                        )

    imported_sinks = named_imports.get(local_name, set())
    if member_name is None:
        if len(imported_sinks) != 1 or next(iter(imported_sinks)) not in filesystem_sinks:
            return False
    elif local_name not in namespace_imports:
        return False

    # A parameter, local declaration, or reassignment can shadow/rebind the
    # module import. Suppress the alias for the whole function in that case;
    # this conservative boundary avoids attributing project callables to fs.
    if local_name in _js_parameters(function.node, function.source):
        return False
    body = function.node.child_by_field_name("body")
    for node in _walk_js_scope(body) if body is not None else ():
        if node.type in {"variable_declarator", "function_declaration", "class_declaration"}:
            binding = node.child_by_field_name("name")
            if binding is not None and local_name in _js_pattern_bindings(binding, function.source):
                return False
        if node.type == "assignment_expression":
            left = node.child_by_field_name("left")
            if left is not None and left.type == "identifier" and _text(function.source, left) == local_name:
                return False
    return True


def _js_open_redirect_sink(function: _Function, node, tainted: set[str]) -> bool:
    """Recognize request-tainted Express redirects and browser location writes."""
    if node.type == "call_expression":
        qualified = _text(function.source, node.child_by_field_name("function")).casefold()
        if qualified.rsplit(".", 1)[-1] != "redirect" or "." not in qualified:
            return False
        positional, keywords = _call_arguments(node, function.source)
        destination = positional[0] if positional else keywords.get("url") or keywords.get("path")
    elif node.type == "assignment_expression":
        left = node.child_by_field_name("left")
        right = node.child_by_field_name("right")
        target = _text(function.source, left).replace(" ", "").casefold() if left is not None else ""
        if target not in {"location", "location.href", "window.location", "window.location.href", "document.location", "document.location.href"}:
            return False
        destination = right
    else:
        return False
    return destination is not None and (
        _js_is_source(destination, function.source) or _contains_identifier(destination, function.source, tainted)
    )


def _js_template_sink(function: _Function, call, tainted: set[str]) -> bool:
    qualified = _text(function.source, call.child_by_field_name("function")).casefold()
    if qualified not in {"handlebars.compile", "ejs.render", "pug.compile"}:
        return False
    positional, keywords = _call_arguments(call, function.source)
    template = positional[0] if positional else keywords.get("template")
    return template is not None and (
        _js_is_source(template, function.source)
        or _contains_identifier(template, function.source, tainted)
    )


def _js_structured_source(node, source: bytes) -> bool:
    return is_structured_json_source("javascript", _text(source, node))


def _js_structured_names_at(function: _Function, seeds: set[str], before_byte: int, fx=None) -> set[str]:
    names = set(seeds)
    for assignment, left, right in _js_assignments(function, fx):
        if assignment.start_byte >= before_byte:
            break
        if left is None:
            fx_event(assignment, names, fx)
            continue
        name = _text(function.source, left)
        if (
            fx.flows(right, names) if fx is not None
            else _js_structured_source(right, function.source) or _contains_identifier_base(right, function.source, names)
        ):
            names.add(name)
        else:
            names.discard(name)
    return names


def _js_nosql_sink(function: _Function, call, structured_names: set[str]) -> bool:
    method = _text(function.source, call.child_by_field_name("function")).rsplit(".", 1)[-1]
    query_indexes = {
        "find": 0, "findOne": 0, "updateOne": 0, "updateMany": 0,
        "replaceOne": 0, "deleteOne": 0, "deleteMany": 0,
        "findOneAndUpdate": 0, "findOneAndReplace": 0, "findOneAndDelete": 0,
        "countDocuments": 0, "aggregate": 0, "bulkWrite": 0, "distinct": 1,
    }
    query_index = query_indexes.get(method)
    if query_index is None:
        return False
    positional, keywords = _call_arguments(call, function.source)
    query = positional[query_index] if len(positional) > query_index else None
    query = keywords.get("filter") or keywords.get("query") or keywords.get("pipeline") or query
    if query is None:
        return False
    return is_structured_json_source("javascript", _text(function.source, query)) or _contains_identifier(
        query, function.source, structured_names,
    )


def _js_prototype_pollution_sink(function: _Function, call, tainted: set[str]) -> bool:
    """Recognize lodash's dynamic path setter when its path comes from input."""
    qualified = _text(function.source, call.child_by_field_name("function")).replace(" ", "").casefold()
    if qualified not in {"_.set", "_.setwith"}:
        return False
    positional, keywords = _call_arguments(call, function.source)
    path = positional[1] if len(positional) > 1 else keywords.get("path")
    return path is not None and (
        _js_is_source(path, function.source) or _contains_identifier(path, function.source, tainted)
    )


# -- return-value and alias flow adapter ---------------------------------------

_JS_MUTATORS = frozenset({
    "push", "unshift", "add", "set", "append", "write", "splice", "fill", "concat_into", "assign",
    "setAttribute", "appendChild", "send", "end",
})
_JS_PATH_TYPES = frozenset({"member_expression"})
_JS_IDENTIFIERS = frozenset({"identifier", "this", "shorthand_property_identifier", "property_identifier"})
_js_path = make_path_of({"member_expression"}, {"identifier", "this"})
_js_base = make_base_of(
    {"identifier", "this"},
    {"member_expression": "object", "subscript_expression": "object", "call_expression": "function",
     "parenthesized_expression": None, "await_expression": None, "non_null_expression": None, "as_expression": None},
)


def _js_call_parts(call, source: bytes):
    function = call.child_by_field_name("function")
    if function is None:
        return "", None
    if function.type == "member_expression":
        return _text(source, function.child_by_field_name("property")), function.child_by_field_name("object")
    return _text(source, function), None


def _js_is_path_sanitizer(call, source: bytes) -> bool:
    """A basename does not prove path containment for `.` or `..`."""
    return False


def _js_return_expressions(function: _Function):
    body = function.node.child_by_field_name("body")
    if body is None:
        return None
    if body.type != "statement_block":
        return [body]
    expressions = []
    for node in _walk_js_scope(body):
        if node.type == "return_statement" and node.named_children:
            expressions.append(node.named_children[0])
        elif node.type == "yield_expression" and node.named_children:
            expressions.append(node.named_children[-1])
    return expressions


def _js_pattern_names(node, source: bytes) -> list[str]:
    if node is None:
        return []
    if node.type in {"identifier", "shorthand_property_identifier_pattern"}:
        return [_text(source, node)]
    if node.type == "pair_pattern":
        return _js_pattern_names(node.child_by_field_name("value"), source)
    if node.type == "assignment_pattern":
        return _js_pattern_names(node.child_by_field_name("left"), source)
    if node.type in {"object_pattern", "array_pattern", "rest_pattern", "object_assignment_pattern"}:
        names: list[str] = []
        for child in node.named_children:
            names.extend(_js_pattern_names(child, source))
        return names
    if node.type == "shorthand_property_identifier":
        return [_text(source, node)]
    return []


def _js_store_targets(left, source: bytes) -> list[tuple[str, bool]]:
    if left.type == "member_expression":
        path = _js_path(left, source)
        if path is not None:
            return [(path, True)]
        base = _js_base(left, source)
        return [(base, False)] if base else []
    if left.type == "subscript_expression":
        base = _js_base(left, source)
        return [(base, False)] if base else []
    if left.type == "identifier":
        return [(_text(source, left), False)]
    return [(name, False) for name in _js_pattern_names(left, source)]


def _js_bindings(function: _Function) -> list[Binding]:
    body = function.node.child_by_field_name("body")
    if body is None:
        return []
    source = function.source
    found: list[Binding] = []
    for node in _walk_js_scope(body):
        kind = node.type
        if kind == "assignment_expression":
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            if left is None or right is None or left.type == "identifier":
                continue
            targets = _js_store_targets(left, source)
            if targets:
                found.append(Binding(
                    node.start_byte, tuple(name for name, _ in targets), (right,),
                    strong=all(strong for _, strong in targets),
                ))
        elif kind == "augmented_assignment_expression":
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            if left is not None and right is not None:
                targets = _js_store_targets(left, source)
                if targets:
                    found.append(Binding(node.start_byte, tuple(name for name, _ in targets), (right,)))
        elif kind == "variable_declarator":
            name, value = node.child_by_field_name("name"), node.child_by_field_name("value")
            if name is not None and value is not None and name.type != "identifier":
                targets = _js_pattern_names(name, source)
                if targets:
                    found.append(Binding(node.start_byte, tuple(targets), (value,)))
        elif kind == "for_in_statement":
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            if left is not None and right is not None:
                targets = _js_store_targets(left, source)
                if targets:
                    found.append(Binding(node.start_byte, tuple(name for name, _ in targets), (right,)))
        elif kind == "call_expression":
            name, receiver = _js_call_parts(node, source)
            if name == "assign" and receiver is not None and _text(source, receiver) == "Object":
                positional, _keywords = _call_arguments(node, source)
                if len(positional) >= 2:
                    base = _js_base(positional[0], source)
                    if base:
                        found.append(Binding(node.start_byte, (base,), tuple(positional[1:])))
    return found


def _js_constructor_target(call, function, by_key):
    if call.type != "new_expression":
        return None
    callee = call.child_by_field_name("constructor")
    if callee is None:
        return None
    name = _text(function.source, callee).rsplit(".", 1)[-1]
    arguments = call.child_by_field_name("arguments")
    count = len(arguments.named_children) if arguments is not None else 0
    matches = [
        item for (_path, key), item in by_key.items()
        if key.rsplit(".", 2)[-2:] == [name, "constructor"] and len(item.parameters) >= count
    ]
    return matches[0] if len(matches) == 1 else None


def _js_constructed_variable(call, source: bytes):
    parent = call.parent
    if parent is None:
        return None
    if parent.type == "variable_declarator" and parent.child_by_field_name("value") == call:
        name = parent.child_by_field_name("name")
        return _text(source, name) if name is not None and name.type == "identifier" else None
    if parent.type == "assignment_expression" and parent.child_by_field_name("right") == call:
        left = parent.child_by_field_name("left")
        return _js_path(left, source) if left is not None else None
    return None


_JAVASCRIPT_ADAPTER = LanguageAdapter(
    language="javascript",
    walk_scope=_walk_js_scope,
    return_expressions=_js_return_expressions,
    arguments=lambda call, source: _call_arguments(call, source),
    edge_call=lambda function, edge: _edge_call(function, edge),
    bindings=_js_bindings,
    call_parts=_js_call_parts,
    path_types=_JS_PATH_TYPES,
    identifier_types=frozenset({"identifier", "this"}),
    mutators=_JS_MUTATORS,
    state_pattern=re.compile(r"\bthis\b"),
    this_names=frozenset({"this"}),
    state_reads=True,
    constructor_target=_js_constructor_target,
    constructed_variable=_js_constructed_variable,
    path_of=_js_path,
    base_of=_js_base,
    plain_targets=lambda function: frozenset(
        _text(function.source, left) for _item, left, _right in _js_assignments(function)
        if left is not None and left.type == "identifier"
    ),
)


def _js_path_clean(node, source: bytes) -> bool:
    if node.type != "call_expression":
        return False
    return _js_is_path_sanitizer(node, source)


def _javascript_models() -> dict[str, ClassModel]:
    return {
        "general": ClassModel("general", _js_tainted_names_at, _js_is_source, _contains_identifier_base, _js_is_sanitized),
        "sensitive": ClassModel(
            "sensitive", _js_sensitive_names_at, _js_sensitive_request_source,
            _contains_identifier_base, lambda _node, _source: False,
        ),
        "html": ClassModel("html", _js_html_tainted_names_at, _js_is_source, _contains_identifier_base, _js_is_html_sanitized),
        "path": ClassModel("path", _js_path_tainted_names_at, _js_is_source, _contains_identifier_base, _js_path_clean),
        "structured": ClassModel(
            "structured", _js_structured_names_at, _js_structured_source, _contains_identifier_base,
            lambda node, source: False,
        ),
    }


def find_javascript_graph_sql_candidates(
    repo_path: Path,
    call_graph: CallGraph | None,
    endpoints: list[dict],
) -> tuple[list[dict], list[dict]]:
    if call_graph is None:
        return [], [{"reason": "Aletheore call graph is unavailable for JavaScript/TypeScript graph-taint analysis"}]
    if "typescript" in set(getattr(call_graph, "failed_languages", ())):
        return [], [{"reason": "Aletheore JavaScript/TypeScript call-graph extraction failed"}]
    edges = trusted_call_edges(call_graph)
    if len(edges) > _MAX_CALL_EDGES:
        return [], [{"reason": f"JavaScript/TypeScript graph-taint pass exceeded its {_MAX_CALL_EDGES}-edge limit"}]
    functions, skipped = _js_functions(repo_path)
    by_key = {key: values[0] for key, values in functions.items() if len(values) == 1}
    outgoing: dict[tuple[str, str], list[CallEdge]] = {}
    for edge in edges:
        outgoing.setdefault((edge.caller_file, edge.caller), []).append(edge)
    models = _javascript_models()
    origin_model = ClassModel(
        "request_origin", _js_origin_names_at, _js_is_origin_source,
        _contains_identifier_base, lambda _node, _source: False,
    )
    models[origin_model.name] = origin_model
    flow = Flow(_JAVASCRIPT_ADAPTER, by_key, outgoing, models)
    attach_inferred(flow, call_graph)
    findings: list[dict] = []
    states_seen = set()
    seen = set()
    route_endpoints = _route_endpoint_index(endpoints)
    roots = _route_functions(functions, endpoints)
    root_keys = {root.key for root in roots}
    route_root_keys = set(root_keys)
    for key, candidates_for_key in functions.items():
        if key in root_keys or len(candidates_for_key) != 1:
            continue
        candidate = candidates_for_key[0]
        body = candidate.node.child_by_field_name("body")
        if body is not None and any(
            _js_is_browser_source(node, candidate.source)
            for node in _walk_js_scope(body)
            if node.type in {"call_expression", "member_expression", "subscript_expression"}
        ):
            roots.append(candidate)
            root_keys.add(key)
    for root in roots:
        root_body = root.node.child_by_field_name("body")
        route_parameters = _route_parameter_names(root, route_endpoints)
        framework_parameters, framework_source_lines = _js_framework_parameter_sources(root, route_endpoints)
        seeds = route_parameters | framework_parameters
        sources = [node for node in _walk_js_scope(root_body) if node.type in {"call_expression", "member_expression", "subscript_expression"} and _js_is_source(node, root.source)] if root_body is not None else []
        sensitive_sources = [
            node for node in _walk_js_scope(root_body)
            if node.type in {"call_expression", "member_expression", "subscript_expression"}
            and _js_sensitive_request_source(node, root.source)
        ] if root_body is not None else []
        returned_sources = flow.returned_sources(root)
        if not sources and not route_parameters and not framework_parameters and not returned_sources:
            continue
        source_line = min(
            (node.start_point[0] + 1 for node in sources),
            default=min(framework_source_lines, default=root.line),
        )
        sensitive_source_line = min(
            (node.start_point[0] + 1 for node in sensitive_sources), default=root.line,
        )
        flow_source_file = root.path
        if not sources and not route_parameters and not framework_parameters and returned_sources:
            flow_source_file = returned_sources[0].source_file or root.path
            source_line = returned_sources[0].source_line or root.line
        root_origin_names = _js_origin_names_at(
            root, set(), None, flow.effects(root, origin_model),
        )
        pending: list[tuple[_Function, frozenset[str], frozenset[str], frozenset[str], frozenset[str], frozenset[str], frozenset[str], tuple[dict, ...]]] = [
            (root, frozenset(seeds), frozenset(seeds), frozenset(), frozenset(seeds), frozenset(root_origin_names), frozenset(), flow.returned_source_hops(root, flow_source_file))
        ]
        while pending and len(states_seen) < _MAX_FLOW_STATES:
            current, seeds, html_seeds, structured_seeds, path_seeds, origin_names, sensitive_seeds, path = pending.pop()
            fx = {name: flow.effects(current, model) for name, model in models.items()}
            state = (current.key, seeds, html_seeds, structured_seeds, path_seeds, origin_names, sensitive_seeds, root.path, source_line)
            if state in states_seen:
                continue
            states_seen.add(state)
            cross_file = flow_source_file != root.path or current.path != root.path or any(item["file"] != root.path for item in path)
            if cross_file or current.key == root.key or bool(path):
                sink_nodes = list(current.calls)
                if cross_file:
                    sink_nodes.extend(item for item in current.assignments if item.type == "assignment_expression")
                    sink_nodes.extend(
                        item for item in _walk(current.node)
                        if item.type == "jsx_attribute"
                        and item.named_children
                        and _text(current.source, item.named_children[0]).casefold() == "dangerouslysetinnerhtml"
                    )
                for sink in sink_nodes:
                    is_call = sink.type == "call_expression"
                    tainted = _js_tainted_names_at(current, set(seeds), sink.start_byte, fx["general"])
                    sensitive_names = _js_sensitive_names_at(
                        current, set(sensitive_seeds), sink.start_byte, fx["sensitive"],
                    )
                    prototype_flow = is_call and _js_prototype_pollution_sink(current, sink, tainted)
                    cors_flow = is_call and _js_cors_reflection_sink(
                        current, sink, set(origin_names), flow.effects(current, origin_model),
                    )
                    html_tainted = _js_html_tainted_names_at(current, set(html_seeds), sink.start_byte, fx["html"])
                    with use_fx(fx["general"]):
                        sql_flow = (cross_file or (current.key == root.key and root.key in route_root_keys)) and is_call and _js_sql_sink(current, sink, tainted)
                        ssrf_flow = cross_file and is_call and _js_ssrf_sink(current, sink, tainted)
                        command_flow = (cross_file or current.key == root.key) and is_call and _js_command_injection_sink(
                            current, sink, tainted,
                        )
                        redirect_flow = (
                            cross_file or current.key == root.key or bool(path)
                        ) and _js_open_redirect_sink(current, sink, tainted)
                        template_flow = cross_file and is_call and _js_template_sink(current, sink, tainted)
                        redos_flow = cross_file and is_call and _js_redos_sink(current, sink, tainted)
                        xxe_flow = cross_file and is_call and _js_xxe_sink(current, sink, tainted)
                    path_tainted = _js_path_tainted_names_at(current, set(path_seeds), sink.start_byte, fx["path"])
                    with use_fx(fx["path"]):
                        path_flow = (cross_file or current.key == root.key) and is_call and _js_path_traversal_sink(
                            current, sink, path_tainted,
                        )
                    with use_fx(fx["html"]):
                        xss_flow = cross_file and _js_xss_sink(current, sink, html_tainted)
                    header_log_flow = cross_file and _js_header_log_sink(current, sink, tainted)
                    with use_fx(fx["sensitive"]):
                        sensitive_log_flow = _js_sensitive_log_sink(current, sink, sensitive_names)
                    structured_names = _js_structured_names_at(
                        current, set(structured_seeds), sink.start_byte, fx["structured"],
                    )
                    with use_fx(fx["structured"]):
                        nosql_flow = cross_file and is_call and _js_nosql_sink(current, sink, structured_names)
                    if not prototype_flow and not cors_flow and not sql_flow and not ssrf_flow and not command_flow and not path_flow and not xss_flow and not redirect_flow and not template_flow and not redos_flow and not xxe_flow and not nosql_flow and not header_log_flow and not sensitive_log_flow:
                        continue
                    sink_line = sink.start_point[0] + 1
                    cors_value = _js_arguments(sink, current.source)[-1] if cors_flow else None
                    candidate_source_file = current.path if cors_flow else flow_source_file
                    candidate_source_line = cors_value.start_point[0] + 1 if cors_value is not None else source_line
                    if sensitive_log_flow:
                        candidate_source_file = root.path
                        candidate_source_line = sensitive_source_line
                    rule_id = (
                        "javascript-graph-sensitive-data-in-logs"
                        if sensitive_log_flow else "javascript-graph-prototype-pollution"
                        if prototype_flow else "javascript-graph-cors-origin-reflection"
                        if cors_flow else "javascript-graph-cross-file-ssrf"
                        if ssrf_flow else ("javascript-graph-cross-file-command-injection" if cross_file else "javascript-graph-route-command-injection")
                        if command_flow else
                        ("javascript-graph-cross-file-path-traversal" if cross_file else "javascript-graph-route-path-traversal")
                        if path_flow else "javascript-graph-cross-file-reflected-xss"
                        if xss_flow else (
                            "javascript-graph-cross-file-open-redirect"
                            if cross_file else "javascript-graph-route-open-redirect"
                        )
                        if redirect_flow else "javascript-graph-cross-file-template-injection"
                        if template_flow else "javascript-graph-cross-file-redos"
                        if redos_flow else "javascript-graph-cross-file-xxe"
                        if xxe_flow else "javascript-graph-cross-file-nosql-injection"
                        if nosql_flow else "javascript-graph-cross-file-header-log-injection"
                        if header_log_flow else ("javascript-graph-cross-file-sql-injection" if cross_file else "javascript-graph-route-sql-injection")
                    )
                    identity = (current.path, sink_line, candidate_source_file, candidate_source_line, rule_id)
                    if identity in seen:
                        continue
                    seen.add(identity)
                    guard = guard_annotation("javascript", flow, root, path, current, sink, set(tainted | html_tainted | path_tainted | structured_names), rule_id)
                    findings.append({
                        "tool": "aletheore_graph", "rule_id": rule_id,
                        "rule_name": (
                            "Sensitive request data may reach a logger through Aletheore's resolved JavaScript/TypeScript call graph"
                            if sensitive_log_flow else "Request or browser input may reach lodash's dynamic path setter through Aletheore's flow graph"
                            if prototype_flow else
                            "Request Origin may be reflected into Access-Control-Allow-Origin while credentials are enabled"
                            if cors_flow else
                            "Request input may reach an outbound HTTP URL through a resolved cross-file call path"
                            if ssrf_flow else "Request input may reach shell execution through Aletheore's route-reachable call graph"
                            if command_flow else "Request input may reach a filesystem operation through a resolved cross-file call path"
                            if path_flow else "Request input may reach an HTML response through a resolved cross-file call path"
                            if xss_flow else "Request input may reach a redirect destination through a resolved cross-file call path"
                            if redirect_flow else "Request input may reach dynamic template source through a resolved cross-file call path"
                            if template_flow else "Request input may reach a regular expression with nested or overlapping quantifiers through a resolved cross-file call path"
                            if redos_flow else "Request input may reach libxmljs with entity substitution enabled through a resolved cross-file call path"
                            if xxe_flow else "Client-controlled JSON structure may reach a document database query through a resolved cross-file call path"
                            if nosql_flow else "Request input may reach a response header or logger through a resolved cross-file call path"
                            if header_log_flow else "Request input may reach dynamic SQL through a resolved cross-file call path"
                        ),
                        "severity": "info", "type": "vulnerability", "category": "security",
                        "cwe": ["CWE-532" if sensitive_log_flow else "CWE-1321" if prototype_flow else "CWE-942" if cors_flow else "CWE-918" if ssrf_flow else "CWE-78" if command_flow else "CWE-22" if path_flow else "CWE-79" if xss_flow else "CWE-601" if redirect_flow else "CWE-1336" if template_flow else "CWE-1333" if redos_flow else "CWE-611" if xxe_flow else "CWE-943" if nosql_flow else "CWE-113" if header_log_flow == "header" else "CWE-117" if header_log_flow else "CWE-89"], "confidence": "LOW", "hint": True,
                        "evidence_type": "internal_graph_taint_candidate", "request_input_flow": root.key in route_root_keys,
                        "path": current.path, "line": sink_line, "column": sink.start_point[1] + 1,
                        "message": (
                            "Sensitive request data reaches a logger through Aletheore's resolved JavaScript/TypeScript call graph; redact credentials and avoid logging request bodies."
                            if sensitive_log_flow else "Request or browser input reaches lodash's dynamic path setter through Aletheore's flow graph; reject prototype-related path components and use a safe setter."
                            if prototype_flow else "Request-derived Origin is reflected into Access-Control-Allow-Origin while Access-Control-Allow-Credentials is enabled; validate Origin against an explicit allowlist and return only an approved origin."
                            if cors_flow else "Request-derived JavaScript/TypeScript input reaches an outbound HTTP URL through Aletheore's resolved cross-file call graph; validate the destination against an explicit allowlist."
                            if ssrf_flow else "Request-derived JavaScript/TypeScript input reaches shell execution through Aletheore's route-reachable call graph; use execFile with an argument array and no shell."
                            if command_flow else "Request-derived JavaScript/TypeScript input reaches a filesystem operation through Aletheore's resolved cross-file call graph; constrain it to an approved base directory."
                            if path_flow else "Request-derived JavaScript/TypeScript input reaches an HTML response through Aletheore's resolved cross-file call graph; escape for HTML or sanitize markup with a maintained context-aware sanitizer."
                            if xss_flow else "Request-derived JavaScript/TypeScript input reaches a redirect destination through Aletheore's resolved cross-file call graph; accept only local paths or validate against an explicit origin allowlist."
                            if redirect_flow else "Request-derived JavaScript/TypeScript input reaches dynamic template source through Aletheore's resolved cross-file call graph; keep the template static and pass input as escaped context data."
                            if template_flow else "Request-derived JavaScript/TypeScript input is tested by a regex with nested or overlapping quantifiers; simplify the pattern or use a linear-time regex engine."
                            if redos_flow else "Request-derived JavaScript/TypeScript XML reaches libxmljs with noent enabled; keep entity substitution disabled when parsing untrusted XML."
                            if xxe_flow else "Client-controlled JSON structure reaches a document database query through Aletheore's resolved cross-file call graph; build query operators server-side and validate scalar values."
                            if nosql_flow else "Request-derived JavaScript/TypeScript input reaches a response header through Aletheore's resolved cross-file call graph; remove CR and LF before writing the header."
                            if header_log_flow == "header" else "Request-derived JavaScript/TypeScript input reaches a logger through Aletheore's resolved cross-file call graph; remove CR and LF before logging and prefer structured fields."
                            if header_log_flow else "Request-derived JavaScript/TypeScript input reaches dynamic SQL through Aletheore's resolved cross-file call graph; bind values as parameters."
                        ),
                        "flow_source": {"file": candidate_source_file, "line": candidate_source_line},
                        "flow_hops": [] if cors_flow else list(path),
                    })
                    findings[-1]["guard"] = guard
            for edge in outgoing.get(current.key, ()):
                target = by_key.get((edge.callee_file, edge.callee))
                if target is None or target.line != edge.callee_line:
                    continue
                call = _edge_call(current, edge)
                if call is None:
                    continue
                tainted = _js_tainted_names_at(current, set(seeds), call.start_byte, fx["general"])
                sensitive_names = _js_sensitive_names_at(
                    current, set(sensitive_seeds), call.start_byte, fx["sensitive"],
                )
                html_tainted = _js_html_tainted_names_at(current, set(html_seeds), call.start_byte, fx["html"])
                structured_names = _js_structured_names_at(current, set(structured_seeds), call.start_byte, fx["structured"])
                path_tainted = _js_path_tainted_names_at(current, set(path_seeds), call.start_byte, fx["path"])
                origin_fx = flow.effects(current, origin_model)
                origin_tainted = _js_origin_names_at(current, set(origin_names), call.start_byte, origin_fx)
                transferred = flow.transfer(current, call, target, tainted, models["general"])
                sensitive_transferred = flow.transfer(
                    current, call, target, sensitive_names, models["sensitive"],
                )
                html_transferred = flow.transfer(current, call, target, html_tainted, models["html"])
                structured_transferred = flow.transfer(current, call, target, structured_names, models["structured"])
                path_transferred = flow.transfer(current, call, target, path_tainted, models["path"])
                origin_transferred = flow.transfer(current, call, target, origin_tainted, origin_model)
                if transferred or html_transferred or structured_transferred or path_transferred or origin_transferred or sensitive_transferred:
                    pending.append((target, frozenset(transferred), frozenset(html_transferred), frozenset(structured_transferred), frozenset(path_transferred), frozenset(origin_transferred), frozenset(sensitive_transferred), (*path, {"file": current.path, "line": edge.line, "callee": edge.callee})))
        if len(states_seen) >= _MAX_FLOW_STATES:
            skipped.append({"reason": f"JavaScript/TypeScript graph-taint pass reached its {_MAX_FLOW_STATES}-state limit"})
            break
    return findings, skipped

