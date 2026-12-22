"""Bounded Aletheore-native Java cross-file SQL candidates."""

from __future__ import annotations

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
    _SQL_LITERAL,
    _contains_identifier_base,
    _route_parameter_names,
    _route_functions,
    _text,
    _walk,
)
from aletheore.static_analysis.graph_guard_facts import attach_inferred, guard_annotation
from aletheore.static_analysis.graph_taint_flow import (
    Binding, ClassModel, Flow, LanguageAdapter, fx_contains, fx_event, fx_flows, fx_steps, make_base_of, make_path_of, use_fx, type_name, constructor_suffix, pick_constructor,
)
from aletheore.static_analysis.graph_taint_models import (
    is_html_sanitizer, is_ldap_filter_sanitizer, is_numeric_sanitizer, is_path_sanitizer, request_source_text,
)

_contains_identifier = fx_contains(_contains_identifier_base)
_JAVA_FUNCTIONS = {"method_declaration", "constructor_declaration"}
_JAVA_SCOPE_BOUNDARIES = _JAVA_FUNCTIONS | {"lambda_expression", "class_body"}
_JAVA_SQL_SINKS = {
    "execute", "executeQuery", "executeUpdate", "executeLargeUpdate", "addBatch", "prepareStatement",
    "prepareCall", "createQuery", "createNativeQuery",
}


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


def _java_functions(repo_path: Path):
    indexed: dict[tuple[str, str], list[_Function]] = {}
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
                tuple(sorted((item for item in scoped if item.type == "local_variable_declaration" or item.type == "assignment_expression"), key=lambda item: item.start_byte)),
                tuple(sorted((item for item in scoped if item.type in {"method_invocation", "object_creation_expression"}), key=lambda item: item.start_byte)),
            )
            indexed.setdefault(fn.key, []).append(fn)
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


def _java_is_html_sanitized(node, source: bytes) -> bool:
    if node.type != "method_invocation":
        return False
    name = _java_name(node, source)
    owner = _text(source, node.child_by_field_name("object"))
    return is_html_sanitizer("java", f"{owner}.{name}" if owner else name)


def _java_arguments(node, source: bytes) -> list:
    arguments = node.child_by_field_name("arguments")
    return list(arguments.named_children) if arguments is not None else []


def _java_call_name(node, source: bytes) -> str:
    return _java_name(node, source)


def _java_flows(fx, node, source: bytes, names: set[str]) -> bool:
    if fx is None:
        return _java_is_source(node, source) or _contains_identifier_base(node, source, names)
    return fx.flows(node, names)


def _java_compound(assignment, source: bytes) -> bool:
    """True for ``x += y`` style updates, which can only add taint to ``x``."""
    if assignment.type != "assignment_expression":
        return False
    operator = assignment.child_by_field_name("operator")
    return operator is not None and _text(source, operator) != "="


def _java_tainted_names_at(function: _Function, seeds: set[str], before_byte: int | None = None, fx=None) -> set[str]:
    tainted = set(seeds)
    for declaration in fx_steps(function, fx):
        if before_byte is not None and declaration.start_byte >= before_byte:
            break
        if fx_event(declaration, tainted, fx):
            continue
        declarators = [declaration] if declaration.type == "assignment_expression" else [n for n in _walk(declaration) if n.type == "variable_declarator"]
        for assignment in declarators:
            left = assignment.child_by_field_name("left") if assignment.type == "assignment_expression" else assignment.child_by_field_name("name")
            right = assignment.child_by_field_name("right") if assignment.type == "assignment_expression" else assignment.child_by_field_name("value")
            name = _taint_binding_name(left, function.source) if left is not None else None
            if name is None or right is None:
                continue
            name = _text(function.source, left)
            if _java_compound(assignment, function.source):
                if _java_flows(fx, right, function.source, tainted):
                    tainted.add(name)
                continue
            if _java_is_sanitized(right, function.source):
                tainted.discard(name)
            elif _java_flows(fx, right, function.source, tainted):
                tainted.add(name)
            else:
                tainted.discard(name)
    return tainted


def _java_html_tainted_names_at(
    function: _Function,
    seeds: set[str],
    before_byte: int | None = None,
    fx=None,
) -> set[str]:
    tainted = set(seeds)
    for declaration in fx_steps(function, fx):
        if before_byte is not None and declaration.start_byte >= before_byte:
            break
        if fx_event(declaration, tainted, fx):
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
    for declaration in fx_steps(function, fx):
        if declaration.start_byte >= before_byte:
            break
        if fx_event(declaration, tainted, fx):
            continue
        declarators = [declaration] if declaration.type == "assignment_expression" else [n for n in _walk(declaration) if n.type == "variable_declarator"]
        for assignment in declarators:
            left = assignment.child_by_field_name("left") if assignment.type == "assignment_expression" else assignment.child_by_field_name("name")
            right = assignment.child_by_field_name("right") if assignment.type == "assignment_expression" else assignment.child_by_field_name("value")
            name = _taint_binding_name(left, function.source) if left is not None else None
            if name is None or right is None:
                continue
            name = _text(function.source, left)
            if _java_compound(assignment, function.source):
                if _java_flows(fx, right, function.source, tainted):
                    tainted.add(name)
                continue
            if right.type == "method_invocation" and is_path_sanitizer(
                "java", _java_call_name(right, function.source),
            ):
                tainted.discard(name)
            elif _java_flows(fx, right, function.source, tainted):
                tainted.add(name)
            else:
                tainted.discard(name)
    return tainted


def _java_path_traversal_sink(function: _Function, call, tainted: set[str]) -> bool:
    name = _java_call_name(call, function.source).casefold()
    receiver = _text(function.source, call.child_by_field_name("object")).casefold()
    if "files" not in receiver or name not in {
        "readallbytes", "readstring", "newinputstream", "newbufferedreader",
        "newoutputstream", "write", "delete", "deleteifexists", "exists",
        "isregularfile", "isdirectory",
    }:
        return False
    arguments = _java_arguments(call, function.source)
    if not arguments:
        return False
    path = arguments[0]
    if path.type == "method_invocation" and is_path_sanitizer(
        "java", _java_call_name(path, function.source),
    ):
        return False
    return _java_is_source(path, function.source) or _contains_identifier(path, function.source, tainted)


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
        for item in _walk(assignment):
            right = item.child_by_field_name("right")
            left = item.child_by_field_name("left")
            if left is None or right is None or left.type != "identifier" or _text(function.source, left) not in tainted:
                continue
            if any(n.type in {"string_literal", "string_fragment"} and _SQL_LITERAL.search(_text(function.source, n)) for n in _walk(right)):
                return True
    return False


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


def _java_ssrf_sink(function: _Function, call, tainted: set[str]) -> bool:
    name = _text(function.source, call.child_by_field_name("name")).casefold()
    if name not in {"getforobject", "getforentity", "exchange", "uri"}:
        return False
    arguments = _java_arguments(call, function.source)
    if not arguments:
        return False
    url = arguments[0]
    return not _java_is_sanitized(url, function.source) and (
        _java_is_source(url, function.source) or _contains_identifier(url, function.source, tainted)
    )


def _java_command_sink(function: _Function, call, tainted: set[str]) -> bool:
    """Recognize request-tainted values reaching an explicitly invoked shell."""
    name = _java_call_name(call, function.source).casefold()
    receiver = _text(function.source, call.child_by_field_name("object")).casefold()
    if not (
        (name == "exec" and "runtime" in receiver)
        or (name == "start" and "processbuilder" in receiver)
    ):
        return False
    invocation = _text(function.source, call)
    if not re.search(r"\b(?:sh|bash|zsh|cmd|powershell)(?:\.exe)?\b", invocation, re.IGNORECASE):
        return False
    if not re.search(r'"[^\"]*(?:-c|/c|-command)[^\"]*"', invocation, re.IGNORECASE):
        return False
    return _contains_identifier(call, function.source, tainted)


def _java_open_redirect_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _java_call_name(call, function.source).casefold() != "sendredirect":
        return False
    arguments = _java_arguments(call, function.source)
    return bool(arguments) and (
        _java_is_source(arguments[0], function.source) or _contains_identifier(arguments[0], function.source, tainted)
    )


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


# -- return-value and alias flow adapter ---------------------------------------

_JAVA_MUTATORS = frozenset({
    "append", "insert", "add", "addAll", "put", "putAll", "push", "offer", "set", "setAttribute",
    "addFirst", "addLast", "putIfAbsent", "setLength",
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
    return node.type == "method_invocation" and is_path_sanitizer("java", _java_call_name(node, source))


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
    functions, skipped = _java_functions(repo_path)
    unique = {key: values[0] for key, values in functions.items() if len(values) == 1}
    outgoing: dict[tuple[str, str], list[CallEdge]] = {}
    for edge in edges:
        outgoing.setdefault((edge.caller_file, edge.caller), []).append(edge)
    models = _java_models()
    flow = Flow(_JAVA_ADAPTER, unique, outgoing, models)
    attach_inferred(flow, call_graph)
    findings: list[dict] = []
    seen: set[tuple[str, int, str, int, str]] = set()
    states_seen = set()
    for root in _route_functions(functions, endpoints):
        annotated_sources = set()
        params_node = root.node.child_by_field_name("parameters")
        if params_node is not None:
            for parameter in params_node.named_children:
                name = parameter.child_by_field_name("name")
                if name is not None and request_source_text("java", _text(root.source, parameter)):
                    annotated_sources.add(_text(root.source, name))
        route_params = _route_parameter_names(root, endpoints)
        body = root.node.child_by_field_name("body")
        sources = [node for node in _walk_java_scope(body) if node.type in {"method_invocation", "field_access", "array_access"} and _java_is_source(node, root.source)] if body is not None else []
        seeds = annotated_sources | route_params
        returned_sources = flow.returned_sources(root)
        if not sources and not seeds and not returned_sources:
            continue
        source_line = min((node.start_point[0] + 1 for node in sources), default=root.line)
        flow_source_file = root.path
        if not sources and not seeds and returned_sources:
            flow_source_file = returned_sources[0].source_file or root.path
            source_line = returned_sources[0].source_line or root.line
        initial_hops = flow.returned_source_hops(root, flow_source_file)
        pending: list[tuple[_Function, frozenset[str], frozenset[str], tuple[dict, ...]]] = [
            (root, frozenset(seeds), frozenset(seeds), initial_hops)
        ]
        while pending and len(states_seen) < _MAX_FLOW_STATES:
            current, seed_names, html_seed_names, hops = pending.pop()
            fx = {name: flow.effects(current, model) for name, model in models.items()}
            state = (current.key, seed_names, html_seed_names, root.path, source_line)
            if state in states_seen:
                continue
            states_seen.add(state)
            if flow_source_file != root.path or current.path != root.path or any(hop["file"] != root.path for hop in hops):
                for sink in current.calls:
                    names = _java_tainted_names_at(current, set(seed_names), sink.start_byte, fx["general"])
                    html_names = _java_html_tainted_names_at(current, set(html_seed_names), sink.start_byte, fx["html"])
                    with use_fx(fx["general"]):
                        sql_flow = _java_is_sql_sink(current, sink, names)
                        ssrf_flow = _java_ssrf_sink(current, sink, names)
                        command_flow = _java_command_sink(current, sink, names)
                        redirect_flow = _java_open_redirect_sink(current, sink, names)
                        template_flow = _java_template_sink(current, sink, names)
                        jndi_flow = _java_jndi_sink(current, sink, names)
                    ldap_names = _java_ldap_tainted_names_at(current, set(seed_names), sink.start_byte, fx["ldap"])
                    with use_fx(fx["ldap"]):
                        ldap_flow = _java_ldap_sink(current, sink, ldap_names)
                    path_names = _java_path_tainted_names_at(current, set(seed_names), sink.start_byte, fx["path"])
                    with use_fx(fx["path"]):
                        path_flow = _java_path_traversal_sink(current, sink, path_names)
                    with use_fx(fx["html"]):
                        xss_flow = _java_is_xss_sink(current, sink, html_names)
                    if not sql_flow and not ssrf_flow and not command_flow and not path_flow and not xss_flow and not redirect_flow and not template_flow and not jndi_flow and not ldap_flow:
                        continue
                    line = sink.start_point[0] + 1
                    rule_id = (
                        "java-graph-cross-file-ssrf" if ssrf_flow else
                        "java-graph-cross-file-command-injection" if command_flow else
                        "java-graph-cross-file-path-traversal" if path_flow else
                        "java-graph-cross-file-reflected-xss" if xss_flow else
                        "java-graph-cross-file-open-redirect" if redirect_flow else
                        "java-graph-cross-file-template-injection" if template_flow else
                        "java-graph-cross-file-jndi-injection" if jndi_flow else
                        "java-graph-cross-file-ldap-injection" if ldap_flow else
                        "java-graph-cross-file-sql-injection"
                    )
                    identity = (current.path, line, root.path, source_line, rule_id)
                    if identity in seen:
                        continue
                    seen.add(identity)
                    guard = guard_annotation("java", flow, root, hops, current, sink, set(names | html_names | path_names), rule_id)
                    findings.append({
                        "tool": "aletheore_graph", "rule_id": rule_id,
                        "rule_name": (
                            "Request input may reach an outbound HTTP URL through a resolved cross-file call path"
                            if ssrf_flow else "Request input may reach shell execution through a resolved cross-file call path"
                            if command_flow else "Request input may reach a filesystem operation through a resolved cross-file call path"
                            if path_flow else "Request input may reach a raw servlet response writer through a resolved cross-file call path"
                            if xss_flow else "Request input may reach an HTTP redirect destination through a resolved cross-file call path"
                            if redirect_flow else "Request input may reach dynamic template source through a resolved cross-file call path"
                            if template_flow else "Request input may reach a JNDI lookup name through a resolved cross-file call path"
                            if jndi_flow else "Request input may reach an LDAP search filter through a resolved cross-file call path"
                            if ldap_flow else "Request input may reach dynamic SQL through a resolved cross-file call path"
                        ),
                        "severity": "info", "type": "vulnerability", "category": "security",
                        "cwe": ["CWE-918" if ssrf_flow else "CWE-78" if command_flow else "CWE-22" if path_flow else "CWE-79" if xss_flow else "CWE-601" if redirect_flow else "CWE-1336" if template_flow else "CWE-90" if jndi_flow or ldap_flow else "CWE-89"],
                        "confidence": "LOW", "hint": True, "evidence_type": "internal_graph_taint_candidate",
                        "request_input_flow": True, "path": current.path, "line": line,
                        "message": (
                            "Request-derived Java input reaches an outbound HTTP URL through Aletheore's resolved cross-file call graph; validate the destination against an explicit allowlist."
                            if ssrf_flow else "Request-derived Java input reaches shell execution through Aletheore's resolved cross-file call graph; avoid shell interpreters or use a strict allowlist."
                            if command_flow else "Request-derived Java input reaches a filesystem operation through Aletheore's resolved cross-file call graph; constrain it to an approved base directory."
                            if path_flow else "Request-derived Java input reaches a raw response writer through Aletheore's resolved cross-file call graph; HTML-encode values before writing into an HTML response."
                            if xss_flow else "Request-derived Java input reaches an HTTP redirect destination through Aletheore's resolved cross-file call graph; accept only local paths or validate against an explicit origin allowlist."
                            if redirect_flow else "Request-derived Java input reaches dynamic template source through Aletheore's resolved cross-file call graph; keep template source static and pass untrusted values as context data."
                            if template_flow else "Request-derived Java input reaches a JNDI lookup name through Aletheore's resolved cross-file call graph; resolve only server-owned names or allowlisted identifiers."
                            if jndi_flow else "Request-derived Java input reaches an LDAP search filter through Aletheore's resolved cross-file call graph; escape assertion values and keep filter structure server-controlled."
                            if ldap_flow else "Request-derived Java input reaches dynamic SQL through Aletheore's resolved cross-file call graph; bind values as parameters."
                        ),
                        "flow_source": {"file": flow_source_file, "line": source_line}, "flow_hops": list(hops),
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
                html_tainted = _java_html_tainted_names_at(current, set(html_seed_names), call.start_byte, fx["html"])
                transferred = flow.transfer(current, call, target, tainted, models["general"])
                html_transferred = flow.transfer(current, call, target, html_tainted, models["html"])
                if transferred:
                    pending.append((target, frozenset(transferred), frozenset(html_transferred), (*hops, {"file": current.path, "line": edge.line, "callee": edge.callee})))
        if len(states_seen) >= _MAX_FLOW_STATES:
            skipped.append({"reason": f"Java graph-taint pass reached its {_MAX_FLOW_STATES}-state limit"})
            break
    return findings, skipped
