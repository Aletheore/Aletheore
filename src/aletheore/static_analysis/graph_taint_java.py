"""Bounded Aletheore-native Java cross-file security taint candidates."""

from __future__ import annotations

import ast as python_ast
import re
from pathlib import Path

from tree_sitter import Parser

from aletheore.call_edges.model import CallEdge, CallGraph
from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import JAVA_LANGUAGE, _iter_source_files
from aletheore.static_analysis.graph_taint import (
    trusted_call_edges,
    _taint_binding_name,
    _Function,
    _MAX_AST_NODES_PER_FILE,
    _MAX_CALL_EDGES,
    _MAX_FLOW_STATES,
    _MAX_PYTHON_FILES,
    _redos_pattern_is_dangerous,
    _SQL_LITERAL,
    _contains_identifier_base,
    _route_parameter_names, _route_endpoint_index,
    _route_functions,
    _text,
    _walk,
)
from aletheore.static_analysis.graph_guard_facts import attach_inferred, guard_annotation
from aletheore.static_analysis.graph_taint_flow import (
    Binding, ClassModel, Flow, LanguageAdapter, fx_contains, fx_event, fx_flows, fx_steps, make_base_of, make_path_of, use_fx, type_name, constructor_suffix, pick_constructor,
)
from aletheore.static_analysis.graph_taint_models import (
    is_framework_handler_parameter_source, is_header_log_sanitizer, is_html_sanitizer, is_ldap_filter_sanitizer,
    is_numeric_sanitizer, is_path_containment_guard, is_sensitive_request_source, request_source_text,
)
from aletheore.static_analysis.java_constant_branch import (
    finding_uses_only_proven_dead_java_input,
    proven_dead_java_assignment_offsets,
)

_contains_identifier = fx_contains(_contains_identifier_base)
_JAVA_FUNCTIONS = {"method_declaration", "constructor_declaration"}
_JAVA_SCOPE_BOUNDARIES = _JAVA_FUNCTIONS | {"lambda_expression", "class_body"}
_JAVA_SQL_SINKS = {
    "execute", "executeQuery", "executeUpdate", "executeLargeUpdate", "addBatch", "prepareStatement",
    "prepareCall", "createQuery", "createNativeQuery", "query", "queryForObject", "queryForList",
    "queryForMap", "queryForRowSet", "queryForLong", "queryForInt", "update", "batchUpdate",
}
_JAVA_PATH_OPEN_CONSTRUCTORS = {
    "fileinputstream", "fileoutputstream", "filereader", "filewriter", "randomaccessfile",
    "zipfile", "jarfile",
}
_JAVA_FILE_PATH_METHODS = {
    "exists", "isfile", "isdirectory", "canread", "canwrite", "delete", "deleteonexit",
    "createnewfile", "mkdir", "mkdirs", "length", "list", "listfiles", "renameto",
}
_JAVA_NOSQL_QUERY_METHODS = {
    "find", "findone", "countdocuments", "distinct", "updateone", "updatemany", "updatefirst",
    "updatemulti", "replaceone", "upsert", "remove", "deleteone", "deletemany", "aggregate",
    "findandmodify", "findandremove", "findoneandupdate", "findoneandreplace", "findoneanddelete",
}
_JAVA_LOG_METHODS = {"trace", "debug", "info", "warn", "warning", "error", "severe", "fine", "finer", "finest", "config", "log", "logp"}


def _walk_java_scope(node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        if current is not node and current.type in _JAVA_SCOPE_BOUNDARIES:
            continue
        stack.extend(reversed(current.named_children))


def _java_name(node, source: bytes) -> str:
    name = node.child_by_field_name("name")
    return _text(source, name)


def _java_qualified_name(node, source: bytes) -> str:
    parts = [_java_name(node, source)]
    current = node.parent
    while current is not None:
        if current.type in {"class_declaration", "interface_declaration", "enum_declaration", "record_declaration"}:
            name = current.child_by_field_name("name")
            if name is not None:
                parts.append(_text(source, name))
        current = current.parent
    return ".".join(reversed([part for part in parts if part]))


def _java_parameters(node, source: bytes) -> tuple[str, ...]:
    params = node.child_by_field_name("parameters")
    result = []
    if params is None:
        return ()
    for parameter in params.named_children:
        name = parameter.child_by_field_name("name")
        if name is not None and name.type == "identifier":
            result.append(_text(source, name))
    return tuple(result)


def _java_functions_and_classes(repo_path: Path):
    """Index Java functions plus a class index used to resolve client types."""
    indexed: dict[tuple[str, str], list[_Function]] = {}
    class_index: dict[str, list[dict[str, object]]] = {}
    skipped: list[dict] = []
    parser = Parser(JAVA_LANGUAGE)
    files_seen = 0
    for path in _iter_source_files(repo_path):
        if path.suffix != ".java" or path.name in {"module-info.java", "package-info.java"}:
            continue
        files_seen += 1
        relative = path.relative_to(repo_path).as_posix()
        if files_seen > _MAX_PYTHON_FILES:
            skipped.append({"reason": f"Java graph-taint pass reached its {_MAX_PYTHON_FILES}-file limit"})
            break
        source = read_bytes_or_none(path)
        if source is None:
            skipped.append({"path": relative, "reason": "Java file was unreadable"})
            continue
        tree = parser.parse(source)
        if tree.root_node.has_error:
            skipped.append({"path": relative, "reason": "Java file did not parse cleanly for graph-taint analysis"})
            continue
        if sum(1 for _ in _walk(tree.root_node)) > _MAX_AST_NODES_PER_FILE:
            skipped.append({"path": relative, "reason": f"Java AST exceeded its {_MAX_AST_NODES_PER_FILE}-node graph-taint limit"})
            continue
        for node in _walk(tree.root_node):
            if node.type in {"class_declaration", "interface_declaration", "enum_declaration", "record_declaration"}:
                class_name_node = node.child_by_field_name("name")
                body = node.child_by_field_name("body")
                if class_name_node is not None and body is not None:
                    superclass = node.child_by_field_name("superclass")
                    superclass_name = (
                        _text(source, superclass.named_children[-1]).rsplit(".", 1)[-1]
                        if superclass is not None and superclass.named_children else None
                    )
                    interfaces_node = node.child_by_field_name("interfaces") or node.child_by_field_name("extends_interfaces")
                    interfaces = []
                    if interfaces_node is not None:
                        for type_list in interfaces_node.named_children:
                            for interface_type in type_list.named_children:
                                interfaces.append(_text(source, interface_type).split("<", 1)[0].rsplit(".", 1)[-1])
                    fields: dict[str, tuple[str, bool]] = {}
                    field_initializers: dict[str, str] = {}
                    for declaration in body.named_children:
                        if declaration.type != "field_declaration":
                            continue
                        declared_type = declaration.child_by_field_name("type")
                        type_text = _text(source, declared_type).rsplit(".", 1)[-1] if declared_type is not None else ""
                        declaration_text = _text(source, declaration).split(";", 1)[0]
                        is_private = bool(re.search(r"\bprivate\b", declaration_text))
                        is_final = bool(re.search(r"\bfinal\b", declaration_text))
                        for variable in _walk(declaration):
                            if variable.type != "variable_declarator":
                                continue
                            field_name = variable.child_by_field_name("name")
                            if field_name is not None:
                                field_name_text = _text(source, field_name)
                                fields[field_name_text] = (type_text, is_private)
                                initializer = variable.child_by_field_name("value")
                                if is_final and initializer is not None and initializer.type == "object_creation_expression":
                                    initializer_type = initializer.child_by_field_name("type")
                                    if initializer_type is not None:
                                        field_initializers[field_name_text] = (
                                            _text(source, initializer_type).split("<", 1)[0].rsplit(".", 1)[-1]
                                        )
                    class_index.setdefault(_text(source, class_name_node), []).append({
                        "kind": node.type,
                        "superclass": superclass_name,
                        "interfaces": interfaces,
                        "fields": fields,
                        "field_initializers": field_initializers,
                    })
            if node.type not in _JAVA_FUNCTIONS:
                continue
            body = node.child_by_field_name("body")
            scoped = tuple(_walk_java_scope(body)) if body is not None else ()
            qualified = _java_qualified_name(node, source)
            if node.type == "constructor_declaration":
                qualified += constructor_suffix(_java_parameter_types(node, source))
            fn = _Function(
                relative, qualified, node.start_point[0] + 1,
                node, source, _java_parameters(node, source),
                tuple(sorted((item for item in scoped if item.type in {"local_variable_declaration", "assignment_expression", "expression_statement"}), key=lambda item: item.start_byte)),
                tuple(sorted((item for item in scoped if item.type in {"method_invocation", "object_creation_expression"}), key=lambda item: item.start_byte)),
            )
            indexed.setdefault(fn.key, []).append(fn)
    return indexed, skipped, class_index


def _java_functions(repo_path: Path):
    """(functions, skipped) in the shape every language loader shares."""
    indexed, skipped, _class_index = _java_functions_and_classes(repo_path)
    return indexed, skipped


def _java_is_source(node, source: bytes) -> bool:
    return request_source_text("java", _text(source, node))


def _java_is_sanitized(node, source: bytes) -> bool:
    if node.type != "method_invocation":
        return False
    name = _java_name(node, source)
    obj = node.child_by_field_name("object")
    owner = _text(source, obj)
    return is_numeric_sanitizer("java", name, owner)


def _java_is_jdk_http_request_builder_factory(node, source: bytes) -> bool:
    if node is None or node.type != "method_invocation" or _java_call_name(node, source) != "newBuilder":
        return False
    receiver = node.child_by_field_name("object")
    receiver_text = _text(source, receiver).strip() if receiver is not None else ""
    if receiver_text == "java.net.http.HttpRequest":
        return True
    return receiver_text == "HttpRequest" and re.search(
        r"(?m)^\s*import\s+java\.net\.http\.HttpRequest\s*;",
        source.decode("utf-8", errors="replace"),
    ) is not None


def _java_track_http_request_builder_uri(
    call, source: bytes, builders: set[str], tainted: set[str],
) -> bool:
    if _java_call_name(call, source) != "uri":
        return False
    receiver = call.child_by_field_name("object")
    if receiver is None or receiver.type != "identifier":
        return False
    receiver_name = _text(source, receiver)
    if receiver_name not in builders:
        return False
    arguments = _java_arguments(call, source)
    if arguments and (
        _java_is_source(arguments[0], source)
        or _contains_identifier(arguments[0], source, tainted)
    ):
        tainted.add(receiver_name)
    elif arguments:
        # HttpRequest.Builder.uri replaces the builder's current URI. A later
        # fixed value therefore removes the earlier request-derived value.
        tainted.discard(receiver_name)
    return True


def _java_is_html_sanitized(node, source: bytes) -> bool:
    if node.type != "method_invocation":
        return False
    name = _java_name(node, source)
    owner = _text(source, node.child_by_field_name("object"))
    return is_html_sanitizer("java", f"{owner}.{name}" if owner else name)


def _java_arguments(node, source: bytes) -> list:
    arguments = node.child_by_field_name("arguments")
    return list(arguments.named_children) if arguments is not None else []


def _java_header_log_sanitized(node, source: bytes) -> bool:
    controls: set[str] = set()
    current = node
    while current.type == "method_invocation":
        owner = current.child_by_field_name("object")
        args = _java_arguments(current, source)
        if owner is None or _java_call_name(current, source).casefold() not in {"replace", "replaceall"} or len(args) != 2:
            return False
        if not is_header_log_sanitizer("java", _java_call_name(current, source)):
            return False
        try:
            control = python_ast.literal_eval(_text(source, args[0]))
            replacement = python_ast.literal_eval(_text(source, args[1]))
        except (RecursionError, SyntaxError, ValueError):
            return False
        if control not in {"\\r", "\\n", "\r", "\n", "[\\r\\n]"} or not isinstance(replacement, str):
            return False
        if any(character in replacement for character in ("\\r", "\\n", "\r", "\n")):
            return False
        controls.add(control)
        current = owner
    return controls in ({"\\r", "\\n"}, {"\r", "\n"}, {"[\\r\\n]"})


def _java_header_log_sink(function: _Function, call, tainted: set[str]) -> str | None:
    qualified = _text(function.source, call.child_by_field_name("object"))
    method = _java_call_name(call, function.source).casefold()
    args = _java_arguments(call, function.source)
    receiver = qualified.casefold()
    is_logger = bool(re.search(r"(?:^|\.)(?:logger|logging|log)$", receiver)) or receiver.endswith("java.util.logging.logger")
    if method in _JAVA_LOG_METHODS and is_logger and args:
        offset = 3 if method == "logp" and len(args) > 3 else 1 if method == "log" and len(args) > 1 else 0
        values = args[offset:]
        return "log" if any(
            not _java_header_log_sanitized(value, function.source)
            and (_java_is_source(value, function.source) or _contains_identifier(value, function.source, tainted))
            for value in values
        ) else None
    if method not in {"setheader", "addheader", "set", "add"} or len(args) < 2:
        return None
    if not (receiver.endswith(".headers") or receiver.endswith("response") or receiver.endswith("httpservletresponse")):
        return None
    value = args[-1]
    return "header" if (
        not _java_header_log_sanitized(value, function.source)
        and (_java_is_source(value, function.source) or _contains_identifier(value, function.source, tainted))
    ) else None


def _java_sensitive_request_source(node, source: bytes) -> bool:
    return is_sensitive_request_source("java", _text(source, node))


def _java_sensitive_names_at(
    function: _Function, seeds: set[str], before_byte: int | None = None, fx=None,
) -> set[str]:
    """Track request fields with sensitive names and full request bodies."""
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        items = [assignment] if assignment.type == "assignment_expression" else [
            item for item in _walk(assignment) if item.type == "variable_declarator"
        ]
        for item in items:
            left = item.child_by_field_name("left") if item.type == "assignment_expression" else item.child_by_field_name("name")
            right = item.child_by_field_name("right") if item.type == "assignment_expression" else item.child_by_field_name("value")
            name = _taint_binding_name(left, function.source) if left is not None else None
            if name is None or right is None:
                continue
            if fx_flows(
                fx, right, function.source, names,
                _java_sensitive_request_source, _contains_identifier,
            ):
                names.add(name)
            else:
                names.discard(name)
    return names


def _java_sensitive_log_sink(function: _Function, call, names: set[str]) -> bool:
    if call.type != "method_invocation":
        return False
    receiver = _text(function.source, call.child_by_field_name("object")).casefold()
    method = _java_call_name(call, function.source).casefold()
    if method not in _JAVA_LOG_METHODS or not (
        re.search(r"(?:^|\.)(?:logger|logging|log)$", receiver)
        or receiver.endswith("java.util.logging.logger")
    ):
        return False
    args = _java_arguments(call, function.source)
    offset = 3 if method == "logp" and len(args) > 3 else 1 if method == "log" and len(args) > 1 else 0
    return any(
        _java_sensitive_request_source(value, function.source)
        or _contains_identifier(value, function.source, names)
        for value in args[offset:]
    )


_JAVA_ORIGIN_SOURCE = re.compile(
    r"\b(?:request|req)\s*\.\s*(?:getHeader\s*\(\s*['\"]Origin['\"]\s*\)|headers\s*\.\s*get\s*\(\s*['\"]Origin['\"]\s*\))",
    re.IGNORECASE,
)


def _java_is_origin_source(node, source: bytes) -> bool:
    return bool(_JAVA_ORIGIN_SOURCE.search(_text(source, node)))


def _java_cors_reflection_sink(function: _Function, call, origin_names: set[str], origin_fx=None) -> bool:
    """Match request Origin aliases and credentials on one response."""
    if call.type != "method_invocation":
        return False
    receiver_node = call.child_by_field_name("object")
    if receiver_node is None:
        return False
    receiver = _text(function.source, receiver_node).replace(" ", "").casefold()
    if not re.search(r"(?:^|\.)(?:response|resp|httpservletresponse|headers)$", receiver):
        return False
    method = _java_call_name(call, function.source).casefold()
    args = _java_arguments(call, function.source)
    if method not in {"setheader", "addheader", "set", "add"} or len(args) < 2:
        return False
    try:
        header_name = python_ast.literal_eval(_text(function.source, args[0]))
    except (RecursionError, SyntaxError, ValueError):
        return False
    if not isinstance(header_name, str) or header_name.casefold() != "access-control-allow-origin":
        return False
    if not _java_is_origin_source(args[-1], function.source) and not _contains_identifier_base(
        args[-1], function.source, origin_names,
    ) and not (origin_fx is not None and origin_fx.flows(args[-1], origin_names)):
        return False
    for other in function.calls:
        if other == call or other.type != "method_invocation":
            continue
        other_receiver = other.child_by_field_name("object")
        if other_receiver is None or _text(function.source, other_receiver).replace(" ", "").casefold() != receiver:
            continue
        other_method = _java_call_name(other, function.source).casefold()
        other_args = _java_arguments(other, function.source)
        if other_method not in {"setheader", "addheader", "set", "add"} or len(other_args) < 2:
            continue
        try:
            other_name = python_ast.literal_eval(_text(function.source, other_args[0]))
        except (RecursionError, SyntaxError, ValueError):
            continue
        credential_text = _text(function.source, other_args[-1]).strip()
        try:
            credential_value = python_ast.literal_eval(credential_text)
        except (RecursionError, SyntaxError, ValueError):
            credential_value = None
        if (
            isinstance(other_name, str)
            and other_name.casefold() == "access-control-allow-credentials"
            and (
                credential_text.casefold() == "true"
                or credential_value is True
                or isinstance(credential_value, str) and credential_value.casefold() == "true"
            )
        ):
            return True
    return False


def _java_call_name(node, source: bytes) -> str:
    return _java_name(node, source)


def _java_flows(fx, node, source: bytes, names: set[str]) -> bool:
    if node is not None and node.type == "method_invocation" and _java_call_name(node, source) == "nextElement":
        receiver = node.child_by_field_name("object")
        if receiver is not None and (
            _java_is_source(receiver, source) or _contains_identifier_base(receiver, source, names)
        ):
            return True
    if fx is None:
        return _java_is_source(node, source) or _contains_identifier_base(node, source, names)
    return fx.flows(node, names)


def _java_compound(assignment, source: bytes) -> bool:
    """True for ``x += y`` style updates, which can only add taint to ``x``."""
    if assignment.type != "assignment_expression":
        return False
    operator = assignment.child_by_field_name("operator")
    return operator is not None and _text(source, operator) != "="


def _java_collection_kind(type_text: str) -> str | None:
    name = type_text.split("<", 1)[0].rsplit(".", 1)[-1]
    if name in {"Map", "HashMap", "LinkedHashMap", "TreeMap", "ConcurrentHashMap", "Hashtable"}:
        return "map"
    if name in {"List", "ArrayList", "LinkedList", "Vector", "Deque", "ArrayDeque"}:
        return "list"
    return None


def _java_if_assignment_may_preserve_taint(node, target: str, source: bytes, tainted: set[str], fx) -> bool:
    """Whether an if assignment has a sibling path that keeps the target tainted.

    A common request pattern is ``value = request.getParameter(...); if
    (value == null) value = \"\";``. Treating the fallback as a strong update
    erases the tainted value on the path where the condition is false. Keep
    the old taint when the sibling branch can skip the assignment or assigns
    a tainted expression. If every sibling path definitely assigns a clean
    expression, the ordinary strong update can clear taint.
    """
    current = node
    while current is not None and current.type not in _JAVA_FUNCTIONS:
        if current.type == "if_statement":
            consequence = current.child_by_field_name("consequence")
            alternative = current.child_by_field_name("alternative")
            if consequence is not None:
                if consequence.start_byte <= node.start_byte < consequence.end_byte:
                    other = alternative
                elif alternative is not None and alternative.start_byte <= node.start_byte < alternative.end_byte:
                    other = consequence
                else:
                    current = current.parent
                    continue
                if other is None:
                    return True
                matches = []
                for candidate in _walk(other):
                    if candidate.type == "assignment_expression":
                        left = candidate.child_by_field_name("left")
                        right = candidate.child_by_field_name("right")
                    elif candidate.type == "variable_declarator":
                        left = candidate.child_by_field_name("name")
                        right = candidate.child_by_field_name("value")
                    else:
                        continue
                    if left is not None and right is not None and _text(source, left) == target:
                        matches.append(right)
                if not _java_branch_definitely_assigns(other, target, source):
                    return True
                return any(_java_flows(fx, value, source, tainted) for value in matches)
        current = current.parent
    return False


def _java_branch_definitely_assigns(node, target: str, source: bytes) -> bool:
    """Whether a straight-line branch assigns ``target`` on every path."""
    if node.type == "assignment_expression":
        left = node.child_by_field_name("left")
        return left is not None and _text(source, left) == target
    if node.type == "variable_declarator":
        name = node.child_by_field_name("name")
        return name is not None and _text(source, name) == target
    if node.type == "if_statement":
        consequence = node.child_by_field_name("consequence")
        alternative = node.child_by_field_name("alternative")
        return (
            consequence is not None and alternative is not None
            and _java_branch_definitely_assigns(consequence, target, source)
            and _java_branch_definitely_assigns(alternative, target, source)
        )
    if node.type in {"while_statement", "for_statement", "enhanced_for_statement", "do_statement", "try_statement", "switch_expression", "switch_statement"}:
        return False
    return any(_java_branch_definitely_assigns(child, target, source) for child in node.named_children)


def _java_standard_collection_kind(type_text: str, source: bytes) -> str | None:
    """Return a collection kind only when the constructed type is java.util.

    A user collection can override ``get`` or mutation methods, so the local
    constant-key/index model is sound only for the standard implementations.
    Resolve simple names through explicit or wildcard java.util imports.
    """
    raw = type_text.split("<", 1)[0].strip()
    simple = raw.rsplit(".", 1)[-1]
    if raw.startswith("java.util."):
        return _java_collection_kind(raw)
    imports = source.decode("utf-8", errors="replace")
    explicit_import = re.search(rf"(?m)^\s*import\s+([\w.]+\.{re.escape(simple)})\s*;", imports)
    explicitly_imported = explicit_import is not None and explicit_import.group(1) == f"java.util.{simple}"
    wildcard_imported = re.search(r"(?m)^\s*import\s+java\.util\.\*\s*;", imports)
    if explicitly_imported or (wildcard_imported and explicit_import is None):
        return _java_collection_kind(simple)
    return None


def _java_int_literal(node, source: bytes) -> int | None:
    if node.type != "decimal_integer_literal":
        return None
    raw = _text(source, node).replace("_", "").removesuffix("L").removesuffix("l")
    try:
        return int(raw, 0)
    except ValueError:
        return None


def _java_constant_key(node, source: bytes) -> str | None:
    if node.type != "string_literal":
        return None
    raw = _text(source, node)
    return raw[1:-1] if len(raw) >= 2 else None


def _java_collection_lookup(node, source: bytes, kinds: dict[str, str], maps: dict[str, dict[str, bool]], lists: dict[str, list[bool]]) -> bool | None:
    """Resolve a constant-key lookup only for a locally constructed collection."""
    current = node
    while current.type in {"cast_expression", "parenthesized_expression"} and current.named_children:
        current = current.named_children[-1]
    if current.type != "method_invocation" or _java_name(current, source) != "get":
        return None
    receiver = current.child_by_field_name("object")
    path = _java_path(receiver, source) if receiver is not None else None
    if path is None or path not in kinds:
        return None
    arguments = _java_arguments(current, source)
    if len(arguments) != 1:
        return None
    if kinds[path] == "map" and path in maps:
        key = _java_constant_key(arguments[0], source)
        if key is not None:
            return maps[path].get(key, False)
    if kinds[path] == "list" and path in lists:
        index = _java_int_literal(arguments[0], source)
        if index is not None and 0 <= index < len(lists[path]):
            return lists[path][index]
    return None


def _java_references_collection(node, source: bytes, path: str) -> bool:
    """True when ``path`` appears other than as the receiver of a method call.

    A read such as ``list.get(0)`` is already reconciled by the collection call
    handling, so only an alias, an argument or another bare use loses tracking.
    """
    for current in _walk(node):
        if current.type != "identifier" or _text(source, current) != path:
            continue
        parent = current.parent
        if parent is not None and parent.type == "method_invocation" and parent.child_by_field_name("object") == current:
            continue
        return True
    return False


# Calls that read a collection without changing what it holds. Views such as
# iterator() or keySet() are left out because they can remove elements.
_JAVA_COLLECTION_READS = frozenset({"size", "isEmpty", "toString", "equals", "hashCode", "stream", "forEach"})
_JAVA_MAP_READS = _JAVA_COLLECTION_READS | {"get", "getOrDefault", "containsKey", "containsValue"}
_JAVA_LIST_READS = _JAVA_COLLECTION_READS | {"get", "contains", "containsAll", "indexOf", "lastIndexOf"}


def _java_reconcile_collection_call(
    path: str | None,
    call_name: str,
    arguments: list,
    source: bytes,
    kinds: dict[str, str],
    maps: dict[str, dict[str, bool]],
    lists: dict[str, list[bool]],
) -> None:
    """Empty or stop tracking collections that a call changes in an unmodelled way.

    ``clear()`` leaves the collection empty. Any other call that is not a modelled
    read or mutator, and any call that receives the collection as an argument,
    makes its contents unknown.
    """
    for collection_path, kind in list(kinds.items()):
        allowed = (
            _JAVA_MAP_READS | {"put"}
            if kind == "map" else
            _JAVA_LIST_READS | {"add", "remove", "set"}
        )
        referenced = any(_contains_identifier(arg, source, {collection_path}) for arg in arguments)
        if referenced and (path != collection_path or call_name not in allowed):
            maps.pop(collection_path, None)
            lists.pop(collection_path, None)
        elif path == collection_path and call_name == "clear" and not arguments:
            if kind == "map":
                maps[collection_path] = {}
            else:
                lists[collection_path] = []
        elif path == collection_path and call_name not in allowed:
            maps.pop(collection_path, None)
            lists.pop(collection_path, None)


def _java_callback_may_change_collection(callback, source: bytes, path: str, kind: str) -> bool:
    """True when a callback uses ``path`` other than through a read-only call.

    ``list.forEach(x -> list.size())`` only reads the list, so its contents stay
    known. A mutator, a bare use or a method reference to a mutator can change it.
    """
    reads = _JAVA_MAP_READS if kind == "map" else _JAVA_LIST_READS
    for current in _walk(callback):
        if current.type != "identifier" or _text(source, current) != path:
            continue
        parent = current.parent
        method = None
        if parent is not None and parent.type == "method_invocation" and parent.child_by_field_name("object") == current:
            method = parent.child_by_field_name("name")
        elif parent is not None and parent.type == "method_reference" and parent.named_children[0] == current:
            method = parent.named_children[-1]
        if method is None or _text(source, method) not in reads:
            return True
    return False


def _java_callback_may_taint_collection(fx, callback, source: bytes, path: str, kind: str, tainted: set[str]) -> bool:
    """True when taint inside a callback can reach ``path``.

    Only the arguments of a mutator called on the collection count, so
    ``list.forEach(x -> { log(value); list.add("safe"); })`` leaves the list
    clean. A local declaration, an assignment or a bare use of the collection
    inside the callback is not followed, so the whole callback is checked then.
    """
    reads = _JAVA_MAP_READS if kind == "map" else _JAVA_LIST_READS
    if any(node.type in {"local_variable_declaration", "assignment_expression"} for node in _walk(callback)):
        return _java_flows(fx, callback, source, tainted)
    for current in _walk(callback):
        if current.type != "identifier" or _text(source, current) != path:
            continue
        parent = current.parent
        if parent is not None and parent.type == "method_reference" and parent.named_children[0] == current:
            continue  # Its elements come from the call's receiver or arguments.
        if parent is None or parent.type != "method_invocation" or parent.child_by_field_name("object") != current:
            return _java_flows(fx, callback, source, tainted)
        if _text(source, parent.child_by_field_name("name")) in reads:
            continue
        if any(_java_flows(fx, argument, source, tainted) for argument in _java_arguments(parent, source)):
            return True
    return False


def _java_callback_touches_collections(
    fx,
    receiver,
    arguments: list,
    source: bytes,
    kinds: dict[str, str],
    maps: dict[str, dict[str, bool]],
    lists: dict[str, list[bool]],
    tainted: set[str],
) -> None:
    """Stop tracking a collection that a lambda or method reference argument uses.

    A callback such as ``list.forEach(x -> list.add(value))`` can change the
    collection while the call runs, and its body is not walked in order, so the
    contents become unknown. When the receiver or another argument that feeds the
    callback can carry taint, or a mutator inside it is handed taint, the
    collection name is tainted so that later reads stay reported.
    """
    callbacks = {"lambda_expression", "method_reference"}
    elements_flow = (receiver is not None and _java_flows(fx, receiver, source, tainted)) or any(
        argument.type not in callbacks and _java_flows(fx, argument, source, tainted) for argument in arguments
    )
    for argument in arguments:
        for node in _walk(argument):
            if node.type not in callbacks:
                continue
            for collection_path, kind in list(kinds.items()):
                if not _java_callback_may_change_collection(node, source, collection_path, kind):
                    continue
                maps.pop(collection_path, None)
                lists.pop(collection_path, None)
                if elements_flow or _java_callback_may_taint_collection(fx, node, source, collection_path, kind, tainted):
                    tainted.add(collection_path)


def _java_reset_reassigned_collection(
    assignment,
    source: bytes,
    kinds: dict[str, str],
    maps: dict[str, dict[str, bool]],
    lists: dict[str, list[bool]],
) -> None:
    """Give a tracked collection fresh contents when it is reassigned."""
    left = assignment.child_by_field_name("left")
    right = assignment.child_by_field_name("right")
    if left is None or right is None:
        return
    name = _text(source, left)
    kind = kinds.get(name)
    if kind is None:
        return
    maps.pop(name, None)
    lists.pop(name, None)
    if (
        right.type == "object_creation_expression"
        and not _java_compound(assignment, source)
        and all(_java_int_literal(argument, source) is not None for argument in _java_arguments(right, source))
    ):
        created_type = right.child_by_field_name("type")
        if created_type is None or _java_standard_collection_kind(_text(source, created_type), source) != kind:
            return
        if kind == "map":
            maps[name] = {}
        else:
            lists[name] = []


def _java_tainted_names_at(
    function: _Function,
    seeds: set[str],
    before_byte: int | None = None,
    fx=None,
    collection_results: dict[int, tuple[str, bool]] | None = None,
) -> set[str]:
    tainted = set(seeds)
    proven_dead_assignments = proven_dead_java_assignment_offsets(function.source)
    kinds: dict[str, str] = {}
    maps: dict[str, dict[str, bool]] = {}
    lists: dict[str, list[bool]] = {}
    request_builders: set[str] = set()
    collection_calls_seen: set[int] = set()
    calls_at: dict[int, list] = {}
    for call in function.calls:
        calls_at.setdefault(call.start_byte, []).append(call)
    for declaration in fx_steps(function, fx):
        if before_byte is not None and declaration.start_byte >= before_byte:
            break
        if declaration.start_byte in proven_dead_assignments:
            continue
        if not hasattr(declaration, "type"):
            calls = calls_at.get(declaration.start_byte, ())
            for call in calls:
                call_name = _java_name(call, function.source)
                receiver = call.child_by_field_name("object")
                path = _java_path(receiver, function.source) if receiver is not None else None
                arguments = _java_arguments(call, function.source)
                if _java_track_http_request_builder_uri(call, function.source, request_builders, tainted):
                    continue
                _java_reconcile_collection_call(path, call_name, arguments, function.source, kinds, maps, lists)
                _java_callback_touches_collections(fx, receiver, arguments, function.source, kinds, maps, lists, tainted)
                if path in maps and call_name == "put" and len(arguments) >= 2:
                    collection_calls_seen.add(call.start_byte)
                    key = _java_constant_key(arguments[0], function.source)
                    if key is None:
                        maps.pop(path, None)
                    else:
                        maps[path][key] = _java_flows(fx, arguments[1], function.source, tainted)
                    continue
                if path in maps:
                    collection_calls_seen.add(call.start_byte)
                    if call_name == "clear":
                        maps[path] = {}
                    elif call_name not in _JAVA_MAP_READS:
                        maps.pop(path, None)
                    continue
                if path in lists:
                    collection_calls_seen.add(call.start_byte)
                    items = lists[path]
                    if call_name == "clear":
                        lists[path] = []
                    elif call_name == "add" and len(arguments) == 1:
                        items.append(_java_flows(fx, arguments[0], function.source, tainted))
                    elif call_name in {"add", "set"} and len(arguments) == 2:
                        index = _java_int_literal(arguments[0], function.source)
                        if index is None or index < 0 or index > len(items) or (call_name == "set" and index >= len(items)):
                            lists.pop(path, None)
                        else:
                            value_is_tainted = _java_flows(fx, arguments[1], function.source, tainted)
                            if call_name == "add":
                                items.insert(index, value_is_tainted)
                            else:
                                items[index] = value_is_tainted
                    elif call_name == "remove" and len(arguments) == 1:
                        index = _java_int_literal(arguments[0], function.source)
                        if index is None or index < 0 or index >= len(items):
                            lists.pop(path, None)
                        else:
                            items.pop(index)
                    elif call_name not in _JAVA_LIST_READS:
                        lists.pop(path, None)
                    continue
            fx_event(declaration, tainted, fx)
            continue
        if getattr(declaration, "type", None) == "local_variable_declaration":
            for item in _walk(declaration):
                if item.type != "variable_declarator":
                    continue
                name_node = item.child_by_field_name("name")
                value = item.child_by_field_name("value")
                if name_node is None:
                    continue
                name = _text(function.source, name_node)
                if _java_is_jdk_http_request_builder_factory(value, function.source):
                    request_builders.add(name)
                    tainted.discard(name)
                else:
                    request_builders.discard(name)
            type_node = declaration.child_by_field_name("type")
            kind = _java_collection_kind(_text(function.source, type_node)) if type_node is not None else None
            if kind is not None:
                for item in _walk(declaration):
                    if item.type != "variable_declarator":
                        continue
                    value = item.child_by_field_name("value")
                    if value is None or value.type != "object_creation_expression":
                        continue
                    created_type = value.child_by_field_name("type")
                    if created_type is None or _java_standard_collection_kind(_text(function.source, created_type), function.source) != kind:
                        continue
                    name = _text(function.source, item.child_by_field_name("name"))
                    kinds[name] = kind
                    if kind == "map":
                        maps[name] = {}
                    else:
                        lists[name] = []
        if getattr(declaration, "type", None) == "assignment_expression":
            left = declaration.child_by_field_name("left")
            right = declaration.child_by_field_name("right")
            name = _text(function.source, left) if left is not None and left.type == "identifier" else None
            if name is not None and name in request_builders:
                if _java_is_jdk_http_request_builder_factory(right, function.source):
                    tainted.discard(name)
                else:
                    request_builders.discard(name)
            _java_reset_reassigned_collection(declaration, function.source, kinds, maps, lists)
        calls = [
            call for start, matching in calls_at.items()
            if start == declaration.start_byte or (
                declaration.start_byte <= start < getattr(declaration, "end_byte", declaration.start_byte)
            )
            for call in matching
        ]
        handled_collection_call = False
        for call in calls:
            if call.start_byte in collection_calls_seen:
                continue
            call_name = _java_name(call, function.source)
            receiver = call.child_by_field_name("object")
            path = _java_path(receiver, function.source) if receiver is not None else None
            arguments = _java_arguments(call, function.source)
            if _java_track_http_request_builder_uri(call, function.source, request_builders, tainted):
                continue
            if fx is not None and path in kinds and call_name in {"put", "add", "remove", "set"}:
                continue  # CallEffects contributes one ordered Step for collection mutators.
            _java_reconcile_collection_call(path, call_name, arguments, function.source, kinds, maps, lists)
            _java_callback_touches_collections(fx, receiver, arguments, function.source, kinds, maps, lists, tainted)
            if path in maps and call_name == "put" and len(arguments) >= 2:
                collection_calls_seen.add(call.start_byte)
                handled_collection_call = True
                key = _java_constant_key(arguments[0], function.source)
                if key is None:
                    maps.pop(path, None)
                else:
                    maps[path][key] = _java_flows(fx, arguments[1], function.source, tainted)
            elif path in maps and call_name == "clear":
                collection_calls_seen.add(call.start_byte)
                handled_collection_call = True
                maps[path] = {}
            elif path in lists:
                items = lists[path]
                if call_name == "clear":
                    collection_calls_seen.add(call.start_byte)
                    handled_collection_call = True
                    lists[path] = []
                elif call_name == "add" and len(arguments) == 1:
                    collection_calls_seen.add(call.start_byte)
                    handled_collection_call = True
                    items.append(_java_flows(fx, arguments[0], function.source, tainted))
                elif call_name in {"add", "set"} and len(arguments) == 2:
                    collection_calls_seen.add(call.start_byte)
                    handled_collection_call = True
                    index = _java_int_literal(arguments[0], function.source)
                    if index is None or index < 0 or index > len(items) or call_name == "set" and index >= len(items):
                        lists.pop(path, None)
                    else:
                        value_is_tainted = _java_flows(fx, arguments[1], function.source, tainted)
                        if call_name == "add":
                            items.insert(index, value_is_tainted)
                        else:
                            items[index] = value_is_tainted
                elif call_name == "remove" and len(arguments) == 1:
                    collection_calls_seen.add(call.start_byte)
                    handled_collection_call = True
                    index = _java_int_literal(arguments[0], function.source)
                    if index is None or index < 0 or index >= len(items):
                        lists.pop(path, None)
                    else:
                        items.pop(index)
        declarators = [declaration] if declaration.type == "assignment_expression" else [n for n in _walk(declaration) if n.type == "variable_declarator"]
        collection_assignments = []
        for item in declarators:
            right = item.child_by_field_name("right") if item.type == "assignment_expression" else item.child_by_field_name("value")
            left = item.child_by_field_name("left") if item.type == "assignment_expression" else item.child_by_field_name("name")
            if right is None or left is None:
                continue
            assigned_name = _text(function.source, left)
            if assigned_name in kinds:
                replacement_kind = None
                if right.type == "object_creation_expression":
                    created_type = right.child_by_field_name("type")
                    if created_type is not None:
                        replacement_kind = _java_standard_collection_kind(_text(function.source, created_type), function.source)
                if replacement_kind is None:
                    kinds.pop(assigned_name, None)
                    maps.pop(assigned_name, None)
                    lists.pop(assigned_name, None)
                else:
                    kinds[assigned_name] = replacement_kind
                    if replacement_kind == "map":
                        maps[assigned_name] = {}
                        lists.pop(assigned_name, None)
                    else:
                        lists[assigned_name] = []
                        maps.pop(assigned_name, None)
                    tainted.discard(assigned_name)
            collection_value = _java_collection_lookup(right, function.source, kinds, maps, lists)
            if collection_value is None:
                continue
            name = _text(function.source, left)
            if collection_results is not None:
                collection_results[item.start_byte] = (name, collection_value)
            if collection_value:
                tainted.add(name)
            else:
                tainted.discard(name)
            collection_assignments.append(item)
        if collection_assignments:
            continue
        if handled_collection_call and not any(
            (item.child_by_field_name("right") if item.type == "assignment_expression" else item.child_by_field_name("value")) is not None
            for item in declarators
        ):
            continue
        if fx_event(declaration, tainted, fx):
            continue
        for assignment in declarators:
            left = assignment.child_by_field_name("left") if assignment.type == "assignment_expression" else assignment.child_by_field_name("name")
            right = assignment.child_by_field_name("right") if assignment.type == "assignment_expression" else assignment.child_by_field_name("value")
            name = _taint_binding_name(left, function.source) if left is not None else None
            if name is None or right is None:
                continue
            name = _text(function.source, left)
            for collection_path in list(kinds):
                if name != collection_path and _java_references_collection(right, function.source, collection_path):
                    maps.pop(collection_path, None)
                    lists.pop(collection_path, None)
            if _java_compound(assignment, function.source):
                if _java_flows(fx, right, function.source, tainted):
                    tainted.add(name)
                continue
            collection_value = _java_collection_lookup(right, function.source, kinds, maps, lists)
            if collection_value is not None:
                if collection_results is not None:
                    collection_results[assignment.start_byte] = (name, collection_value)
                if collection_value:
                    tainted.add(name)
                else:
                    tainted.discard(name)
            elif _java_is_sanitized(right, function.source):
                if not _java_if_assignment_may_preserve_taint(assignment, name, function.source, tainted, fx):
                    tainted.discard(name)
            elif _java_flows(fx, right, function.source, tainted):
                tainted.add(name)
            elif not _java_if_assignment_may_preserve_taint(assignment, name, function.source, tainted, fx):
                tainted.discard(name)
    return tainted


def _java_html_tainted_names_at(
    function: _Function,
    seeds: set[str],
    before_byte: int | None = None,
    fx=None,
) -> set[str]:
    tainted = set(seeds)
    collection_results: dict[int, tuple[str, bool]] = {}
    _java_tainted_names_at(function, seeds, before_byte, fx, collection_results)
    assignments_by_start = {assignment.start_byte: assignment for assignment in function.assignments}
    for step in fx_steps(function, fx):
        if before_byte is not None and step.start_byte >= before_byte:
            break
        if fx_event(step, tainted, fx):
            declaration = assignments_by_start.get(step.start_byte)
            if declaration is not None:
                declarators = [declaration] if declaration.type == "assignment_expression" else [
                    item for item in _walk(declaration) if item.type == "variable_declarator"
                ]
                for assignment in declarators:
                    collection_result = collection_results.get(assignment.start_byte)
                    if collection_result is None:
                        continue
                    name, value_is_tainted = collection_result
                    if value_is_tainted:
                        tainted.add(name)
                    else:
                        tainted.discard(name)
            continue
        declaration = assignments_by_start.get(step.start_byte)
        if declaration is None:
            continue
        declarators = [declaration] if declaration.type == "assignment_expression" else [
            item for item in _walk(declaration) if item.type == "variable_declarator"
        ]
        for assignment in declarators:
            left = assignment.child_by_field_name("left") if assignment.type == "assignment_expression" else assignment.child_by_field_name("name")
            right = assignment.child_by_field_name("right") if assignment.type == "assignment_expression" else assignment.child_by_field_name("value")
            name = _taint_binding_name(left, function.source) if left is not None else None
            if name is None or right is None:
                continue
            name = _text(function.source, left)
            collection_result = collection_results.get(assignment.start_byte)
            if collection_result is not None and collection_result[0] == name:
                if collection_result[1]:
                    tainted.add(name)
                else:
                    tainted.discard(name)
                continue
            if _java_compound(assignment, function.source):
                if _java_flows(fx, right, function.source, tainted):
                    tainted.add(name)
                continue
            if _java_is_html_sanitized(right, function.source):
                tainted.discard(name)
            elif _java_flows(fx, right, function.source, tainted):
                tainted.add(name)
            else:
                tainted.discard(name)
    return tainted


def _java_is_xss_sink(function: _Function, call, tainted: set[str]) -> bool:
    name = _java_call_name(call, function.source).casefold()
    if name not in {"write", "print", "println", "append", "printf", "format"}:
        return False
    receiver = _text(function.source, call.child_by_field_name("object"))
    if ".getWriter()" not in receiver and not _java_writer_parameter(function, receiver):
        return False
    arguments = _java_arguments(call, function.source)
    if not arguments:
        return False
    if name in {"printf", "format"}:
        has_html_literal = any(
            item.type == "string_literal" and "<" in _text(function.source, item)
            for item in _walk(arguments[0])
        )
        values = arguments[1:]
        return has_html_literal and any(
            _java_is_source(value, function.source) or _contains_identifier(value, function.source, tainted)
            for value in values
        )
    value = arguments[0]
    return not _java_is_html_sanitized(value, function.source) and (
        _java_is_source(value, function.source) or _contains_identifier(value, function.source, tainted)
    )


def _java_writer_parameter(function: _Function, receiver: str) -> bool:
    if not receiver.isidentifier():
        return False
    parameters = function.node.child_by_field_name("parameters")
    if parameters is None:
        return False
    for parameter in parameters.named_children:
        name = parameter.child_by_field_name("name")
        type_node = parameter.child_by_field_name("type")
        if name is None or type_node is None or _text(function.source, name) != receiver:
            continue
        type_name = _text(function.source, type_node).rsplit(".", 1)[-1]
        return type_name in {"PrintWriter", "Writer"}
    return False


def _java_path_tainted_names_at(function: _Function, seeds: set[str], before_byte: int, fx=None) -> set[str]:
    tainted = set(seeds)
    collection_results: dict[int, tuple[str, bool]] = {}
    _java_tainted_names_at(function, seeds, before_byte, fx, collection_results)
    proven_dead_assignments = proven_dead_java_assignment_offsets(function.source)
    assignments_by_start = {assignment.start_byte: assignment for assignment in function.assignments}
    for step in fx_steps(function, fx):
        if step.start_byte >= before_byte:
            break
        if fx_event(step, tainted, fx):
            declaration = assignments_by_start.get(step.start_byte)
            if declaration is not None:
                declarators = [declaration] if declaration.type == "assignment_expression" else [
                    item for item in _walk(declaration) if item.type == "variable_declarator"
                ]
                for assignment in declarators:
                    collection_result = collection_results.get(assignment.start_byte)
                    if collection_result is None:
                        continue
                    name, value_is_tainted = collection_result
                    if value_is_tainted:
                        tainted.add(name)
                    else:
                        tainted.discard(name)
            continue
        declaration = assignments_by_start.get(step.start_byte)
        if declaration is None:
            continue
        declarators = [declaration] if declaration.type == "assignment_expression" else [n for n in _walk(declaration) if n.type == "variable_declarator"]
        for assignment in declarators:
            if assignment.start_byte in proven_dead_assignments:
                continue
            left = assignment.child_by_field_name("left") if assignment.type == "assignment_expression" else assignment.child_by_field_name("name")
            right = assignment.child_by_field_name("right") if assignment.type == "assignment_expression" else assignment.child_by_field_name("value")
            name = _taint_binding_name(left, function.source) if left is not None else None
            if name is None or right is None:
                continue
            name = _text(function.source, left)
            collection_result = collection_results.get(assignment.start_byte)
            if collection_result is not None and collection_result[0] == name:
                if collection_result[1]:
                    tainted.add(name)
                else:
                    tainted.discard(name)
                continue
            if _java_compound(assignment, function.source):
                if _java_flows(fx, right, function.source, tainted):
                    tainted.add(name)
                continue
            if right.type == "method_invocation" and _java_is_path_sanitizer(function.source, right):
                if not _java_if_assignment_may_preserve_taint(assignment, name, function.source, tainted, fx):
                    tainted.discard(name)
            elif _java_flows(fx, right, function.source, tainted):
                tainted.add(name)
            elif not _java_if_assignment_may_preserve_taint(assignment, name, function.source, tainted, fx):
                tainted.discard(name)
    return tainted
def _java_path_has_containment_guard(function: _Function, candidate_name: str, sink, tainted: set[str]) -> bool:
    """Accept only a same-block, fail-closed check on a normalized root-relative Path."""
    if not _java_is_declared_receiver_type(function, candidate_name, sink, {"Path"}):
        return False

    def assignment_parts(statement):
        if statement.type == "assignment_expression":
            return [statement]
        if statement.type == "local_variable_declaration":
            return [node for node in _walk(statement) if node.type == "variable_declarator"]
        return []

    def names_and_values(statement):
        for assignment in assignment_parts(statement):
            left = assignment.child_by_field_name("left") if assignment.type == "assignment_expression" else assignment.child_by_field_name("name")
            right = assignment.child_by_field_name("right") if assignment.type == "assignment_expression" else assignment.child_by_field_name("value")
            if left is not None and left.type == "identifier":
                yield _text(function.source, left), right

    def terminal_exit(branch) -> bool:
        if branch is None:
            return False
        if branch.type in {"throw_statement", "return_statement"}:
            return True
        if branch.type == "block" and branch.named_children:
            return terminal_exit(branch.named_children[-1])
        return False

    def unwrap(node):
        while node is not None and node.type in {"parenthesized_expression"} and len(node.named_children) == 1:
            node = node.named_children[0]
        return node

    for control in _walk(function.node):
        if control.type != "if_statement" or control.start_byte >= sink.start_byte:
            continue
        condition = unwrap(control.child_by_field_name("condition"))
        if condition is None:
            continue
        condition_text = re.sub(r"\s+", "", _text(function.source, condition))
        match = re.fullmatch(r"(!?)([A-Za-z_$][\w$]*)\.startsWith\(([A-Za-z_$][\w$]*)\)", condition_text)
        if match is None or not is_path_containment_guard("java", "startsWith"):
            continue
        negated, checked_name, root_name = match.groups()
        if checked_name != candidate_name:
            continue
        consequence = control.child_by_field_name("consequence")
        alternative = control.child_by_field_name("alternative")
        if negated:
            if not terminal_exit(consequence):
                continue
            container = control.parent
            if (
                container is None
                or container.type not in {"block", "constructor_body", "switch_block"}
                or not container.start_byte <= sink.start_byte < container.end_byte
                or control.end_byte >= sink.start_byte
            ):
                continue
        else:
            if not terminal_exit(alternative) or consequence is None:
                continue
            cursor = sink
            while cursor is not None and not (
                cursor.start_byte == consequence.start_byte
                and cursor.end_byte == consequence.end_byte
            ):
                cursor = cursor.parent
            if cursor is None:
                continue

        prior_definitions = []
        for statement in function.assignments:
            if statement.start_byte >= control.start_byte:
                continue
            prior_definitions.extend(
                (statement.start_byte, right)
                for name, right in names_and_values(statement)
                if name == candidate_name and right is not None
            )
        if not prior_definitions:
            continue
        definition_start, candidate_value = max(prior_definitions, key=lambda item: item[0])
        candidate_value = unwrap(candidate_value)
        if candidate_value is None or candidate_value.type != "method_invocation" or _java_call_name(candidate_value, function.source) != "normalize":
            continue
        resolve_calls = [
            node for node in _walk(candidate_value)
            if node.type == "method_invocation" and _java_call_name(node, function.source) == "resolve"
        ]
        if not resolve_calls:
            continue
        resolve_receiver = resolve_calls[0].child_by_field_name("object")
        resolve_args = _java_arguments(resolve_calls[0], function.source)
        if (
            resolve_receiver is None
            or resolve_receiver.type != "identifier"
            or _text(function.source, resolve_receiver) != root_name
            or not resolve_args
            or root_name in tainted
            or _java_is_source(resolve_receiver, function.source)
            or not _java_is_declared_receiver_type(function, root_name, sink, {"Path"})
        ):
            continue

        changed = False
        for statement in function.assignments:
            if statement.start_byte <= definition_start or statement.start_byte >= sink.start_byte:
                continue
            if any(name in {candidate_name, root_name} for name, _right in names_and_values(statement)):
                changed = True
                break
        if not changed:
            return True
    return False


def _java_path_expr_is_tainted(function: _Function, path, tainted: set[str], sink) -> bool:
    for node in _walk(path):
        if node.type == "identifier":
            name = _text(function.source, node)
            if name in tainted and not _java_path_has_containment_guard(function, name, sink, tainted):
                return True
    return False


def _java_path_traversal_sink(function: _Function, call, tainted: set[str]) -> bool:
    def path_is_tainted(path) -> bool:
        if path.type == "method_invocation" and _java_is_path_sanitizer(function.source, path):
            return False
        if path.type == "object_creation_expression":
            created_type = path.child_by_field_name("type")
            arguments = _java_arguments(path, function.source)
            if created_type is not None and _text(function.source, created_type).rsplit(".", 1)[-1].casefold() == "file":
                return bool(arguments) and path_is_tainted(arguments[0])
        return _java_is_source(path, function.source) or _java_path_expr_is_tainted(function, path, tainted, call)

    if call.type == "object_creation_expression":
        constructed_type = call.child_by_field_name("type")
        if constructed_type is None or _text(function.source, constructed_type).rsplit(".", 1)[-1].casefold() not in _JAVA_PATH_OPEN_CONSTRUCTORS:
            return False
        arguments = _java_arguments(call, function.source)
        return bool(arguments) and path_is_tainted(arguments[0])
    name = _java_call_name(call, function.source).casefold()
    receiver_node = call.child_by_field_name("object")
    receiver = _text(function.source, receiver_node).casefold()
    if name in _JAVA_FILE_PATH_METHODS:
        if receiver_node is None:
            return False
        candidates = []
        if receiver_node.type == "object_creation_expression":
            created_type = receiver_node.child_by_field_name("type")
            if created_type is None or _text(function.source, created_type).rsplit(".", 1)[-1].casefold() != "file":
                return False
            candidates.extend(_java_arguments(receiver_node, function.source)[:1])
        elif receiver_node.type == "identifier" and _java_is_declared_receiver_type(
            function, _text(function.source, receiver_node), call, {"File"},
        ):
            candidates.append(receiver_node)
        else:
            return False
        if name == "renameto":
            candidates.extend(_java_arguments(call, function.source)[:1])
        return any(path_is_tainted(path) for path in candidates)
    if "files" not in receiver or name not in {
        "readallbytes", "readstring", "newinputstream", "newbufferedreader",
        "newoutputstream", "write", "delete", "deleteifexists", "exists",
        "isregularfile", "isdirectory", "move", "copy", "createlink",
        "createsymboliclink", "issamefile", "mismatch", "readattributes",
        "getattribute", "setattribute", "getlastmodifiedtime", "setlastmodifiedtime",
        "isreadable", "iswritable", "isexecutable", "issymboliclink", "ishidden",
        "notexists", "size", "getowner", "newdirectoryStream", "newbytechannel",
        "newbufferedwriter", "readalllines", "lines", "list", "walk", "find",
        "probecontenttype",
    }:
        return False
    arguments = _java_arguments(call, function.source)
    if not arguments:
        return False
    paths = arguments[:2] if name in {
        "move", "createlink", "createsymboliclink", "issamefile", "mismatch",
    } else arguments[1:2] if name == "copy" else arguments[:1]
    if name == "copy" and arguments:
        source_path = arguments[0]
        source_is_path = False
        if source_path.type == "method_invocation":
            source_receiver = source_path.child_by_field_name("object")
            source_is_path = (
                _java_call_name(source_path, function.source) in {"of", "get"}
                and source_receiver is not None
                and _text(function.source, source_receiver).rsplit(".", 1)[-1] in {"Path", "Paths"}
            )
        elif source_path.type == "identifier":
            source_is_path = _java_is_declared_receiver_type(
                function, _text(function.source, source_path), call, {"Path", "File"},
            )
        if source_is_path:
            paths.insert(0, source_path)
    return any(path_is_tainted(path) for path in paths)


def _java_is_sql_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _java_call_name(call, function.source) not in _JAVA_SQL_SINKS:
        return False
    arguments = _java_arguments(call, function.source)
    if not arguments:
        return False
    query = arguments[0]
    if _java_is_sanitized(query, function.source):
        return False
    if not (_java_is_source(query, function.source) or _contains_identifier(query, function.source, tainted)):
        return False
    if any(node.type in {"string_literal", "string_fragment"} and _SQL_LITERAL.search(_text(function.source, node)) for node in _walk(query)):
        return True
    for assignment in function.assignments:
        if assignment.start_byte >= call.start_byte:
            continue
        declarators = (
            [assignment] if assignment.type == "assignment_expression"
            else [node for node in _walk(assignment) if node.type == "variable_declarator"]
        )
        for declarator in declarators:
            left = declarator.child_by_field_name("left") if declarator.type == "assignment_expression" else declarator.child_by_field_name("name")
            right = declarator.child_by_field_name("right") if declarator.type == "assignment_expression" else declarator.child_by_field_name("value")
            if left is None or right is None or left.type != "identifier" or _text(function.source, left) not in tainted:
                continue
            if any(
                node.type in {"string_literal", "string_fragment"} and _SQL_LITERAL.search(_text(function.source, node))
                for node in _walk(right)
            ):
                return True
    return False


def _java_xpath_sink(
    function: _Function, call, tainted: set[str], class_index: dict[str, list[dict[str, object]]],
) -> bool:
    """Match request-tainted XPath expressions on a declared XPath receiver."""
    if _java_call_name(call, function.source).casefold() not in {"evaluate", "compile"}:
        return False
    receiver = call.child_by_field_name("object")
    if receiver is None or receiver.type != "identifier":
        return False
    if not _java_is_declared_receiver_type(
        function, _text(function.source, receiver), call, {"XPath"}, class_index,
    ):
        return False
    arguments = _java_arguments(call, function.source)
    if not arguments:
        return False
    expression = arguments[0]
    return _java_is_source(expression, function.source) or _contains_identifier(
        expression, function.source, tainted,
    )


def _java_is_xxe_sink(function: _Function, call, tainted: set[str]) -> bool:
    """Match request XML parsed by a builder whose factory enables entities."""
    if _java_call_name(call, function.source) != "parse":
        return False
    arguments = _java_arguments(call, function.source)
    if not arguments or not (
        _java_is_source(arguments[0], function.source)
        or _contains_identifier(arguments[0], function.source, tainted)
    ):
        return False
    receiver = call.child_by_field_name("object")
    if receiver is None or receiver.type != "identifier":
        return False
    parser_name = _text(function.source, receiver)
    declared_types = _java_declared_types(function)
    parser_type = declared_types.get(parser_name, "").rsplit(".", 1)[-1]
    if parser_type not in {"DocumentBuilder", "SAXParser", "XMLReader"}:
        return False
    factory_name: str | None = None
    for statement in function.assignments:
        if statement.start_byte >= call.start_byte:
            break
        declarators = (
            [node for node in _walk(statement) if node.type == "variable_declarator"]
            if statement.type == "local_variable_declaration"
            else [statement] if statement.type == "assignment_expression" else []
        )
        for declarator in declarators:
            left = declarator.child_by_field_name("left") if declarator.type == "assignment_expression" else declarator.child_by_field_name("name")
            right = declarator.child_by_field_name("right") if declarator.type == "assignment_expression" else declarator.child_by_field_name("value")
            if left is None or right is None or left.type != "identifier" or _text(function.source, left) != parser_name:
                continue
            if right.type == "method_invocation" and _java_call_name(right, function.source) in {"newDocumentBuilder", "newSAXParser"}:
                factory = right.child_by_field_name("object")
                candidate_factory = _text(function.source, factory) if factory is not None and factory.type == "identifier" else None
                factory_type = declared_types.get(candidate_factory or "", "").rsplit(".", 1)[-1]
                expected_factory = "DocumentBuilderFactory" if parser_type == "DocumentBuilder" else "SAXParserFactory"
                factory_name = candidate_factory if factory_type == expected_factory else None
            else:
                factory_name = None

    configured_receivers = {parser_name}
    if factory_name:
        configured_receivers.add(factory_name)
    enabled_settings: dict[tuple[str, str], bool] = {}
    for config in function.calls:
        if config.start_byte >= call.start_byte or _java_call_name(config, function.source) not in {
            "setFeature", "setProperty", "setAttribute", "setXIncludeAware",
        }:
            continue
        config_receiver = config.child_by_field_name("object")
        if config_receiver is None or _text(function.source, config_receiver) not in configured_receivers:
            continue
        values = _java_arguments(config, function.source)
        method = _java_call_name(config, function.source)
        config_receiver_name = _text(function.source, config_receiver)
        if method == "setXIncludeAware" and values:
            enabled_settings[(config_receiver_name, "xinclude")] = _text(function.source, values[-1]).strip().casefold() == "true"
            continue
        if method == "setFeature" and len(values) >= 2:
            feature = _text(function.source, values[0]).casefold()
            enabled = _text(function.source, values[-1]).strip().casefold()
            if any(
                token in feature for token in (
                    "external-general-entities", "external-parameter-entities",
                    "load-external-dtd", "isupportingexternalentities", "supportdtd",
                )
            ):
                enabled_settings[(config_receiver_name, feature)] = enabled == "true"
        if method in {"setProperty", "setAttribute"} and len(values) >= 2:
            key = _text(function.source, values[0]).casefold()
            value = _text(function.source, values[-1]).strip()
            if "access_external_dtd" in key or "accessexternaldtd" in key or "access_external_schema" in key:
                if value[:1] in {'"', "'"} and value[-1:] == value[:1]:
                    enabled_settings[(config_receiver_name, key)] = len(value) > 2
    return any(enabled_settings.values())


def _java_edge_call(function: _Function, edge: CallEdge):
    possible = []
    for call in function.calls:
        name = call.child_by_field_name("name")
        if name is None or call.start_point[0] + 1 != edge.line or _text(function.source, name) != edge.callee.rsplit(".", 1)[-1]:
            continue
        if edge.col and name.start_point[1] != edge.col:
            continue
        possible.append(call)
    return possible[0] if len(possible) == 1 else None


def _java_class_implements_interface(
    class_name: str, interface_name: str,
    class_index: dict[str, list[dict[str, object]]], seen: set[str] | None = None,
) -> bool:
    if class_name == interface_name:
        return True
    visited = set() if seen is None else seen
    if class_name in visited:
        return False
    visited.add(class_name)
    definitions = class_index.get(class_name, [])
    if len(definitions) != 1:
        return False
    definition = definitions[0]
    parents = list(definition.get("interfaces", []))
    superclass = definition.get("superclass")
    if isinstance(superclass, str):
        parents.append(superclass)
    return any(
        isinstance(parent, str)
        and _java_class_implements_interface(parent, interface_name, class_index, visited)
        for parent in parents
    )


def _java_resolve_unique_interface_implementation(
    edge: CallEdge,
    unique: dict[tuple[str, str], _Function],
    class_index: dict[str, list[dict[str, object]]],
) -> CallEdge:
    declaration = unique.get((edge.callee_file, edge.callee))
    if declaration is None or declaration.node.child_by_field_name("body") is not None:
        return edge
    interface_name = edge.callee.rsplit(".", 1)[0].rsplit(".", 1)[-1]
    definitions = class_index.get(interface_name, [])
    if len(definitions) != 1 or definitions[0].get("kind") != "interface_declaration":
        return edge
    method_name = edge.callee.rsplit(".", 1)[-1]
    caller = unique.get((edge.caller_file, edge.caller))
    call = _java_edge_call(caller, edge) if caller is not None else None
    receiver = call.child_by_field_name("object") if call is not None else None
    if caller is None or receiver is None or receiver.type not in {"identifier", "field_access"}:
        return edge
    receiver_name = _text(caller.source, receiver).rsplit(".", 1)[-1]

    local_bindings = []
    for assignment in caller.assignments:
        if assignment.type != "local_variable_declaration" or assignment.start_byte >= call.start_byte:
            continue
        scope = assignment.parent
        while scope is not None and scope.type not in {
            "block", "constructor_body", "switch_block", "for_statement",
            "enhanced_for_statement", "lambda_expression",
        }:
            scope = scope.parent
        if scope is None or not scope.start_byte <= call.start_byte < scope.end_byte:
            continue
        for variable in _walk(assignment):
            if variable.type != "variable_declarator":
                continue
            name = variable.child_by_field_name("name")
            if name is None or _text(caller.source, name) != receiver_name:
                continue
            initializer = variable.child_by_field_name("value")
            if initializer is not None and initializer.type == "object_creation_expression":
                initializer_type = initializer.child_by_field_name("type")
                is_final = re.search(
                    r"\bfinal\b", _text(caller.source, assignment).split(";", 1)[0],
                ) is not None
                if initializer_type is not None and is_final:
                    local_bindings.append((assignment.start_byte, _text(caller.source, initializer_type).rsplit(".", 1)[-1]))
                else:
                    local_bindings.append((assignment.start_byte, None))
            else:
                local_bindings.append((assignment.start_byte, None))
    if local_bindings:
        bound_type = max(local_bindings, key=lambda item: item[0])[1]
    else:
        owner_name = caller.name.rsplit(".", 1)[0].rsplit(".", 1)[-1]
        owner_definitions = class_index.get(owner_name, [])
        if len(owner_definitions) != 1:
            return edge
        initializers = owner_definitions[0].get("field_initializers", {})
        bound_type = initializers.get(receiver_name) if isinstance(initializers, dict) else None
    if not isinstance(bound_type, str):
        return edge

    def parameter_shape(function: _Function) -> tuple[str, ...]:
        return tuple(
            re.sub(r"\s+", "", item or "").replace("...", "[]").rsplit(".", 1)[-1]
            for item in _java_parameter_types(function.node, function.source)
        )

    wanted_parameters = parameter_shape(declaration)
    implementations = []
    for candidate in unique.values():
        owner, separator, candidate_method = candidate.name.rpartition(".")
        if not separator or candidate_method != method_name:
            continue
        if candidate.node.child_by_field_name("body") is None:
            continue
        owner_name = owner.rsplit(".", 1)[-1]
        if owner_name != bound_type:
            continue
        if not _java_class_implements_interface(owner_name, interface_name, class_index):
            continue
        if parameter_shape(candidate) == wanted_parameters:
            implementations.append(candidate)
    if len(implementations) != 1:
        return edge
    implementation = implementations[0]
    return CallEdge(
        edge.caller_file, edge.caller, edge.line,
        implementation.path, implementation.name, edge.confidence,
        implementation.line, edge.col,
    )


def _java_ssrf_sink(
    function: _Function, call, tainted: set[str],
    class_index: dict[str, list[dict[str, object]]] | None = None,
) -> bool:
    name = _text(function.source, call.child_by_field_name("name")).casefold()
    if name in {"send", "sendasync"}:
        receiver = call.child_by_field_name("object")
        receiver_name = _text(function.source, receiver)
        if receiver is None or receiver.type != "identifier":
            return False
        # HttpClient.send(HttpRequest, ...) is the network sink; do not treat
        # arbitrary application methods named send as outbound HTTP. Restrict
        # this adapter to locals or enclosing-class fields declared HttpClient.
        if not _java_is_declared_receiver_type(function, receiver_name, call, {"HttpClient"}, class_index):
            return False
    elif name in {"execute", "enqueue"}:
        receiver = call.child_by_field_name("object")
        if receiver is None:
            return False
        if receiver.type == "identifier":
            if name != "execute":
                return False
            receiver_name = _text(function.source, receiver)
            if not _java_is_declared_receiver_type(
                function, receiver_name, call, {"HttpClient", "CloseableHttpClient"}, class_index,
            ):
                return False
        elif (
            receiver.type == "method_invocation"
            and _java_call_name(receiver, function.source) == "newCall"
        ):
            client = receiver.child_by_field_name("object")
            request_arguments = _java_arguments(receiver, function.source)
            if (
                client is None or client.type != "identifier"
                or not _java_is_declared_receiver_type(
                    function, _text(function.source, client), call, {"OkHttpClient"}, class_index,
                )
                or not request_arguments
                or not (
                    _java_is_source(request_arguments[0], function.source)
                    or _contains_identifier(request_arguments[0], function.source, tainted)
                )
            ):
                return False
            return True
        else:
            return False
    elif name in {"openconnection", "openstream"}:
        receiver = call.child_by_field_name("object")
        if receiver is None or not _java_is_url_value(function, receiver, call):
            return False
        return _java_is_source(receiver, function.source) or _contains_identifier(
            receiver, function.source, tainted
        )
    elif name == "uri":
        receiver = call.child_by_field_name("object")
        if (
            receiver is not None
            and receiver.type == "identifier"
            and _java_is_jdk_http_request_builder_name(function, _text(function.source, receiver), call)
        ):
            return False
    elif name not in {"getforobject", "getforentity", "exchange"}:
        return False
    arguments = _java_arguments(call, function.source)
    if not arguments:
        return False
    url = arguments[0]
    return not _java_is_sanitized(url, function.source) and (
        _java_is_source(url, function.source) or _contains_identifier(url, function.source, tainted)
    )


def _java_is_declared_receiver_type(
    function: _Function, receiver_name: str, call, accepted_types: set[str],
    class_index: dict[str, list[dict[str, object]]] | None = None,
) -> bool:
    def type_matches(type_name: str, seen: set[str] | None = None) -> bool:
        simple_name = re.sub(r"<.*>$", "", type_name.strip()).rsplit(".", 1)[-1]
        if simple_name in accepted_types:
            return True
        visited = set() if seen is None else seen
        if simple_name in visited:
            return False
        visited.add(simple_name)
        candidates = (class_index or {}).get(simple_name, [])
        if len(candidates) != 1:
            return False
        superclass_name = candidates[0].get("superclass")
        return isinstance(superclass_name, str) and type_matches(superclass_name, visited)

    parameters = function.node.child_by_field_name("parameters")
    if parameters is not None:
        for parameter in parameters.named_children:
            parameter_name = parameter.child_by_field_name("name")
            parameter_type = parameter.child_by_field_name("type")
            if (
                parameter_name is not None
                and _text(function.source, parameter_name) == receiver_name
                and parameter_type is not None
                and type_matches(_text(function.source, parameter_type))
            ):
                return True

    def declaration_binding(declaration) -> tuple[bool, bool]:
        declared_type = declaration.child_by_field_name("type")
        declared_http_client = (
            declared_type is not None
            and type_matches(_text(function.source, declared_type))
        )
        inferred_http_client = False
        has_receiver = False
        for variable in _walk(declaration):
            if variable.type != "variable_declarator":
                continue
            name = variable.child_by_field_name("name")
            if name is None or _text(function.source, name) != receiver_name:
                continue
            has_receiver = True
            if declared_http_client:
                inferred_http_client = True
                continue
            if declared_type is None or _text(function.source, declared_type) != "var":
                continue
            initializer = variable.child_by_field_name("value")
            if initializer is None or initializer.type != "method_invocation":
                continue
            factory_name = _java_call_name(initializer, function.source)
            factory_receiver = initializer.child_by_field_name("object")
            receiver_text = _text(function.source, factory_receiver).strip() if factory_receiver is not None else ""
            apache_factory_receiver = receiver_text in {
                "org.apache.http.impl.client.HttpClients",
                "org.apache.hc.client5.http.impl.classic.HttpClients",
            } or (
                receiver_text == "HttpClients"
                and re.search(
                    r"(?m)^\s*import\s+org\.apache\.(?:http\.impl\.client|hc\.client5\.http\.impl\.classic)\.HttpClients\s*;",
                    function.source.decode("utf-8", errors="replace"),
                ) is not None
            )
            if (
                accepted_types == {"HttpClient"}
                and factory_name == "newHttpClient"
                and receiver_text.rsplit(".", 1)[-1] == "HttpClient"
            ):
                inferred_http_client = True
            elif (
                accepted_types == {"HttpClient"}
                and factory_name == "build"
                and factory_receiver is not None
                and factory_receiver.type == "method_invocation"
            ):
                builder_name = _java_call_name(factory_receiver, function.source)
                builder_type = factory_receiver.child_by_field_name("object")
                if builder_name == "newBuilder" and _text(function.source, builder_type).rsplit(".", 1)[-1] == "HttpClient":
                    inferred_http_client = True
            elif (
                "CloseableHttpClient" in accepted_types
                and factory_name in {"createDefault", "createSystem", "createMinimal"}
                and apache_factory_receiver
            ):
                inferred_http_client = True
        return has_receiver, inferred_http_client

    for declaration in function.assignments:
        if declaration.type != "local_variable_declaration" or declaration.start_byte >= call.start_byte:
            continue
        has_receiver, is_http_client = declaration_binding(declaration)
        scope = declaration.parent
        while scope is not None and scope.type not in {
            "block", "constructor_body", "switch_block", "for_statement",
            "enhanced_for_statement", "lambda_expression",
        }:
            scope = scope.parent
        if has_receiver and scope is not None and scope.start_byte <= call.start_byte < scope.end_byte:
            # A same-named local shadows the class field, including when it is
            # a non-HTTP client whose method is also named send.
            return is_http_client

    parent = function.node.parent
    while parent is not None and parent.type not in {
        "class_declaration", "interface_declaration", "enum_declaration", "record_declaration",
    }:
        parent = parent.parent
    if parent is None:
        return False

    root = function.node
    while root.parent is not None:
        root = root.parent
    classes_by_name: dict[str, list] = {}
    for candidate in _walk(root):
        if candidate.type not in {"class_declaration", "interface_declaration", "enum_declaration", "record_declaration"}:
            continue
        candidate_name = candidate.child_by_field_name("name")
        if candidate_name is not None:
            classes_by_name.setdefault(_text(function.source, candidate_name), []).append(candidate)
    seen_classes: set[str] = set()
    current_class = parent
    for depth in range(8):
        if isinstance(current_class, dict):
            fields = current_class.get("fields", {})
            if isinstance(fields, dict) and receiver_name in fields:
                field_type, is_private = fields[receiver_name]
                return not is_private and type_matches(str(field_type))
            superclass_name = current_class.get("superclass")
            if not isinstance(superclass_name, str):
                return False
        else:
            class_name_node = current_class.child_by_field_name("name")
            class_name = _text(function.source, class_name_node) if class_name_node is not None else ""
            if not class_name or class_name in seen_classes:
                return False
            seen_classes.add(class_name)

            body = current_class.child_by_field_name("body")
            if body is None:
                return False
            for declaration in body.named_children:
                if declaration.type != "field_declaration":
                    continue
                has_receiver, is_http_client = declaration_binding(declaration)
                if has_receiver:
                    if depth and re.search(r"\bprivate\b", _text(function.source, declaration).split(";", 1)[0]):
                        return False
                    return is_http_client

            superclass = current_class.child_by_field_name("superclass")
            if superclass is None or not superclass.named_children:
                return False
            superclass_name = _text(function.source, superclass.named_children[-1]).rsplit(".", 1)[-1]

        matches = classes_by_name.get(superclass_name, [])
        if len(matches) == 1:
            current_class = matches[0]
            continue
        external_matches = (class_index or {}).get(superclass_name, [])
        if len(external_matches) != 1:
            return False
        current_class = external_matches[0]
    return False


def _java_is_path_sanitizer(source: bytes, call) -> bool:
    """Trust JDK basename APIs only when their receiver is a declared path or File."""
    method_name = _java_call_name(call, source)
    receiver = call.child_by_field_name("object")
    if receiver is None:
        return False
    receiver_text = _text(source, receiver)
    source_text = source.decode("utf-8", errors="replace")
    if method_name == "getFileName":
        if re.match(r"(?:java\.nio\.file\.)?Path\.of\s*\(", receiver_text):
            return receiver_text.startswith("java.nio.file.Path.") or bool(
                re.search(r"\bimport\s+java\.nio\.file\.Path\s*;", source_text)
            )
        if receiver.type != "identifier":
            return False
        name = re.escape(receiver_text)
        fully_qualified = re.search(rf"\bjava\.nio\.file\.Path\s+{name}\b", source_text)
        imported_type = re.search(r"\bimport\s+java\.nio\.file\.Path\s*;", source_text)
        simple_declaration = imported_type and re.search(rf"\bPath\s+{name}\b", source_text)
        return bool(fully_qualified or simple_declaration)
    if method_name != "getName":
        return False
    if receiver.type == "object_creation_expression":
        created_type = receiver.child_by_field_name("type")
        return created_type is not None and _text(source, created_type).rsplit(".", 1)[-1] == "File"
    if receiver.type != "identifier":
        return False
    name = re.escape(receiver_text)
    fully_qualified = re.search(rf"\bjava\.io\.File\s+{name}\b", source_text)
    imported_type = re.search(r"\bimport\s+java\.io\.File\s*;", source_text)
    simple_declaration = imported_type and re.search(rf"\bFile\s+{name}\b", source_text)
    return bool(fully_qualified or simple_declaration)


def _java_is_jdk_http_request_builder_name(function: _Function, receiver_name: str, call) -> bool:
    bindings = []
    for declaration in function.assignments:
        if declaration.type != "local_variable_declaration" or declaration.start_byte >= call.start_byte:
            continue
        scope = declaration.parent
        while scope is not None and scope.type not in {
            "block", "constructor_body", "switch_block", "for_statement",
            "enhanced_for_statement", "lambda_expression",
        }:
            scope = scope.parent
        if scope is None or not scope.start_byte <= call.start_byte < scope.end_byte:
            continue
        declared_type = declaration.child_by_field_name("type")
        typed_builder = (
            declared_type is not None
            and _text(function.source, declared_type).replace(" ", "")
            in {"java.net.http.HttpRequest.Builder", "HttpRequest.Builder"}
        )
        for variable in _walk(declaration):
            if variable.type != "variable_declarator":
                continue
            name = variable.child_by_field_name("name")
            if name is None or _text(function.source, name) != receiver_name:
                continue
            value = variable.child_by_field_name("value")
            bindings.append((
                declaration.start_byte,
                typed_builder or _java_is_jdk_http_request_builder_factory(value, function.source),
            ))
    return bool(bindings and max(bindings, key=lambda item: item[0])[1])


def _java_is_url_value(function: _Function, receiver, call) -> bool:
    if receiver.type == "object_creation_expression":
        constructed_type = receiver.child_by_field_name("type")
        return (
            constructed_type is not None
            and _text(function.source, constructed_type).rsplit(".", 1)[-1] == "URL"
        )
    if receiver.type == "method_invocation":
        if _java_call_name(receiver, function.source) != "toURL":
            return False
        uri_value = receiver.child_by_field_name("object")
        if uri_value is None:
            return False
        if uri_value.type == "identifier":
            return _java_is_declared_receiver_type(
                function, _text(function.source, uri_value), call, {"URI"}
            )
        return (
            uri_value.type == "method_invocation"
            and _java_call_name(uri_value, function.source) == "create"
            and _text(function.source, uri_value.child_by_field_name("object")).rsplit(".", 1)[-1] == "URI"
        )
    return (
        receiver.type == "identifier"
        and _java_is_declared_receiver_type(function, _text(function.source, receiver), call, {"URL"})
    )


def _java_command_array_shell_flow(
    function: _Function,
    array_expression,
    sink_call,
    tainted: set[str],
) -> list | None:
    """Resolve a simple local Java string array used as a shell command."""
    source = function.source

    def initializer(node):
        if node is None:
            return None
        if node.type == "array_initializer":
            return node
        if node.type == "array_creation_expression":
            return node.child_by_field_name("value")
        return None

    pending_variants = []
    if array_expression.type == "identifier":
        array_name = _text(source, array_expression)
        declarations = []
        for statement in function.assignments:
            if statement.type != "local_variable_declaration" or statement.start_byte >= sink_call.start_byte:
                continue
            for node in _walk(statement):
                if node.type != "variable_declarator":
                    continue
                name = node.child_by_field_name("name")
                if name is not None and _text(source, name) == array_name:
                    declarations.append(node)
        if len(declarations) != 1:
            return None
        array_declaration = declarations[0]
        array_value = array_declaration.child_by_field_name("value")
        if array_value is not None:
            if initializer(array_value) is not None:
                pending_variants.append((initializer(array_value), array_declaration, array_value.start_byte))
            elif _text(source, array_value).strip() != "null":
                return None
        for statement in function.assignments:
            if not array_declaration.start_byte < statement.start_byte < sink_call.start_byte:
                continue
            if statement.type != "assignment_expression":
                continue
            left = statement.child_by_field_name("left")
            right = statement.child_by_field_name("right")
            if left is None or _text(source, left).strip() != array_name:
                continue
            if right is None or initializer(right) is None:
                return None
            pending_variants.append((initializer(right), statement, right.start_byte))
    else:
        array_initializer = initializer(array_expression)
        if array_initializer is None:
            return None
        pending_variants.append((array_initializer, array_expression, array_expression.start_byte))

    def branch_signature(node) -> tuple[tuple[int, str], ...]:
        signature = []
        child = node
        parent = child.parent
        while parent is not None and parent is not function.node:
            if parent.type == "if_statement":
                consequence = parent.child_by_field_name("consequence")
                alternative = parent.child_by_field_name("alternative")
                branch = "then" if consequence is not None and child == consequence else "else" if alternative is not None and child == alternative else "other"
                signature.append((parent.start_byte, branch))
            child, parent = parent, parent.parent
        return tuple(signature)

    def compatible(*signatures: tuple[tuple[int, str], ...]) -> bool:
        branches: dict[int, str] = {}
        for signature in signatures:
            for conditional, branch in signature:
                prior = branches.get(conditional)
                if prior is not None and prior != branch:
                    return False
                branches[conditional] = branch
        return True

    def literal_options(node, array_position) -> list[tuple[str, tuple[tuple[int, str], ...], int, object]]:
        if node.type == "string_literal":
            try:
                value = python_ast.literal_eval(_text(source, node))
            except (RecursionError, SyntaxError, ValueError):
                return []
            return [(value, branch_signature(node), node.start_byte, node)] if isinstance(value, str) else []
        if node.type != "identifier":
            return []
        name = _text(source, node)
        writes: list[tuple[object, tuple[tuple[int, str], ...], int]] = []
        for statement in function.assignments:
            if statement.start_byte >= array_position:
                continue
            for candidate in _walk(statement):
                if candidate.type == "variable_declarator":
                    target = candidate.child_by_field_name("name")
                    value = candidate.child_by_field_name("value")
                    if target is not None and _text(source, target) == name and value is not None:
                        writes.append((value, branch_signature(candidate), value.start_byte))
                elif candidate.type == "assignment_expression":
                    target = candidate.child_by_field_name("left")
                    value = candidate.child_by_field_name("right")
                    if target is not None and target.type == "identifier" and _text(source, target) == name and value is not None:
                        writes.append((value, branch_signature(candidate), value.start_byte))
        options = []
        for value_node, signature, position in writes:
            if value_node.type != "string_literal":
                return []
            try:
                value = python_ast.literal_eval(_text(source, value_node))
            except (RecursionError, SyntaxError, ValueError):
                return []
            if not isinstance(value, str):
                return []
            if any(
                later_position > position and compatible(signature, later_signature)
                for _later_value, later_signature, later_position in writes
            ):
                continue
            options.append((value, signature, position, value_node))
        return options

    variants = []
    for array_node, variant_owner, position in pending_variants:
        variants.append((list(array_node.named_children), branch_signature(variant_owner), position))
    for variant_index, (elements, array_branch, array_position) in enumerate(variants):
        if len(elements) < 3:
            continue
        if any(
            later_position > array_position and compatible(array_branch, later_branch)
            for _later_elements, later_branch, later_position in variants[variant_index + 1:]
        ):
            continue
        shell_options = literal_options(elements[0], array_position)
        flag_options = literal_options(elements[1], array_position)
        for executable, shell_branch, _shell_pos, shell_node in shell_options:
            if not re.search(r"(?:^|[/\\])(?:sh|bash|zsh|cmd|powershell)(?:\.exe)?$", executable, re.IGNORECASE):
                continue
            for flag, flag_branch, _flag_pos, flag_node in flag_options:
                if flag.casefold() not in {"-c", "/c", "-command"}:
                    continue
                if not compatible(array_branch, shell_branch, flag_branch):
                    continue
                for argument in elements[2:]:
                    if _contains_identifier(argument, source, tainted) and compatible(
                        array_branch, shell_branch, flag_branch, branch_signature(argument),
                    ):
                        return [shell_node, flag_node, argument]
    return None


def _java_local_array_elements(function: _Function, expression, sink_call) -> list | None:
    """Read a uniquely initialized local array without following later writes."""
    source = function.source
    if expression.type == "identifier":
        name = _text(source, expression)
        declarations = []
        for statement in function.assignments:
            if statement.type != "local_variable_declaration" or statement.start_byte >= sink_call.start_byte:
                continue
            for node in _walk(statement):
                if node.type != "variable_declarator":
                    continue
                target = node.child_by_field_name("name")
                if target is not None and _text(source, target) == name:
                    declarations.append(node)
        if len(declarations) != 1:
            return None
        declaration = declarations[0]
        value = declaration.child_by_field_name("value")
        if value is None:
            return None
        if any(
            statement.type == "assignment_expression"
            and statement.start_byte > declaration.start_byte
            and statement.start_byte < sink_call.start_byte
            and statement.child_by_field_name("left") is not None
            and _text(source, statement.child_by_field_name("left")).strip() == name
            for statement in function.assignments
        ):
            return None
        expression = value
    if expression.type == "array_creation_expression":
        expression = expression.child_by_field_name("value")
    if expression is None or expression.type != "array_initializer":
        return None
    return list(expression.named_children)


def _java_script_resources_returned_by(helper: _Function) -> set[str]:
    """Resolve classpath script names returned through a local String alias."""
    source = helper.source
    returned_names = set()
    for node in _walk(helper.node):
        if node.type != "return_statement" or not node.named_children:
            continue
        returned_names.update(
            child.text.decode("utf-8", errors="replace")
            for child in _walk(node.named_children[0])
            if child.type == "identifier"
        )
    resources = set()
    for statement in helper.assignments:
        if statement.type == "local_variable_declaration":
            candidates = [n for n in _walk(statement) if n.type == "variable_declarator"]
        elif statement.type == "assignment_expression":
            candidates = [statement]
        else:
            continue
        for candidate in candidates:
            if candidate.type == "variable_declarator":
                target = candidate.child_by_field_name("name")
                value = candidate.child_by_field_name("value")
            else:
                target = candidate.child_by_field_name("left")
                value = candidate.child_by_field_name("right")
            if target is None or _text(source, target) not in returned_names or value is None:
                continue
            for call in _walk(value):
                if call.type != "method_invocation" or _java_call_name(call, source) != "getFileFromClasspath":
                    continue
                args = _java_arguments(call, source)
                if not args or args[0].type != "string_literal":
                    continue
                try:
                    resource = python_ast.literal_eval(_text(source, args[0]))
                except (RecursionError, SyntaxError, ValueError):
                    continue
                if isinstance(resource, str) and resource and Path(resource).name == resource:
                    resources.add(resource)
    return resources


def _java_environment_script_command_flow(
    function: _Function,
    call,
    tainted: set[str],
    repo_path: Path,
    unique_functions: dict[tuple[str, str], _Function],
    outgoing_edges: list[CallEdge],
) -> bool:
    """Prove tainted exec environment reaches an interpreted local script."""
    args = _java_arguments(call, function.source)
    if len(args) < 2:
        return False
    command_elements = _java_local_array_elements(function, args[0], call)
    environment_elements = _java_local_array_elements(function, args[1], call)
    if not command_elements or len(command_elements) != 1 or not environment_elements:
        return False
    if not any(_contains_identifier(item, function.source, tainted) for item in environment_elements):
        return False
    command_value = command_elements[0]
    if command_value.type != "identifier":
        return False
    command_name = _text(function.source, command_value)
    assignments = []
    for statement in function.assignments:
        if statement.start_byte >= call.start_byte or statement.type != "local_variable_declaration":
            continue
        assignments.extend(
            node for node in _walk(statement)
            if node.type == "variable_declarator"
            and node.child_by_field_name("name") is not None
            and _text(function.source, node.child_by_field_name("name")) == command_name
        )
    if len(assignments) != 1:
        return False
    command_initializer = assignments[0].child_by_field_name("value")
    if command_initializer is None or command_initializer.type != "method_invocation":
        return False
    target_helpers = []
    for edge in outgoing_edges:
        edge_call = _java_edge_call(function, edge)
        if edge_call is None or edge_call.start_byte != command_initializer.start_byte:
            continue
        helper = unique_functions.get((edge.callee_file, edge.callee))
        if helper is not None:
            target_helpers.append(helper)
    if len(target_helpers) != 1:
        return False
    resource_names = _java_script_resources_returned_by(target_helpers[0])
    if not resource_names:
        return False

    scripts = []
    for resource in sorted(resource_names):
        for relative in (
            Path("src/main/resources") / resource,
            Path("src/test/resources") / resource,
            Path("resources") / resource,
        ):
            script = repo_path / relative
            contents = read_bytes_or_none(script, max_bytes=128 * 1024)
            if contents is not None:
                scripts.append((script.suffix.casefold(), contents.decode("utf-8", errors="replace")))
    for suffix, script in scripts:
        if suffix in {".sh", ".bash", ".zsh"} and re.search(
            r"(?im)^\s*eval\b[^\r\n]*\$\{?[A-Za-z_][A-Za-z0-9_]*\}?[^\r\n]*$", script,
        ):
            return True
        if suffix in {".bat", ".cmd"} and re.search(
            r"(?im)^\s*(?:call\s+)?%[A-Za-z_][A-Za-z0-9_]*%\s*(?:[&|].*)?$", script,
        ):
            return True
    return False


def _java_process_builder_shell_flow(
    function: _Function,
    receiver_name: str,
    start_call,
    tainted: set[str],
    class_index: dict[str, list[dict[str, object]]],
) -> int | None:
    """Follow a local ProcessBuilder command only while its state is unambiguous."""
    if "ProcessBuilder" in class_index or not _java_is_declared_receiver_type(
        function, receiver_name, start_call, {"ProcessBuilder"}, class_index,
    ):
        return None

    source = function.source
    declarations = []
    for statement in function.assignments:
        if statement.type != "local_variable_declaration" or statement.start_byte >= start_call.start_byte:
            continue
        for declaration in _walk(statement):
            if declaration.type != "variable_declarator":
                continue
            name = declaration.child_by_field_name("name")
            if name is not None and _text(source, name) == receiver_name:
                declarations.append(declaration)
    if len(declarations) != 1:
        return None

    declaration = declarations[0]
    value = declaration.child_by_field_name("value")
    if value is None or value.type != "object_creation_expression":
        return None
    built_type = value.child_by_field_name("type")
    if built_type is None or _text(source, built_type).rsplit(".", 1)[-1] != "ProcessBuilder":
        return None

    def in_control_flow(node) -> bool:
        current = node.parent
        while current is not None and current is not function.node:
            if current.type in {
                "if_statement", "for_statement", "enhanced_for_statement", "while_statement",
                "do_statement", "switch_expression", "switch_statement", "conditional_expression",
                "try_statement", "catch_clause", "synchronized_statement", "lambda_expression",
            }:
                return True
            current = current.parent
        return None

    if in_control_flow(declaration):
        return None

    arguments = _java_arguments(value, source)
    command_proof_line = None

    def list_builder_arguments(list_name: str, command_call) -> list | None:
        """Resolve a local command list only while its mutations are explicit."""
        declarations = []
        for statement in function.assignments:
            if statement.type != "local_variable_declaration" or statement.start_byte >= command_call.start_byte:
                continue
            for candidate in _walk(statement):
                if candidate.type != "variable_declarator":
                    continue
                name = candidate.child_by_field_name("name")
                if name is not None and _text(source, name) == list_name:
                    declarations.append(candidate)
        if len(declarations) != 1:
            return None
        declaration = declarations[0]
        declaration_statement = declaration.parent
        if declaration_statement is None or declaration_statement.type != "local_variable_declaration":
            return None
        type_node = declaration_statement.child_by_field_name("type")
        initializer = declaration.child_by_field_name("value")
        if type_node is None or initializer is None or initializer.type != "object_creation_expression":
            return None
        declared_name = _text(source, type_node).split("<", 1)[0].rsplit(".", 1)[-1]
        constructed = initializer.child_by_field_name("type")
        constructed_name = (
            _text(source, constructed).split("<", 1)[0].rsplit(".", 1)[-1]
            if constructed else ""
        )
        safe_list_types = {"List", "ArrayList", "LinkedList", "Vector"}
        if declared_name not in safe_list_types or constructed_name not in safe_list_types - {"List"}:
            return None
        if declaration.start_byte >= command_call.start_byte:
            return None

        items = []

        def branch_signature(node) -> tuple[tuple[int, str], ...]:
            signature = []
            child = node
            parent = child.parent
            while parent is not None and parent is not function.node:
                if parent.type == "if_statement":
                    consequence = parent.child_by_field_name("consequence")
                    alternative = parent.child_by_field_name("alternative")
                    branch = "then" if consequence is not None and child == consequence else "else" if alternative is not None and child == alternative else "other"
                    signature.append((parent.start_byte, branch))
                child, parent = parent, parent.parent
            return tuple(signature)

        for statement in function.assignments:
            if not declaration.start_byte < statement.start_byte < start_call.start_byte:
                continue
            if statement.type == "assignment_expression":
                left = statement.child_by_field_name("left")
                if left is not None and _text(source, left).strip() == list_name:
                    return None
            for candidate in _walk(statement):
                if candidate.type != "method_invocation":
                    continue
                if candidate.start_byte == command_call.start_byte:
                    continue
                owner = candidate.child_by_field_name("object")
                if owner is None or owner.type != "identifier" or _text(source, owner) != list_name:
                    if any(_contains_identifier(arg, source, {list_name}) for arg in _java_arguments(candidate, source)):
                        return None
                    continue
                method = _java_call_name(candidate, source).casefold()
                call_args = _java_arguments(candidate, source)
                if method != "add" or len(call_args) != 1:
                    return None
                items.append((call_args[0], branch_signature(candidate)))

        def compatible(*signatures: tuple[tuple[int, str], ...]) -> bool:
            branches: dict[int, str] = {}
            for signature in signatures:
                for conditional, branch in signature:
                    prior = branches.get(conditional)
                    if prior is not None and prior != branch:
                        return False
                    branches[conditional] = branch
            return True

        for shell_index, (shell_node, shell_branch) in enumerate(items):
            try:
                executable = python_ast.literal_eval(_text(source, shell_node))
            except (RecursionError, SyntaxError, ValueError):
                continue
            if not isinstance(executable, str) or not re.search(
                r"(?:^|[/\\])(?:sh|bash|zsh|cmd|powershell)(?:\.exe)?$", executable, re.IGNORECASE,
            ):
                continue
            for flag_index in range(shell_index + 1, len(items)):
                flag_node, flag_branch = items[flag_index]
                try:
                    flag = python_ast.literal_eval(_text(source, flag_node))
                except (RecursionError, SyntaxError, ValueError):
                    continue
                if not isinstance(flag, str) or flag.casefold() not in {"-c", "/c", "-command"}:
                    continue
                for tainted_index in range(flag_index + 1, len(items)):
                    tainted_node, tainted_branch = items[tainted_index]
                    if _contains_identifier(tainted_node, source, tainted) and compatible(
                        shell_branch, flag_branch, tainted_branch,
                    ):
                        return [shell_node, flag_node, tainted_node]
        return None

    if len(arguments) == 1 and arguments[0].type == "identifier":
        resolved = list_builder_arguments(_text(source, arguments[0]), value)
        if resolved is not None:
            arguments = resolved
        else:
            resolved_array = _java_command_array_shell_flow(
                function, arguments[0], value, tainted,
            )
            if resolved_array is not None:
                arguments = resolved_array
                command_proof_line = value.start_point[0] + 1
            else:
                command_proof_line = None
    else:
        command_proof_line = None

    for statement in function.assignments:
        if not declaration.start_byte < statement.start_byte < start_call.start_byte:
            continue
        if in_control_flow(statement):
            # A conditional write can change which command reaches start().
            # Leave that state unresolved until the path-sensitive builder
            # model can prove it.
            if statement.type == "assignment_expression":
                left = statement.child_by_field_name("left")
                if left is not None and _text(source, left).strip() == receiver_name:
                    return None
            if any(
                node.type == "method_invocation"
                and _java_call_name(node, source) == "command"
                and node.child_by_field_name("object") is not None
                and _text(source, node.child_by_field_name("object")).strip() == receiver_name
                for node in _walk(statement)
            ):
                    return None
        if statement.type == "assignment_expression":
            left = statement.child_by_field_name("left")
            right = statement.child_by_field_name("right")
            if left is not None and _text(source, left).strip() == receiver_name:
                if (
                    right is not None
                    and right.type == "object_creation_expression"
                    and right.child_by_field_name("type") is not None
                    and _text(source, right.child_by_field_name("type")).rsplit(".", 1)[-1] == "ProcessBuilder"
                ):
                    arguments = _java_arguments(right, source)
                else:
                    arguments = []
        for node in _walk(statement):
            if node.type != "method_invocation":
                continue
            owner = node.child_by_field_name("object")
            method_name = _java_call_name(node, source).casefold()
            if method_name == "command" and owner is not None and _text(source, owner).strip() == receiver_name:
                command_arguments = _java_arguments(node, source)
                command_proof_line = None
                if len(command_arguments) == 1:
                    command_list = command_arguments[0]
                    if command_list.type == "method_invocation":
                        command_proof_line = None
                        factory = _java_call_name(command_list, source).casefold()
                        factory_owner = command_list.child_by_field_name("object")
                        owner_name = _text(source, factory_owner).rsplit(".", 1)[-1] if factory_owner else ""
                        if (factory == "of" and owner_name == "List") or (
                            factory == "aslist" and owner_name == "Arrays"
                        ):
                            command_arguments = _java_arguments(command_list, source)
                    elif command_list.type == "identifier":
                        resolved = list_builder_arguments(_text(source, command_list), node)
                        if resolved is not None:
                            command_arguments = resolved
                            command_proof_line = None
                        else:
                            resolved_array = _java_command_array_shell_flow(
                                function, command_list, node, tainted,
                            )
                            if resolved_array is not None:
                                command_arguments = resolved_array
                                command_proof_line = node.start_point[0] + 1
                    else:
                        command_proof_line = None
                else:
                    command_proof_line = None
                arguments = command_arguments
            elif any(
                _contains_identifier(argument, source, {receiver_name})
                for argument in _java_arguments(node, source)
            ):
                # An unresolved helper can mutate the builder through an alias.
                return None

    if len(arguments) < 3:
        return None
    try:
        executable = python_ast.literal_eval(_text(source, arguments[0]))
        shell_flag = python_ast.literal_eval(_text(source, arguments[1]))
    except (RecursionError, SyntaxError, ValueError):
        return None
    if not isinstance(executable, str) or not isinstance(shell_flag, str):
        return None
    if not re.search(r"(?:^|[/\\])(?:sh|bash|zsh|cmd|powershell)(?:\.exe)?$", executable, re.IGNORECASE):
        return None
    if shell_flag.casefold() not in {"-c", "/c", "-command"}:
        return None

    tainted_argument = next((
        argument.start_point[0] + 1
        for argument in arguments[2:]
        if _contains_identifier(argument, source, tainted)
    ), None)
    return command_proof_line or tainted_argument


def _java_command_sink(
    function: _Function,
    call,
    tainted: set[str],
    class_index: dict[str, list[dict[str, object]]],
    repo_path: Path,
    unique_functions: dict[tuple[str, str], _Function],
    outgoing_edges: list[CallEdge],
) -> tuple[bool, int | None]:
    """Recognize request-tainted values reaching an explicitly invoked shell."""
    name = _java_call_name(call, function.source).casefold()
    receiver_node = call.child_by_field_name("object")
    receiver = _text(function.source, receiver_node).casefold()
    if (
        name == "start"
        and receiver_node is not None
        and receiver_node.type == "identifier"
    ):
        command_line = _java_process_builder_shell_flow(
            function, _text(function.source, receiver_node), call, tainted, class_index,
        )
        if command_line is not None:
            return True, command_line
    runtime_alias = (
        name == "exec"
        and receiver_node is not None
        and receiver_node.type == "identifier"
        and "Runtime" not in class_index
        and _java_is_declared_receiver_type(
            function, _text(function.source, receiver_node), call, {"Runtime"}, class_index,
        )
    )
    if not (
        (name == "exec" and ("runtime" in receiver or runtime_alias))
        or (name == "start" and "processbuilder" in receiver)
    ):
        return False, None
    if name == "exec":
        command_arguments = _java_arguments(call, function.source)
        if command_arguments and _java_command_array_shell_flow(function, command_arguments[0], call, tainted) is not None:
            return True, None
        if _java_environment_script_command_flow(
            function, call, tainted, repo_path, unique_functions, outgoing_edges,
        ):
            return True, None
    invocation = _text(function.source, call)
    if not re.search(r"\b(?:sh|bash|zsh|cmd|powershell)(?:\.exe)?\b", invocation, re.IGNORECASE):
        return False, None
    if not re.search(r'"[^\"]*(?:-c|/c|-command)[^\"]*"', invocation, re.IGNORECASE):
        return False, None
    return _contains_identifier(call, function.source, tainted), None
def _java_open_redirect_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _java_call_name(call, function.source).casefold() != "sendredirect":
        return False
    arguments = _java_arguments(call, function.source)
    return bool(arguments) and (
        _java_is_source(arguments[0], function.source) or _contains_identifier(arguments[0], function.source, tainted)
    )


def _java_regex_pattern_text(function: _Function, node, before_byte: int) -> str | None:
    if node is None:
        return None
    if node.type == "string_literal":
        raw = _text(function.source, node)
        return raw[1:-1] if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"' else None
    if node.type == "method_invocation":
        if _java_call_name(node, function.source).casefold() != "compile":
            return None
        receiver = _text(function.source, node.child_by_field_name("object")).rsplit(".", 1)[-1]
        if receiver != "Pattern":
            return None
        arguments = _java_arguments(node, function.source)
        return _java_regex_pattern_text(function, arguments[0], node.start_byte) if arguments else None
    if node.type != "identifier":
        return None
    name = _text(function.source, node)
    value = None
    for assignment in function.assignments:
        if assignment.start_byte >= before_byte:
            break
        if assignment.type == "local_variable_declaration":
            candidates = [item for item in _walk(assignment) if item.type == "variable_declarator"]
        elif assignment.type == "assignment_expression":
            candidates = [assignment]
        else:
            candidates = []
        for candidate in candidates:
            left = candidate.child_by_field_name("name") or candidate.child_by_field_name("left")
            right = candidate.child_by_field_name("value") or candidate.child_by_field_name("right")
            if left is not None and right is not None and left.type == "identifier" and _text(function.source, left) == name:
                value = _java_regex_pattern_text(function, right, candidate.start_byte)
    return value


def _java_redos_sink(function: _Function, call, tainted: set[str]) -> bool:
    if call.type != "method_invocation":
        return False
    name = _java_call_name(call, function.source).casefold()
    receiver = call.child_by_field_name("object")
    arguments = _java_arguments(call, function.source)
    pattern = value = None
    if name == "matches" and receiver is not None and _text(function.source, receiver).rsplit(".", 1)[-1] == "Pattern":
        if len(arguments) >= 2:
            pattern, value = arguments[0], arguments[1]
    elif name in {"matches", "find", "lookingat"} and receiver is not None:
        matcher = receiver if receiver.type == "method_invocation" and _java_call_name(receiver, function.source).casefold() == "matcher" else None
        if matcher is not None:
            matcher_args = _java_arguments(matcher, function.source)
            pattern = _java_regex_pattern_text(function, matcher.child_by_field_name("object"), matcher.start_byte)
            value = matcher_args[0] if matcher_args else None
        elif name == "matches" and arguments:
            pattern, value = arguments[0], receiver
    if pattern is None or value is None:
        return False
    if not (_java_is_source(value, function.source) or _contains_identifier(value, function.source, tainted)):
        return False
    if isinstance(pattern, str):
        pattern_text = pattern
    else:
        pattern_text = _java_regex_pattern_text(function, pattern, call.start_byte)
    return pattern_text is not None and _redos_pattern_is_dangerous(pattern_text)


def _java_template_sink(function: _Function, node, tainted: set[str]) -> bool:
    if node.type != "object_creation_expression":
        return False
    created_type = _text(function.source, node.child_by_field_name("type")).rsplit(".", 1)[-1]
    if created_type != "Template":
        return False
    arguments = _java_arguments(node, function.source)
    if len(arguments) < 2 or "StringReader" not in _text(function.source, arguments[1]):
        return False
    return _java_is_source(arguments[1], function.source) or _contains_identifier(arguments[1], function.source, tainted)


def _java_jndi_sink(function: _Function, call, tainted: set[str]) -> bool:
    if call.type != "method_invocation" or _java_call_name(call, function.source).casefold() != "lookup":
        return False
    receiver = _text(function.source, call.child_by_field_name("object")).casefold()
    if not any(name in receiver for name in ("context", "initialcontext", "dircontext")):
        return False
    arguments = _java_arguments(call, function.source)
    return bool(arguments) and (
        _java_is_source(arguments[0], function.source)
        or _contains_identifier(arguments[0], function.source, tainted)
    )


def _java_nosql_sink(function: _Function, call, tainted: set[str]) -> bool:
    """Detect tainted serialized documents used as Mongo query structures."""
    if call.type != "method_invocation" or _java_call_name(call, function.source).casefold() not in _JAVA_NOSQL_QUERY_METHODS:
        return False
    arguments = _java_arguments(call, function.source)
    if not arguments:
        return False
    method = _java_call_name(call, function.source).casefold()
    # Mongo update and replacement APIs accept both a filter and a document
    # whose keys/operators change database behavior. Other query APIs use arg 0.
    query_indexes = {0, 1} if method in {
        "updateone", "updatemany", "updatefirst", "updatemulti", "replaceone", "upsert",
        "findandmodify", "findoneandupdate", "findoneandreplace",
    } else {0}
    for index in query_indexes:
        if index >= len(arguments):
            continue
        query = arguments[index]
        query_text = _text(function.source, query)
        if re.search(r"\b(?:Document|BsonDocument|BasicDBObject)\s*\.\s*parse\s*\(", query_text) and (
            _java_is_source(query, function.source)
            or _contains_identifier(query, function.source, tainted)
        ):
            return True
    return False


# -- return-value and alias flow adapter ---------------------------------------

_JAVA_MUTATORS = frozenset({
    "append", "insert", "add", "addAll", "put", "putAll", "push", "offer", "set", "setAttribute",
    "addFirst", "addLast", "putIfAbsent", "setLength", "remove", "clear", "removeIf", "retainAll",
    "replace", "replaceAll", "compute", "computeIfAbsent", "computeIfPresent", "merge", "sort",
})
_java_path = make_path_of({"field_access"}, {"identifier", "this"})
_java_base = make_base_of(
    {"identifier", "this"},
    {"field_access": "object", "array_access": "array", "method_invocation": "object",
     "parenthesized_expression": None, "cast_expression": "value"},
)


def _java_call_parts(call, source: bytes):
    if call.type == "method_invocation":
        return _java_name(call, source), call.child_by_field_name("object")
    if call.type == "object_creation_expression":
        return _text(source, call.child_by_field_name("type")), None
    return "", None


def _java_return_expressions(function: _Function):
    body = function.node.child_by_field_name("body")
    if body is None:
        return None
    return [
        node.named_children[0] for node in _walk_java_scope(body)
        if node.type == "return_statement" and node.named_children
    ]


def _java_store_targets(left, source: bytes) -> list[tuple[str, bool]]:
    if left.type == "field_access":
        path = _java_path(left, source)
        if path is not None:
            return [(path, True)]
    base = _java_base(left, source)
    return [(base, False)] if base else []


def _java_bindings(function: _Function) -> list[Binding]:
    body = function.node.child_by_field_name("body")
    if body is None:
        return []
    source = function.source
    found: list[Binding] = []
    for node in _walk_java_scope(body):
        kind = node.type
        if kind == "assignment_expression":
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            if left is None or right is None or left.type == "identifier":
                continue
            compound = _java_compound(node, source)
            targets = _java_store_targets(left, source)
            if targets:
                found.append(Binding(
                    node.start_byte, tuple(name for name, _ in targets), (right,),
                    strong=not compound and all(strong for _, strong in targets),
                ))
        elif kind == "enhanced_for_statement":
            name, value = node.child_by_field_name("name"), node.child_by_field_name("value")
            if name is not None and value is not None:
                found.append(Binding(node.start_byte, (_text(source, name),), (value,)))
        elif kind == "resource":
            name, value = node.child_by_field_name("name"), node.child_by_field_name("value")
            if name is not None and value is not None:
                found.append(Binding(node.start_byte, (_text(source, name),), (value,)))
        elif kind == "method_invocation":
            name, receiver = _java_call_parts(node, source)
            arguments = _java_arguments(node, source)
            owner = _text(source, receiver) if receiver is not None else ""
            if owner == "Collections" and name == "addAll" and len(arguments) >= 2:
                base = _java_base(arguments[0], source)
                if base:
                    found.append(Binding(node.start_byte, (base,), tuple(arguments[1:])))
            elif owner == "System" and name == "arraycopy" and len(arguments) >= 3:
                base = _java_base(arguments[2], source)
                if base:
                    found.append(Binding(node.start_byte, (base,), (arguments[0],)))
    return found


_JAVA_CLASS_TYPES = {"class_declaration", "enum_declaration", "record_declaration", "interface_declaration"}


def _java_implicit_fields(function: _Function) -> frozenset[str]:
    """Instance fields of the enclosing class that bare names refer to inside this method."""
    owner = function.node.parent
    while owner is not None and owner.type not in _JAVA_CLASS_TYPES:
        owner = owner.parent
    body = owner.child_by_field_name("body") if owner is not None else None
    if body is None or any(child.type == "modifiers" and "static" in _text(function.source, child).split() for child in function.node.children):
        return frozenset()
    fields: set[str] = set()
    for member in body.named_children:
        if member.type != "field_declaration":
            continue
        modifiers = next((child for child in member.named_children if child.type == "modifiers"), None)
        if modifiers is not None and "static" in _text(function.source, modifiers).split():
            continue
        for declarator in member.children_by_field_name("declarator"):
            name = declarator.child_by_field_name("name")
            if name is not None:
                fields.add(_text(function.source, name))
    method_body = function.node.child_by_field_name("body")
    shadowed = set(function.parameters)
    for node in _walk(method_body) if method_body is not None else ():
        if node.type in {"variable_declarator", "formal_parameter", "catch_formal_parameter", "inferred_parameters"}:
            name = node.child_by_field_name("name")
            if name is not None:
                shadowed.add(_text(function.source, name))
    return frozenset(fields - shadowed)


def _java_parameter_types(node, source: bytes) -> list[str | None]:
    params = node.child_by_field_name("parameters")
    found = []
    for parameter in params.named_children if params is not None else ():
        kind = parameter.child_by_field_name("type")
        found.append(_text(source, kind) if kind is not None else None)
    return found


def _java_constructor_target(call, function, by_key):
    if call.type != "object_creation_expression":
        return None
    type_node = call.child_by_field_name("type")
    if type_node is None:
        return None
    name = _text(function.source, type_node).split("<", 1)[0].rsplit(".", 1)[-1]
    arguments = call.child_by_field_name("arguments")
    return pick_constructor(
        by_key, name, list(arguments.named_children) if arguments is not None else [],
        function.source, _java_declared_types(function),
    )


def _java_constructed_variable(call, source: bytes):
    parent = call.parent
    if parent is None:
        return None
    if parent.type == "variable_declarator" and parent.child_by_field_name("value") == call:
        name = parent.child_by_field_name("name")
        return _text(source, name) if name is not None else None
    if parent.type == "assignment_expression" and parent.child_by_field_name("right") == call:
        left = parent.child_by_field_name("left")
        return _java_path(left, source) if left is not None else None
    return None


def _java_declared_types(function: _Function) -> dict[str, str]:
    source = function.source
    found: dict[str, str] = {}
    params = function.node.child_by_field_name("parameters")
    body = function.node.child_by_field_name("body")
    nodes = [*(params.named_children if params is not None else ()), *(_walk(body) if body is not None else ())]
    for node in nodes:
        if node.type == "formal_parameter":
            kind, name = node.child_by_field_name("type"), node.child_by_field_name("name")
            if kind is not None and name is not None and (label := type_name(_text(source, kind))):
                found[_text(source, name)] = label
        elif node.type == "local_variable_declaration":
            kind = node.child_by_field_name("type")
            label = type_name(_text(source, kind)) if kind is not None else None
            for declarator in node.children_by_field_name("declarator"):
                name, value = declarator.child_by_field_name("name"), declarator.child_by_field_name("value")
                if label and name is not None:
                    found[_text(source, name)] = label
                elif name is not None and value is not None and value.type == "object_creation_expression":
                    created = value.child_by_field_name("type")
                    if created is not None and (label := type_name(_text(source, created))):
                        found[_text(source, name)] = label
    return found


_JAVA_ADAPTER = LanguageAdapter(
    language="java",
    walk_scope=_walk_java_scope,
    return_expressions=_java_return_expressions,
    arguments=lambda call, source: (_java_arguments(call, source), {}),
    edge_call=lambda function, edge: _java_edge_call(function, edge),
    bindings=_java_bindings,
    call_parts=_java_call_parts,
    path_types=frozenset({"field_access"}),
    identifier_types=frozenset({"identifier", "this"}),
    mutators=_JAVA_MUTATORS,
    state_pattern=re.compile(r"\bthis\b"),
    this_names=frozenset({"this"}),
    state_reads=True,
    implicit_fields=_java_implicit_fields,
    declared_types=_java_declared_types,
    constructor_target=_java_constructor_target,
    constructed_variable=_java_constructed_variable,
    path_of=_java_path,
    base_of=_java_base,
    plain_targets=lambda function: frozenset(
        _text(function.source, left)
        for item in function.assignments if item.type == "assignment_expression"
        if (left := item.child_by_field_name("left")) is not None and left.type == "identifier"
    ),
)


def _java_path_clean(node, source: bytes) -> bool:
    return node.type == "method_invocation" and _java_is_path_sanitizer(source, node)


def _java_ldap_is_sanitized(node, source: bytes) -> bool:
    if node is None or node.type != "method_invocation":
        return False
    receiver = _text(source, node.child_by_field_name("object"))
    name = _java_call_name(node, source)
    return is_ldap_filter_sanitizer("java", f"{receiver}.{name}" if receiver else name)


def _java_ldap_tainted_names_at(function: _Function, seeds: set[str], before_byte: int | None = None, fx=None) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        items = [assignment] if assignment.type == "assignment_expression" else [
            item for item in _walk(assignment) if item.type == "variable_declarator"
        ]
        for item in items:
            left = item.child_by_field_name("left") if item.type == "assignment_expression" else item.child_by_field_name("name")
            right = item.child_by_field_name("right") if item.type == "assignment_expression" else item.child_by_field_name("value")
            name = _taint_binding_name(left, function.source) if left is not None else None
            if name is None or right is None:
                continue
            if _java_ldap_is_sanitized(right, function.source):
                names.discard(name)
            elif fx_flows(fx, right, function.source, names, _java_is_source, _contains_identifier):
                names.add(name)
            else:
                names.discard(name)
    return names


def _java_ldap_sink(function: _Function, call, tainted: set[str]) -> bool:
    if call.type != "method_invocation" or _java_call_name(call, function.source).casefold() != "search":
        return False
    receiver = _text(function.source, call.child_by_field_name("object")).casefold()
    if not any(name in receiver for name in ("context", "dircontext", "ldaptemplate")):
        return False
    arguments = _java_arguments(call, function.source)
    if len(arguments) < 2:
        return False
    expression = arguments[1]
    return not _java_ldap_is_sanitized(expression, function.source) and (
        _java_is_source(expression, function.source) or _contains_identifier(expression, function.source, tainted)
    )


def _java_models() -> dict[str, ClassModel]:
    return {
        "general": ClassModel("general", _java_tainted_names_at, _java_is_source, _contains_identifier_base, _java_is_sanitized),
        "sensitive": ClassModel(
            "sensitive", _java_sensitive_names_at, _java_sensitive_request_source,
            _contains_identifier_base, lambda _node, _source: False,
        ),
        "html": ClassModel("html", _java_html_tainted_names_at, _java_is_source, _contains_identifier_base, _java_is_html_sanitized),
        "path": ClassModel("path", _java_path_tainted_names_at, _java_is_source, _contains_identifier_base, _java_path_clean),
        "ldap": ClassModel("ldap", _java_ldap_tainted_names_at, _java_is_source, _contains_identifier_base, _java_ldap_is_sanitized),
    }


def find_java_graph_sql_candidates(repo_path: Path, call_graph: CallGraph | None, endpoints: list[dict]) -> tuple[list[dict], list[dict]]:
    if call_graph is None:
        return [], [{"reason": "Aletheore call graph is unavailable for Java graph-taint analysis"}]
    if "java" in set(getattr(call_graph, "failed_languages", ())):
        return [], [{"reason": "Aletheore Java call-graph extraction failed"}]
    edges = trusted_call_edges(call_graph)
    if len(edges) > _MAX_CALL_EDGES:
        return [], [{"reason": f"Java graph-taint pass exceeded its {_MAX_CALL_EDGES}-edge limit"}]
    functions, skipped, class_index = _java_functions_and_classes(repo_path)
    unique = {key: values[0] for key, values in functions.items() if len(values) == 1}
    edges = [
        _java_resolve_unique_interface_implementation(edge, unique, class_index)
        for edge in edges
    ]
    outgoing: dict[tuple[str, str], list[CallEdge]] = {}
    for edge in edges:
        outgoing.setdefault((edge.caller_file, edge.caller), []).append(edge)
    models = _java_models()
    origin_model = ClassModel(
        "request_origin", _java_tainted_names_at, _java_is_origin_source,
        _contains_identifier_base, lambda _node, _source: False,
    )
    models[origin_model.name] = origin_model
    flow = Flow(_JAVA_ADAPTER, unique, outgoing, models)
    attach_inferred(flow, call_graph)
    findings: list[dict] = []
    seen: set[tuple[str, int, str, int, str]] = set()
    states_seen = set()
    route_endpoints = _route_endpoint_index(endpoints)
    for root in _route_functions(functions, endpoints):
        annotated_sources = set()
        sensitive_parameter_names: set[str] = set()
        sensitive_parameter_lines: list[int] = []
        params_node = root.node.child_by_field_name("parameters")
        frameworks = {
            endpoint["framework"] for endpoint in route_endpoints.get(root.path, [])
            if isinstance(endpoint, dict) and endpoint.get("file") == root.path
            and isinstance(endpoint.get("handler"), str)
            and endpoint["handler"].rsplit(".", 1)[-1] == root.name.rsplit(".", 1)[-1]
            and isinstance(endpoint.get("framework"), str)
        }
        if params_node is not None:
            for parameter in params_node.named_children:
                name = parameter.child_by_field_name("name")
                parameter_text = _text(root.source, parameter)
                if name is not None and (
                    request_source_text("java", parameter_text)
                    or any(
                        is_framework_handler_parameter_source("java", parameter_text, framework)
                        for framework in frameworks
                    )
                ):
                    annotated_sources.add(_text(root.source, name))
                if name is not None and is_sensitive_request_source("java", parameter_text):
                    sensitive_parameter_names.add(_text(root.source, name))
                    sensitive_parameter_lines.append(parameter.start_point[0] + 1)
        route_params = _route_parameter_names(root, route_endpoints)
        body = root.node.child_by_field_name("body")
        sources = [node for node in _walk_java_scope(body) if node.type in {"method_invocation", "field_access", "array_access"} and _java_is_source(node, root.source)] if body is not None else []
        sensitive_sources = [
            node for node in _walk_java_scope(body)
            if node.type in {"method_invocation", "field_access", "array_access"}
            and _java_sensitive_request_source(node, root.source)
        ] if body is not None else []
        seeds = annotated_sources | route_params | sensitive_parameter_names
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
        initial_hops = flow.returned_source_hops(root, flow_source_file)
        root_origin_names = _java_tainted_names_at(
            root, set(), None, flow.effects(root, origin_model),
        )
        pending: list[tuple[_Function, frozenset[str], frozenset[str], frozenset[str], frozenset[str], frozenset[str], tuple[dict, ...]]] = [
            (root, frozenset(seeds), frozenset(seeds), frozenset(seeds), frozenset(root_origin_names), frozenset(sensitive_parameter_names), initial_hops)
        ]
        while pending and len(states_seen) < _MAX_FLOW_STATES:
            current, seed_names, html_seed_names, path_seed_names, origin_names, sensitive_seed_names, hops = pending.pop()
            fx = {name: flow.effects(current, model) for name, model in models.items()}
            state = (current.key, seed_names, html_seed_names, path_seed_names, origin_names, sensitive_seed_names, root.path, source_line)
            if state in states_seen:
                continue
            states_seen.add(state)
            flow_crosses_file = (
                flow_source_file != root.path or current.path != root.path
                or any(hop["file"] != root.path for hop in hops)
            )
            for sink in current.calls:
                    cors_flow = _java_cors_reflection_sink(
                        current, sink, set(origin_names), fx["request_origin"],
                    )
                    names = _java_tainted_names_at(current, set(seed_names), sink.start_byte, fx["general"])
                    sensitive_names = _java_sensitive_names_at(
                        current, set(sensitive_seed_names), sink.start_byte, fx["sensitive"],
                    )
                    html_names = _java_html_tainted_names_at(current, set(html_seed_names), sink.start_byte, fx["html"])
                    with use_fx(fx["general"]):
                        sql_flow = _java_is_sql_sink(current, sink, names)
                        xpath_flow = _java_xpath_sink(current, sink, names, class_index)
                        ssrf_flow = _java_ssrf_sink(current, sink, names, class_index)
                        command_flow, command_input_line = _java_command_sink(
                            current, sink, names, class_index, repo_path, unique,
                            outgoing.get(current.key, []),
                        )
                        redirect_flow = _java_open_redirect_sink(current, sink, names)
                        template_flow = _java_template_sink(current, sink, names)
                        xxe_flow = _java_is_xxe_sink(current, sink, names)
                        jndi_flow = _java_jndi_sink(current, sink, names)
                        nosql_flow = _java_nosql_sink(current, sink, names)
                        redos_flow = _java_redos_sink(current, sink, names)
                    ldap_names = _java_ldap_tainted_names_at(current, set(seed_names), sink.start_byte, fx["ldap"])
                    with use_fx(fx["ldap"]):
                        ldap_flow = _java_ldap_sink(current, sink, ldap_names)
                    path_names = _java_path_tainted_names_at(current, set(path_seed_names), sink.start_byte, fx["path"])
                    with use_fx(fx["path"]):
                        path_flow = _java_path_traversal_sink(current, sink, path_names)
                    with use_fx(fx["html"]):
                        xss_flow = _java_is_xss_sink(current, sink, html_names)
                    header_log_flow = _java_header_log_sink(current, sink, names)
                    with use_fx(fx["sensitive"]):
                        sensitive_log_flow = _java_sensitive_log_sink(current, sink, sensitive_names)
                    if not sql_flow and not xpath_flow and not ssrf_flow and not command_flow and not path_flow and not xss_flow and not redirect_flow and not template_flow and not xxe_flow and not jndi_flow and not ldap_flow and not nosql_flow and not redos_flow and not header_log_flow and not cors_flow and not sensitive_log_flow:
                        continue
                    line = sink.start_point[0] + 1
                    cors_value = _java_arguments(sink, current.source)[-1] if cors_flow else None
                    candidate_source_file = current.path if cors_flow else flow_source_file
                    candidate_source_line = cors_value.start_point[0] + 1 if cors_value is not None else source_line
                    if sensitive_log_flow:
                        candidate_source_file = root.path
                        candidate_source_line = sensitive_source_line
                    # The local proof is sink-generic: it traces the value at
                    # a sink through assignments, constant branches, and safe
                    # collection reads. Apply it to every Java security sink,
                    # not only SQL, so dead input paths do not become XSS,
                    # LDAP, command, or path candidates either.
                    if finding_uses_only_proven_dead_java_input(
                        repo_path / current.path, command_input_line or line,
                        set(names | html_names | path_names),
                        sink_method_names=(
                            {"add"} if command_input_line is not None and re.search(
                                rb"\.\s*add\s*\(",
                                current.source.splitlines()[command_input_line - 1],
                            ) else
                            {"evaluate", "compile"} if xpath_flow else None
                        ),
                    ):
                        continue
                    flow_prefix = "java-graph-cross-file-" if flow_crosses_file else "java-graph-route-"
                    rule_id = (
                        "java-graph-sensitive-data-in-logs" if sensitive_log_flow else
                        flow_prefix + "cors-origin-reflection" if cors_flow else
                        flow_prefix + "ssrf" if ssrf_flow else
                        flow_prefix + "command-injection" if command_flow else
                        flow_prefix + "path-traversal" if path_flow else
                        flow_prefix + "xpath-injection" if xpath_flow else
                        flow_prefix + "reflected-xss" if xss_flow else
                        flow_prefix + "open-redirect" if redirect_flow else
                        flow_prefix + "template-injection" if template_flow else
                        flow_prefix + "xxe" if xxe_flow else
                        flow_prefix + "jndi-injection" if jndi_flow else
                        flow_prefix + "ldap-injection" if ldap_flow else
                        flow_prefix + "redos" if redos_flow else
                        flow_prefix + "nosql-injection" if nosql_flow else
                        flow_prefix + "header-log-injection" if header_log_flow else
                        flow_prefix + "sql-injection"
                    )
                    identity = (current.path, line, root.path, source_line, rule_id)
                    if identity in seen:
                        continue
                    seen.add(identity)
                    guard = guard_annotation(
                        "java", flow, root, hops, current, sink,
                        set(names | sensitive_names | html_names | path_names), rule_id,
                    )
                    findings.append({
                        "tool": "aletheore_graph", "rule_id": rule_id,
                        "rule_name": (
                            "Sensitive request data may reach a Java logger through Aletheore's resolved call graph"
                            if sensitive_log_flow else
                            "Request Origin may be reflected into Access-Control-Allow-Origin while credentials are enabled"
                            if cors_flow else
                            "Request input may reach an outbound HTTP URL through Aletheore's resolved route call graph"
                            if ssrf_flow else "Request input may reach shell execution through Aletheore's resolved route call graph"
                            if command_flow else "Request input may reach a filesystem operation through Aletheore's resolved route call graph"
                            if path_flow else "Request input may reach an XPath expression through Aletheore's resolved route call graph"
                            if xpath_flow else "Request input may reach a raw servlet response writer through Aletheore's resolved route call graph"
                            if xss_flow else "Request input may reach an HTTP redirect destination through Aletheore's resolved route call graph"
                            if redirect_flow else "Request input may reach dynamic template source through Aletheore's resolved route call graph"
                            if template_flow else "Request input may reach a Java XML parser with external entities enabled through Aletheore's resolved call graph"
                            if xxe_flow else "Request input may reach a JNDI lookup name through Aletheore's resolved route call graph"
                            if jndi_flow else "Request input may reach an LDAP search filter through Aletheore's resolved route call graph"
                            if ldap_flow else "Request input may reach a regular expression with nested or overlapping quantifiers through Aletheore's resolved route call graph"
                            if redos_flow else "Request input may reach a request-controlled MongoDB document query through Aletheore's resolved route call graph"
                            if nosql_flow else "Request input may reach dynamic SQL through Aletheore's resolved route call graph"
                            if not header_log_flow else "Request input may reach an HTTP response header or log message through Aletheore's resolved route call graph"
                        ),
                        "severity": "info", "type": "vulnerability", "category": "security",
                        "cwe": ["CWE-532" if sensitive_log_flow else "CWE-942" if cors_flow else "CWE-918" if ssrf_flow else "CWE-78" if command_flow else "CWE-22" if path_flow else "CWE-643" if xpath_flow else "CWE-79" if xss_flow else "CWE-601" if redirect_flow else "CWE-1336" if template_flow else "CWE-611" if xxe_flow else "CWE-90" if jndi_flow or ldap_flow else "CWE-1333" if redos_flow else "CWE-943" if nosql_flow else "CWE-113" if header_log_flow == "header" else "CWE-117" if header_log_flow else "CWE-89"],
                        "confidence": "LOW", "hint": True, "evidence_type": "internal_graph_taint_candidate",
                        "request_input_flow": True, "path": current.path, "line": line,
                        "column": sink.start_point[1] + 1,
                        "message": (
                            "Sensitive request data reaches a Java logger through Aletheore's resolved call graph; redact credentials and avoid logging request bodies."
                            if sensitive_log_flow else
                            "Request-derived Origin is reflected into Access-Control-Allow-Origin while Access-Control-Allow-Credentials is enabled; validate Origin against an explicit allowlist and return only an approved origin."
                            if cors_flow else
                            "Request-derived Java input reaches an outbound HTTP URL through Aletheore's resolved route call graph; validate the destination against an explicit allowlist."
                            if ssrf_flow else "Request-derived Java input reaches shell execution through Aletheore's resolved route call graph; avoid shell interpreters or use a strict allowlist."
                            if command_flow else "Request-derived Java input reaches a filesystem operation through Aletheore's resolved route call graph; constrain it to an approved base directory."
                            if path_flow else "Request-derived Java input reaches an XPath expression through Aletheore's resolved route call graph; bind values as XPath variables and keep query structure server-controlled."
                            if xpath_flow else "Request-derived Java input reaches a raw response writer through Aletheore's resolved route call graph; HTML-encode values before writing into an HTML response."
                            if xss_flow else "Request-derived Java input reaches an HTTP redirect destination through Aletheore's resolved route call graph; accept only local paths or validate against an explicit origin allowlist."
                            if redirect_flow else "Request-derived Java input reaches dynamic template source through Aletheore's resolved route call graph; keep template source static and pass untrusted values as context data."
                            if template_flow else "Request-derived Java XML reaches a parser with external entity processing explicitly enabled; disable DTD and external entity features for untrusted input."
                            if xxe_flow else "Request-derived Java input reaches a JNDI lookup name through Aletheore's resolved route call graph; resolve only server-owned names or allowlisted identifiers."
                            if jndi_flow else "Request-derived Java input reaches an LDAP search filter through Aletheore's resolved route call graph; escape assertion values and keep filter structure server-controlled."
                            if ldap_flow else "Request-derived Java input is tested by a regex with nested or overlapping quantifiers; simplify the pattern or use a linear-time regex engine."
                            if redos_flow else "Request-derived Java input is parsed into a MongoDB query document and reaches a database operation through Aletheore's resolved route call graph; build the filter with server-owned operators and validated scalar fields."
                            if nosql_flow else "Request-derived Java input reaches dynamic SQL through Aletheore's resolved route call graph; bind values as parameters."
                            if not header_log_flow else "Request-derived Java input reaches an HTTP response header or log message through Aletheore's resolved route call graph; remove both carriage returns and line feeds before emitting it."
                        ),
                        "flow_source": {"file": candidate_source_file, "line": candidate_source_line},
                        "flow_hops": [] if cors_flow else list(hops),
                    })
                    findings[-1]["guard"] = guard
            for edge in outgoing.get(current.key, ()):
                target = unique.get((edge.callee_file, edge.callee))
                if target is None or target.line != edge.callee_line:
                    continue
                call = _java_edge_call(current, edge)
                if call is None:
                    continue
                tainted = _java_tainted_names_at(current, set(seed_names), call.start_byte, fx["general"])
                sensitive_names = _java_sensitive_names_at(
                    current, set(sensitive_seed_names), call.start_byte, fx["sensitive"],
                )
                html_tainted = _java_html_tainted_names_at(current, set(html_seed_names), call.start_byte, fx["html"])
                path_tainted = _java_path_tainted_names_at(current, set(path_seed_names), call.start_byte, fx["path"])
                origin_tainted = _java_tainted_names_at(
                    current, set(origin_names), call.start_byte, fx["request_origin"],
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
            skipped.append({"reason": f"Java graph-taint pass reached its {_MAX_FLOW_STATES}-state limit"})
            break
    return findings, skipped

