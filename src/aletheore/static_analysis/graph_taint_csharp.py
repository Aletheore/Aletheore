"""Bounded Aletheore-native C# request-to-sink graph candidates."""

from __future__ import annotations

import ast as python_ast
import re
from pathlib import Path

from tree_sitter import Node, Parser

from aletheore.call_edges.model import CallEdge, CallGraph
from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import CSHARP_LANGUAGE, _iter_source_files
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
    is_framework_handler_parameter_source, is_header_log_sanitizer, is_html_sanitizer, is_numeric_sanitizer,
    is_path_containment_guard, is_sensitive_request_source,
    request_source_text,
)

_contains_identifier = fx_contains(_contains_identifier_base)
_CSHARP_FUNCTIONS = {"method_declaration", "constructor_declaration"}
_CSHARP_SQL_SINKS = {"ExecuteSqlRaw", "FromSqlRaw", "ExecuteSqlCommand", "ExecuteSqlCommandAsync", "SqlQueryRaw"}
_CSHARP_SQL_COMMAND_EXECUTION = {
    "ExecuteNonQuery", "ExecuteNonQueryAsync", "ExecuteScalar", "ExecuteScalarAsync",
    "ExecuteReader", "ExecuteReaderAsync", "ExecuteXmlReader", "ExecuteXmlReaderAsync",
}
_CSHARP_HTTP_SINKS = {"GetAsync", "GetStringAsync", "GetByteArrayAsync", "GetStreamAsync", "PostAsync", "PutAsync", "PatchAsync", "DeleteAsync"}
_CSHARP_REDIRECT_SINKS = {
    "redirect", "redirectpermanent", "redirectpreservemethod",
    "redirectpermanentpreservemethod",
}
_CSHARP_LOG_METHODS = {"logtrace", "logdebug", "loginformation", "logwarning", "logerror", "logcritical", "trace", "debug", "info", "information", "warning", "error", "critical", "log"}


def _endpoint_names_function(endpoint: dict, function_name: str) -> bool:
    """Match route evidence to a handler by its qualified name when the mapper gave one."""
    qualified = endpoint.get("qualified_handler")
    if isinstance(qualified, str) and qualified:
        return function_name == qualified or function_name.endswith("." + qualified)
    return endpoint["handler"].rsplit(".", 1)[-1] == function_name.rsplit(".", 1)[-1]


def _csharp_name(node, source: bytes) -> str:
    name = node.child_by_field_name("name")
    if name is not None:
        return _text(source, name)
    function = node.child_by_field_name("function")
    if function is not None:
        candidate = function.child_by_field_name("name")
        if candidate is not None:
            return _text(source, candidate)
        return _text(source, function).rsplit(".", 1)[-1]
    return ""


def _csharp_qualified_name(node, source: bytes) -> str:
    parts = [_csharp_name(node, source)]
    current = node.parent
    while current is not None:
        if current.type in {"class_declaration", "struct_declaration", "record_declaration", "record_struct_declaration", "interface_declaration"}:
            name = current.child_by_field_name("name")
            if name is not None:
                parts.append(_text(source, name))
        current = current.parent
    return ".".join(reversed([part for part in parts if part]))


def _csharp_parameters(node, source: bytes) -> tuple[str, ...]:
    params = node.child_by_field_name("parameters")
    if params is None:
        params = next((child for child in node.named_children if child.type == "parameter_list"), None)
    if params is None:
        return ()
    return tuple(
        _text(source, name)
        for parameter in params.named_children
        if parameter.type == "parameter"
        and (name := parameter.child_by_field_name("name")) is not None
        and name.type == "identifier"
    )


def _csharp_functions(repo_path: Path):
    indexed: dict[tuple[str, str], list[_Function]] = {}
    skipped: list[dict] = []
    parser = Parser(CSHARP_LANGUAGE)
    class_index: dict[str, list[str]] = {}
    files_seen = 0
    for path in _iter_source_files(repo_path):
        if path.suffix != ".cs":
            continue
        files_seen += 1
        relative = path.relative_to(repo_path).as_posix()
        if files_seen > _MAX_PYTHON_FILES:
            skipped.append({"reason": f"C# graph-taint pass reached its {_MAX_PYTHON_FILES}-file limit"})
            break
        source = read_bytes_or_none(path)
        if source is None:
            skipped.append({"path": relative, "reason": "C# file was unreadable"})
            continue
        tree = parser.parse(source)
        if tree.root_node.has_error:
            skipped.append({"path": relative, "reason": "C# file did not parse cleanly for graph-taint analysis"})
            continue
        if sum(1 for _ in _walk(tree.root_node)) > _MAX_AST_NODES_PER_FILE:
            skipped.append({"path": relative, "reason": f"C# AST exceeded its {_MAX_AST_NODES_PER_FILE}-node graph-taint limit"})
            continue
        for node in _walk(tree.root_node):
            if node.type in _CSHARP_TYPE_NODES:
                _csharp_index_type(node, source, class_index)
        for node in _walk(tree.root_node):
            if node.type not in _CSHARP_FUNCTIONS:
                continue
            body = node.child_by_field_name("body")
            scoped = tuple(_walk(body)) if body is not None else ()
            qualified = _csharp_qualified_name(node, source)
            if node.type == "constructor_declaration":
                qualified += constructor_suffix(_csharp_parameter_types(node, source))
            fn = _Function(
                relative, qualified, node.start_point[0] + 1,
                node, source, _csharp_parameters(node, source),
                tuple(sorted((item for item in scoped if item.type in {"variable_declaration", "assignment_expression"}), key=lambda item: item.start_byte)),
                tuple(sorted((item for item in scoped if item.type in {"invocation_expression", "object_creation_expression"}), key=lambda item: item.start_byte)),
            )
            object.__setattr__(fn, "class_index", class_index)  # shared per-load type table
            indexed.setdefault(fn.key, []).append(fn)
    return indexed, skipped


def _csharp_is_source(node, source: bytes) -> bool:
    return request_source_text("csharp", _text(source, node))


def _csharp_is_sanitized(node, source: bytes) -> bool:
    if node.type != "invocation_expression":
        return False
    function = node.child_by_field_name("function")
    name = _csharp_name(node, source)
    receiver = _text(source, function).split(".", 1)[0]
    return is_numeric_sanitizer("csharp", name, receiver)


def _csharp_is_html_sanitized(node, source: bytes) -> bool:
    if node.type == "argument" and node.named_children:
        node = node.named_children[0]
    if node.type != "invocation_expression":
        return False
    return is_html_sanitizer("csharp", _text(source, node.child_by_field_name("function")))


def _csharp_arguments(node):
    arguments = node.child_by_field_name("arguments")
    if arguments is None:
        arguments = next((child for child in node.named_children if child.type == "argument_list"), None)
    return list(arguments.named_children) if arguments is not None else []


def _csharp_header_log_sanitized(node, source: bytes) -> bool:
    controls: set[str] = set()
    if node.type == "argument" and len(node.named_children) == 1:
        node = node.named_children[0]
    current = node
    while current.type == "invocation_expression":
        function = current.child_by_field_name("function")
        args = _csharp_arguments(current)
        if function is None or _csharp_name(current, source).casefold() != "replace" or len(args) not in {2, 3}:
            return False
        if not is_header_log_sanitizer("csharp", "Replace"):
            return False
        try:
            control = python_ast.literal_eval(_text(source, args[0]))
            replacement = python_ast.literal_eval(_text(source, args[1]))
        except (RecursionError, SyntaxError, ValueError):
            return False
        if control not in {"\\r", "\\n", "\r", "\n"} or not isinstance(replacement, str):
            return False
        if any(character in replacement for character in ("\\r", "\\n", "\r", "\n")):
            return False
        controls.add(control)
        current = function.child_by_field_name("expression")
        if current is None:
            return False
    return controls in ({"\\r", "\\n"}, {"\r", "\n"})


def _csharp_header_log_sink(function: _Function, call, tainted: set[str]) -> str | None:
    qualified = _text(function.source, call.child_by_field_name("function"))
    method = _csharp_name(call, function.source).casefold()
    args = _csharp_arguments(call)
    receiver = qualified.rsplit(".", 1)[0].casefold() if "." in qualified else ""
    is_logger = bool(re.search(r"(?:^|\.)(?:logger|logging|log)$", receiver))
    if method in _CSHARP_LOG_METHODS and is_logger and args:
        values = args[1:] if method == "log" and len(args) > 1 else args
        return "log" if any(
            not _csharp_header_log_sanitized(value, function.source)
            and (_csharp_is_source(value, function.source) or _contains_identifier(value, function.source, tainted))
            for value in values
        ) else None
    if method not in {"append", "add", "set"} or len(args) < 2 or ".headers." not in qualified.casefold():
        return None
    value = args[-1]
    return "header" if (
        not _csharp_header_log_sanitized(value, function.source)
        and (_csharp_is_source(value, function.source) or _contains_identifier(value, function.source, tainted))
    ) else None


def _csharp_sensitive_request_source(node, source: bytes) -> bool:
    return is_sensitive_request_source("csharp", _text(source, node))


def _csharp_sensitive_names_at(
    function: _Function, seeds: set[str], before_byte: int | None = None, fx=None,
) -> set[str]:
    """Track sensitive request fields and full ASP.NET request bodies."""
    names = set(seeds)
    for item in fx_steps(function, fx):
        if before_byte is not None and item.start_byte >= before_byte:
            break
        if fx_event(item, names, fx):
            continue
        declarations = [node for node in _walk(item) if node.type == "variable_declarator"] if item.type == "variable_declaration" else [item]
        for assignment in declarations:
            left = assignment.child_by_field_name("left") or assignment.child_by_field_name("name")
            right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value")
            name = _taint_binding_name(left, function.source) if left is not None else None
            if name is None or right is None:
                continue
            name = _text(function.source, left)
            if fx_flows(
                fx, right, function.source, names,
                _csharp_sensitive_request_source, _contains_identifier_base,
            ):
                names.add(name)
            elif not _csharp_compound(assignment, function.source):
                names.discard(name)
    return names


def _csharp_sensitive_log_sink(function: _Function, call, names: set[str]) -> bool:
    if call.type != "invocation_expression":
        return False
    qualified = _text(function.source, call.child_by_field_name("function"))
    method = _csharp_name(call, function.source).casefold()
    receiver = qualified.rsplit(".", 1)[0].casefold() if "." in qualified else ""
    if method not in _CSHARP_LOG_METHODS or not re.search(r"(?:^|\.)(?:logger|logging|log)$", receiver):
        return False
    args = _csharp_arguments(call)
    values = args[1:] if method == "log" and len(args) > 1 else args
    return any(
        _csharp_sensitive_request_source(value, function.source)
        or _contains_identifier(value, function.source, names)
        for value in values
    )


_CSHARP_ORIGIN_SOURCE = re.compile(
    r"\b(?:request|req|context|httpContext|HttpContext)\s*(?:\.\s*Headers\s*\[\s*['\"]Origin['\"]\s*\]|\.\s*Request\s*\.\s*Headers\s*\[\s*['\"]Origin['\"]\s*\])",
    re.IGNORECASE,
)


def _csharp_is_origin_source(node, source: bytes) -> bool:
    return bool(_CSHARP_ORIGIN_SOURCE.search(_text(source, node)))


def _csharp_cors_reflection_sink(function: _Function, call, origin_names: set[str], origin_fx=None) -> bool:
    """Match ASP.NET Origin aliases and credential enablement on one response."""
    if call.type != "invocation_expression":
        return False
    qualified = _text(function.source, call.child_by_field_name("function"))
    method = _csharp_name(call, function.source).casefold()
    receiver = qualified.rsplit(".", 1)[0].replace(" ", "").casefold() if "." in qualified else ""
    if method not in {"append", "add", "set"} or not re.search(r"(?:^|\.)response\.headers$", receiver):
        return False
    args = _csharp_arguments(call)
    if len(args) < 2:
        return False
    try:
        header_name = python_ast.literal_eval(_text(function.source, args[0].named_children[0] if args[0].named_children else args[0]))
    except (RecursionError, SyntaxError, ValueError):
        return False
    if not isinstance(header_name, str) or header_name.casefold() != "access-control-allow-origin":
        return False
    origin_node = args[-1].named_children[0] if args[-1].named_children else args[-1]
    origin_value = _text(function.source, origin_node)
    if not re.search(
        r"\b(?:request|req|context|httpContext|HttpContext)\s*(?:\.\s*Headers\s*\[\s*['\"]Origin['\"]\s*\]|\.\s*Request\s*\.\s*Headers\s*\[\s*['\"]Origin['\"]\s*\])",
        origin_value,
        re.IGNORECASE,
    ) and not _contains_identifier_base(origin_node, function.source, origin_names) and not (
        origin_fx is not None and origin_fx.flows(origin_node, origin_names)
    ):
        return False
    for other in function.calls:
        if other == call or other.type != "invocation_expression":
            continue
        other_function = _text(function.source, other.child_by_field_name("function"))
        other_receiver = other_function.rsplit(".", 1)[0].replace(" ", "").casefold() if "." in other_function else ""
        if other_receiver != receiver or _csharp_name(other, function.source).casefold() not in {"append", "add", "set"}:
            continue
        other_args = _csharp_arguments(other)
        if len(other_args) < 2:
            continue
        try:
            other_name = python_ast.literal_eval(_text(function.source, other_args[0].named_children[0] if other_args[0].named_children else other_args[0]))
        except (RecursionError, SyntaxError, ValueError):
            continue
        credential_text = _text(function.source, other_args[-1].named_children[0] if other_args[-1].named_children else other_args[-1]).strip()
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




def _csharp_flows(fx, node, source: bytes, names: set[str]) -> bool:
    if fx is None:
        return _csharp_is_source(node, source) or _contains_identifier_base(node, source, names)
    return fx.flows(node, names)


def _csharp_compound(assignment, source: bytes) -> bool:
    """True for ``x += y`` style updates, which can only add taint to ``x``."""
    if assignment.type != "assignment_expression":
        return False
    left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
    if left is None or right is None:
        return False
    return source[left.end_byte:right.start_byte].decode("utf-8", errors="replace").strip() != "="


def _csharp_tainted_names_at(
    function: _Function, seeds: set[str], before_byte: int | None = None, fx=None,
    preserve_conditional: bool = False,
) -> set[str]:
    names = set(seeds)
    for item in fx_steps(function, fx):
        if before_byte is not None and item.start_byte >= before_byte:
            break
        if fx_event(item, names, fx):
            continue
        if item.type == "variable_declaration":
            declarations = [node for node in _walk(item) if node.type == "variable_declarator"]
        else:
            declarations = [item]
        for assignment in declarations:
            left = assignment.child_by_field_name("left") or assignment.child_by_field_name("name")
            right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value")
            name = _taint_binding_name(left, function.source) if left is not None else None
            if name is None or right is None:
                continue
            name = _text(function.source, left)
            if _csharp_compound(assignment, function.source):
                if _csharp_flows(fx, right, function.source, names):
                    names.add(name)
                continue
            if _csharp_is_sanitized(right, function.source):
                if not (preserve_conditional and name in names and conditional_write_may_skip(assignment, function.node)):
                    names.discard(name)
            elif _csharp_flows(fx, right, function.source, names):
                names.add(name)
            elif not (preserve_conditional and name in names and conditional_write_may_skip(assignment, function.node)):
                names.discard(name)
    return names


def _csharp_html_tainted_names_at(function: _Function, seeds: set[str], before_byte: int | None = None, fx=None) -> set[str]:
    names = set(seeds)
    for item in fx_steps(function, fx):
        if before_byte is not None and item.start_byte >= before_byte:
            break
        if fx_event(item, names, fx):
            continue
        declarations = [node for node in _walk(item) if node.type == "variable_declarator"] if item.type == "variable_declaration" else [item]
        for assignment in declarations:
            left = assignment.child_by_field_name("left") or assignment.child_by_field_name("name")
            right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value")
            name = _taint_binding_name(left, function.source) if left is not None else None
            if name is None or right is None:
                continue
            name = _text(function.source, left)
            if _csharp_compound(assignment, function.source):
                if _csharp_flows(fx, right, function.source, names):
                    names.add(name)
                continue
            if _csharp_is_html_sanitized(right, function.source):
                names.discard(name)
            elif _csharp_flows(fx, right, function.source, names):
                names.add(name)
            else:
                names.discard(name)
    return names


def _csharp_is_xss_sink(function: _Function, call, tainted: set[str]) -> bool:
    if call.type == "object_creation_expression":
        raw_html = _text(function.source, call.child_by_field_name("type")).endswith("HtmlString")
        response_write = False
    elif call.type == "invocation_expression":
        qualified = _text(function.source, call.child_by_field_name("function"))
        name = _csharp_name(call, function.source)
        receiver = qualified.rsplit(".", 1)[0]
        raw_html = qualified.endswith("Html.Raw")
        response_write = name == "Write" and "response" in receiver.casefold()
    else:
        return False
    if not raw_html and not response_write:
        return False
    arguments = _csharp_arguments(call)
    if not arguments:
        return False
    value = arguments[0]
    return not _csharp_is_html_sanitized(value, function.source) and (
        _csharp_is_source(value, function.source) or _contains_identifier(value, function.source, tainted)
    )


def _csharp_path_tainted_names_at(function: _Function, seeds: set[str], before_byte: int, fx=None) -> set[str]:
    names = set(seeds)
    for item in fx_steps(function, fx):
        if item.start_byte >= before_byte:
            break
        if fx_event(item, names, fx):
            continue
        declarations = [node for node in _walk(item) if node.type == "variable_declarator"] if item.type == "variable_declaration" else [item]
        for assignment in declarations:
            left = assignment.child_by_field_name("left") or assignment.child_by_field_name("name")
            right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value")
            name = _taint_binding_name(left, function.source) if left is not None else None
            if name is None or right is None:
                continue
            name = _text(function.source, left)
            if _csharp_compound(assignment, function.source):
                if _csharp_flows(fx, right, function.source, names):
                    names.add(name)
                continue
            if right.type == "invocation_expression" and _csharp_is_path_sanitizer(right, function.source):
                names.discard(name)
            elif _csharp_flows(fx, right, function.source, names):
                names.add(name)
            else:
                names.discard(name)
    return names


def _csharp_is_path_sink(function: _Function, call, tainted: set[str]) -> bool:
    qualified = _text(function.source, call.child_by_field_name("function")).casefold()
    name = _csharp_name(call, function.source).casefold()
    if name not in {
        "readalltext", "readallbytes", "readalllines", "readlines", "writealltext",
        "writeallbytes", "writealllines", "appendalltext", "appendalllines", "delete",
        "exists", "getfiles", "getdirectories", "getcreationtime", "getlastwritetime",
        "copy", "move",
    }:
        return False
    if not (qualified.startswith("file.") or qualified.startswith("directory.") or ".file." in qualified or ".directory." in qualified):
        return False
    args = _csharp_arguments(call)
    if not args:
        return False
    paths = args[:2] if name in {"copy", "move"} else args[:1]
    return any(
        not (path.type == "invocation_expression" and _csharp_is_path_sanitizer(path, function.source))
        and (_csharp_is_source(path, function.source) or _contains_identifier(path, function.source, tainted))
        and not _csharp_path_is_proven_contained(function, path, call, tainted)
        for path in paths
    )


def _csharp_path_is_proven_contained(function: _Function, sink_path, sink, tainted: set[str]) -> bool:
    """Prove a fully-qualified Path.GetFullPath and boundary guard for the sink value."""
    if sink_path.type == "argument" and sink_path.named_children:
        sink_path = sink_path.named_children[0]
    if sink_path.type != "identifier" or not is_path_containment_guard("csharp", "GetFullPath"):
        return False
    source = function.source
    candidate_name = _text(source, sink_path)
    body = function.node.child_by_field_name("body")
    if body is None:
        return False

    def call_is(node, qualified_name: str) -> bool:
        return (
            node is not None and node.type == "invocation_expression"
            and _text(source, node.child_by_field_name("function")).casefold() == qualified_name.casefold()
        )

    def assignment_parts(node):
        if node.type == "variable_declarator":
            children = node.named_children
            return (children[0], children[-1]) if len(children) > 1 else (children[0] if children else None, None)
        return node.child_by_field_name("left"), node.child_by_field_name("right")

    def argument_value(node):
        return node.named_children[0] if node.type == "argument" and node.named_children else node

    def block_statement(node, block):
        current = node
        while current is not None and current.parent != block:
            current = current.parent
        return current if current is not None and current.parent == block else None

    def terminal_exit(node):
        if node is None:
            return False
        if node.type in {"return_statement", "throw_statement"}:
            return True
        return node.type == "block" and bool(node.named_children) and terminal_exit(node.named_children[-1])

    assignments = [
        node for node in _walk(body)
        if node.type in {"variable_declarator", "assignment_expression"}
    ]
    for candidate_assignment in assignments:
        candidate_left, candidate_right = assignment_parts(candidate_assignment)
        if (
            candidate_left is None or candidate_left.type != "identifier" or _text(source, candidate_left) != candidate_name
            or not call_is(candidate_right, "System.IO.Path.GetFullPath")
        ):
            continue
        candidate_args = _csharp_arguments(candidate_right)
        candidate_expr = argument_value(candidate_args[0]) if len(candidate_args) == 1 else None
        if not call_is(candidate_expr, "System.IO.Path.Combine"):
            continue
        combine_args = [argument_value(item) for item in _csharp_arguments(candidate_expr)]
        if len(combine_args) < 2 or combine_args[0].type != "identifier":
            continue
        root_name = _text(source, combine_args[0])
        if not any(_contains_identifier(arg, source, tainted) for arg in combine_args[1:]):
            continue

        root_assignments = []
        for assignment in assignments:
            left, right = assignment_parts(assignment)
            if (
                left is None or left.type != "identifier" or _text(source, left) != root_name
                or not call_is(right, "System.IO.Path.GetFullPath")
            ):
                continue
            args = _csharp_arguments(right)
            value = argument_value(args[0]) if len(args) == 1 else None
            if value is not None and value.type == "string_literal" and re.match(r'^"/(?:[^"\\]|\\.)*"$', _text(source, value)):
                root_assignments.append(assignment)
        prior_roots = [item for item in root_assignments if item.start_byte < candidate_assignment.start_byte]
        if not prior_roots:
            continue
        root_assignment = max(prior_roots, key=lambda item: item.start_byte)

        for guard in (node for node in _walk(body) if node.type == "if_statement"):
            condition = guard.child_by_field_name("condition")
            consequence = guard.child_by_field_name("consequence")
            if condition is None or consequence is None or not terminal_exit(consequence):
                continue
            condition_text = re.sub(r"\s+", "", _text(source, condition))
            prefix_guard = (
                rf"!{re.escape(candidate_name)}\.StartsWith\("
                rf"{re.escape(root_name)}\+System\.IO\.Path\.DirectorySeparatorChar,"
                r"System\.StringComparison\.Ordinal\)"
            )
            if (
                re.fullmatch(prefix_guard, condition_text) is None
                or not is_path_containment_guard("csharp", "StartsWith")
                or not is_path_containment_guard("csharp", "DirectorySeparatorChar")
            ):
                continue
            block = guard.parent
            if block != body or guard.end_byte >= sink.start_byte or not block.start_byte <= sink.start_byte < block.end_byte:
                continue
            if not (
                block_statement(root_assignment, block)
                and block_statement(candidate_assignment, block)
                and block_statement(sink, block)
                and root_assignment.end_byte <= candidate_assignment.start_byte <= guard.start_byte
            ):
                continue
            changed = False
            for assignment in assignments:
                if not root_assignment.start_byte < assignment.start_byte < sink.start_byte:
                    continue
                left, _right = assignment_parts(assignment)
                if left is None or left.type != "identifier":
                    continue
                changed_name = _text(source, left)
                if changed_name == root_name or (
                    changed_name == candidate_name and assignment.start_byte > candidate_assignment.start_byte
                ):
                    changed = True
                    break
            if not changed:
                return True
    return False


def _csharp_is_open_redirect_sink(function: _Function, call, tainted: set[str]) -> bool:
    """Recognize tainted ASP.NET redirect URLs, excluding LocalRedirect.

    ASP.NET's ControllerBase.Redirect family and HttpResponse.Redirect accept
    absolute external destinations. LocalRedirect performs the framework's
    local URL validation, so it is deliberately not treated as a sink.
    RedirectToAction/RedirectToRoute generate application routes and are also
    excluded because their arguments are action/route data, not destination URLs.
    """
    if _csharp_name(call, function.source).casefold() not in _CSHARP_REDIRECT_SINKS:
        return False
    args = _csharp_arguments(call)
    if not args:
        return False
    value = args[0]
    if value.type == "argument" and value.named_children:
        value = value.named_children[0]
    return _csharp_is_source(value, function.source) or _contains_identifier(value, function.source, tainted)


def _csharp_is_sql_sink(function: _Function, call, tainted: set[str]) -> bool:
    name = _csharp_name(call, function.source)
    if name in _CSHARP_SQL_COMMAND_EXECUTION:
        member = call.child_by_field_name("function")
        receiver = member.child_by_field_name("expression") if member is not None else None
        receiver_path = _csharp_path(receiver, function.source) if receiver is not None else None
        if receiver_path is not None:
            receiver_path = _csharp_canonical_path(receiver_path)
        if receiver is not None and receiver.type == "object_creation_expression":
            command_type = receiver.child_by_field_name("type")
            arguments = _csharp_arguments(receiver)
            return (
                command_type is not None
                and _text(function.source, command_type).rsplit(".", 1)[-1] == "SqlCommand"
                and bool(arguments)
                and (
                    _csharp_is_source(arguments[0], function.source)
                    or _contains_identifier(arguments[0], function.source, tainted)
                )
            )
        if receiver_path is None or not _csharp_is_sql_command_receiver(function, receiver_path, call.start_byte):
            return False
        command_text = f"{receiver_path}.CommandText"
        return (
            command_text in tainted
            and _csharp_sql_command_text_survives_reassignment(function, receiver_path, call.start_byte)
        ) or _csharp_sql_command_constructor_is_tainted(function, receiver_path, call.start_byte, tainted)
    if name not in _CSHARP_SQL_SINKS:
        return False
    args = _csharp_arguments(call)
    if not args:
        return False
    query = args[0]
    if _csharp_is_sanitized(query, function.source):
        return False
    if not (_csharp_is_source(query, function.source) or _contains_identifier(query, function.source, tainted)):
        return False
    return any(node.type in {"string_literal", "interpolated_string_expression", "string_content"} and _SQL_LITERAL.search(_text(function.source, node)) for node in _walk(query))


def _csharp_is_raw_bson_parse(call, source: bytes) -> bool:
    if _csharp_name(call, source) != "Parse":
        return False
    function_node = call.child_by_field_name("function")
    return function_node is not None and _text(source, function_node).endswith("BsonDocument.Parse")


def _csharp_returns_raw_bson(function: _Function, parameters: frozenset[str]) -> bool:
    """Prove a helper returns a BSON document parsed from one of its parameters."""
    if not parameters:
        return False
    parsed_names = set()
    direct_return = False
    for call in function.calls:
        if not _csharp_is_raw_bson_parse(call, function.source):
            continue
        arguments = _csharp_arguments(call)
        if not any(_contains_identifier(argument, function.source, set(parameters)) for argument in arguments):
            continue
        ancestor = call.parent
        while ancestor is not None and ancestor.type not in {"return_statement", "variable_declarator", "function_declaration", "method_declaration"}:
            ancestor = ancestor.parent
        if ancestor is not None and ancestor.type == "return_statement":
            direct_return = True
        elif ancestor is not None and ancestor.type == "variable_declarator":
            name = ancestor.child_by_field_name("name")
            if name is not None and name.type == "identifier":
                parsed_names.add(_text(function.source, name))
    if direct_return:
        return True
    if not parsed_names:
        return False
    return any(
        node.type == "return_statement"
        and any(
            item.type == "identifier" and _text(function.source, item) in parsed_names
            for item in _walk(node)
        )
        for node in _walk(function.node)
    )


def _csharp_is_nosql_sink(function: _Function, call, tainted: set[str], fx=None) -> bool:
    """Find raw request-controlled BSON documents executed by MongoDB collections.

    Requiring both the MongoDB driver collection type and a tainted
    ``BsonDocument.Parse`` call keeps unrelated methods and values supplied
    through the driver's typed filter builders quiet. Query-bearing positions
    include reads, update filters, replacement filters, deletes, counts, and
    aggregation pipeline documents.
    Replacement and update documents are not query filters and are excluded
    from this CWE-943 check.
    """
    if _csharp_name(call, function.source) not in {
        "Find", "FindAsync", "Aggregate", "AggregateAsync",
        "Match", "AppendStage",
        "CountDocuments", "CountDocumentsAsync", "Distinct", "DistinctAsync",
        "UpdateOne", "UpdateOneAsync", "UpdateMany", "UpdateManyAsync",
        "ReplaceOne", "ReplaceOneAsync", "DeleteOne", "DeleteOneAsync",
        "DeleteMany", "DeleteManyAsync", "FindOneAndDelete", "FindOneAndDeleteAsync",
        "FindOneAndReplace", "FindOneAndReplaceAsync", "FindOneAndUpdate", "FindOneAndUpdateAsync",
    }:
        return False
    source = function.source.decode("utf-8", errors="replace")
    member = call.child_by_field_name("function")
    receiver = member.child_by_field_name("expression") if member is not None else None
    if receiver is None:
        return False
    if not re.search(r"(?m)^\s*using\s+MongoDB\.Driver\s*;", source):
        return False
    method_name = _csharp_name(call, function.source)
    if method_name in {"Match", "AppendStage"}:
        if not _csharp_is_mongodb_aggregate_receiver(function, receiver):
            return False
    elif not _csharp_is_mongodb_collection_receiver(function, receiver):
        return False
    arguments = _csharp_arguments(call)
    if not arguments:
        return False
    declared_types = _csharp_declared_types(function)
    has_session = declared_types.get(_text(function.source, arguments[0]), "").rsplit(".", 1)[-1] == "IClientSessionHandle"
    if method_name in {"Match", "AppendStage", "Aggregate", "AggregateAsync"}:
        query_index = 1 if method_name in {"Aggregate", "AggregateAsync"} and has_session else 0
    elif method_name in {"Distinct", "DistinctAsync"}:
        query_index = 2 if has_session else 1
    else:
        query_index = 1 if has_session else 0
    if query_index >= len(arguments):
        return False
    query_arguments = (arguments[query_index],)
    if not any(_contains_identifier(argument, function.source, tainted) for argument in query_arguments):
        return False
    query_names = {
        _text(function.source, item) for argument in query_arguments for item in _walk(argument)
        if item.type == "identifier" and _text(function.source, item) in tainted
    }
    for argument in query_arguments:
        for candidate in _walk(argument):
            if _csharp_is_raw_bson_parse(candidate, function.source) and any(
                _csharp_is_source(value, function.source)
                or _contains_identifier(value, function.source, tainted)
                for value in _csharp_arguments(candidate)
            ):
                return True
    returned_bson_calls = {
        entry.call.start_byte: entry
        for entry in (fx.entries().values() if fx is not None else ())
    }
    reaching_assignments: dict[str, list[Node]] = {}
    for assignment in function.assignments:
        if assignment.start_byte >= call.start_byte:
            break
        declarations = [node for node in _walk(assignment) if node.type == "variable_declarator"] \
            if assignment.type == "variable_declaration" else [assignment]
        for declaration in declarations:
            left = declaration.child_by_field_name("left") or declaration.child_by_field_name("name")
            right = declaration.child_by_field_name("right") or declaration.child_by_field_name("value")
            if right is None and declaration.type == "variable_declarator":
                right = next((item for item in declaration.named_children if left is None or item != left), None)
            if left is None or right is None or left.type != "identifier" or _text(function.source, left) not in query_names:
                continue
            name = _text(function.source, left)
            previous = reaching_assignments.get(name, [])
            if previous and conditional_write_may_skip(declaration, function.node):
                previous.append(right)
                reaching_assignments[name] = previous
            else:
                reaching_assignments[name] = [right]
    for right_values in reaching_assignments.values():
        for right in right_values:
            calls = [item for item in _walk(right) if item.type == "invocation_expression"]
            if any(
                _csharp_is_raw_bson_parse(candidate, function.source)
                and _csharp_arguments(candidate)
                and any(
                    _csharp_is_source(argument, function.source)
                    or _contains_identifier(argument, function.source, tainted)
                    for argument in _csharp_arguments(candidate)
                )
                for candidate in calls
            ):
                return True
            for candidate in calls:
                entry = returned_bson_calls.get(candidate.start_byte)
                if entry is not None and _csharp_returns_raw_bson(entry.target, entry.summary.params):
                    return True
    return False


def _csharp_is_mongodb_collection_receiver(function: _Function, receiver) -> bool:
    receiver_name = _text(function.source, receiver).rsplit(".", 1)[-1]
    collection_type = rf"\b(?:IMongoCollection|MongoCollection)\s*<[^;{{}}]*>\s+{re.escape(receiver_name)}\b"
    return bool(re.search(collection_type, function.source.decode("utf-8", errors="replace")))


def _csharp_is_mongodb_aggregate_receiver(function: _Function, receiver) -> bool:
    source = function.source
    receiver_text = _text(source, receiver)
    receiver_name = receiver_text.rsplit(".", 1)[-1]
    declared = _csharp_declared_types(function)
    declared_type = declared.get(receiver_name, "").split("<", 1)[0].rsplit(".", 1)[-1]
    if declared_type in {"IAggregateFluent", "IOrderedAggregateFluent", "AggregateFluent"}:
        return True

    def is_aggregate_call(node) -> bool:
        if node is None or node.type != "invocation_expression":
            return False
        name, collection = _csharp_call_parts(node, source)
        return name == "Aggregate" and collection is not None and _csharp_is_mongodb_collection_receiver(function, collection)

    if is_aggregate_call(receiver):
        return True
    for node in _walk(function.node):
        if node.type != "variable_declarator":
            continue
        name_node = node.child_by_field_name("name")
        if name_node is None or _text(source, name_node) != receiver_name:
            continue
        value = node.child_by_field_name("value") or next(
            (item for item in node.named_children if item != name_node), None,
        )
        if is_aggregate_call(value):
            return True
    return False


def _csharp_is_ldap_sink(function: _Function, node, tainted: set[str]) -> bool:
    if node.type == "object_creation_expression":
        type_node = node.child_by_field_name("type")
        if type_node is None:
            return False
        name = _text(function.source, type_node).rsplit(".", 1)[-1]
        arguments = _csharp_arguments(node)
        filter_index = 1 if name == "SearchRequest" else 0
        if name not in {"DirectorySearcher", "SearchRequest"} or len(arguments) <= filter_index:
            return False
        value = arguments[filter_index]
        return _csharp_is_source(value, function.source) or _contains_identifier(value, function.source, tainted)
    if node.type != "assignment_expression":
        return False
    left = node.child_by_field_name("left")
    right = node.child_by_field_name("right")
    if left is None or right is None or left.type != "member_access_expression":
        return False
    if _text(function.source, left.child_by_field_name("name")).casefold() != "filter":
        return False
    receiver = left.child_by_field_name("expression")
    if receiver is None:
        return False
    receiver_name = _text(function.source, receiver)
    declared = _csharp_declared_types(function).get(receiver_name, "").rsplit(".", 1)[-1]
    if declared not in {"DirectorySearcher", "SearchRequest"}:
        return False
    return _csharp_is_source(right, function.source) or _contains_identifier(right, function.source, tainted)


def _csharp_is_xpath_sink(function: _Function, call, tainted: set[str]) -> bool:
    if call.type != "invocation_expression":
        return False
    name, receiver = _csharp_call_parts(call, function.source)
    name = name.casefold()
    if name not in {"select", "selectsinglenode", "selectnodes", "evaluate", "compile"}:
        return False
    function_text = _text(function.source, call.child_by_field_name("function"))
    if name == "compile":
        if function_text.rsplit(".", 1)[0].rsplit(".", 1)[-1] != "XPathExpression":
            return False
    else:
        if receiver is None:
            return False
        declared_types = _csharp_declared_types(function)
        receiver_name = _text(function.source, receiver)
        receiver_type = declared_types.get(receiver_name)
        current = receiver
        while receiver_type is None and current.type == "member_access_expression":
            current = current.child_by_field_name("expression")
            if current is None:
                break
            receiver_type = declared_types.get(_text(function.source, current))
        receiver_type = (receiver_type or "").rsplit(".", 1)[-1]
        if receiver_type not in {"XPathNavigator", "XmlNode", "XmlDocument"}:
            return False
    arguments = _csharp_arguments(call)
    if not arguments:
        return False
    expression = arguments[0]
    return _csharp_is_source(expression, function.source) or _contains_identifier(
        expression, function.source, tainted,
    )


def _csharp_is_xxe_sink(function: _Function, call, tainted: set[str]) -> bool:
    """Match tainted XML passed to XmlReader with explicitly unsafe settings."""
    qualified = _text(function.source, call.child_by_field_name("function"))
    if _csharp_name(call, function.source) != "Create":
        return False
    normalized = qualified.replace(" ", "").casefold()
    if normalized not in {"system.xml.xmlreader.create", "global::system.xml.xmlreader.create"}:
        source_text = function.source.decode("utf-8", errors="replace")
        if normalized != "xmlreader.create" or not re.search(r"(?m)^\s*using\s+System\.Xml\s*;", source_text):
            return False
        if re.search(r"\b(?:class|struct|record)\s+XmlReader\b", source_text):
            return False
    arguments = _csharp_arguments(call)
    if len(arguments) < 2:
        return False
    xml_input = arguments[0].named_children[-1] if arguments[0].type == "argument" and arguments[0].named_children else arguments[0]
    if not (_csharp_is_source(xml_input, function.source) or _contains_identifier(xml_input, function.source, tainted)):
        return False
    settings_arg = arguments[1].named_children[-1] if arguments[1].type == "argument" and arguments[1].named_children else arguments[1]
    settings_name = _text(function.source, settings_arg) if settings_arg.type == "identifier" else None
    if settings_arg.type == "object_creation_expression":
        settings_type = _text(function.source, settings_arg.child_by_field_name("type")).replace(" ", "")
        if settings_type not in {"System.Xml.XmlReaderSettings", "global::System.Xml.XmlReaderSettings"}:
            source_text = function.source.decode("utf-8", errors="replace")
            if settings_type != "XmlReaderSettings" or not re.search(r"(?m)^\s*using\s+System\.Xml\s*;", source_text):
                return False
            if re.search(r"\b(?:class|struct|record)\s+XmlReaderSettings\b", source_text):
                return False
    if settings_name is not None:
        declared_type = _csharp_declared_types(function).get(settings_name, "")
        if declared_type not in {"System.Xml.XmlReaderSettings", "global::System.Xml.XmlReaderSettings"}:
            source_text = function.source.decode("utf-8", errors="replace")
            if declared_type != "XmlReaderSettings" or not re.search(r"(?m)^\s*using\s+System\.Xml\s*;", source_text):
                return False
            if re.search(r"\b(?:class|struct|record)\s+XmlReaderSettings\b", source_text):
                return False

    assignments: list[tuple[int, str, object]] = []
    if settings_arg.type == "object_creation_expression":
        initializer = settings_arg.child_by_field_name("initializer")
        if initializer is not None:
            assignments.extend(
                (item.start_byte, _text(function.source, item.child_by_field_name("left")), item.child_by_field_name("right"))
                for item in initializer.named_children if item.type == "assignment_expression"
            )
    for statement in function.assignments:
        if statement.start_byte >= call.start_byte:
            break
        if statement.type == "variable_declaration" and settings_name is not None:
            for declarator in (item for item in _walk(statement) if item.type == "variable_declarator"):
                name = declarator.child_by_field_name("name")
                value = next((item for item in declarator.named_children if item.type == "object_creation_expression"), None)
                if name is None or _text(function.source, name) != settings_name:
                    continue
                assignments.append((statement.start_byte, "__reset__", None))
                if value is None:
                    continue
                initializer = value.child_by_field_name("initializer")
                if initializer is not None:
                    assignments.extend(
                        (statement.start_byte, _text(function.source, nested.child_by_field_name("left")), nested.child_by_field_name("right"))
                        for nested in initializer.named_children if nested.type == "assignment_expression"
                    )
        nodes = (
            [item for item in _walk(statement) if item.type == "assignment_expression"]
            if statement.type == "variable_declaration" else [statement]
        )
        for item in nodes:
            left, right = item.child_by_field_name("left"), item.child_by_field_name("right")
            if left is None or right is None:
                continue
            left_text = _text(function.source, left)
            if settings_name is not None and left_text.startswith(settings_name + "."):
                assignments.append((item.start_byte, left_text.rsplit(".", 1)[-1], right))
            elif settings_name is not None and left_text == settings_name:
                assignments.append((item.start_byte, "__reset__", None))
                if right.type == "object_creation_expression":
                    initializer = right.child_by_field_name("initializer")
                    if initializer is not None:
                        assignments.extend(
                            (item.start_byte, _text(function.source, nested.child_by_field_name("left")), nested.child_by_field_name("right"))
                            for nested in initializer.named_children if nested.type == "assignment_expression"
                        )

    states: dict[str, bool] = {}
    for _offset, property_name, value in sorted(assignments, key=lambda item: item[0]):
        if property_name == "__reset__":
            states.clear()
            continue
        if value is None:
            continue
        text = _text(function.source, value).strip()
        if property_name == "DtdProcessing":
            states[property_name] = text.rsplit(".", 1)[-1] == "Parse"
        elif property_name == "XmlResolver":
            states[property_name] = text != "null" and "XmlUrlResolver" in text
    return states.get("DtdProcessing", False) and states.get("XmlResolver", False)


def _csharp_is_sql_command_receiver(
    function: _Function, receiver: str, before_byte: int, seen: frozenset[str] = frozenset(),
) -> bool:
    """Require a local or parameter declaration whose type is SqlCommand."""
    if not re.fullmatch(r"(?:this\.)?[A-Za-z_]\w*", receiver) or receiver in seen:
        return False
    seen = seen | {receiver}
    receiver_name = receiver.removeprefix("this.")
    params = function.node.child_by_field_name("parameters")
    if params is not None:
        for parameter in params.named_children:
            name = parameter.child_by_field_name("name")
            kind = parameter.child_by_field_name("type")
            if name is not None and _text(function.source, name) == receiver_name:
                return bool(kind is not None and _text(function.source, kind).rsplit(".", 1)[-1] == "SqlCommand")

    for item in function.assignments:
        if item.start_byte >= before_byte:
            break
        if item.type != "variable_declaration":
            continue
        declared_type = item.child_by_field_name("type")
        for declarator in (node for node in _walk(item) if node.type == "variable_declarator"):
            name = declarator.child_by_field_name("name")
            value = declarator.child_by_field_name("initializer") or declarator.child_by_field_name("value")
            if value is None and len(declarator.named_children) > 1:
                value = declarator.named_children[-1]
            if name is None or _text(function.source, name) != receiver_name:
                continue
            if declared_type is not None and _text(function.source, declared_type).rsplit(".", 1)[-1] == "SqlCommand":
                return True
            if value is not None and value.type == "object_creation_expression":
                constructed_type = value.child_by_field_name("type")
                if constructed_type is not None and _text(function.source, constructed_type).rsplit(".", 1)[-1] == "SqlCommand":
                    return True
            if value is not None and value.type == "identifier":
                if _csharp_is_sql_command_receiver(function, _text(function.source, value), item.start_byte, seen):
                    return True
            return False

    owner = function.node.parent
    while owner is not None and owner.type not in _CSHARP_TYPE_NODES:
        owner = owner.parent
    body = owner.child_by_field_name("body") if owner is not None else None
    for member in body.named_children if body is not None else ():
        if member.type == "field_declaration":
            declaration = next((node for node in _walk(member) if node.type == "variable_declaration"), None)
            declared_type = declaration.child_by_field_name("type") if declaration is not None else None
            if declared_type is None or _text(function.source, declared_type).rsplit(".", 1)[-1] != "SqlCommand":
                continue
            if any(
                (name := node.child_by_field_name("name")) is not None
                and _text(function.source, name) == receiver_name
                for node in _walk(declaration) if node.type == "variable_declarator"
            ):
                return True
        if member.type == "property_declaration":
            name = member.child_by_field_name("name")
            declared_type = member.child_by_field_name("type")
            if (
                name is not None
                and declared_type is not None
                and _text(function.source, name) == receiver_name
                and _text(function.source, declared_type).rsplit(".", 1)[-1] == "SqlCommand"
            ):
                return True
    return False


def _csharp_sql_command_constructor_is_tainted(
    function: _Function, receiver: str, before_byte: int, tainted: set[str], seen: frozenset[str] = frozenset(),
) -> bool:
    if receiver in seen:
        return False
    seen = seen | {receiver}
    latest_value = None
    latest_assignment_byte = before_byte
    for item in function.assignments:
        if item.start_byte >= before_byte:
            break
        if item.type == "variable_declaration":
            declarators = [node for node in _walk(item) if node.type == "variable_declarator"]
        elif item.type == "assignment_expression":
            declarators = [item]
        else:
            continue
        for assignment in declarators:
            if item.type == "variable_declaration":
                name = assignment.child_by_field_name("name")
                value = assignment.child_by_field_name("initializer") or assignment.child_by_field_name("value")
                if value is None and len(assignment.named_children) > 1:
                    value = assignment.named_children[-1]
            else:
                name = assignment.child_by_field_name("left")
                value = assignment.child_by_field_name("right")
            if name is None or _csharp_canonical_path(_text(function.source, name)) != _csharp_canonical_path(receiver):
                continue
            latest_value = value
            latest_assignment_byte = assignment.start_byte
    if latest_value is None:
        return False
    if latest_value.type == "identifier":
        return _csharp_sql_command_constructor_is_tainted(
            function, _text(function.source, latest_value), latest_assignment_byte, tainted, seen,
        )
    if latest_value.type != "object_creation_expression":
        return False
    command_type = latest_value.child_by_field_name("type")
    arguments = _csharp_arguments(latest_value)
    return bool(
        command_type is not None
        and _text(function.source, command_type).rsplit(".", 1)[-1] == "SqlCommand"
        and arguments
        and (
            _csharp_is_source(arguments[0], function.source)
            or _contains_identifier(arguments[0], function.source, tainted)
        )
    )


def _csharp_sql_command_text_survives_reassignment(function: _Function, receiver: str, before_byte: int) -> bool:
    receiver_write = -1
    command_text_write = -1
    for item in function.assignments:
        if item.start_byte >= before_byte:
            break
        if item.type == "variable_declaration":
            assignments = [node for node in _walk(item) if node.type == "variable_declarator"]
        elif item.type == "assignment_expression":
            assignments = [item]
        else:
            continue
        for assignment in assignments:
            if item.type == "variable_declaration":
                left = assignment.child_by_field_name("name")
            else:
                left = assignment.child_by_field_name("left")
            if left is None:
                continue
            target = _text(function.source, left).strip().removeprefix("this.")
            receiver_name = receiver.removeprefix("this.")
            if target == receiver_name:
                receiver_write = assignment.start_byte
            elif target == f"{receiver_name}.CommandText":
                command_text_write = assignment.start_byte
    return command_text_write > receiver_write


def _csharp_is_ssrf_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _csharp_name(call, function.source) not in _CSHARP_HTTP_SINKS:
        return False
    args = _csharp_arguments(call)
    return bool(args) and not _csharp_is_sanitized(args[0], function.source) and (
        _csharp_is_source(args[0], function.source) or _contains_identifier(args[0], function.source, tainted)
    )


def _csharp_is_command_sink(function: _Function, call, tainted: set[str]) -> bool:
    qualified = _text(function.source, call.child_by_field_name("function"))
    if not re.search(r"(?:^|\.)Process\.Start$", qualified):
        return False
    args = _csharp_arguments(call)
    if len(args) < 2:
        return False
    executable = _text(function.source, args[0]).strip().strip('"').casefold()
    command = args[1]
    command_text = _text(function.source, command)
    return executable in {"cmd", "cmd.exe", "powershell", "powershell.exe"} and bool(
        re.search(r"(?:/c|-command)\b", command_text, re.IGNORECASE)
    ) and _contains_identifier(command, function.source, tainted)


def _csharp_edge_call(function: _Function, edge: CallEdge):
    possible = []
    for call in function.calls:
        if call.type != "invocation_expression":
            continue
        if call.start_point[0] + 1 != edge.line or _csharp_name(call, function.source) != edge.callee.rsplit(".", 1)[-1]:
            continue
        function_node = call.child_by_field_name("function")
        name_node = function_node.child_by_field_name("name") if function_node is not None else None
        if edge.col and name_node is not None and name_node.start_point[1] != edge.col:
            continue
        possible.append(call)
    return possible[0] if len(possible) == 1 else None


# -- return-value and alias flow adapter ---------------------------------------

_CSHARP_SCOPE_BOUNDARIES = {
    "method_declaration", "constructor_declaration", "lambda_expression", "local_function_statement",
    "anonymous_method_expression", "class_declaration",
}
_CSHARP_MUTATORS = frozenset({
    "Add", "AddRange", "Append", "AppendLine", "Insert", "Push", "Enqueue", "TryAdd", "Set", "AddFirst",
    "AddLast", "SetValue",
})
_CSHARP_TYPE_NODES = {"class_declaration", "struct_declaration", "record_declaration", "record_struct_declaration"}


def _csharp_index_type(node, source: bytes, index: dict[str, list[str]]) -> None:
    """Record primary-constructor parameters (records and C# 12 classes), in order."""
    name = node.child_by_field_name("name")
    params = node.child_by_field_name("parameters") or next(
        (child for child in node.children if child.type == "parameter_list"), None,
    )
    if name is None or params is None:
        return
    fields = []
    for parameter in params.named_children:
        ident = parameter.child_by_field_name("name")
        fields.append(_text(source, ident) if ident is not None else "")
    index[_text(source, name)] = fields


def _csharp_implicit_fields(function: _Function) -> frozenset[str]:
    owner = function.node.parent
    while owner is not None and owner.type not in _CSHARP_TYPE_NODES:
        owner = owner.parent
    body = owner.child_by_field_name("body") if owner is not None else None
    if body is None or any(
        child.type == "modifier" and _text(function.source, child) == "static" for child in function.node.children
    ):
        return frozenset()
    fields: set[str] = set()
    for member in body.named_children:
        modifiers = {_text(function.source, child) for child in member.children if child.type == "modifier"}
        if "static" in modifiers or "const" in modifiers:
            continue
        if member.type == "field_declaration":
            for item in _walk(member):
                if item.type == "variable_declarator":
                    ident = item.child_by_field_name("name")
                    if ident is not None:
                        fields.add(_text(function.source, ident))
        elif member.type == "property_declaration":
            ident = member.child_by_field_name("name")
            if ident is not None:
                fields.add(_text(function.source, ident))
    primary = _csharp_class_index(function).get(_text(function.source, owner.child_by_field_name("name"))) if owner is not None else None
    fields.update(name for name in primary or () if name)
    shadowed = set(function.parameters)
    method_body = function.node.child_by_field_name("body")
    for node in _walk(method_body) if method_body is not None else ():
        if node.type == "variable_declarator":
            ident = node.child_by_field_name("name")
            if ident is not None:
                shadowed.add(_text(function.source, ident))
    return frozenset(fields - shadowed)


def _csharp_class_index(function) -> dict:
    return getattr(function, "class_index", {})


def _csharp_parameter_types(node, source: bytes) -> list[str | None]:
    params = node.child_by_field_name("parameters")
    found = []
    for parameter in params.named_children if params is not None else ():
        kind = parameter.child_by_field_name("type")
        found.append(_text(source, kind) if kind is not None else None)
    return found


def _csharp_declared_types(function: _Function) -> dict[str, str]:
    source = function.source
    found: dict[str, str] = {}
    params = function.node.child_by_field_name("parameters")
    for parameter in params.named_children if params is not None else ():
        kind, name = parameter.child_by_field_name("type"), parameter.child_by_field_name("name")
        if kind is not None and name is not None:
            found[_text(source, name)] = _text(source, kind)
    body = function.node.child_by_field_name("body")
    for node in _walk(body) if body is not None else ():
        if node.type != "variable_declaration":
            continue
        kind = node.child_by_field_name("type")
        label = _text(source, kind) if kind is not None and kind.type != "implicit_type" else None
        for declarator in (item for item in node.named_children if item.type == "variable_declarator"):
            name = declarator.child_by_field_name("name")
            value = next((item for item in declarator.named_children if item.type == "object_creation_expression"), None)
            created = value.child_by_field_name("type") if value is not None else None
            chosen = label or (_text(source, created) if created is not None else None)
            if name is not None and chosen:
                found[_text(source, name)] = chosen
    return found


def _csharp_constructor_target(call, function, by_key):
    if call.type != "object_creation_expression":
        return None
    type_node = call.child_by_field_name("type")
    if type_node is None:
        return None
    name = _text(function.source, type_node).split("<", 1)[0].rsplit(".", 1)[-1]
    arguments = call.child_by_field_name("arguments")
    return pick_constructor(
        by_key, name, [argument.named_children[-1] if argument.type == "argument" and argument.named_children else argument
                       for argument in (arguments.named_children if arguments is not None else [])],
        function.source, _csharp_declared_types(function),
    )


def _csharp_constructed_variable(call, source: bytes):
    parent = call.parent
    if parent is None:
        return None
    if parent.type == "variable_declarator":
        ident = parent.child_by_field_name("name")
        return _text(source, ident) if ident is not None else None
    if parent.type == "equals_value_clause" and parent.parent is not None and parent.parent.type == "variable_declarator":
        ident = parent.parent.child_by_field_name("name")
        return _text(source, ident) if ident is not None else None
    if parent.type == "assignment_expression" and parent.child_by_field_name("right") == call:
        left = parent.child_by_field_name("left")
        return _csharp_path(left, source) if left is not None else None
    return None


def _csharp_constructor_fields(call, function) -> dict:
    if call.type != "object_creation_expression":
        return {}
    type_node = call.child_by_field_name("type")
    index = _csharp_class_index(function)
    if type_node is None or not index:
        return {}
    fields = index.get(_text(function.source, type_node).split("<", 1)[0].rsplit(".", 1)[-1])
    arguments = call.child_by_field_name("arguments")
    if not fields or arguments is None:
        return {}
    found = {}
    for position, argument in enumerate(arguments.named_children):
        label = argument.child_by_field_name("name") if argument.type == "argument" else None
        value = argument.named_children[-1] if argument.named_children else argument
        field = _text(function.source, label) if label is not None else (fields[position] if position < len(fields) else "")
        if field:
            found[field] = value
    return found


_csharp_path = make_path_of({"member_access_expression"}, {"identifier", "this_expression", "this"})
_csharp_base = make_base_of(
    {"identifier"},
    {"member_access_expression": "expression", "element_access_expression": "expression",
     "invocation_expression": "function", "parenthesized_expression": None, "cast_expression": "value",
     "declaration_expression": "name", "argument": None, "postfix_unary_expression": None,
     "conditional_access_expression": "condition", "await_expression": None},
    path_of=_csharp_path,
)


def _walk_csharp_scope(node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        if current is not node and current.type in _CSHARP_SCOPE_BOUNDARIES:
            continue
        stack.extend(reversed(current.named_children))


def _csharp_call_parts(call, source: bytes):
    if call.type == "object_creation_expression":
        return _text(source, call.child_by_field_name("type")), None
    if call.type != "invocation_expression":
        return "", None
    function = call.child_by_field_name("function")
    if function is not None and function.type == "member_access_expression":
        return _text(source, function.child_by_field_name("name")), function.child_by_field_name("expression")
    return _csharp_name(call, source), None


def _csharp_adapter_arguments(call):
    positional = []
    for argument in _csharp_arguments(call):
        if argument.type == "argument" and argument.named_children:
            positional.append(argument.named_children[-1])
        else:
            positional.append(argument)
    return positional, {}


def _csharp_returned(node):
    """The returned expression; ``this`` is an anonymous token in this grammar."""
    return next((child for child in node.children if child.type not in {"return", "yield", ";", "=>"}), None)


def _csharp_return_expressions(function: _Function):
    body = function.node.child_by_field_name("body")
    if body is None:
        return None
    if body.type == "arrow_expression_clause":
        value = _csharp_returned(body)
        return [value] if value is not None else None
    return [
        value for node in _walk_csharp_scope(body)
        if node.type in {"return_statement", "yield_statement"} and (value := _csharp_returned(node)) is not None
    ]


def _csharp_pattern_names(node, source: bytes) -> list[str]:
    if node is None:
        return []
    if node.type == "identifier":
        return [_text(source, node)]
    names: list[str] = []
    if node.type in {"tuple_pattern", "parenthesized_variable_designation", "declaration_pattern", "var_pattern", "tuple_expression", "argument", "declaration_expression"}:
        for child in node.named_children:
            names.extend(_csharp_pattern_names(child, source))
    return names


def _csharp_store_targets(left, source: bytes) -> list[tuple[str, bool]]:
    if left.type == "identifier":
        return [(_text(source, left), False)]
    if left.type == "member_access_expression":
        path = _csharp_path(left, source)
        if path is not None:
            return [(_csharp_canonical_path(path), True)]
    base = _csharp_base(left, source)
    if base:
        return [(base, False)]
    return [(name, False) for name in _csharp_pattern_names(left, source)]


def _csharp_canonical_path(path: str) -> str:
    """Treat explicit and implicit access to the current instance field as one binding."""
    return path.removeprefix("this.")


def _csharp_bindings(function: _Function) -> list[Binding]:
    body = function.node.child_by_field_name("body")
    if body is None:
        return []
    source = function.source
    found: list[Binding] = []
    for node in _walk_csharp_scope(body):
        kind = node.type
        if kind == "variable_declarator":
            named = [child for child in node.named_children]
            if len(named) < 2:
                continue
            target, value = named[0], named[-1]
            names = [_text(source, target)] if target.type == "identifier" else _csharp_pattern_names(target, source)
            if names and value is not target:
                found.append(Binding(node.start_byte, tuple(names), (value,), strong=target.type == "identifier"))
        elif kind == "assignment_expression":
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            if left is None or right is None:
                continue
            compound = _csharp_compound(node, source)
            if left.type == "identifier" and not compound:
                continue
            targets = _csharp_store_targets(left, source)
            if targets:
                found.append(Binding(
                    node.start_byte, tuple(name for name, _ in targets), (right,),
                    strong=not compound and all(strong for _, strong in targets),
                ))
        elif kind == "foreach_statement":
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            if left is not None and right is not None:
                names = _csharp_pattern_names(left, source)
                if names:
                    found.append(Binding(node.start_byte, tuple(names), (right,)))
    return found


def _csharp_plain_targets(function: _Function) -> frozenset[str]:
    return frozenset(
        _text(function.source, left)
        for item in function.assignments if item.type == "assignment_expression"
        if (left := item.child_by_field_name("left")) is not None and left.type == "identifier"
        and not _csharp_compound(item, function.source)
    )


def _csharp_reference_parameters(function: _Function) -> frozenset[str]:
    params = function.node.child_by_field_name("parameters")
    if params is None:
        return frozenset()
    found = set()
    for parameter in params.named_children:
        text = _text(function.source, parameter)
        name = parameter.child_by_field_name("name")
        if name is not None and re.match(r"^(?:\[[^\]]*\]\s*)*(?:out|ref)\b", text):
            found.add(_text(function.source, name))
    return frozenset(found)


_CSHARP_ADAPTER = LanguageAdapter(
    language="csharp",
    walk_scope=_walk_csharp_scope,
    return_expressions=_csharp_return_expressions,
    arguments=lambda call, source: _csharp_adapter_arguments(call),
    edge_call=lambda function, edge: _csharp_edge_call(function, edge),
    bindings=_csharp_bindings,
    call_parts=_csharp_call_parts,
    path_types=frozenset({"member_access_expression"}),
    identifier_types=frozenset({"identifier", "this_expression", "this"}),
    mutators=_CSHARP_MUTATORS,
    state_pattern=re.compile(r"\bthis\b"),
    this_names=frozenset({"this"}),
    state_reads=True,
    implicit_fields=_csharp_implicit_fields,
    constructor_target=_csharp_constructor_target,
    declared_types=_csharp_declared_types,
    constructed_variable=_csharp_constructed_variable,
    constructor_fields=_csharp_constructor_fields,
    path_of=_csharp_path,
    base_of=_csharp_base,
    plain_targets=_csharp_plain_targets,
    reference_parameters=_csharp_reference_parameters,
)


def _csharp_path_clean(node, source: bytes) -> bool:
    return node.type == "invocation_expression" and _csharp_is_path_sanitizer(node, source)


def _csharp_is_path_sanitizer(node, source: bytes) -> bool:
    """A basename does not prove path containment for `.` or `..`."""
    return False

def _csharp_models() -> dict[str, ClassModel]:
    return {
        "general": ClassModel("general", _csharp_tainted_names_at, _csharp_is_source, _contains_identifier_base, _csharp_is_sanitized),
        "sensitive": ClassModel(
            "sensitive", _csharp_sensitive_names_at, _csharp_sensitive_request_source,
            _contains_identifier_base, lambda _node, _source: False,
        ),
        "html": ClassModel("html", _csharp_html_tainted_names_at, _csharp_is_source, _contains_identifier_base, _csharp_is_html_sanitized),
        "path": ClassModel("path", _csharp_path_tainted_names_at, _csharp_is_source, _contains_identifier_base, _csharp_path_clean),
    }


def find_csharp_graph_sql_candidates(repo_path: Path, call_graph: CallGraph | None, endpoints: list[dict]) -> tuple[list[dict], list[dict]]:
    if call_graph is None:
        return [], [{"reason": "Aletheore call graph is unavailable for C# graph-taint analysis"}]
    if "csharp" in set(getattr(call_graph, "failed_languages", ())):
        return [], [{"reason": "Aletheore C# call-graph extraction failed"}]
    edges = trusted_call_edges(call_graph)
    if len(edges) > _MAX_CALL_EDGES:
        return [], [{"reason": f"C# graph-taint pass exceeded its {_MAX_CALL_EDGES}-edge limit"}]
    functions, skipped = _csharp_functions(repo_path)
    unique = {key: values[0] for key, values in functions.items() if len(values) == 1}
    outgoing: dict[tuple[str, str], list[CallEdge]] = {}
    for edge in edges:
        outgoing.setdefault((edge.caller_file, edge.caller), []).append(edge)
    models = _csharp_models()
    origin_model = ClassModel(
        "request_origin", _csharp_tainted_names_at, _csharp_is_origin_source,
        _contains_identifier_base, lambda _node, _source: False,
    )
    models[origin_model.name] = origin_model
    flow = Flow(_CSHARP_ADAPTER, unique, outgoing, models)
    attach_inferred(flow, call_graph)
    findings: list[dict] = []
    seen = set()
    states_seen = set()
    route_endpoints = _route_endpoint_index(endpoints)
    for root in _route_functions(functions, endpoints):
        body = root.node.child_by_field_name("body")
        sources = [node for node in _walk(body) if node.type in {"invocation_expression", "member_access_expression", "element_access_expression"} and _csharp_is_source(node, root.source)] if body is not None else []
        sensitive_sources = [
            node for node in _walk(body)
            if node.type in {"invocation_expression", "member_access_expression", "element_access_expression"}
            and _csharp_sensitive_request_source(node, root.source)
        ] if body is not None else []
        route_params = _route_parameter_names(root, route_endpoints)
        annotated = set()
        sensitive_parameter_names: set[str] = set()
        sensitive_parameter_lines: list[int] = []
        params = root.node.child_by_field_name("parameters")
        frameworks = {
            endpoint["framework"] for endpoint in route_endpoints.get(root.path, [])
            if isinstance(endpoint, dict) and endpoint.get("file") == root.path
            and isinstance(endpoint.get("handler"), str)
            and _endpoint_names_function(endpoint, root.name)
            and isinstance(endpoint.get("framework"), str)
        }
        if params is not None:
            for parameter in params.named_children:
                name = parameter.child_by_field_name("name")
                parameter_text = _text(root.source, parameter)
                if name is not None and (
                    request_source_text("csharp", parameter_text)
                    or any(
                        is_framework_handler_parameter_source("csharp", parameter_text, framework)
                        for framework in frameworks
                    )
                ):
                    annotated.add(_text(root.source, name))
                if name is not None and _csharp_sensitive_request_source(parameter, root.source):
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
        root_origin_names = _csharp_tainted_names_at(
            root, set(), None, flow.effects(root, origin_model), preserve_conditional=True,
        )
        pending: list[tuple[_Function, frozenset[str], frozenset[str], frozenset[str], frozenset[str], frozenset[str], tuple[dict, ...]]] = [
            (root, frozenset(seeds), frozenset(seeds), frozenset(seeds), frozenset(root_origin_names), frozenset(sensitive_parameter_names), flow.returned_source_hops(root, flow_source_file))
        ]
        while pending and len(states_seen) < _MAX_FLOW_STATES:
            current, seed_names, html_seed_names, path_seed_names, origin_names, sensitive_seed_names, hops = pending.pop()
            fx = {name: flow.effects(current, model) for name, model in models.items()}
            state = (current.key, seed_names, html_seed_names, path_seed_names, origin_names, sensitive_seed_names, root.path, source_line)
            if state in states_seen:
                continue
            states_seen.add(state)
            cross_file = flow_source_file != root.path or current.path != root.path or any(hop["file"] != root.path for hop in hops)
            if cross_file or current.key == root.key:
                ldap_property_assignments = [
                    item for item in current.assignments
                    if item.type == "assignment_expression"
                    and re.search(r"\.\s*Filter\s*$", _text(current.source, item.child_by_field_name("left")), re.IGNORECASE)
                ]
                for sink in (*current.calls, *ldap_property_assignments):
                    cors_flow = _csharp_cors_reflection_sink(
                        current, sink, set(origin_names), fx["request_origin"],
                    )
                    tainted = _csharp_tainted_names_at(current, set(seed_names), sink.start_byte, fx["general"])
                    sensitive_names = _csharp_sensitive_names_at(
                        current, set(sensitive_seed_names), sink.start_byte, fx["sensitive"],
                    )
                    html_tainted = _csharp_html_tainted_names_at(current, set(html_seed_names), sink.start_byte, fx["html"])
                    with use_fx(fx["general"]):
                        sql_flow = (cross_file or current.key == root.key) and _csharp_is_sql_sink(current, sink, tainted)
                        ssrf_flow = cross_file and _csharp_is_ssrf_sink(current, sink, tainted)
                        command_flow = (cross_file or current.key == root.key) and _csharp_is_command_sink(
                            current, sink, tainted,
                        )
                    nosql_flow = (cross_file or current.key == root.key) and _csharp_is_nosql_sink(
                        current, sink, tainted, fx["general"],
                    )
                    ldap_flow = (cross_file or current.key == root.key) and _csharp_is_ldap_sink(
                        current, sink, tainted,
                    )
                    xpath_flow = (cross_file or current.key == root.key) and _csharp_is_xpath_sink(
                        current, sink, tainted,
                    )
                    path_tainted = _csharp_path_tainted_names_at(current, set(path_seed_names), sink.start_byte, fx["path"])
                    with use_fx(fx["path"]):
                        path_flow = (cross_file or current.key == root.key) and _csharp_is_path_sink(
                            current, sink, path_tainted,
                        )
                    with use_fx(fx["html"]):
                        xss_flow = cross_file and _csharp_is_xss_sink(current, sink, html_tainted)
                    redirect_flow = (cross_file or current.key == root.key) and _csharp_is_open_redirect_sink(
                        current, sink, tainted,
                    )
                    xxe_flow = cross_file and _csharp_is_xxe_sink(current, sink, tainted)
                    header_log_flow = _csharp_header_log_sink(current, sink, tainted) if cross_file else None
                    with use_fx(fx["sensitive"]):
                        sensitive_log_flow = _csharp_sensitive_log_sink(current, sink, sensitive_names)
                    if not sql_flow and not nosql_flow and not ldap_flow and not xpath_flow and not ssrf_flow and not command_flow and not path_flow and not xss_flow and not redirect_flow and not xxe_flow and not header_log_flow and not cors_flow and not sensitive_log_flow:
                        continue
                    line = sink.start_point[0] + 1
                    cors_args = _csharp_arguments(sink) if cors_flow else []
                    cors_value = cors_args[-1] if cors_args else None
                    if cors_value is not None and cors_value.named_children:
                        cors_value = cors_value.named_children[0]
                    candidate_source_file = current.path if cors_flow else flow_source_file
                    candidate_source_line = cors_value.start_point[0] + 1 if cors_value is not None else source_line
                    if sensitive_log_flow:
                        candidate_source_file = root.path
                        candidate_source_line = sensitive_source_line
                    rule_id = (
                        "csharp-graph-sensitive-data-in-logs" if sensitive_log_flow else
                        "csharp-graph-cors-origin-reflection" if cors_flow else
                        "csharp-graph-nosql-injection" if nosql_flow else
                        ("csharp-graph-cross-file-ldap-injection" if cross_file else "csharp-graph-route-ldap-injection") if ldap_flow else
                        ("csharp-graph-cross-file-xpath-injection" if cross_file else "csharp-graph-route-xpath-injection") if xpath_flow else
                        "csharp-graph-cross-file-ssrf" if ssrf_flow else
                        ("csharp-graph-cross-file-command-injection" if cross_file else "csharp-graph-route-command-injection") if command_flow else
                        ("csharp-graph-cross-file-path-traversal" if cross_file else "csharp-graph-route-path-traversal") if path_flow else
                        "csharp-graph-cross-file-reflected-xss" if xss_flow else
                        ("csharp-graph-cross-file-open-redirect" if cross_file else "csharp-graph-route-open-redirect") if redirect_flow else
                        "csharp-graph-cross-file-xxe" if xxe_flow else
                        "csharp-graph-cross-file-header-log-injection" if header_log_flow else
                        ("csharp-graph-cross-file-sql-injection" if cross_file else "csharp-graph-route-sql-injection")
                    )
                    identity = (current.path, line, root.path, source_line, rule_id)
                    if identity in seen:
                        continue
                    seen.add(identity)
                    guard = guard_annotation(
                        "csharp", flow, root, hops, current, sink,
                        set(tainted | sensitive_names | html_tainted | path_tainted), rule_id,
                    )
                    if redirect_flow and guard.get("status") == "proven":
                        # The shared path-sensitive guard model proves this exact
                        # redirect value local or allow-listed on every path to
                        # the sink. Preserve hints when that proof is unknown.
                        continue
                    findings.append({
                        "tool": "aletheore_graph", "rule_id": rule_id,
                        "rule_name": (
                            "Sensitive request data may reach a C# logger through Aletheore's resolved call graph"
                            if sensitive_log_flow else
                            "Request Origin may be reflected into Access-Control-Allow-Origin while credentials are enabled"
                            if cors_flow else
                            "Request-controlled JSON may reach a MongoDB query as a raw BSON filter"
                            if nosql_flow else
                            "Request input may reach a Directory Services LDAP filter through the native C# graph"
                            if ldap_flow else
                            "Request input may reach a typed .NET XPath expression through the native C# graph"
                            if xpath_flow else
                            "Request input may reach an outbound HTTP URL through a resolved cross-file call path"
                            if ssrf_flow else "Request input may reach shell execution through Aletheore's route-reachable call graph"
                            if command_flow else "Request input may reach a filesystem operation through the native C# graph"
                            if path_flow else "Request input may reach raw HTML output through a resolved cross-file call path"
                            if xss_flow else "Request input may reach an HTTP redirect destination through the native C# graph"
                            if redirect_flow else "Request input may reach an XML reader with external entities enabled through a resolved cross-file call path"
                            if xxe_flow else "Request input may reach a response header or logger through a resolved cross-file call path"
                            if header_log_flow else "Request input may reach dynamic SQL through Aletheore's native C# graph"
                        ),
                        "severity": "info", "type": "vulnerability", "category": "security",
                        "cwe": ["CWE-532" if sensitive_log_flow else "CWE-942" if cors_flow else "CWE-943" if nosql_flow else "CWE-90" if ldap_flow else "CWE-643" if xpath_flow else "CWE-918" if ssrf_flow else "CWE-78" if command_flow else "CWE-22" if path_flow else "CWE-79" if xss_flow else "CWE-601" if redirect_flow else "CWE-611" if xxe_flow else "CWE-113" if header_log_flow == "header" else "CWE-117" if header_log_flow else "CWE-89"],
                        "confidence": "LOW", "hint": True, "evidence_type": "internal_graph_taint_candidate",
                        "request_input_flow": True, "path": current.path, "line": line,
                        "column": sink.start_point[1] + 1,
                        "message": (
                            "Sensitive request data reaches a C# logger through Aletheore's resolved call graph; redact credentials and avoid logging request bodies."
                            if sensitive_log_flow else
                            "Request-derived Origin is reflected into Access-Control-Allow-Origin while Access-Control-Allow-Credentials is enabled; validate Origin against an explicit allowlist and return only an approved origin."
                            if cors_flow else
                            "Request-derived text is parsed as a raw BSON document and reaches a MongoDB collection query; use typed filters and bind values."
                            if nosql_flow else
                            "Request-derived C# input reaches an LDAP filter; keep the filter structure server-controlled and escape assertion values with a library-specific encoder."
                            if ldap_flow else
                            "Request-derived C# input reaches a .NET XPath expression; keep the expression fixed and use an API with bound values where available."
                            if xpath_flow else
                            "Request-derived C# input reaches an outbound HTTP URL through Aletheore's resolved cross-file call graph; validate the destination against an explicit allowlist."
                            if ssrf_flow else "Request-derived C# input reaches shell execution through Aletheore's route-reachable call graph; avoid shell interpreters or strictly validate command arguments."
                            if command_flow else "Request-derived C# input reaches a filesystem operation through Aletheore's native C# call graph; constrain it to an approved base directory."
                            if path_flow else "Request-derived C# input reaches raw HTML output through Aletheore's resolved cross-file call graph; preserve Razor encoding or encode for HTML before writing."
                            if xss_flow else "Request-derived C# input reaches an HTTP redirect destination through Aletheore's graph; use LocalRedirect for local-only destinations or validate external origins against an explicit allowlist."
                            if redirect_flow else "Request-derived C# XML reaches XmlReader with DTD parsing and an external resolver explicitly enabled; prohibit DTD processing or set XmlResolver to null."
                            if xxe_flow else "Request-derived C# input reaches a response header through Aletheore's resolved cross-file call graph; remove CR and LF before writing the header."
                            if header_log_flow == "header" else "Request-derived C# input reaches a logger through Aletheore's resolved cross-file call graph; remove CR and LF before logging and prefer structured fields."
                            if header_log_flow else "Request-derived C# input reaches dynamic SQL through Aletheore's native graph; use query parameters."
                        ),
                        "flow_source": {"file": candidate_source_file, "line": candidate_source_line},
                        "flow_hops": [] if cors_flow else list(hops),
                    })
                    findings[-1]["guard"] = guard
            for edge in outgoing.get(current.key, ()):
                target = unique.get((edge.callee_file, edge.callee))
                if target is None or target.line != edge.callee_line:
                    continue
                call = _csharp_edge_call(current, edge)
                if call is None:
                    continue
                tainted = _csharp_tainted_names_at(current, set(seed_names), call.start_byte, fx["general"])
                sensitive_names = _csharp_sensitive_names_at(
                    current, set(sensitive_seed_names), call.start_byte, fx["sensitive"],
                )
                html_tainted = _csharp_html_tainted_names_at(current, set(html_seed_names), call.start_byte, fx["html"])
                path_tainted = _csharp_path_tainted_names_at(current, set(path_seed_names), call.start_byte, fx["path"])
                origin_tainted = _csharp_tainted_names_at(
                    current, set(origin_names), call.start_byte, fx["request_origin"], preserve_conditional=True,
                )
                transferred = flow.transfer(current, call, target, tainted, models["general"])
                sensitive_transferred = flow.transfer(
                    current, call, target, sensitive_names, models["sensitive"],
                )
                html_transferred = flow.transfer(current, call, target, html_tainted, models["html"])
                path_transferred = flow.transfer(current, call, target, path_tainted, models["path"])
                origin_transferred = flow.transfer(current, call, target, origin_tainted, origin_model)
                if transferred or html_transferred or path_transferred or origin_transferred or sensitive_transferred:
                    pending.append((target, frozenset(transferred), frozenset(html_transferred), frozenset(path_transferred), frozenset(origin_transferred), frozenset(sensitive_transferred), (*hops, {"file": current.path, "line": edge.line, "callee": edge.callee})))
        if len(states_seen) >= _MAX_FLOW_STATES:
            skipped.append({"reason": f"C# graph-taint pass reached its {_MAX_FLOW_STATES}-state limit"})
            break
    return findings, skipped

