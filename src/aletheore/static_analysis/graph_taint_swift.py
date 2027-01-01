"""Bounded Aletheore-native Swift cross-file SQL candidates."""

from __future__ import annotations

import ast as python_ast
import re
from pathlib import Path

from tree_sitter import Parser

from aletheore.call_edges.model import CallEdge, CallGraph
from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import SWIFT_LANGUAGE, _iter_source_files
from aletheore.static_analysis.graph_taint import (
    trusted_call_edges,
    _Function,
    _MAX_AST_NODES_PER_FILE,
    _MAX_CALL_EDGES,
    _MAX_FLOW_STATES,
    _MAX_PYTHON_FILES,
    _SQL_LITERAL,
    _taint_binding_name,
    _route_parameter_names, _route_endpoint_index,
    _route_functions,
    _text,
    _walk,
)
from aletheore.static_analysis.graph_guard_facts import attach_inferred, guard_annotation
from aletheore.static_analysis.graph_taint_flow import (
    Binding, ClassModel, Flow, LanguageAdapter, conditional_write_may_skip, fx_contains, fx_event, fx_steps,
    make_base_of, make_path_of, use_fx,
)
from aletheore.static_analysis.graph_taint_models import (
    is_framework_handler_parameter_source, is_header_log_sanitizer, is_html_sanitizer, is_path_containment_guard,
    is_sensitive_request_source, request_source_text,
)

_SWIFT_FUNCTIONS = {"function_declaration", "init_declaration"}
_SWIFT_SQL_SINKS = {"execute", "query", "executeQuery", "executeUpdate", "prepare", "executeUpdate"}
_SWIFT_HTTP_SINKS = {"data", "download", "upload", "bytes"}
_SWIFT_NOSQL_SINKS = {"find", "findOne"}


def _swift_is_open_redirect_sink(function: _Function, call, tainted: set[str]) -> bool:
    """Match request-derived Vapor redirect destinations, excluding fixed paths."""
    called = _swift_called_expression(call)
    if called is None:
        return False
    qualified = _text(function.source, called).replace(" ", "")
    source_text = function.source.decode("utf-8", errors="replace")
    if not re.search(r"(?m)^\s*import\s+Vapor(?:\s|$)", source_text):
        return False
    receiver_match = re.search(r"(?:^|\.)(?P<receiver>[A-Za-z_]\w*)\.redirect$", qualified, re.IGNORECASE)
    if receiver_match is None:
        return False
    receiver = receiver_match.group("receiver")
    receiver_is_vapor_request = any(
        (name := parameter.child_by_field_name("name")) is not None
        and _text(function.source, name) == receiver
        and (type_node := parameter.child_by_field_name("type")) is not None
        and _text(function.source, type_node).strip() in {"Request", "Vapor.Request"}
        for parameter in (child for child in function.node.children if child.type == "parameter")
    )
    if not receiver_is_vapor_request:
        return False
    args = _swift_arguments(call)
    if not args:
        return False
    target = _swift_argument_value(args[0])
    return _swift_is_source(target, function.source) or _swift_contains(target, function.source, tainted)


def _parse_source(parser: Parser, source: bytes):
    # Swift diagnostic directives are compile-time messages, not executable
    # statements. Older tree-sitter-swift grammars flag valid #error lines;
    # blanking each whole directive preserves every later byte offset.
    masked = re.sub(
        rb"(?m)^[ \t]*#error\b[^\r\n]*",
        lambda match: b" " * len(match.group(0)),
        source,
    )
    tree = parser.parse(masked)
    if not tree.root_node.has_error:
        return tree

    # tree-sitter-swift currently inserts a missing `!` into valid empty tuple
    # values such as `.success(())`. Replace only those parser-proven spans
    # with same-length inert expressions so node offsets remain exact.
    adjusted = bytearray(masked)
    changed = False
    for node in _walk(tree.root_node):
        if node.type != "tuple_expression":
            continue
        missing_bang = any(
            child.type == "bang" and any(grandchild.is_missing for grandchild in child.children)
            for child in node.children
        )
        start, end = node.start_byte, node.end_byte
        if missing_bang and adjusted[start:end] == b"()":
            adjusted[start:end] = b"0 "
            changed = True
    return parser.parse(bytes(adjusted)) if changed else tree


def _swift_functions(repo_path: Path):
    indexed: dict[tuple[str, str], list[_Function]] = {}
    skipped: list[dict] = []
    parser = Parser(SWIFT_LANGUAGE)
    class_index: dict[str, list[str]] = {}
    files_seen = 0
    for path in _iter_source_files(repo_path):
        if path.suffix != ".swift":
            continue
        files_seen += 1
        relative = path.relative_to(repo_path).as_posix()
        if files_seen > _MAX_PYTHON_FILES:
            skipped.append({"reason": f"Swift graph-taint pass reached its {_MAX_PYTHON_FILES}-file limit"})
            break
        source = read_bytes_or_none(path)
        if source is None:
            skipped.append({"path": relative, "reason": "Swift file was unreadable"})
            continue
        tree = _parse_source(parser, source)
        if tree.root_node.has_error:
            skipped.append({"path": relative, "reason": "Swift file did not parse cleanly for graph-taint analysis"})
            continue
        if sum(1 for _ in _walk(tree.root_node)) > _MAX_AST_NODES_PER_FILE:
            skipped.append({"path": relative, "reason": f"Swift AST exceeded its {_MAX_AST_NODES_PER_FILE}-node graph-taint limit"})
            continue
        for node in _walk(tree.root_node):
            if node.type in _SWIFT_TYPE_NODES:
                _swift_index_type(node, source, class_index)
        for node in _walk(tree.root_node):
            if node.type not in _SWIFT_FUNCTIONS:
                continue
            name = node.child_by_field_name("name")
            if name is None and node.type != "init_declaration":
                continue
            owner = node.parent
            while owner is not None and owner.type not in {"class_declaration", "struct_declaration", "enum_declaration", "protocol_declaration", "actor_declaration", "source_file"}:
                owner = owner.parent
            function_name = _text(source, name) if name is not None else "init"
            if owner is not None and owner.type != "source_file":
                owner_name = owner.child_by_field_name("name")
                if owner_name is not None:
                    function_name = f"{_text(source, owner_name)}.{function_name}"
            parameters = []
            for parameter in (child for child in node.children if child.type == "parameter"):
                internal = parameter.child_by_field_name("name")
                if internal is not None:
                    parameters.append(_text(source, internal))
            body = node.child_by_field_name("body")
            scoped = tuple(_walk(body)) if body is not None else ()
            fn = _Function(
                relative, function_name, node.start_point[0] + 1, node, source, tuple(parameters),
                tuple(sorted((item for item in scoped if item.type in {"property_declaration", "assignment"}), key=lambda item: item.start_byte)),
                tuple(sorted((item for item in scoped if item.type == "call_expression"), key=lambda item: item.start_byte)),
            )
            object.__setattr__(fn, "class_index", class_index)  # shared per-load type table
            indexed.setdefault(fn.key, []).append(fn)
    return indexed, skipped


def _swift_is_source(node, source: bytes) -> bool:
    return request_source_text("swift", _text(source, node))


def _swift_is_structured_source(node, source: bytes) -> bool:
    if node.type != "call_expression" or _swift_call_name(node, source) != "decode":
        return False
    text = _text(source, node)
    return _swift_is_source(node, source) and bool(
        re.search(r"\b(?:BSONDocument|\[\s*String\s*:\s*BSON\s*\])(?:\.self)?", text)
    )


def _swift_structured_names_at(function: _Function, seeds: set[str], before_byte: int | None = None, fx=None) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        if assignment.type == "property_declaration":
            left = assignment.child_by_field_name("name") or assignment.child_by_field_name("pattern")
            right = assignment.child_by_field_name("value")
        else:
            left = assignment.child_by_field_name("left") or assignment.child_by_field_name("target")
            right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value") or assignment.child_by_field_name("result")
        if left is None or right is None:
            continue
        target_names = _swift_pattern_names(left, function.source)
        if not target_names:
            binding = _taint_binding_name(left, function.source)
            target_names = [binding] if binding is not None else []
        if len(target_names) != 1:
            continue
        target = target_names[0]
        if _swift_flows(fx, right, function.source, names) or any(
            _swift_is_structured_source(item, function.source) for item in _walk(right)
        ):
            names.add(target)
        elif not _swift_compound(assignment, function.source):
            names.discard(target)
    return names


def _swift_is_mongodb_collection_receiver(function: _Function, call) -> bool:
    called = _swift_called_expression(call)
    qualified = _text(function.source, called)
    if "." not in qualified:
        return False
    names = set(re.findall(r"[A-Za-z_]\w*", qualified.rsplit(".", 1)[0])) - {"self", "Self"}
    source = function.source.decode("utf-8", errors="replace")
    return bool(names) and any(
        re.search(
            rf"\b{re.escape(name)}\s*:\s*(?:MongoSwift\.)?MongoCollection\s*<\s*(?:MongoSwift\.)?BSONDocument\s*>",
            source,
        )
        for name in names
    )


def _swift_is_nosql_sink(
    function: _Function, call, structured_names: set[str], tainted_names: set[str] | None = None,
) -> bool:
    if _swift_call_name(call, function.source) not in _SWIFT_NOSQL_SINKS:
        return False
    if not _swift_is_mongodb_collection_receiver(function, call):
        return False
    arguments = _swift_arguments(call)
    if not arguments:
        return False
    query = _swift_argument_value(arguments[0])
    if _swift_is_structured_source(query, function.source) or _swift_contains_base(
        query, function.source, structured_names,
    ):
        return True
    if not tainted_names or not _swift_contains_base(query, function.source, tainted_names):
        return False
    query_name = _text(function.source, query).strip()
    return bool(re.search(
        rf"\b{re.escape(query_name)}\s*:\s*(?:MongoSwift\.)?BSONDocument\b",
        function.source.decode("utf-8", errors="replace"),
    ))


def _swift_sensitive_request_source(node, source: bytes) -> bool:
    return is_sensitive_request_source("swift", _text(source, node))


def _swift_sensitive_names_at(
    function: _Function, seeds: set[str], before_byte: int | None = None, fx=None,
) -> set[str]:
    """Track sensitive request fields and full Vapor/Foundation request bodies."""
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left = assignment.child_by_field_name("left") or assignment.child_by_field_name("target")
        right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value") or assignment.child_by_field_name("result")
        if assignment.type == "assignment" and _swift_compound(assignment, function.source):
            if right is not None and _swift_flows(fx, right, function.source, names):
                inner = left.named_children[0] if left is not None and left.type == "directly_assignable_expression" and left.named_children else left
                if inner is not None and inner.type == "simple_identifier":
                    names.add(_text(function.source, inner))
            continue
        if left is None or right is None:
            continue
        name = _taint_binding_name(left, function.source)
        if name is None:
            continue
        name = _text(function.source, left)
        if _swift_flows(fx, right, function.source, names) and (
            _swift_sensitive_request_source(right, function.source)
            or _swift_contains_base(right, function.source, names)
        ):
            names.add(name)
        elif not _swift_compound(assignment, function.source):
            names.discard(name)
    return names


def _swift_contains_base(node, source: bytes, names: set[str]) -> bool:
    return any(item.type in {"simple_identifier", "identifier", "self_expression"} and _text(source, item) in names for item in _walk(node))


_swift_contains = fx_contains(_swift_contains_base)


def _swift_flows(fx, node, source: bytes, names: set[str]) -> bool:
    if fx is None:
        return _swift_is_source(node, source) or _swift_contains_base(node, source, names)
    return fx.flows(node, names)


def _swift_called_expression(call):
    return next((item for item in call.named_children if item.type != "call_suffix"), None)


def _swift_call_name(call, source: bytes) -> str:
    called = _swift_called_expression(call)
    if called is None:
        return ""
    identifiers = [node for node in _walk(called) if node.type in {"simple_identifier", "identifier"}]
    return _text(source, identifiers[-1]) if identifiers else _text(source, called).rsplit(".", 1)[-1]


def _swift_arguments(call):
    suffix = next((item for item in call.named_children if item.type == "call_suffix"), None)
    values = next((item for item in suffix.named_children if item.type == "value_arguments"), None) if suffix is not None else None
    return list(values.named_children) if values is not None else []


def _swift_argument_value(node):
    if node.type != "value_argument":
        return node
    children = [child for child in node.named_children if child.type != "value_argument_label"]
    return children[-1] if children else node


def _swift_header_log_sanitized(node, source: bytes) -> bool:
    current = _swift_argument_value(node)
    controls: set[str] = set()
    while current.type == "call_expression":
        called = _swift_called_expression(current)
        method = _swift_call_name(current, source)
        args = _swift_arguments(current)
        if called is None or method != "replacingOccurrences" or len(args) != 2:
            return False
        if not is_header_log_sanitizer("swift", method):
            return False
        try:
            control = python_ast.literal_eval(_text(source, _swift_argument_value(args[0])))
            replacement = python_ast.literal_eval(_text(source, _swift_argument_value(args[1])))
        except (RecursionError, SyntaxError, ValueError):
            return False
        if control not in {"\r", "\n"} or replacement != "":
            return False
        controls.add(control)
        receiver = called.named_children[0] if called.named_children else None
        if receiver is None:
            return False
        current = receiver
    return controls == {"\r", "\n"}


def _swift_header_log_sink(function: _Function, call, tainted: set[str]) -> str | None:
    called = _swift_called_expression(call)
    qualified = _text(function.source, called)
    method = _swift_call_name(call, function.source).casefold()
    receiver = qualified.rsplit(".", 1)[0].casefold() if "." in qualified else ""
    args = _swift_arguments(call)
    if method in {"trace", "debug", "info", "notice", "warning", "error", "critical", "log"} and re.search(r"(?:^|\.)(?:logger|logging|log)$", receiver):
        values = args[1:2] if method == "log" and len(args) > 1 else args[:1]
        kind = "log"
    elif method in {"add", "replaceOrAdd", "replaceOrAdd(name:value:)".casefold()} and receiver.endswith(".headers") and len(args) >= 2:
        values, kind = args[-1:], "header"
    else:
        return None
    return kind if any(
        not _swift_header_log_sanitized(value, function.source)
        and _swift_flows(None, _swift_argument_value(value), function.source, tainted)
        for value in values
    ) else None


def _swift_sensitive_log_sink(function: _Function, call, names: set[str]) -> bool:
    called = _swift_called_expression(call)
    if called is None:
        return False
    qualified = _text(function.source, called)
    method = _swift_call_name(call, function.source).casefold()
    receiver = qualified.rsplit(".", 1)[0].casefold() if "." in qualified else ""
    if method not in {"trace", "debug", "info", "notice", "warning", "error", "critical", "log"} or not re.search(
        r"(?:^|\.)(?:logger|logging|log)$", receiver,
    ):
        return False
    args = _swift_arguments(call)
    values = args[1:] if method == "log" and len(args) > 1 else args
    return any(
        _swift_sensitive_request_source(_swift_argument_value(value), function.source)
        or _swift_contains(_swift_argument_value(value), function.source, names)
        for value in values
    )


_SWIFT_ORIGIN_SOURCE = re.compile(
    r"\b(?:request|req)\s*\.\s*headers\s*\.\s*first\s*\(\s*name\s*:\s*['\"]Origin['\"]\s*\)",
    re.IGNORECASE,
)


def _swift_is_origin_source(node, source: bytes) -> bool:
    return bool(_SWIFT_ORIGIN_SOURCE.search(_text(source, node)))


def _swift_cors_reflection_sink(function: _Function, call, origin_names: set[str], origin_fx=None) -> bool:
    """Match Vapor Origin aliases and credentials on one response."""
    if call.type != "call_expression":
        return False
    called = _swift_called_expression(call)
    qualified = _text(function.source, called)
    method = _swift_call_name(call, function.source).casefold()
    receiver = qualified.rsplit(".", 1)[0].replace(" ", "").casefold() if "." in qualified else ""
    if method not in {"add", "replaceoradd"} or not receiver.endswith(".headers"):
        return False

    def named_arg(args, label: str):
        for argument in args:
            if _text(function.source, argument).lstrip().startswith(label + ":"):
                return _swift_argument_value(argument)
        return None

    args = _swift_arguments(call)
    name_node = named_arg(args, "name")
    value_node = named_arg(args, "value")
    if name_node is None or value_node is None:
        return False
    try:
        header_name = python_ast.literal_eval(_text(function.source, name_node))
    except (RecursionError, SyntaxError, ValueError):
        return False
    if not isinstance(header_name, str) or header_name.casefold() != "access-control-allow-origin":
        return False
    if not _swift_is_origin_source(value_node, function.source) and not _swift_contains_base(
        value_node, function.source, origin_names,
    ) and not (origin_fx is not None and origin_fx.flows(value_node, origin_names)):
        return False
    for other in function.calls:
        if other == call or other.type != "call_expression":
            continue
        other_called = _swift_called_expression(other)
        other_qualified = _text(function.source, other_called)
        other_receiver = other_qualified.rsplit(".", 1)[0].replace(" ", "").casefold() if "." in other_qualified else ""
        if other_receiver != receiver or _swift_call_name(other, function.source).casefold() not in {"add", "replaceoradd"}:
            continue
        other_args = _swift_arguments(other)
        other_name_node = named_arg(other_args, "name")
        other_value_node = named_arg(other_args, "value")
        if other_name_node is None or other_value_node is None:
            continue
        try:
            other_name = python_ast.literal_eval(_text(function.source, other_name_node))
        except (RecursionError, SyntaxError, ValueError):
            continue
        credential_text = _text(function.source, other_value_node).strip()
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


def _swift_tainted_names_at(
    function: _Function, seeds: set[str], before_byte: int | None = None, fx=None,
    preserve_conditional: bool = False,
) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left = assignment.child_by_field_name("left") or assignment.child_by_field_name("target")
        right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value") or assignment.child_by_field_name("result")
        if assignment.type == "assignment" and _swift_compound(assignment, function.source):
            if right is not None and _swift_flows(fx, right, function.source, names):
                inner = left.named_children[0] if left is not None and left.type == "directly_assignable_expression" and left.named_children else left
                if inner is not None and inner.type == "simple_identifier":
                    names.add(_text(function.source, inner))
            continue
        if left is None or right is None:
            continue
        name = _taint_binding_name(left, function.source)
        if name is None:
            continue
        name = _text(function.source, left)
        if _swift_flows(fx, right, function.source, names):
            names.add(name)
        elif not (preserve_conditional and name in names and conditional_write_may_skip(assignment, function.node)):
            names.discard(name)
    return names


def _swift_is_html_sanitized(node, source: bytes) -> bool:
    return node.type == "call_expression" and is_html_sanitizer("swift", _text(source, _swift_called_expression(node)))


def _swift_html_tainted_names_at(function: _Function, seeds: set[str], before_byte: int | None = None, fx=None) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left = assignment.child_by_field_name("left") or assignment.child_by_field_name("target")
        right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value") or assignment.child_by_field_name("result")
        if assignment.type == "assignment" and _swift_compound(assignment, function.source):
            if right is not None and _swift_flows(fx, right, function.source, names):
                inner = left.named_children[0] if left is not None and left.type == "directly_assignable_expression" and left.named_children else left
                if inner is not None and inner.type == "simple_identifier":
                    names.add(_text(function.source, inner))
            continue
        if left is None or right is None:
            continue
        name = _taint_binding_name(left, function.source)
        if name is None:
            continue
        name = _text(function.source, left)
        if _swift_is_html_sanitized(right, function.source):
            names.discard(name)
        elif _swift_flows(fx, right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _swift_is_xss_sink(function: _Function, call, tainted: set[str]) -> bool:
    called = _swift_called_expression(call)
    qualified = _text(function.source, called).casefold() if called is not None else ""
    if _swift_call_name(call, function.source) != "loadHTMLString" or "webview" not in qualified:
        return False
    args = _swift_arguments(call)
    if not args or _swift_is_html_sanitized(args[0], function.source):
        return False
    return _swift_is_source(args[0], function.source) or _swift_contains(args[0], function.source, tainted)


def _swift_path_tainted_names_at(function: _Function, seeds: set[str], before_byte: int, fx=None) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left = assignment.child_by_field_name("left") or assignment.child_by_field_name("target")
        right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value") or assignment.child_by_field_name("result")
        if assignment.type == "assignment" and _swift_compound(assignment, function.source):
            if right is not None and _swift_flows(fx, right, function.source, names):
                inner = left.named_children[0] if left is not None and left.type == "directly_assignable_expression" and left.named_children else left
                if inner is not None and inner.type == "simple_identifier":
                    names.add(_text(function.source, inner))
            continue
        if left is None or right is None:
            continue
        name = _taint_binding_name(left, function.source)
        if name is None:
            continue
        if _swift_is_path_sanitizer(right, function.source):
            names.discard(name)
        elif _swift_flows(fx, right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _swift_is_path_sink(function: _Function, call, tainted: set[str]) -> bool:
    name = _swift_call_name(call, function.source)
    called = _swift_called_expression(call)
    qualified = _text(function.source, called).casefold() if called is not None else ""
    if "filemanager" not in qualified or name not in {
        "fileexists", "contents", "contentsatpath", "removeitem", "createfile",
        "copyitem", "moveitem", "createDirectory", "attributesofitem",
    }:
        return False
    args = _swift_arguments(call)
    return any(
        (_swift_is_source(arg, function.source) or _swift_contains(arg, function.source, tainted))
        and not _swift_path_is_proven_contained(function, arg, call, tainted)
        for arg in args
    )


def _swift_path_is_proven_contained(function: _Function, sink_path, sink, tainted: set[str]) -> bool:
    """Prove a resolved Swift URL path stays beneath a resolved root path."""
    sink_path = _swift_argument_value(sink_path)
    if sink_path.type != "simple_identifier" or not is_path_containment_guard("swift", "resolvingSymlinksInPath"):
        return False
    source = function.source
    candidate_name = _text(source, sink_path)
    body = function.node.child_by_field_name("body")
    if body is None:
        return False

    def path_expression(node):
        text = re.sub(r"\s+", "", _text(source, node))
        return (
            text.startswith("Foundation.URL(fileURLWithPath:")
            and text.endswith(").resolvingSymlinksInPath().standardizedFileURL.path")
            and text.count("Foundation.URL(fileURLWithPath:") == 1
        )

    def url_call(node):
        return next(
            (
                item for item in _walk(node)
                if item.type == "call_expression"
                and _text(source, _swift_called_expression(item)) == "Foundation.URL"
            ),
            None,
        )

    def direct_statement(node, block):
        current = node
        while current is not None and current.parent != block:
            current = current.parent
        return current if current is not None and current.parent == block else None

    def assignment_name(node):
        if node.type == "property_declaration":
            pattern = node.child_by_field_name("name")
            names = _swift_pattern_names(pattern, source) if pattern is not None else []
            return names[0] if len(names) == 1 else None
        if node.type == "assignment":
            target, _result = _swift_assignment_parts(node, source)
            inner = target.named_children[0] if target is not None and target.type == "directly_assignable_expression" and target.named_children else target
            return _text(source, inner) if inner is not None and inner.type == "simple_identifier" else None
        return None

    assignments = [node for node in _walk_swift_scope(body) if node.type in {"property_declaration", "assignment"}]
    for candidate_assignment in assignments:
        if assignment_name(candidate_assignment) != candidate_name:
            continue
        candidate_value = candidate_assignment.child_by_field_name("value")
        if candidate_value is None or not path_expression(candidate_value):
            continue
        candidate_url = url_call(candidate_value)
        candidate_args = _swift_arguments(candidate_url) if candidate_url is not None else []
        if len(candidate_args) != 1:
            continue
        candidate_input = _swift_argument_value(candidate_args[0])
        if not (_swift_is_source(candidate_input, source) or _swift_contains(candidate_input, source, tainted)):
            continue
        for root_assignment in assignments:
            if root_assignment.start_byte >= candidate_assignment.start_byte:
                continue
            root_value = root_assignment.child_by_field_name("value")
            root_name = assignment_name(root_assignment)
            if root_name is None or root_value is None or not path_expression(root_value):
                continue
            root_url = url_call(root_value)
            root_args = _swift_arguments(root_url) if root_url is not None else []
            if len(root_args) != 1:
                continue
            root_input = _swift_argument_value(root_args[0])
            root_literal = _text(source, root_input)
            if root_input.type != "line_string_literal" or not re.match(r'^"/(?:[^"\\]|\\.)*"$', root_literal):
                continue

            for guard in (item for item in _walk_swift_scope(body) if item.type == "if_statement"):
                condition = guard.child_by_field_name("condition")
                children = guard.named_children
                guard_body = children[-1] if len(children) == 2 else None
                if condition is None or guard_body is None or guard_body.type != "statements":
                    continue
                if condition.type != "call_expression" or _swift_call_name(condition, source) != "hasPrefix":
                    continue
                if not is_path_containment_guard("swift", "hasPrefix"):
                    continue
                called = _swift_called_expression(condition)
                if called is None or _text(source, called) != f"{candidate_name}.hasPrefix":
                    continue
                guard_args = _swift_arguments(condition)
                prefix = _text(source, _swift_argument_value(guard_args[0])) if len(guard_args) == 1 else ""
                if re.sub(r"\s+", "", prefix) != f'{root_name}+"/"':
                    continue
                if not (guard_body.start_byte <= sink.start_byte < guard_body.end_byte):
                    continue
                if not (
                    direct_statement(root_assignment, body)
                    and direct_statement(candidate_assignment, body)
                    and root_assignment.end_byte <= candidate_assignment.start_byte < guard.start_byte
                ):
                    continue
                changed = False
                for assignment in assignments:
                    if not root_assignment.start_byte < assignment.start_byte < sink.start_byte:
                        continue
                    name = assignment_name(assignment)
                    if name == root_name or (name == candidate_name and assignment.start_byte > candidate_assignment.start_byte):
                        changed = True
                        break
                if not changed:
                    return True
    return False


def _swift_edge_call(function: _Function, edge: CallEdge):
    possible = []
    for call in function.calls:
        if call.start_point[0] + 1 != edge.line or _swift_call_name(call, function.source) != edge.callee.rsplit(".", 1)[-1]:
            continue
        called = _swift_called_expression(call)
        identifiers = [item for item in _walk(called) if item.type in {"simple_identifier", "identifier"}] if called is not None else []
        leaf = identifiers[-1] if identifiers else None
        if edge.col and leaf is not None and leaf.start_point[1] != edge.col:
            continue
        possible.append(call)
    return possible[0] if len(possible) == 1 else None


def _swift_is_sql_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _swift_call_name(call, function.source) not in _SWIFT_SQL_SINKS:
        return False
    args = _swift_arguments(call)
    if not args:
        return False
    query = args[0]
    if not _swift_contains(query, function.source, tainted):
        return False
    return any(node.type in {"line_string_literal", "multi_line_string_literal", "string_literal", "interpolated_expression"} and _SQL_LITERAL.search(_text(function.source, node)) for node in _walk(query))


def _swift_is_xxe_sink(function: _Function, call, tainted: set[str]) -> bool:
    """Match request-derived XML parsed with Foundation external entities enabled."""
    if _swift_call_name(call, function.source) != "XMLParser":
        return False
    declaration = call.parent
    if declaration is None or declaration.type != "property_declaration":
        return False
    parser_binding = next((item for item in declaration.named_children if item.type == "pattern"), None)
    parser_name = _text(function.source, parser_binding).strip() if parser_binding is not None else ""
    if not re.fullmatch(r"[A-Za-z_]\w*", parser_name):
        return False
    arguments = _swift_arguments(call)
    data = next((item for item in arguments if _text(function.source, item).lstrip().startswith("data:")), None)
    data = _swift_argument_value(data) if data is not None else None
    if data is None or not (_swift_is_source(data, function.source) or _swift_contains(data, function.source, tainted)):
        return False

    source_text = function.source.decode("utf-8", errors="replace")
    called = _text(function.source, _swift_called_expression(call))
    if not (
        called.startswith("Foundation.XMLParser")
        or called.startswith("FoundationXML.XMLParser")
        or re.search(r"(?m)^\s*import\s+(?:Foundation|FoundationXML)(?:\s|$)", source_text)
    ):
        return False
    if re.search(r"\b(?:class|struct|enum|actor)\s+XMLParser\b", source_text):
        return False

    parse_calls = [
        candidate for candidate in function.calls
        if candidate.start_byte > call.start_byte
        and _swift_call_name(candidate, function.source) == "parse"
        and _text(function.source, _swift_called_expression(candidate)).strip() == f"{parser_name}.parse"
    ]
    for parse_call in parse_calls:
        enabled = False
        parser_identity_proven = True
        for assignment in function.assignments:
            if assignment.start_byte <= call.start_byte or assignment.start_byte >= parse_call.start_byte:
                continue
            left = assignment.child_by_field_name("left") or assignment.child_by_field_name("target")
            right = assignment.child_by_field_name("right") or assignment.child_by_field_name("result")
            if left is None or right is None:
                continue
            left_text = _text(function.source, left).strip()
            if left_text == parser_name:
                parser_identity_proven = False
                enabled = False
            elif parser_identity_proven and left_text == f"{parser_name}.shouldResolveExternalEntities":
                enabled = _text(function.source, right).strip().casefold() == "true"
        if enabled:
            return True
    return False


def _swift_is_ssrf_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _swift_call_name(call, function.source) not in _SWIFT_HTTP_SINKS:
        return False
    called = _swift_called_expression(call)
    if called is None or "URLSession" not in _text(function.source, called):
        return False
    args = _swift_arguments(call)
    return bool(args) and _swift_contains(args[0], function.source, tainted)


def _swift_is_command_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _swift_call_name(call, function.source).casefold() not in {"system", "popen"}:
        return False
    args = _swift_arguments(call)
    return bool(args) and _swift_contains(args[0], function.source, tainted)


# -- return-value and alias flow adapter ---------------------------------------

_SWIFT_SCOPE_BOUNDARIES = {
    "function_declaration", "lambda_literal", "class_declaration", "struct_declaration", "actor_declaration",
    "enum_declaration", "init_declaration",
}
_SWIFT_MUTATORS = frozenset({
    "append", "insert", "add", "push", "formUnion", "updateValue", "set", "extend", "appendString",
    "replaceSubrange", "setValue", "addEntries",
})
_SWIFT_TYPE_NODES = {"class_declaration", "struct_declaration", "actor_declaration"}


def _swift_stored_properties(owner, source: bytes) -> list[tuple[str, bool]]:
    """(name, has default value) for each stored instance property of a type, in order."""
    body = owner.child_by_field_name("body")
    found = []
    for member in body.named_children if body is not None else ():
        if member.type != "property_declaration" or "static" in _text(source, member).split("var")[0].split("let")[0]:
            continue
        if any(child.type == "computed_property" for child in member.named_children):
            continue
        pattern = member.child_by_field_name("name")
        names = _swift_pattern_names(pattern, source)
        value = member.child_by_field_name("value")
        found.extend((name, value is not None and _text(source, member).lstrip().startswith("let")) for name in names)
    return found


def _swift_index_type(node, source: bytes, index: dict[str, list[str]]) -> None:
    """Memberwise-initializer fields of a struct that declares no ``init``."""
    name = node.child_by_field_name("name")
    body = node.child_by_field_name("body")
    is_struct = node.type == "struct_declaration" or any(
        child.type == "struct" or _text(source, child) == "struct" for child in node.children if not child.is_named
    )
    if name is None or body is None or not is_struct:
        return
    if any(child.type == "init_declaration" for child in body.named_children):
        return
    index[_text(source, name)] = [field for field, fixed in _swift_stored_properties(node, source) if not fixed]


def _swift_owner(function: _Function):
    owner = function.node.parent
    while owner is not None and owner.type not in _SWIFT_TYPE_NODES:
        owner = owner.parent
    return owner


def _swift_implicit_fields(function: _Function) -> frozenset[str]:
    owner = _swift_owner(function)
    if owner is None or any(
        child.type == "modifiers" and "static" in _text(function.source, child) for child in function.node.children
    ):
        return frozenset()
    fields = {name for name, _ in _swift_stored_properties(owner, function.source)}
    shadowed = set(function.parameters)
    body = function.node.child_by_field_name("body")
    for node in _walk(body) if body is not None else ():
        if node.type == "property_declaration":
            shadowed.update(_swift_pattern_names(node.child_by_field_name("name"), function.source))
    return frozenset(fields - shadowed)


def _swift_constructor_target(call, function, by_key):
    if call.type != "call_expression":
        return None
    callee = _swift_called_expression(call)
    if callee is None or callee.type != "simple_identifier":
        return None
    name = _text(function.source, callee)
    count = len(_swift_arguments(call))
    matches = [
        item for (_path, key), item in by_key.items()
        if key.rsplit(".", 2)[-2:] == [name, "init"] and len(item.parameters) == count
    ]
    return matches[0] if len(matches) == 1 else None


def _swift_constructed_variable(call, source: bytes):
    parent = call.parent
    if parent is None:
        return None
    if parent.type == "property_declaration":
        names = _swift_pattern_names(parent.child_by_field_name("name"), source)
        return names[0] if len(names) == 1 else None
    if parent.type == "assignment" and parent.child_by_field_name("result") == call:
        target = parent.child_by_field_name("target")
        inner = target.named_children[0] if target is not None and target.type == "directly_assignable_expression" and target.named_children else target
        return _swift_path(inner, source) if inner is not None else None
    return None


def _swift_constructor_fields(call, function) -> dict:
    if call.type != "call_expression":
        return {}
    callee = _swift_called_expression(call)
    index = getattr(function, "class_index", None)
    if callee is None or callee.type != "simple_identifier" or not index:
        return {}
    fields = index.get(_text(function.source, callee))
    if not fields:
        return {}
    found = {}
    for position, argument in enumerate(_swift_arguments(call)):
        label = argument.child_by_field_name("name")
        value = argument.child_by_field_name("value") or (argument.named_children[-1] if argument.named_children else argument)
        field = _text(function.source, label).rstrip(":") if label is not None else (fields[position] if position < len(fields) else "")
        if field in fields:
            found[field] = value
    return found


_swift_path = make_path_of({"navigation_expression"}, {"simple_identifier", "self_expression"})
_swift_base = make_base_of(
    {"simple_identifier", "self_expression"},
    {"navigation_expression": "target", "call_expression": None, "directly_assignable_expression": None,
     "prefix_expression": "target", "parenthesized_expression": None, "postfix_expression": None,
     "try_expression": None, "await_expression": None},
    path_of=_swift_path,
)


def _walk_swift_scope(node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        if current is not node and current.type in _SWIFT_SCOPE_BOUNDARIES:
            continue
        stack.extend(reversed(current.named_children))


def _swift_call_parts(call, source: bytes):
    if call.type != "call_expression":
        return "", None
    called = _swift_called_expression(call)
    if called is not None and called.type == "navigation_expression":
        return _swift_call_name(call, source), called.child_by_field_name("target")
    return _swift_call_name(call, source), None


def _swift_adapter_arguments(call):
    positional = []
    for argument in _swift_arguments(call):
        value = argument.child_by_field_name("value")
        positional.append(value if value is not None else (argument.named_children[-1] if argument.named_children else argument))
    return positional, {}


def _swift_body_statements(function: _Function):
    body = function.node.child_by_field_name("body")
    if body is None:
        return None, []
    statements = next((child for child in body.named_children if child.type == "statements"), None)
    return body, list(statements.named_children) if statements is not None else []


def _swift_return_expressions(function: _Function):
    body, statements = _swift_body_statements(function)
    if body is None:
        return None
    expressions = []
    for node in _walk_swift_scope(body):
        if node.type == "control_transfer_statement" and _text(function.source, node).lstrip().startswith("return"):
            result = node.child_by_field_name("result")
            if result is not None:
                expressions.append(result)
    returns_value = any(child.type == "->" for child in function.node.children)
    if returns_value and len(statements) == 1:
        only = statements[0]
        if only.type not in {
            "property_declaration", "assignment", "control_transfer_statement", "for_statement", "while_statement",
            "if_statement", "guard_statement", "switch_statement", "do_statement",
        }:
            expressions.append(only)
    return expressions


def _swift_pattern_names(node, source: bytes) -> list[str]:
    if node is None:
        return []
    if node.type == "simple_identifier":
        return [_text(source, node)]
    if node.type == "pattern":
        bound = node.child_by_field_name("bound_identifier")
        if bound is not None:
            return [_text(source, bound)]
        names: list[str] = []
        for child in node.named_children:
            names.extend(_swift_pattern_names(child, source))
        return names
    return []


def _swift_assignment_parts(node, source: bytes):
    target, result = node.child_by_field_name("target"), node.child_by_field_name("result")
    return target, result


def _swift_compound(node, source: bytes) -> bool:
    target, result = _swift_assignment_parts(node, source)
    if target is None or result is None:
        return False
    return source[target.end_byte:result.start_byte].decode("utf-8", errors="replace").strip() != "="


def _swift_store_targets(target, source: bytes) -> list[tuple[str, bool]]:
    inner = target.named_children[0] if target.type == "directly_assignable_expression" and target.named_children else target
    if inner.type == "simple_identifier":
        return [(_text(source, inner), False)]
    if inner.type == "navigation_expression":
        path = _swift_path(inner, source)
        if path is not None:
            return [(path, True)]
    base = _swift_base(inner, source)
    return [(base, False)] if base else []


def _swift_bindings(function: _Function) -> list[Binding]:
    body = function.node.child_by_field_name("body")
    if body is None:
        return []
    source = function.source
    found: list[Binding] = []
    for node in _walk_swift_scope(body):
        kind = node.type
        if kind == "property_declaration":
            pattern, value = node.child_by_field_name("name"), node.child_by_field_name("value")
            if pattern is not None and value is not None:
                names = _swift_pattern_names(pattern, source)
                if names:
                    found.append(Binding(node.start_byte, tuple(names), (value,), strong=len(names) == 1))
        elif kind == "assignment":
            target, result = _swift_assignment_parts(node, source)
            if target is None or result is None:
                continue
            compound = _swift_compound(node, source)
            targets = _swift_store_targets(target, source)
            if targets:
                strong = not compound and len(targets) == 1 and targets[0][1]
                found.append(Binding(node.start_byte, tuple(name for name, _ in targets), (result,), strong=strong))
        elif kind == "for_statement":
            item, collection = node.child_by_field_name("item"), node.child_by_field_name("collection")
            if item is not None and collection is not None:
                names = _swift_pattern_names(item, source)
                if names:
                    found.append(Binding(node.start_byte, tuple(names), (collection,)))
        elif kind in {"if_statement", "guard_statement", "while_statement"}:
            children = list(node.named_children)
            for index, child in enumerate(children):
                if child.type == "value_binding_pattern" and index + 2 < len(children):
                    bound, value = children[index + 1], children[index + 2]
                    if bound.type == "simple_identifier":
                        found.append(Binding(node.start_byte, (_text(source, bound),), (value,)))
    return found


def _swift_plain_targets(function: _Function) -> frozenset[str]:
    names = set()
    for item in function.assignments:
        if item.type != "assignment" or _swift_compound(item, function.source):
            continue
        target = item.child_by_field_name("target")
        inner = target.named_children[0] if target is not None and target.type == "directly_assignable_expression" and target.named_children else target
        if inner is not None and inner.type == "simple_identifier":
            names.add(_text(function.source, inner))
    return frozenset(names)


def _swift_reference_parameters(function: _Function) -> frozenset[str]:
    found = set()
    for parameter in (child for child in function.node.children if child.type == "parameter"):
        name = parameter.child_by_field_name("name")
        if name is not None and "inout" in _text(function.source, parameter):
            found.add(_text(function.source, name))
    return frozenset(found)


def _swift_resolve(edge: CallEdge, by_key: dict):
    target = by_key.get((edge.callee_file, edge.callee))
    if target is None:
        matches = [item for (path, name), item in by_key.items() if path == edge.callee_file and name.rsplit(".", 1)[-1] == edge.callee.rsplit(".", 1)[-1]]
        target = matches[0] if len(matches) == 1 else None
    return target


_SWIFT_ADAPTER = LanguageAdapter(
    language="swift",
    walk_scope=_walk_swift_scope,
    return_expressions=_swift_return_expressions,
    arguments=lambda call, source: _swift_adapter_arguments(call),
    edge_call=lambda function, edge: _swift_edge_call(function, edge),
    bindings=_swift_bindings,
    call_parts=_swift_call_parts,
    path_types=frozenset({"navigation_expression"}),
    identifier_types=frozenset({"simple_identifier", "self_expression"}),
    mutators=_SWIFT_MUTATORS,
    state_pattern=re.compile(r"\bself\b"),
    this_names=frozenset({"self"}),
    state_reads=True,
    implicit_fields=_swift_implicit_fields,
    constructor_target=_swift_constructor_target,
    constructed_variable=_swift_constructed_variable,
    constructor_fields=_swift_constructor_fields,
    path_of=_swift_path,
    base_of=_swift_base,
    resolve_target=_swift_resolve,
    plain_targets=_swift_plain_targets,
    reference_parameters=_swift_reference_parameters,
    transparent_types=frozenset({"prefix_expression", "parenthesized_expression"}),
)


def _swift_path_clean(node, source: bytes) -> bool:
    return _swift_is_path_sanitizer(node, source)


def _swift_is_path_sanitizer(node, source: bytes) -> bool:
    """A basename does not prove path containment for `.` or `..`."""
    return False

def _swift_models() -> dict[str, ClassModel]:
    return {
        "general": ClassModel("general", _swift_tainted_names_at, _swift_is_source, _swift_contains_base, lambda node, source: False),
        "structured": ClassModel(
            "structured", _swift_structured_names_at, _swift_is_structured_source,
            _swift_contains_base, lambda _node, _source: False,
        ),
        "sensitive": ClassModel(
            "sensitive", _swift_sensitive_names_at, _swift_sensitive_request_source,
            _swift_contains_base, lambda _node, _source: False,
        ),
        "html": ClassModel("html", _swift_html_tainted_names_at, _swift_is_source, _swift_contains_base, _swift_is_html_sanitized),
        "path": ClassModel("path", _swift_path_tainted_names_at, _swift_is_source, _swift_contains_base, _swift_path_clean),
    }


def find_swift_graph_sql_candidates(repo_path: Path, call_graph: CallGraph | None, endpoints: list[dict]) -> tuple[list[dict], list[dict]]:
    if call_graph is None:
        return [], [{"reason": "Aletheore call graph is unavailable for Swift graph-taint analysis"}]
    if "swift" in set(getattr(call_graph, "failed_languages", ())):
        return [], [{"reason": "Aletheore Swift call-graph extraction failed"}]
    edges = trusted_call_edges(call_graph)
    if len(edges) > _MAX_CALL_EDGES:
        return [], [{"reason": f"Swift graph-taint pass exceeded its {_MAX_CALL_EDGES}-edge limit"}]
    functions, skipped = _swift_functions(repo_path)
    unique = {key: values[0] for key, values in functions.items() if len(values) == 1}
    outgoing: dict[tuple[str, str], list[CallEdge]] = {}
    for edge in edges:
        outgoing.setdefault((edge.caller_file, edge.caller), []).append(edge)
    models = _swift_models()
    origin_model = ClassModel(
        "request_origin", _swift_tainted_names_at, _swift_is_origin_source,
        _swift_contains_base, lambda _node, _source: False,
    )
    models[origin_model.name] = origin_model
    flow = Flow(_SWIFT_ADAPTER, unique, outgoing, models)
    attach_inferred(flow, call_graph)
    findings: list[dict] = []
    seen = set()
    states_seen = set()
    route_endpoints = _route_endpoint_index(endpoints)
    for root in _route_functions(functions, endpoints):
        body = root.node.child_by_field_name("body")
        sources = [node for node in _walk(body) if node.type in {"call_expression", "navigation_expression", "simple_identifier"} and _swift_is_source(node, root.source)] if body is not None else []
        sensitive_sources = [
            node for node in _walk(body)
            if node.type in {"call_expression", "navigation_expression", "simple_identifier"}
            and _swift_sensitive_request_source(node, root.source)
        ] if body is not None else []
        route_params = _route_parameter_names(root, route_endpoints)
        annotated = set()
        sensitive_parameter_names: set[str] = set()
        sensitive_parameter_lines: list[int] = []
        source_text = root.source.decode("utf-8", errors="replace")
        frameworks = [
            framework for framework, module in (("vapor", "Vapor"), ("kitura", "Kitura"))
            if re.search(rf"(?m)^\s*import\s+{module}\b", source_text)
        ]
        for parameter in (child for child in root.node.children if child.type == "parameter"):
            name = parameter.child_by_field_name("name")
            if name is not None and any(
                request_source_text("swift", _text(root.source, parameter), framework)
                or is_framework_handler_parameter_source("swift", _text(root.source, parameter), framework)
                for framework in frameworks
            ):
                annotated.add(_text(root.source, name))
            if name is not None and _swift_sensitive_request_source(parameter, root.source):
                sensitive_parameter_names.add(_text(root.source, name))
                sensitive_parameter_lines.append(parameter.start_point[0] + 1)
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
        root_origin_names = _swift_tainted_names_at(
            root, set(), None, flow.effects(root, origin_model), preserve_conditional=True,
        )
        structured_root_names = _swift_structured_names_at(
            root, set(), None, flow.effects(root, models["structured"]),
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
                    cors_flow = _swift_cors_reflection_sink(
                        current, sink, set(origin_names), fx["request_origin"],
                    )
                    tainted = _swift_tainted_names_at(current, set(seed_names), sink.start_byte, fx["general"])
                    structured_names = _swift_structured_names_at(
                        current, set(structured_seed_names), sink.start_byte, fx["structured"],
                    )
                    sensitive_names = _swift_sensitive_names_at(
                        current, set(sensitive_seed_names), sink.start_byte, fx["sensitive"],
                    )
                    html_tainted = _swift_html_tainted_names_at(current, set(html_seed_names), sink.start_byte, fx["html"])
                    with use_fx(fx["general"]):
                        sql_flow = (cross_file or current.key == root.key) and _swift_is_sql_sink(current, sink, tainted)
                        nosql_flow = (cross_file or current.key == root.key) and _swift_is_nosql_sink(
                            current, sink, structured_names, tainted,
                        )
                        ssrf_flow = cross_file and _swift_is_ssrf_sink(current, sink, tainted)
                        command_flow = (cross_file or current.key == root.key) and _swift_is_command_sink(
                            current, sink, tainted,
                        )
                        redirect_flow = (cross_file or current.key == root.key) and _swift_is_open_redirect_sink(
                            current, sink, tainted,
                        )
                    path_tainted = _swift_path_tainted_names_at(current, set(path_seed_names), sink.start_byte, fx["path"])
                    with use_fx(fx["path"]):
                        path_flow = (cross_file or current.key == root.key) and _swift_is_path_sink(
                            current, sink, path_tainted,
                        )
                    with use_fx(fx["html"]):
                        xss_flow = cross_file and _swift_is_xss_sink(current, sink, html_tainted)
                    xxe_flow = cross_file and _swift_is_xxe_sink(current, sink, tainted)
                    header_log_flow = _swift_header_log_sink(current, sink, tainted) if cross_file else None
                    with use_fx(fx["sensitive"]):
                        sensitive_log_flow = _swift_sensitive_log_sink(current, sink, sensitive_names)
                    if not sql_flow and not nosql_flow and not ssrf_flow and not command_flow and not redirect_flow and not path_flow and not xss_flow and not xxe_flow and not header_log_flow and not cors_flow and not sensitive_log_flow:
                        continue
                    line = sink.start_point[0] + 1
                    cors_value = _swift_argument_value(_swift_arguments(sink)[-1]) if cors_flow else None
                    candidate_source_file = current.path if cors_flow else flow_source_file
                    candidate_source_line = cors_value.start_point[0] + 1 if cors_value is not None else source_line
                    if sensitive_log_flow:
                        candidate_source_file = root.path
                        candidate_source_line = sensitive_source_line
                    rule_id = (
                        "swift-graph-sensitive-data-in-logs" if sensitive_log_flow else
                        "swift-graph-cors-origin-reflection" if cors_flow else
                        ("swift-graph-cross-file-nosql-injection" if cross_file else "swift-graph-route-nosql-injection") if nosql_flow else
                        "swift-graph-cross-file-ssrf" if ssrf_flow else
                        ("swift-graph-cross-file-command-injection" if cross_file else "swift-graph-route-command-injection") if command_flow else
                        ("swift-graph-cross-file-path-traversal" if cross_file else "swift-graph-route-path-traversal") if path_flow else
                        ("swift-graph-cross-file-open-redirect" if cross_file else "swift-graph-route-open-redirect") if redirect_flow else
                        "swift-graph-cross-file-reflected-xss" if xss_flow else
                        "swift-graph-cross-file-xxe" if xxe_flow else
                        "swift-graph-cross-file-header-log-injection" if header_log_flow else
                        ("swift-graph-cross-file-sql-injection" if cross_file else "swift-graph-route-sql-injection")
                    )
                    identity = (current.path, line, root.path, source_line, rule_id)
                    if identity in seen:
                        continue
                    seen.add(identity)
                    guard = guard_annotation(
                        "swift", flow, root, hops, current, sink,
                        set(tainted | structured_names | sensitive_names | html_tainted | path_tainted), rule_id,
                    )
                    findings.append({
                        "tool": "aletheore_graph", "rule_id": rule_id,
                        "rule_name": (
                            "Sensitive request data may reach a Swift logger through Aletheore's resolved call graph"
                            if sensitive_log_flow else
                            "Request Origin may be reflected into Access-Control-Allow-Origin while credentials are enabled"
                            if cors_flow else
                            "Structured request-controlled BSON may reach a typed MongoDB query through Aletheore's native Swift graph"
                            if nosql_flow else
                            "Request input may reach an outbound HTTP URL through a resolved cross-file call path"
                            if ssrf_flow else "Request input may reach shell execution through Aletheore's route-reachable call graph"
                            if command_flow else "Request input may reach a filesystem operation through Aletheore's graph"
                            if path_flow else "Request input may reach an HTTP redirect destination through Aletheore's native Swift graph"
                            if redirect_flow else "Request input may reach a WebKit HTML rendering sink through a resolved cross-file call path"
                            if xss_flow else "Request input may reach a Foundation XML parser with external entity resolution enabled"
                            if xxe_flow else "Request input may reach an HTTP response header or log message through a resolved cross-file call path"
                            if header_log_flow else "Request input may reach dynamic SQL through Aletheore's native Swift graph"
                        ),
                        "severity": "info", "type": "vulnerability", "category": "security",
                        "cwe": ["CWE-532" if sensitive_log_flow else "CWE-942" if cors_flow else "CWE-943" if nosql_flow else "CWE-918" if ssrf_flow else "CWE-78" if command_flow else "CWE-22" if path_flow else "CWE-601" if redirect_flow else "CWE-79" if xss_flow else "CWE-611" if xxe_flow else "CWE-113" if header_log_flow == "header" else "CWE-117" if header_log_flow else "CWE-89"],
                        "confidence": "LOW", "hint": True, "evidence_type": "internal_graph_taint_candidate",
                        "request_input_flow": True, "path": current.path, "line": line,
                        "column": sink.start_point[1] + 1,
                        "message": (
                            "Sensitive request data reaches a Swift logger through Aletheore's resolved call graph; redact credentials and avoid logging request bodies."
                            if sensitive_log_flow else
                            "Request-derived Origin is reflected into Access-Control-Allow-Origin while Access-Control-Allow-Credentials is enabled; validate Origin against an explicit allowlist and return only an approved origin."
                            if cors_flow else
                            "Request-controlled BSON reaches a typed MongoDB filter through Aletheore's native call graph; validate scalar fields and construct query operators from server-owned keys."
                            if nosql_flow else
                            "Request-derived Swift input reaches an outbound HTTP URL through Aletheore's resolved cross-file call graph; validate the destination against an explicit allowlist."
                            if ssrf_flow else "Request-derived Swift input reaches a shell command through Aletheore's route-reachable call graph; avoid system/popen or use fixed command arguments."
                            if command_flow else "Request-derived Swift input reaches a filesystem operation through Aletheore's graph; constrain it to an approved base directory."
                            if path_flow else "Request-derived Swift input reaches a Vapor redirect destination through Aletheore's native graph; allow only local paths or validate external origins."
                            if redirect_flow else "Request-derived Swift input reaches WKWebView.loadHTMLString through Aletheore's resolved cross-file call graph; escape it or sanitize markup first."
                            if xss_flow else "Request-derived Swift XML reaches Foundation XMLParser with shouldResolveExternalEntities enabled; leave it false for untrusted documents."
                            if xxe_flow else "Request-derived Swift input reaches an HTTP header or log message through a resolved cross-file call path; remove both CR and LF before emitting it."
                            if header_log_flow else "Request-derived Swift input reaches dynamic SQL through Aletheore's native graph; bind values as query parameters."
                        ),
                        "flow_source": {"file": candidate_source_file, "line": candidate_source_line},
                        "flow_hops": [] if cors_flow else list(hops),
                    })
                    findings[-1]["guard"] = guard
            for edge in outgoing.get(current.key, ()):
                target = _swift_resolve(edge, unique)
                if target is None or target.line != edge.callee_line:
                    continue
                call = _swift_edge_call(current, edge)
                if call is None:
                    continue
                tainted = _swift_tainted_names_at(current, set(seed_names), call.start_byte, fx["general"])
                structured_names = _swift_structured_names_at(
                    current, set(structured_seed_names), call.start_byte, fx["structured"],
                )
                sensitive_names = _swift_sensitive_names_at(
                    current, set(sensitive_seed_names), call.start_byte, fx["sensitive"],
                )
                html_tainted = _swift_html_tainted_names_at(current, set(html_seed_names), call.start_byte, fx["html"])
                path_tainted = _swift_path_tainted_names_at(current, set(path_seed_names), call.start_byte, fx["path"])
                origin_tainted = _swift_tainted_names_at(
                    current, set(origin_names), call.start_byte, fx["request_origin"], preserve_conditional=True,
                )
                transferred = flow.transfer(current, call, target, tainted, models["general"])
                structured_transferred = flow.transfer(
                    current, call, target, structured_names, models["structured"],
                )
                sensitive_transferred = flow.transfer(
                    current, call, target, sensitive_names, models["sensitive"],
                )
                html_transferred = flow.transfer(current, call, target, html_tainted, models["html"])
                path_transferred = flow.transfer(current, call, target, path_tainted, models["path"])
                origin_transferred = flow.transfer(current, call, target, origin_tainted, origin_model)
                if transferred or structured_transferred or html_transferred or path_transferred or origin_transferred or sensitive_transferred:
                    pending.append((
                        target, frozenset(transferred), frozenset(html_transferred), frozenset(path_transferred), frozenset(structured_transferred), frozenset(origin_transferred), frozenset(sensitive_transferred),
                        (*hops, {"file": current.path, "line": edge.line, "callee": edge.callee}),
                    ))
        if len(states_seen) >= _MAX_FLOW_STATES:
            skipped.append({"reason": f"Swift graph-taint pass reached its {_MAX_FLOW_STATES}-state limit"})
            break
    return findings, skipped
