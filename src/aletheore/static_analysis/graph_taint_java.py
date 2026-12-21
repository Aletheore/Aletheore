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
    _Function,
    _MAX_AST_NODES_PER_FILE,
    _MAX_CALL_EDGES,
    _MAX_FLOW_STATES,
    _MAX_PYTHON_FILES,
    _SQL_LITERAL,
    _contains_identifier,
    _taint_binding_name,
    _route_parameter_names,
    _route_functions,
    _text,
    _walk,
)
from aletheore.static_analysis.graph_taint_models import (
    is_html_sanitizer, is_ldap_filter_sanitizer, is_numeric_sanitizer, is_path_sanitizer, request_source_text,
)

_JAVA_FUNCTIONS = {"method_declaration", "constructor_declaration"}
_JAVA_SCOPE_BOUNDARIES = _JAVA_FUNCTIONS | {"lambda_expression", "class_body"}
_JAVA_SQL_SINKS = {"execute", "executeQuery", "executeUpdate", "executeLargeUpdate", "addBatch", "prepareStatement", "createQuery", "createNativeQuery"}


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
            fn = _Function(
                relative, _java_qualified_name(node, source), node.start_point[0] + 1,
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


def _java_tainted_names_at(function: _Function, seeds: set[str], before_byte: int | None = None) -> set[str]:
    tainted = set(seeds)
    for declaration in function.assignments:
        if before_byte is not None and declaration.start_byte >= before_byte:
            break
        declarators = [declaration] if declaration.type == "assignment_expression" else [n for n in _walk(declaration) if n.type == "variable_declarator"]
        for assignment in declarators:
            left = assignment.child_by_field_name("left") if assignment.type == "assignment_expression" else assignment.child_by_field_name("name")
            right = assignment.child_by_field_name("right") if assignment.type == "assignment_expression" else assignment.child_by_field_name("value")
            name = _taint_binding_name(left, function.source) if left is not None else None
            if name is None or right is None:
                continue
            if _java_is_sanitized(right, function.source):
                tainted.discard(name)
            elif _java_is_source(right, function.source) or _contains_identifier(right, function.source, tainted):
                tainted.add(name)
            else:
                tainted.discard(name)
    return tainted


def _java_html_tainted_names_at(
    function: _Function,
    seeds: set[str],
    before_byte: int | None = None,
    sanitized_call_bytes: frozenset[int] = frozenset(),
) -> set[str]:
    tainted = set(seeds)
    for declaration in function.assignments:
        if before_byte is not None and declaration.start_byte >= before_byte:
            break
        declarators = [declaration] if declaration.type == "assignment_expression" else [
            item for item in _walk(declaration) if item.type == "variable_declarator"
        ]
        for assignment in declarators:
            left = assignment.child_by_field_name("left") if assignment.type == "assignment_expression" else assignment.child_by_field_name("name")
            right = assignment.child_by_field_name("right") if assignment.type == "assignment_expression" else assignment.child_by_field_name("value")
            name = _taint_binding_name(left, function.source) if left is not None else None
            if name is None or right is None:
                continue
            if _java_is_html_sanitized(right, function.source) or (
                right.type == "method_invocation" and right.start_byte in sanitized_call_bytes
            ):
                tainted.discard(name)
            elif _java_is_source(right, function.source) or _contains_identifier(right, function.source, tainted):
                tainted.add(name)
            else:
                tainted.discard(name)
    return tainted


def _java_html_sanitized_return_parameters(function: _Function) -> frozenset[str]:
    """Prove parameters whose only returned values are modeled HTML encodings.

    This summary is deliberately strict: all explicit returns must directly
    return a known sanitizer applied to one parameter, with the same parameter
    used on every return. Branches, aliases, mixed values, and implicit returns
    do not produce a summary.
    """
    body = function.node.child_by_field_name("body")
    if body is None:
        return frozenset()
    returns = [node for node in _walk_java_scope(body) if node.type == "return_statement"]
    if not returns or any(len(node.named_children) != 1 for node in returns):
        return frozenset()
    returned_parameters: set[str] = set()
    for statement in returns:
        value = statement.named_children[0]
        if not _java_is_html_sanitized(value, function.source):
            return frozenset()
        arguments = _java_arguments(value, function.source)
        if len(arguments) != 1 or arguments[0].type != "identifier":
            return frozenset()
        parameter = _text(function.source, arguments[0])
        if parameter not in function.parameters:
            return frozenset()
        returned_parameters.add(parameter)
    return frozenset(returned_parameters) if len(returned_parameters) == 1 else frozenset()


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


def _java_path_tainted_names_at(function: _Function, seeds: set[str], before_byte: int) -> set[str]:
    tainted = set(seeds)
    for declaration in function.assignments:
        if declaration.start_byte >= before_byte:
            break
        declarators = [declaration] if declaration.type == "assignment_expression" else [n for n in _walk(declaration) if n.type == "variable_declarator"]
        for assignment in declarators:
            left = assignment.child_by_field_name("left") if assignment.type == "assignment_expression" else assignment.child_by_field_name("name")
            right = assignment.child_by_field_name("right") if assignment.type == "assignment_expression" else assignment.child_by_field_name("value")
            name = _taint_binding_name(left, function.source) if left is not None else None
            if name is None or right is None:
                continue
            if right.type == "method_invocation" and is_path_sanitizer(
                "java", _java_call_name(right, function.source),
            ):
                tainted.discard(name)
            elif _java_is_source(right, function.source) or _contains_identifier(right, function.source, tainted):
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


def _java_sanitized_html_calls(
    function: _Function,
    outgoing: dict[tuple[str, str], list[CallEdge]],
    unique: dict[tuple[str, str], _Function],
    summaries: dict[tuple[str, str], frozenset[str]],
) -> frozenset[int]:
    sanitized: set[int] = set()
    for edge in outgoing.get(function.key, ()):
        target_key = (edge.callee_file, edge.callee)
        target = unique.get(target_key)
        returned = summaries.get(target_key, frozenset())
        if target is None or not returned or target.line != edge.callee_line:
            continue
        call = _java_edge_call(function, edge)
        if call is None:
            continue
        arguments = _java_arguments(call, function.source)
        if any(index < len(arguments) for index, parameter in enumerate(target.parameters) if parameter in returned):
            sanitized.add(call.start_byte)
    return frozenset(sanitized)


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


def _java_ldap_is_sanitized(node, source: bytes) -> bool:
    if node is None or node.type != "method_invocation":
        return False
    receiver = _text(source, node.child_by_field_name("object"))
    name = _text(source, node.child_by_field_name("name"))
    return is_ldap_filter_sanitizer(
        "java", f"{receiver}.{name}" if receiver else name,
    )


def _java_ldap_tainted_names_at(function: _Function, seeds: set[str], before_byte: int) -> set[str]:
    names = set(seeds)
    for assignment in function.assignments:
        if assignment.start_byte >= before_byte:
            break
        declarators = [assignment] if assignment.type == "assignment_expression" else [
            item for item in _walk(assignment) if item.type == "variable_declarator"
        ]
        for item in declarators:
            left = item.child_by_field_name("left") if item.type == "assignment_expression" else item.child_by_field_name("name")
            right = item.child_by_field_name("right") if item.type == "assignment_expression" else item.child_by_field_name("value")
            name = _taint_binding_name(left, function.source) if left is not None else None
            if name is None or right is None:
                continue
            if _java_ldap_is_sanitized(right, function.source):
                names.discard(name)
            elif _java_is_source(right, function.source) or _contains_identifier(right, function.source, names):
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
    filter_expression = arguments[1]
    return not _java_ldap_is_sanitized(filter_expression, function.source) and (
        _java_is_source(filter_expression, function.source)
        or _contains_identifier(filter_expression, function.source, tainted)
    )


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
    html_return_summaries = {
        key: summary
        for key, function in unique.items()
        if (summary := _java_html_sanitized_return_parameters(function))
    }
    outgoing: dict[tuple[str, str], list[CallEdge]] = {}
    for edge in edges:
        outgoing.setdefault((edge.caller_file, edge.caller), []).append(edge)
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
        if not sources and not seeds:
            continue
        source_line = min((node.start_point[0] + 1 for node in sources), default=root.line)
        pending: list[tuple[_Function, frozenset[str], frozenset[str], tuple[dict, ...]]] = [
            (root, frozenset(seeds), frozenset(seeds), ())
        ]
        while pending and len(states_seen) < _MAX_FLOW_STATES:
            current, seed_names, html_seed_names, hops = pending.pop()
            html_sanitized_calls = _java_sanitized_html_calls(
                current, outgoing, unique, html_return_summaries,
            )
            state = (current.key, seed_names, html_seed_names, root.path, source_line)
            if state in states_seen:
                continue
            states_seen.add(state)
            if current.path != root.path or any(hop["file"] != root.path for hop in hops):
                for sink in current.calls:
                    names = _java_tainted_names_at(current, set(seed_names), sink.start_byte)
                    html_names = _java_html_tainted_names_at(
                        current, set(html_seed_names), sink.start_byte, html_sanitized_calls,
                    )
                    sql_flow = _java_is_sql_sink(current, sink, names)
                    ssrf_flow = _java_ssrf_sink(current, sink, names)
                    command_flow = _java_command_sink(current, sink, names)
                    path_names = _java_path_tainted_names_at(current, set(seed_names), sink.start_byte)
                    path_flow = _java_path_traversal_sink(current, sink, path_names)
                    xss_flow = _java_is_xss_sink(current, sink, html_names)
                    redirect_flow = _java_open_redirect_sink(current, sink, names)
                    template_flow = _java_template_sink(current, sink, names)
                    jndi_flow = _java_jndi_sink(current, sink, names)
                    ldap_names = _java_ldap_tainted_names_at(current, set(seed_names), sink.start_byte)
                    ldap_flow = _java_ldap_sink(current, sink, ldap_names)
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
                        "flow_source": {"file": root.path, "line": source_line}, "flow_hops": list(hops),
                    })
            for edge in outgoing.get(current.key, ()):
                target = unique.get((edge.callee_file, edge.callee))
                if target is None or target.line != edge.callee_line:
                    continue
                call = _java_edge_call(current, edge)
                if call is None:
                    continue
                args = _java_arguments(call, current.source)
                tainted = _java_tainted_names_at(current, set(seed_names), call.start_byte)
                html_tainted = _java_html_tainted_names_at(
                    current, set(html_seed_names), call.start_byte, html_sanitized_calls,
                )
                transferred = set()
                for index, parameter in enumerate(target.parameters):
                    if index < len(args) and not _java_is_sanitized(args[index], current.source) and (
                        _java_is_source(args[index], current.source) or _contains_identifier(args[index], current.source, tainted)
                    ):
                        transferred.add(parameter)
                html_transferred = set()
                for index, parameter in enumerate(target.parameters):
                    if index < len(args) and not _java_is_html_sanitized(args[index], current.source) and not (
                        args[index].type == "method_invocation" and args[index].start_byte in html_sanitized_calls
                    ) and (
                        _java_is_source(args[index], current.source) or _contains_identifier(args[index], current.source, html_tainted)
                    ):
                        html_transferred.add(parameter)
                if transferred:
                    pending.append((target, frozenset(transferred), frozenset(html_transferred), (*hops, {"file": current.path, "line": edge.line, "callee": edge.callee})))
        if len(states_seen) >= _MAX_FLOW_STATES:
            skipped.append({"reason": f"Java graph-taint pass reached its {_MAX_FLOW_STATES}-state limit"})
            break
    return findings, skipped
