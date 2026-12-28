"""Bounded Aletheore-native Go cross-file SQL candidates."""

from __future__ import annotations

import ast as python_ast
import re
from dataclasses import replace
from pathlib import Path

# This grammar includes Go 1.26's new(expr) syntax, which appears in real repos.
import tree_sitter_golang as go
from tree_sitter import Language, Parser

from aletheore.call_edges.model import CallEdge, CallGraph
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
    Binding, ClassModel, Flow, LanguageAdapter, conditional_write_may_skip, fx_contains, fx_event, fx_steps,
    make_base_of, make_path_of, use_fx,
)
from aletheore.static_analysis.graph_taint_models import (
    is_framework_handler_parameter_source, is_header_log_sanitizer, is_html_sanitizer,
    is_numeric_sanitizer, is_path_canonicalizer, is_path_containment_guard,
    is_sensitive_request_source,
    request_source_text,
)

_contains_identifier = fx_contains(_contains_identifier_base)
_GO_FUNCTIONS = {"function_declaration", "method_declaration"}
_GO_SQL_SINKS = {"Query", "QueryContext", "QueryRow", "QueryRowContext", "Exec", "ExecContext", "Prepare", "PrepareContext", "Raw"}
_GO_NOSQL_QUERY_ARGUMENTS = {
    "Find": (1,), "FindOne": (1,), "CountDocuments": (1,),
    "DeleteOne": (1,), "DeleteMany": (1,), "FindOneAndDelete": (1,),
    "UpdateOne": (1, 2), "UpdateMany": (1, 2), "ReplaceOne": (1, 2),
    "FindOneAndUpdate": (1, 2), "FindOneAndReplace": (1, 2),
    "Aggregate": (1,), "Distinct": (2,), "BulkWrite": (1,),
}
_GO_HTTP_METHODS = {"Get", "Post", "PostForm"}
_GO_LOG_METHODS = {"debug", "info", "warn", "warning", "error", "print", "printf", "println", "fatal", "fatalf", "fatalln", "panic", "panicf", "panicln", "log", "logattrs", "infocontext", "warncontext", "errorcontext", "debugcontext"}
_GO_STANDARD_IMPORT_ROOTS = frozenset({
    "archive", "bufio", "bytes", "cmp", "compress", "container", "context", "crypto", "database", "debug",
    "embed", "encoding", "errors", "expvar", "flag", "fmt", "go", "hash", "html", "image", "index",
    "io", "iter", "log", "maps", "math", "mime", "net", "os", "path", "plugin", "reflect", "regexp",
    "runtime", "slices", "sort", "strconv", "strings", "structs", "sync", "syscall", "testing", "text",
    "time", "unicode", "unsafe", "weak",
})


def _go_is_test_path(path: str) -> bool:
    normalized = path.replace("\\", "/")
    return normalized.endswith("_test.go") or bool({"test", "tests", "testdata"} & set(normalized.casefold().split("/")))


def _go_function_name(node, source: bytes) -> str:
    name = node.child_by_field_name("name")
    simple = _text(source, name)
    if node.type != "method_declaration":
        return simple
    receiver = node.child_by_field_name("receiver")
    if receiver is None:
        return simple
    for item in _walk(receiver):
        if item.type == "parameter_declaration":
            ty = item.child_by_field_name("type")
            if ty is not None:
                receiver_type = _text(source, ty).lstrip("*").rsplit(".", 1)[-1]
                return f"{receiver_type}.{simple}"
    return simple


def _go_parameters(node, source: bytes) -> tuple[str, ...]:
    params = node.child_by_field_name("parameters")
    if params is None:
        return ()
    names = []
    for parameter in params.named_children:
        if parameter.type not in {"parameter_declaration", "variadic_parameter_declaration"}:
            continue
        for name in parameter.children_by_field_name("name"):
            names.append(_text(source, name))
    return tuple(names)


def _go_functions(repo_path: Path):
    indexed: dict[tuple[str, str], list[_Function]] = {}
    skipped: list[dict] = []
    package_scopes: dict[tuple[str, str], set[str]] = {}
    package_for_path: dict[str, tuple[str, str]] = {}
    parser = Parser(Language(go.language()))
    files_seen = 0
    for path in _iter_source_files(repo_path):
        if path.suffix != ".go":
            continue
        files_seen += 1
        relative = path.relative_to(repo_path).as_posix()
        if files_seen > _MAX_PYTHON_FILES:
            skipped.append({"reason": f"Go graph-taint pass reached its {_MAX_PYTHON_FILES}-file limit"})
            break
        source = read_bytes_or_none(path)
        if source is None:
            skipped.append({"path": relative, "reason": "Go file was unreadable"})
            continue
        tree = parser.parse(source)
        if sum(1 for _ in _walk(tree.root_node)) > _MAX_AST_NODES_PER_FILE:
            skipped.append({"path": relative, "reason": f"Go AST exceeded its {_MAX_AST_NODES_PER_FILE}-node graph-taint limit"})
            continue
        package_clause = next((item for item in tree.root_node.named_children if item.type == "package_clause"), None)
        package_name = _text(source, package_clause.named_children[-1]) if package_clause and package_clause.named_children else ""
        package_key = (path.parent.relative_to(repo_path).as_posix(), package_name)
        package_for_path[relative] = package_key
        package_names = package_scopes.setdefault(package_key, set())
        for declaration in tree.root_node.named_children:
            if declaration.type == "function_declaration":
                if declaration.has_error:
                    continue
                declared = declaration.child_by_field_name("name")
                if declared is not None:
                    package_names.add(_text(source, declared))
            elif declaration.type in {"var_declaration", "const_declaration", "type_declaration"}:
                for spec in declaration.named_children:
                    package_names.update(
                        _text(source, declared) for declared in spec.children_by_field_name("name")
                    )
            elif declaration.type == "import_declaration":
                for spec in declaration.named_children:
                    if spec.type != "import_spec":
                        continue
                    alias = spec.child_by_field_name("name")
                    if alias is not None:
                        package_names.add(_text(source, alias))
                    else:
                        import_path = spec.child_by_field_name("path")
                        if import_path is not None:
                            raw_path = _text(source, import_path).strip('"`')
                            package_names.add(raw_path.rsplit("/", 1)[-1])
                            # A dependency can declare a package name different
                            # from its import-path tail. Until its source is
                            # available locally, do not prove that `panic`
                            # resolves to Go's predeclared builtin.
                            if raw_path.split("/", 1)[0] not in _GO_STANDARD_IMPORT_ROOTS:
                                package_names.add("panic")
        function_parse_error = False
        function_node_found = False
        for node in _walk(tree.root_node):
            if node.type not in _GO_FUNCTIONS:
                continue
            function_node_found = True
            if node.has_error:
                function_parse_error = True
                skipped.append({
                    "path": relative,
                    "line": node.start_point[0] + 1,
                    "reason": "Go function did not parse cleanly for graph-taint analysis",
                })
                continue
            body = node.child_by_field_name("body")
            scoped = tuple(_walk(body)) if body is not None else ()
            fn = _Function(
                relative, _go_function_name(node, source), node.start_point[0] + 1,
                node, source, _go_parameters(node, source),
                tuple(sorted((item for item in scoped if item.type in {"short_var_declaration", "assignment_statement", "assignment"}), key=lambda item: item.start_byte)),
                tuple(sorted((item for item in scoped if item.type == "call_expression"), key=lambda item: item.start_byte)),
            )
            indexed.setdefault(fn.key, []).append(fn)
        if tree.root_node.has_error and not function_parse_error and not function_node_found:
            # A malformed sibling can hide a package-level declaration that
            # shadows Go's predeclared panic, even when the parser cannot
            # recover a function node for the broken syntax.
            skipped.append({"path": relative, "reason": "Go file did not parse cleanly for graph-taint analysis"})
    if skipped:
        # An unreadable, malformed, or over-limit sibling may contain a
        # package-scope declaration that shadows the builtin.
        for package_names in package_scopes.values():
            package_names.add("panic")
    indexed = {
        key: [replace(fn, package_scope_names=frozenset(package_scopes.get(package_for_path.get(fn.path, ("", "")), ()))) for fn in values]
        for key, values in indexed.items()
    }
    return indexed, skipped


def _go_fiber_context_source(node, source: bytes) -> bool:
    """Recognize Fiber request accessors only on a typed Ctx parameter."""
    if node.type != "call_expression" or "github.com/gofiber/fiber" not in source.decode("utf-8", errors="replace"):
        return False
    function = node.child_by_field_name("function")
    if function is None or function.type != "selector_expression":
        return False
    field = function.child_by_field_name("field")
    receiver = function.child_by_field_name("operand")
    if field is None or receiver is None:
        return False
    method = _text(source, field)
    if method == "BodyStream":
        request = receiver
        request_function = request.child_by_field_name("function") if request.type == "call_expression" else None
        request_field = request_function.child_by_field_name("field") if request_function is not None else None
        if (
            request_function is None
            or request_function.type != "selector_expression"
            or request_field is None
            or _text(source, request_field) != "Request"
        ):
            return False
        receiver = request_function.child_by_field_name("operand")
    elif method not in {"Get", "BodyRaw", "Body"}:
        return False
    if receiver is None:
        return False
    receiver_name = _text(source, receiver)
    ancestor = node.parent
    while ancestor is not None and ancestor.type not in {
        "func_literal", "function_literal", "function_declaration", "method_declaration",
    }:
        ancestor = ancestor.parent
    parameters = ancestor.child_by_field_name("parameters") if ancestor is not None else None
    if parameters is None:
        return False
    for parameter in parameters.named_children:
        if parameter.type != "parameter_declaration":
            continue
        names = parameter.children_by_field_name("name")
        type_node = parameter.child_by_field_name("type")
        if (
            type_node is not None
            and _text(source, type_node).endswith(".Ctx")
            and any(_text(source, name) == receiver_name for name in names)
        ):
            return True
    return False


def _go_is_source(node, source: bytes) -> bool:
    return _go_fiber_context_source(node, source) or request_source_text("go", _text(source, node))


def _go_request_source_lines(
    node, function: _Function, before_byte: int, tainted: set[str], seen: frozenset[str] = frozenset(),
) -> set[int]:
    if node.type == "call_expression" and _go_is_source(node, function.source):
        return {node.start_point[0] + 1}
    if node.type == "call_expression" and _go_call_name(node, function.source) in {
        "NewMultipartParser", "NewReader",
    }:
        # The first argument is the multipart payload reader; the following
        # boundary/size arguments configure parsing but do not supply field
        # values. Keeping those separate gives the finding the right source.
        arguments = _go_arguments(node)
        if arguments:
            return _go_request_source_lines(arguments[0], function, before_byte, tainted, seen)
    if node.type == "identifier":
        name = _text(function.source, node)
        if name not in tainted or name in seen:
            return set()
        assignments = []
        for assignment in function.assignments:
            if assignment.start_byte >= before_byte:
                break
            left = assignment.child_by_field_name("left")
            right = assignment.child_by_field_name("right")
            if left is None or right is None:
                continue
            targets = list(left.named_children) if left.type == "expression_list" else [left]
            if any(target.type == "identifier" and _text(function.source, target) == name for target in targets):
                assignments.append((assignment, right))
        if not assignments:
            return set()
        assignment, right = assignments[-1]
        return _go_request_source_lines(
            right, function, assignment.start_byte, tainted, seen | {name},
        )
    return {
        line
        for child in node.named_children
        for line in _go_request_source_lines(child, function, before_byte, tainted, seen)
    }


def _go_is_ldap_filter_sanitized(node, source: bytes) -> bool:
    if node.type != "call_expression":
        return False
    function = node.child_by_field_name("function")
    if function is None or function.type != "selector_expression":
        return False
    field = function.child_by_field_name("field")
    receiver = function.child_by_field_name("operand")
    if field is None or _text(source, field) != "EscapeFilter" or receiver is None:
        return False
    code = source.decode("utf-8", errors="replace")
    aliases = set()
    for match in re.finditer(
            r"(?:^|[\s(])(?:(?P<alias>[A-Za-z_]\w*)\s+)?['\"]github\.com/go-ldap/ldap(?:/v\d+)?['\"]",
            code,
            re.MULTILINE,
    ):
        alias = match.group("alias")
        aliases.add("ldap" if alias in {None, "import"} else alias)
    return _text(source, receiver) in aliases


def _go_ldap_expression_has_unescaped_taint(
    node, function: _Function, tainted: set[str], before_byte: int,
    safe_helpers: frozenset[tuple[str, str]] = frozenset(),
    seen: frozenset[str] = frozenset(),
) -> bool:
    source = function.source
    if node.type == "call_expression" and _go_is_ldap_filter_sanitized(node, source):
        return False
    if node.type == "call_expression" and safe_helpers:
        call_function = node.child_by_field_name("function")
        helper_name = _text(source, call_function) if call_function is not None else ""
        helper_key = (str(Path(function.path).parent), helper_name)
        if (
            helper_key in safe_helpers
            and call_function is not None
            and call_function.type == "identifier"
            and not _go_local_name_shadowed(function, helper_name, node.start_byte)
        ):
            # A helper is trusted only when its unique same-package body
            # directly returns ldap.EscapeFilter(one formal parameter).
            # That makes this call's result an escaped assertion value even
            # when the request value crossed a file boundary first.
            return False
    if node.type == "identifier":
        name = _text(source, node)
        if name not in tainted:
            return False
        if name in seen:
            return True
        assignments = []
        for assignment in function.assignments:
            if assignment.start_byte >= before_byte:
                break
            left = assignment.child_by_field_name("left")
            right = assignment.child_by_field_name("right")
            if left is None or right is None:
                continue
            targets = list(left.named_children) if left.type == "expression_list" else [left]
            if any(target.type == "identifier" and _text(source, target) == name for target in targets):
                assignments.append((assignment, right))
        if assignments:
            _, right = assignments[-1]
            values = list(right.named_children) if right.type == "expression_list" else [right]
            if values:
                value = values[0]
                return _go_ldap_expression_has_unescaped_taint(
                    value, function, tainted, assignments[-1][0].start_byte,
                    safe_helpers, seen | {name},
                )
        return True
    if node.type == "call_expression" and _go_is_source(node, source):
        return True
    return any(
        _go_ldap_expression_has_unescaped_taint(
            child, function, tainted, before_byte, safe_helpers, seen,
        )
        for child in node.named_children
    )


def _go_local_name_shadowed(function: _Function, name: str, before_byte: int) -> bool:
    """Conservatively reject a helper proof if a local binding shadows it."""
    if name in function.parameters:
        return True
    body = function.node.child_by_field_name("body")
    if body is None:
        return True
    for node in _walk_go_scope(body):
        if node.start_byte > before_byte:
            continue
        if node.type in {"var_spec", "short_var_declaration", "range_clause"}:
            left = node.child_by_field_name("left")
            names = node.children_by_field_name("name") if node.type == "var_spec" else (
                left.named_children if left is not None and left.type == "expression_list" else [left]
            )
            if any(item is not None and item.type == "identifier" and _text(function.source, item) == name for item in names):
                return True
        elif node.type == "assignment_statement":
            left = node.child_by_field_name("left")
            targets = left.named_children if left is not None and left.type == "expression_list" else [left]
            if any(item is not None and item.type == "identifier" and _text(function.source, item) == name for item in targets):
                return True
    return False


def _go_ldap_filter_helpers(functions: dict[tuple[str, str], _Function]) -> frozenset[tuple[str, str]]:
    """Return unique same-package helpers that only return EscapeFilter(param)."""
    candidates: dict[tuple[str, str], int] = {}
    for function in functions.values():
        if function.node.type != "function_declaration":
            continue
        body = function.node.child_by_field_name("body")
        if body is None or len(body.named_children) != 1:
            continue
        statement = body.named_children[0]
        if statement.type != "return_statement" or len(statement.named_children) != 1:
            continue
        expression = statement.named_children[0]
        if expression.type == "expression_list":
            if len(expression.named_children) != 1:
                continue
            expression = expression.named_children[0]
        if not _go_is_ldap_filter_sanitized(expression, function.source):
            continue
        arguments = _go_arguments(expression)
        if len(arguments) != 1 or arguments[0].type != "identifier":
            continue
        parameter = _text(function.source, arguments[0])
        if parameter not in function.parameters:
            continue
        key = (str(Path(function.path).parent), function.name)
        candidates[key] = candidates.get(key, 0) + 1
    return frozenset(key for key, definitions in candidates.items() if definitions == 1)


def _go_sensitive_request_source(node, source: bytes) -> bool:
    return is_sensitive_request_source("go", _text(source, node))


def _go_sensitive_names_at(function: _Function, seeds: set[str], before_byte: int | None = None, fx=None) -> set[str]:
    """Track visibly sensitive request fields and decoded request bodies."""
    names = set(seeds)
    events = [(assignment.start_byte, "assignment", assignment) for assignment in fx_steps(function, fx)]
    events.extend(
        (call.start_byte, "decode", call)
        for call in function.calls
        if _go_call_name(call, function.source) in {"Decode", "Unmarshal"}
    )
    for position, kind, item in sorted(events, key=lambda event: event[0]):
        if before_byte is not None and position >= before_byte:
            break
        if kind == "decode":
            args = _go_arguments(item)
            decoder_body = is_sensitive_request_source(
                "go", function.source.decode("utf-8", errors="replace"),
            )
            if _go_call_name(item, function.source) == "Decode":
                source_flows = decoder_body and "NewDecoder" in function.source.decode("utf-8", errors="replace")
                target = args[0] if args else None
            else:
                source_flows = bool(args) and (
                    _go_sensitive_request_source(args[0], function.source)
                    or any(_contains_identifier_base(args[0], function.source, {name}) for name in names)
                    or decoder_body
                )
                target = args[1] if len(args) > 1 else None
            if source_flows and target is not None:
                for identifier in _walk(target):
                    if identifier.type == "identifier" and _text(function.source, identifier) != "_":
                        names.add(_text(function.source, identifier))
            continue
        assignment = item
        if fx_event(assignment, names, fx):
            continue
        left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        if left is None or right is None:
            continue
        lhs = list(left.named_children) if left.type == "expression_list" else [left]
        rhs = list(right.named_children) if right.type == "expression_list" else [right]
        for index, target in enumerate(lhs):
            if target.type != "identifier" or _text(function.source, target) == "_":
                continue
            name = _text(function.source, target)
            value = rhs[index] if index < len(rhs) else (rhs[0] if len(rhs) == 1 and len(lhs) > 1 else None)
            if value is None:
                continue
            flows = (
                fx.flows(value, names) if fx is not None else
                _go_sensitive_request_source(value, function.source)
                or _contains_identifier_base(value, function.source, names)
            )
            if flows:
                names.add(name)
            elif not _go_compound(assignment, function.source):
                names.discard(name)
    return names


def _go_sensitive_log_sink(function: _Function, call, names: set[str]) -> bool:
    args = _go_arguments(call)
    if not args:
        return False
    qualified = _text(function.source, call.child_by_field_name("function"))
    method = _go_call_name(call, function.source).casefold()
    receiver = qualified.rsplit(".", 1)[0].casefold() if "." in qualified else ""
    is_logger = receiver in {"log", "slog"} or bool(re.search(r"(?:^|\.)(?:log|logger|logging)$", receiver))
    if method not in _GO_LOG_METHODS or not is_logger:
        return False
    offset = 2 if method in {"log", "logattrs"} else 1 if method.endswith("context") else 0
    return any(
        _go_sensitive_request_source(value, function.source)
        or _contains_identifier(value, function.source, names)
        for value in args[offset:]
    )


def _go_framework_parameter_sources(
    function: _Function, endpoints: list[dict] | dict[str, list[dict]],
) -> tuple[set[str], list[int]]:
    parameters = function.node.child_by_field_name("parameters")
    if parameters is None:
        return set(), []
    route_entries = endpoints.get(function.path, []) if isinstance(endpoints, dict) else endpoints
    names: set[str] = set()
    lines: list[int] = []
    for endpoint in route_entries:
        if not isinstance(endpoint, dict) or endpoint.get("file") != function.path:
            continue
        handler, framework = endpoint.get("handler"), endpoint.get("framework")
        if not isinstance(handler, str) or not isinstance(framework, str):
            continue
        if re.split(r"[.#:\\\\]", handler)[-1] != function.name.rsplit(".", 1)[-1]:
            continue
        for parameter in parameters.named_children:
            if parameter.type not in {"parameter_declaration", "variadic_parameter_declaration"}:
                continue
            parameter_name = next(iter(parameter.children_by_field_name("name")), None)
            parameter_text = _text(function.source, parameter)
            if parameter_name is not None and is_framework_handler_parameter_source("go", parameter_text, framework):
                names.add(_text(function.source, parameter_name))
                lines.append(parameter.start_point[0] + 1)
    return names, lines


def _go_cross_file_route_endpoints(
    functions: dict[tuple[str, str], list[_Function]], endpoints: list[dict],
) -> dict[tuple[str, str], list[dict]]:
    """Associate uniquely named qualified Go route handlers with definitions in other files."""
    by_terminal: dict[str, dict[tuple[str, str], _Function]] = {}
    for values in functions.values():
        for function in values:
            terminal = function.name.rsplit(".", 1)[-1]
            by_terminal.setdefault(terminal, {})[function.key] = function
    resolved: dict[tuple[str, str], list[dict]] = {}
    for endpoint in endpoints:
        if not isinstance(endpoint, dict):
            continue
        framework = endpoint.get("framework")
        handler = endpoint.get("qualified_handler") or endpoint.get("handler")
        route_file = endpoint.get("file")
        if (
            framework not in {"fiber", "echo", "chi", "httprouter", "gin"}
            or not isinstance(handler, str)
            or "." not in handler
            or not isinstance(route_file, str)
        ):
            continue
        terminal = handler.rsplit(".", 1)[-1]
        candidates = list(by_terminal.get(terminal, {}).values())
        if len(candidates) != 1 or candidates[0].path == route_file:
            continue
        # Route-parameter helpers consume endpoint records grouped by handler
        # source file. Preserve the registration location while associating
        # this resolved copy with the actual handler definition.
        resolved.setdefault(candidates[0].key, []).append(
            {**endpoint, "file": candidates[0].path, "route_file": route_file},
        )
    return resolved


def _go_route_reachable_source_roots(
    functions: dict[tuple[str, str], list[_Function]],
    endpoints: list[dict],
    edges: list[CallEdge],
) -> list[_Function]:
    """Find request-source functions called while registering a Go route or middleware chain."""
    unique = {key: values[0] for key, values in functions.items() if len(values) == 1}
    outgoing: dict[tuple[str, str], list[CallEdge]] = {}
    for edge in edges:
        outgoing.setdefault((edge.caller_file, edge.caller), []).append(edge)
    registration_owners: dict[tuple[str, str], _Function] = {}
    for endpoint in endpoints:
        if not isinstance(endpoint, dict):
            continue
        route_file, line = endpoint.get("file"), endpoint.get("line")
        if not isinstance(route_file, str) or _go_is_test_path(route_file) or not isinstance(line, int):
            continue
        for function in unique.values():
            if (
                function.path == route_file
                and function.node.start_point[0] + 1 <= line <= function.node.end_point[0] + 1
            ):
                registration_owners[function.key] = function
                break

    roots: dict[tuple[str, str], _Function] = {}
    for owner in registration_owners.values():
        pending = [owner]
        seen = {owner.key}
        while pending and len(seen) <= _MAX_FLOW_STATES:
            current = pending.pop()
            for edge in outgoing.get(current.key, ()):
                target = unique.get((edge.callee_file, edge.callee))
                if (
                    target is None
                    or _go_is_test_path(target.path)
                    or target.line != edge.callee_line
                    or target.key in seen
                ):
                    continue
                seen.add(target.key)
                body = target.node.child_by_field_name("body")
                has_request_source = body is not None and any(
                    node.type in {"call_expression", "selector_expression", "index_expression"}
                    and _go_is_source(node, target.source)
                    for node in _walk(body)
                )
                if has_request_source:
                    roots[target.key] = target
                pending.append(target)
    return list(roots.values())


def _go_interface_dispatch_edges(
    repo_path: Path,
    edges: list[CallEdge],
    functions: dict[tuple[str, str], list[_Function]],
) -> list[CallEdge]:
    """Expand resolved Go interface calls to same-package methods with that interface method."""
    methods_by_directory_and_name: dict[tuple[str, str], dict[tuple[str, str], _Function]] = {}
    for values in functions.values():
        for function in values:
            method = function.name.rsplit(".", 1)[-1]
            key = (str(Path(function.path).parent), method)
            methods_by_directory_and_name.setdefault(key, {})[function.key] = function

    interface_method_cache: dict[tuple[str, str, str], bool] = {}
    implementer_cache: dict[tuple[str, str], set[str]] = {}
    dispatch: list[CallEdge] = []
    seen: set[tuple[str, str, int, str, str]] = set()
    for edge in edges:
        if "." not in edge.callee:
            continue
        interface_name, method_name = edge.callee.rsplit(".", 1)
        interface_file = edge.callee_file
        cache_key = (interface_file, interface_name, method_name)
        declares_method = interface_method_cache.get(cache_key)
        if declares_method is None:
            source = read_bytes_or_none(repo_path / interface_file)
            declares_method = False
            if source is not None:
                tree = Parser(Language(go.language())).parse(source)
                for node in _walk(tree.root_node):
                    if node.type != "type_definition":
                        continue
                    name = node.child_by_field_name("name")
                    type_node = node.child_by_field_name("type")
                    if name is None or type_node is None or _text(source, name) != interface_name:
                        continue
                    if type_node.type != "interface_type":
                        continue
                    declares_method = any(
                        member.type == "method_elem"
                        and (member_name := member.child_by_field_name("name")) is not None
                        and _text(source, member_name) == method_name
                        for member in _walk(type_node)
                    )
                    break
            interface_method_cache[cache_key] = declares_method
        if not declares_method:
            continue
        directory = str(Path(interface_file).parent)
        implementer_key = (directory, interface_name)
        implementers = implementer_cache.get(implementer_key)
        if implementers is None:
            implementers = set()
            package_dir = repo_path / directory
            try:
                package_files = sorted(package_dir.glob("*.go"))
            except OSError:
                package_files = []
            interface_pattern = re.escape(interface_name.encode())
            assertion = re.compile(
                rb"\b_\s+" + interface_pattern + rb"\s*=\s*&?\s*([A-Za-z_]\w*)\s*\{",
            )
            for package_file in package_files:
                source = read_bytes_or_none(package_file)
                if source is None:
                    continue
                implementers.update(match.group(1).decode("utf-8", errors="replace") for match in assertion.finditer(source))
            implementer_cache[implementer_key] = implementers
        candidates = methods_by_directory_and_name.get((directory, method_name), {})
        for target in candidates.values():
            receiver = target.name.rsplit(".", 1)[0] if "." in target.name else ""
            if receiver not in implementers:
                continue
            key = (edge.caller_file, edge.caller, edge.line, target.path, target.name)
            if key in seen or target.name == edge.callee:
                continue
            seen.add(key)
            dispatch.append(CallEdge(
                edge.caller_file, edge.caller, edge.line,
                target.path, target.name, "inferred", target.line, edge.col,
            ))
    return dispatch


def _go_first_hop_request_source_line(
    root: _Function,
    hops: tuple[dict, ...],
    outgoing: dict[tuple[str, str], list[CallEdge]],
    functions: dict[tuple[str, str], _Function],
    flow: Flow,
    model: ClassModel,
    seeds: set[str],
) -> int | None:
    first_hop = next((hop for hop in hops if hop.get("file") == root.path), None)
    if first_hop is None:
        return None
    for edge in outgoing.get(root.key, ()):
        if edge.line != first_hop.get("line") or edge.callee != first_hop.get("callee"):
            continue
        target = functions.get((edge.callee_file, edge.callee))
        if target is None or target.line != edge.callee_line:
            continue
        call = _go_edge_call(root, edge)
        if call is None:
            continue
        fx = flow.effects(root, model)
        tainted = _go_tainted_names_at(root, set(seeds), call.start_byte, fx)
        bound = flow.bind(root, call, target)
        source_lines = {
            line
            for argument in bound.values()
            if fx.flows(argument, tainted)
            for line in _go_request_source_lines(argument, root, call.start_byte, tainted)
        }
        if source_lines:
            return min(source_lines)
    return None


def _go_is_sanitized(node, source: bytes) -> bool:
    if node.type != "call_expression":
        return False
    function = node.child_by_field_name("function")
    name = _text(source, function).rsplit(".", 1)[-1]
    return is_numeric_sanitizer("go", name)


def _go_is_html_sanitized(node, source: bytes) -> bool:
    if node.type != "call_expression":
        return False
    function = node.child_by_field_name("function")
    return is_html_sanitizer("go", _text(source, function))


def _go_flows(fx, node, source: bytes, names: set[str]) -> bool:
    if fx is None:
        return _go_is_source(node, source) or _contains_identifier_base(node, source, names)
    # A source nested inside an ordinary wrapper still taints the wrapper's
    # value (for example bytes.NewReader(ctx.BodyRaw())). Flow.effects handles
    # modeled calls and aliases; retain direct source evidence across
    # unresolved wrappers whose summaries cannot describe the return value.
    return fx.flows(node, names) or any(
        child.type == "call_expression" and _go_is_source(child, source)
        for child in _walk(node)
    )


def _go_parse_returns_receiver_derived_fields(function: _Function) -> bool:
    """Recognize a Parse method that returns a Fields map filled from its receiver."""
    receiver = _go_receiver_name(function)
    if not receiver or function.name.rsplit(".", 1)[-1].casefold() != "parse":
        return False

    def receiver_call(node, seen: frozenset[str] = frozenset()) -> bool:
        if node.type == "call_expression":
            _name, call_receiver = _go_call_parts(node, function.source)
            if call_receiver is not None and _go_base(call_receiver, function.source) == receiver:
                return True
        if node.type == "identifier":
            name = _text(function.source, node)
            if name in seen:
                return False
            prior = [
                assignment for assignment in function.assignments
                if assignment.start_byte < node.start_byte
                and (left := assignment.child_by_field_name("left")) is not None
                and any(
                    target.type == "identifier" and _text(function.source, target) == name
                    for target in (left.named_children if left.type == "expression_list" else [left])
                )
            ]
            if prior:
                right = prior[-1].child_by_field_name("right")
                if right is not None:
                    return receiver_call(right, seen | {name})
        return any(receiver_call(child, seen) for child in node.named_children)

    returned_maps: set[str] = set()
    for returned in _go_return_expressions(function) or ():
        while returned.type == "expression_list" and returned.named_children:
            returned = returned.named_children[0]
        fields = _go_object_fields(returned, function.source)
        field_value = fields.get("Fields") if fields else None
        if field_value is not None and field_value.type == "identifier":
            returned_maps.add(_text(function.source, field_value))
    if not returned_maps:
        return False

    for assignment in function.assignments:
        left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        if left is None or right is None:
            continue
        left_values = list(left.named_children) if left.type == "expression_list" else [left]
        right_values = list(right.named_children) if right.type == "expression_list" else [right]
        if len(left_values) != 1 or len(right_values) != 1:
            continue
        left, right = left_values[0], right_values[0]
        if left.type != "index_expression":
            continue
        if _go_base(left, function.source) not in returned_maps:
            continue
        if receiver_call(right):
            return True
    return False


def _go_parse_result_fields_flow(fx, call, source: bytes, names: set[str]) -> bool:
    """Carry receiver taint through a proven Parse-to-Fields map summary."""
    if fx is None or call.type != "call_expression" or _go_call_name(call, source).casefold() != "parse":
        return False
    receiver = _go_call_parts(call, source)[1]
    if receiver is None:
        return False
    receiver_path = _go_path(receiver, source)
    receiver_tainted = fx.flows(receiver, names) or _contains_identifier_base(receiver, source, names)
    if receiver_path is not None:
        receiver_tainted = receiver_tainted or any(
            name == receiver_path or name.startswith(receiver_path + ".") or receiver_path.startswith(name + ".")
            for name in names
        )
    if not receiver_tainted:
        return False
    entry = fx.entries().get((call.start_byte, call.end_byte))
    return entry is not None and _go_parse_returns_receiver_derived_fields(entry.target)


def _go_compound(assignment, source: bytes) -> bool:
    """True for ``x += y`` style updates, which can only add taint to ``x``."""
    if assignment.type != "assignment_statement":
        return False
    left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
    if left is None or right is None:
        return False
    return source[left.end_byte:right.start_byte].decode("utf-8", errors="replace").strip() != "="


def _go_tainted_names_at(function: _Function, seeds: set[str], before_byte: int | None = None, fx=None) -> set[str]:
    names = set(seeds)
    events = [(assignment.start_byte, "assignment", assignment) for assignment in fx_steps(function, fx)]
    events.extend(
        (call.start_byte, "decode", call)
        for call in function.calls
        if _go_call_name(call, function.source) in {"Decode", "Unmarshal"}
    )
    for position, kind, item in sorted(events, key=lambda event: event[0]):
        if before_byte is not None and position >= before_byte:
            break
        if kind == "decode":
            call_name = _go_call_name(item, function.source)
            args = _go_arguments(item)
            if call_name == "Decode":
                source_flows = (
                    "NewDecoder(" in _text(function.source, item)
                    and _go_is_source(item, function.source)
                )
                target = args[0] if args else None
            else:
                source_flows = (
                    bool(re.search(r"encoding/(?:json|xml)", function.source.decode("utf-8", errors="replace")))
                    and bool(args)
                    and (
                        _go_flows(fx, args[0], function.source, names)
                        or _go_is_source(args[0], function.source)
                    )
                )
                target = args[1] if len(args) > 1 else None
            if not source_flows or target is None:
                continue
            target_name = next(
                (_text(function.source, node) for node in _walk(target) if node.type == "identifier"),
                None,
            )
            if target_name and target_name != "_":
                names.add(target_name)
            continue
        assignment = item
        if fx_event(assignment, names, fx):
            continue
        left = assignment.child_by_field_name("left")
        right = assignment.child_by_field_name("right")
        if left is None or right is None:
            continue
        lhs = list(left.named_children) if left.type == "expression_list" else [left]
        rhs = list(right.named_children) if right.type == "expression_list" else [right]
        for index, target in enumerate(lhs):
            name = _taint_binding_name(target, function.source)
            if name is None or name == "_":
                continue
            name = _text(function.source, target)
            value = rhs[index] if index < len(rhs) else (rhs[0] if len(rhs) == 1 and len(lhs) > 1 else None)
            if value is None:
                continue
            if _go_compound(assignment, function.source):
                if _go_flows(fx, value, function.source, names):
                    names.add(name)
                continue
            if _go_is_sanitized(value, function.source):
                names.discard(name)
            elif _go_parse_result_fields_flow(fx, value, function.source, names):
                names.add(name)
            elif _go_flows(fx, value, function.source, names):
                names.add(name)
            else:
                names.discard(name)
    return names


def _go_html_tainted_names_at(function: _Function, seeds: set[str], before_byte: int | None = None, fx=None) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left = assignment.child_by_field_name("left")
        right = assignment.child_by_field_name("right")
        if left is None or right is None:
            continue
        lhs = list(left.named_children) if left.type == "expression_list" else [left]
        rhs = list(right.named_children) if right.type == "expression_list" else [right]
        for index, target in enumerate(lhs):
            name = _taint_binding_name(target, function.source)
            if name is None or name == "_":
                continue
            value = rhs[index] if index < len(rhs) else (rhs[0] if len(rhs) == 1 and len(lhs) > 1 else None)
            if value is None:
                continue
            name = _text(function.source, target)
            if _go_compound(assignment, function.source):
                if _go_flows(fx, value, function.source, names):
                    names.add(name)
                continue
            if _go_is_html_sanitized(value, function.source):
                names.discard(name)
            elif _go_flows(fx, value, function.source, names):
                names.add(name)
            else:
                names.discard(name)
    return names


def _go_is_xss_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _go_call_name(call, function.source) != "HTML" or not _text(
        function.source, call.child_by_field_name("function"),
    ).startswith("template."):
        return False
    args = _go_arguments(call)
    if not args:
        return False
    value = args[0]
    return not _go_is_html_sanitized(value, function.source) and (
        _go_is_source(value, function.source) or _contains_identifier(value, function.source, tainted)
    )


def _go_path_tainted_names_at(function: _Function, seeds: set[str], before_byte: int, fx=None) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left = assignment.child_by_field_name("left")
        right = assignment.child_by_field_name("right")
        if left is None or right is None:
            continue
        lhs = list(left.named_children) if left.type == "expression_list" else [left]
        rhs = list(right.named_children) if right.type == "expression_list" else [right]
        for index, target in enumerate(lhs):
            name = _taint_binding_name(target, function.source)
            if name is None or name == "_":
                continue
            value = rhs[index] if index < len(rhs) else (rhs[0] if len(rhs) == 1 and len(lhs) > 1 else None)
            if value is None:
                continue
            name = _text(function.source, target)
            if _go_compound(assignment, function.source):
                if _go_flows(fx, value, function.source, names):
                    names.add(name)
                continue
            if value.type == "call_expression" and _go_is_path_sanitizer(value, function.source):
                names.discard(name)
            elif _go_flows(fx, value, function.source, names):
                names.add(name)
            else:
                names.discard(name)
    return names


def _go_is_path_sink(function: _Function, call, tainted: set[str]) -> bool:
    target = call.child_by_field_name("function")
    if target is None or target.type != "selector_expression":
        return False
    receiver = target.child_by_field_name("operand")
    method = target.child_by_field_name("field")
    if receiver is None or receiver.type != "identifier" or method is None:
        return False
    package_name = _text(function.source, receiver)
    method_name = _text(function.source, method)
    if not _go_imported_filesystem_sink(function, package_name, method_name):
        return False
    args = _go_arguments(call)
    if not args:
        return False
    paths = args[:2] if method_name in {"Rename", "Link"} else args[1:2] if method_name == "Symlink" else args[:1]
    return any(
        not (path.type == "call_expression" and _go_is_path_sanitizer(path, function.source))
        and _go_path_expr_is_tainted(function, path, tainted, call)
        for path in paths
    )


def _go_path_expr_is_tainted(function: _Function, path, tainted: set[str], sink) -> bool:
    if _go_is_source(path, function.source):
        return True
    input_names, tracked_names = _go_path_input_names(function, path, tainted, sink)
    if not input_names:
        return _contains_identifier(path, function.source, tainted)
    return not all(
        _go_path_has_containment_guard(function, name, sink, tracked_names)
        for name in input_names
    )


def _go_path_input_names(function: _Function, path, tainted: set[str], sink) -> tuple[set[str], set[str]]:
    """Trace a sink path through one local filepath.Join to its untrusted component."""
    source = function.source
    tracked: set[str] = set()
    candidates = []
    if path.type == "identifier":
        name = _text(source, path)
        tracked.add(name)
        prior = [
            item for item in function.assignments
            if item.start_byte < sink.start_byte
            and item.child_by_field_name("left") is not None
            and any(
                node.type == "identifier" and _text(source, node) == name
                for node in _walk(item.child_by_field_name("left"))
            )
        ]
        if prior:
            assignment = prior[-1]
            right = assignment.child_by_field_name("right")
            if right is not None and right.type == "expression_list" and len(right.named_children) == 1:
                right = right.named_children[0]
            if (
                right is not None and right.type == "call_expression"
                and _go_filepath_call(function, right, "EvalSymlinks")
            ):
                canonical_args = _go_arguments(right)
                right = canonical_args[0] if len(canonical_args) == 1 else right
            if right is not None and right.type == "call_expression" and _go_is_filepath_join(function, right):
                candidates.extend(_go_arguments(right))
            elif right is not None and right.type == "identifier":
                candidates.append(right)
            else:
                candidates.append(path)
        else:
            candidates.append(path)
    elif path.type == "call_expression" and _go_is_filepath_join(function, path):
        candidates.extend(_go_arguments(path))
    else:
        candidates.append(path)

    inputs = set()
    for candidate in candidates:
        for node in _walk(candidate):
            if node.type != "identifier":
                continue
            name = _text(source, node)
            if name in tainted:
                inputs.add(name)
    return inputs, tracked | inputs


def _go_path_has_containment_guard(function: _Function, value_name: str, sink, tracked_names: set[str]) -> bool:
    """Prove a fail-closed filepath.Rel/IsLocal check over symlink-resolved paths."""
    if sink.type != "call_expression":
        return False
    body = function.node.child_by_field_name("body")
    if body is None:
        return False

    def direct_statement(node):
        current = node
        while current is not None and current.parent is not None and current.parent != body:
            current = current.parent
        return (
            current if current is not None and current.parent == body else None
        )

    def call_named(node, name: str):
        if node is None or node.type != "call_expression":
            return None
        target = node.child_by_field_name("function")
        if target is None or target.type != "selector_expression":
            return None
        package = target.child_by_field_name("operand")
        method = target.child_by_field_name("field")
        if (
            package is None or package.type != "identifier" or method is None
            or _text(function.source, method) != name
            or not _go_imported_filepath_is_local(function, _text(function.source, package))
        ):
            return None
        if name == "EvalSymlinks" and not is_path_canonicalizer("go", name):
            return None
        if name in {"Rel", "IsLocal"} and not is_path_containment_guard("go", name):
            return None
        return node

    def assigned_value(assignment, name: str):
        if assignment is None or assignment.type != "short_var_declaration":
            return None
        left = assignment.child_by_field_name("left")
        right = assignment.child_by_field_name("right")
        if left is None or right is None:
            return None
        names = list(left.named_children) if left.type == "expression_list" else [left]
        values = list(right.named_children) if right.type == "expression_list" else [right]
        for index, item in enumerate(names):
            if item.type == "identifier" and _text(function.source, item) == name:
                return values[index] if index < len(values) else None
        return None

    def direct_assignment(name: str, before: int):
        candidates = [
            assignment for assignment in function.assignments
            if assignment.type == "short_var_declaration"
            and assignment.start_byte < before
            and direct_statement(assignment) is assignment
            and assigned_value(assignment, name) is not None
        ]
        return max(candidates, key=lambda item: item.start_byte) if candidates else None

    def error_returns_after(assignment, before: int) -> bool:
        if assignment is None:
            return False
        for control in _walk(body):
            if control.type != "if_statement" or not assignment.end_byte < control.start_byte < before:
                continue
            if direct_statement(control) is not control:
                continue
            condition = control.child_by_field_name("condition")
            if condition is None or re.sub(r"\s+", "", _text(function.source, condition)) != "err!=nil":
                continue
            if _go_go_block_terminates(function, control.child_by_field_name("body")):
                return True
        return False

    def error_name(assignment):
        left = assignment.child_by_field_name("left") if assignment is not None else None
        names = list(left.named_children) if left is not None and left.type == "expression_list" else [left]
        return any(item is not None and item.type == "identifier" and _text(function.source, item) == "err" for item in names)

    sink_args = _go_arguments(sink)
    candidates = [
        _text(function.source, item) for item in sink_args
        if item.type == "identifier" and _text(function.source, item) in tracked_names
    ]
    candidate_name = next((name for name in candidates if direct_assignment(name, sink.start_byte) is not None), None)
    if candidate_name is None:
        return False
    candidate_assignment = direct_assignment(candidate_name, sink.start_byte)
    candidate_value = assigned_value(candidate_assignment, candidate_name)
    canonical_candidate = call_named(candidate_value, "EvalSymlinks")
    candidate_args = _go_arguments(canonical_candidate) if canonical_candidate is not None else []
    if len(candidate_args) != 1 or not _go_is_filepath_join(function, candidate_args[0]):
        return False
    join_args = _go_arguments(candidate_args[0])
    if len(join_args) < 2 or join_args[0].type != "identifier":
        return False
    root_name = _text(function.source, join_args[0])
    if not any(
        (item.type == "identifier" and _text(function.source, item) == value_name)
        or _go_is_source(item, function.source)
        for arg in join_args[1:] for item in _walk(arg)
    ):
        return False
    root_assignment = direct_assignment(root_name, candidate_assignment.start_byte)
    root_value = assigned_value(root_assignment, root_name)
    canonical_root = call_named(root_value, "EvalSymlinks")
    root_args = _go_arguments(canonical_root) if canonical_root is not None else []
    if (
        len(root_args) != 1 or root_args[0].type != "interpreted_string_literal"
        or not re.match(r'^"/(?:[^"\\]|\\.)*"$', _text(function.source, root_args[0]))
        or not error_name(root_assignment)
    ):
        return False

    relative_bindings = []
    for assignment in function.assignments:
        if assignment.type != "short_var_declaration" or assignment.start_byte >= sink.start_byte:
            continue
        left = assignment.child_by_field_name("left")
        right = assignment.child_by_field_name("right")
        if left is None or right is None:
            continue
        names = list(left.named_children) if left.type == "expression_list" else [left]
        values = list(right.named_children) if right.type == "expression_list" else [right]
        for index, value in enumerate(values):
            call = call_named(value, "Rel")
            args = _go_arguments(call) if call is not None else []
            if len(args) == 2 and all(item.type == "identifier" for item in args):
                if [_text(function.source, item) for item in args] == [root_name, candidate_name] and index < len(names):
                    name = names[index]
                    if name.type == "identifier":
                        relative_bindings.append((assignment, _text(function.source, name)))
    if len(relative_bindings) != 1:
        return False
    relative_assignment, relative_name = relative_bindings[0]
    relative_value = assigned_value(relative_assignment, relative_name)
    if (
        relative_value is None or not error_name(candidate_assignment)
        or not error_name(relative_assignment)
    ):
        return False

    root_err_stop = candidate_assignment.start_byte
    candidate_err_stop = relative_assignment.start_byte
    guard = None
    for control in _walk(body):
        if control.type != "if_statement" or control.start_byte <= relative_assignment.end_byte or control.start_byte >= sink.start_byte:
            continue
        condition = control.child_by_field_name("condition")
        if condition is None:
            continue
        normalized = re.sub(r"\s+", "", _text(function.source, condition))
        match = re.fullmatch(r"!([A-Za-z_]\w*)\.IsLocal\(([A-Za-z_]\w*)\)", normalized)
        if match is not None and match.group(2) == relative_name:
            package_name = match.group(1)
            accepted_guard = (
                is_path_containment_guard("go", "IsLocal")
                and _go_imported_filepath_is_local(function, package_name)
            )
        else:
            parts = normalized.split("||")
            if len(parts) != 2:
                continue
            equality = next(
                (item for part in parts if (item := re.fullmatch(r'([A-Za-z_]\w*)=="\.\."', part))),
                None,
            )
            parent_prefix = next(
                (
                    item for part in parts
                    if (item := re.fullmatch(
                        r'([A-Za-z_]\w*)\.HasPrefix\(([A-Za-z_]\w*),"\.\."\+'
                        r'string\(([A-Za-z_]\w*)\.PathSeparator\)\)',
                        part,
                    ))
                ),
                None,
            )
            if equality is None or parent_prefix is None:
                continue
            equality_value = equality.group(1)
            prefix_package, prefix_value, prefix_os = parent_prefix.groups()
            accepted_guard = (
                equality_value == prefix_value == relative_name
                and is_path_containment_guard("go", "Rel")
                and _go_imported_stdlib_package(function, prefix_package, "strings")
                and _go_imported_stdlib_package(function, prefix_os, "os")
            )
        if not accepted_guard:
            continue
        if not _go_go_block_terminates(function, control.child_by_field_name("body")):
            continue
        guard = control
        break
    if guard is None:
        return False
    if not (
        direct_statement(root_assignment) == root_assignment
        and direct_statement(candidate_assignment) == candidate_assignment
        and direct_statement(relative_assignment) == relative_assignment
        and direct_statement(guard) == guard
        and direct_statement(sink) is not None
        and direct_statement(root_assignment).parent == direct_statement(sink).parent
        and direct_statement(candidate_assignment).parent == direct_statement(sink).parent
        and direct_statement(relative_assignment).parent == direct_statement(sink).parent
        and direct_statement(guard).parent == direct_statement(sink).parent
        and root_assignment.end_byte < candidate_assignment.start_byte < relative_assignment.start_byte < guard.start_byte < sink.start_byte
        and error_returns_after(root_assignment, root_err_stop)
        and error_returns_after(candidate_assignment, candidate_err_stop)
        and error_returns_after(relative_assignment, guard.start_byte)
    ):
        return False
    for assignment in function.assignments:
        if assignment in {root_assignment, candidate_assignment, relative_assignment}:
            continue
        if not root_assignment.start_byte < assignment.start_byte < sink.start_byte:
            continue
        left = assignment.child_by_field_name("left")
        if left is not None and any(
            item.type == "identifier" and _text(function.source, item) in {root_name, candidate_name, relative_name}
            for item in _walk(left)
        ):
            return False
    return True


def _go_go_block_terminates(function: _Function, node) -> bool:
    if node is None:
        return False
    if node.type == "return_statement":
        return True
    if node.type == "block" and node.named_children:
        return _go_go_block_terminates(function, node.named_children[-1])
    return False


def _go_filepath_call(function: _Function, call, method_name: str) -> bool:
    target = call.child_by_field_name("function")
    if target is None or target.type != "selector_expression":
        return False
    receiver = target.child_by_field_name("operand")
    method = target.child_by_field_name("field")
    return (
        receiver is not None and method is not None
        and _text(function.source, method) == method_name
        and _go_imported_filepath_is_local(function, _text(function.source, receiver))
    )


def _go_is_filepath_join(function: _Function, call) -> bool:
    return _go_filepath_call(function, call, "Join")


def _go_imported_filepath_is_local(function: _Function, package_name: str) -> bool:
    """Resolve filepath APIs to the standard-library path/filepath import."""
    return _go_imported_stdlib_package(function, package_name, "path/filepath")


def _go_imported_stdlib_package(function: _Function, package_name: str, expected_import_path: str) -> bool:
    """Resolve a Go package binding to one exact standard-library import."""
    root = function.node
    while root.parent is not None:
        root = root.parent
    imported = set()
    for declaration in root.named_children:
        if declaration.type != "import_declaration":
            continue
        for spec in declaration.named_children:
            if spec.type != "import_spec":
                continue
            path_node = spec.child_by_field_name("path")
            if path_node is None:
                continue
            imported_path = _text(function.source, path_node).strip(chr(34) + chr(96))
            alias_node = spec.child_by_field_name("name")
            bound = _text(function.source, alias_node) if alias_node is not None else imported_path.rsplit("/", 1)[-1]
            if bound == package_name:
                imported.add(imported_path)
    if imported != {expected_import_path} or package_name in function.parameters:
        return False
    body = function.node.child_by_field_name("body")
    for node in _walk(body) if body is not None else ():
        if node.type in {"short_var_declaration", "assignment_statement", "assignment"}:
            left = node.child_by_field_name("left")
            if left is not None and any(
                item.type == "identifier" and _text(function.source, item) == package_name
                for item in _walk(left)
            ):
                return False
        elif node.type == "var_spec" and any(
            _text(function.source, item) == package_name
            for item in node.children_by_field_name("name")
        ):
            return False
        elif node.type == "range_clause":
            left = node.child_by_field_name("left")
            if left is not None and any(
                item.type == "identifier" and _text(function.source, item) == package_name
                for item in _walk(left)
            ):
                return False
    return True


def _go_imported_filesystem_sink(function: _Function, package_name: str, method_name: str) -> bool:
    """Resolve filesystem APIs only when their package binding imports the Go standard library."""
    sinks = {
        "os": {
            "Open", "OpenFile", "ReadFile", "WriteFile", "ReadDir", "Create", "CreateTemp",
            "Mkdir", "MkdirAll", "MkdirTemp", "Remove", "RemoveAll", "Stat", "Lstat",
            "Chmod", "Chown", "Chtimes", "Truncate", "Chdir", "Rename", "Link", "Symlink",
        },
        "io/ioutil": {"ReadFile", "WriteFile", "TempFile"},
    }
    root = function.node
    while root.parent is not None:
        root = root.parent
    imported_paths = set()
    for declaration in root.named_children:
        if declaration.type != "import_declaration":
            continue
        for spec in declaration.named_children:
            if spec.type != "import_spec":
                continue
            path_node = spec.child_by_field_name("path")
            if path_node is None:
                continue
            import_path = _text(function.source, path_node).strip('"`')
            alias_node = spec.child_by_field_name("name")
            bound_name = (
                _text(function.source, alias_node)
                if alias_node is not None
                else import_path.rsplit("/", 1)[-1]
            )
            if bound_name == package_name:
                imported_paths.add(import_path)
    if len(imported_paths) != 1 or method_name not in sinks.get(next(iter(imported_paths)), set()):
        return False

    # A local parameter or declaration can shadow the package binding. Skip
    # the entire function in that case rather than treating an arbitrary
    # receiver with an os-like name as a standard-library filesystem API.
    if package_name in function.parameters:
        return False
    body = function.node.child_by_field_name("body")
    for node in _walk(body) if body is not None else ():
        if node.type == "short_var_declaration":
            left = node.child_by_field_name("left")
            if left is not None and any(
                item.type == "identifier" and _text(function.source, item) == package_name
                for item in _walk(left)
            ):
                return False
        elif node.type == "var_spec":
            if any(
                _text(function.source, item) == package_name
                for item in node.children_by_field_name("name")
            ):
                return False
        elif node.type == "range_clause":
            left = node.child_by_field_name("left")
            if left is not None and any(
                item.type == "identifier" and _text(function.source, item) == package_name
                for item in _walk(left)
            ):
                return False
    return True


def _go_call_name(call, source: bytes) -> str:
    function = call.child_by_field_name("function")
    return _text(source, function).rsplit(".", 1)[-1]


def _go_is_path_sanitizer(call, source: bytes) -> bool:
    """A basename does not prove path containment for `.` or `..`."""
    return False

def _go_edge_call(function: _Function, edge: CallEdge):
    possible = []
    for call in function.calls:
        target = call.child_by_field_name("function")
        name_node = target.child_by_field_name("field") if target is not None and target.type == "selector_expression" else target
        if name_node is None or name_node.start_point[0] + 1 != edge.line or _text(function.source, name_node) != edge.callee.rsplit(".", 1)[-1]:
            continue
        if edge.col and name_node.start_point[1] != edge.col:
            continue
        possible.append(call)
    return possible[0] if len(possible) == 1 else None


def _go_arguments(call):
    arguments = call.child_by_field_name("arguments")
    return list(arguments.named_children) if arguments is not None else []


def _go_string_literal(node, source: bytes) -> str | None:
    value = _text(source, node)
    try:
        if value.startswith("`") and value.endswith("`"):
            return value[1:-1]
        parsed = python_ast.literal_eval(value)
    except (RecursionError, SyntaxError, ValueError):
        return None
    return parsed if isinstance(parsed, str) else None


def _go_header_log_sanitized(node, source: bytes) -> bool:
    """Prove strings.ReplaceAll removes CR and LF from one complete value."""
    controls: set[str] = set()
    current = node
    while current.type == "call_expression":
        function = current.child_by_field_name("function")
        args = _go_arguments(current)
        if function is None or _text(source, function) != "strings.ReplaceAll" or len(args) != 3:
            return False
        if not is_header_log_sanitizer("go", "strings.ReplaceAll"):
            return False
        control = _go_string_literal(args[1], source)
        replacement = _go_string_literal(args[2], source)
        if control not in {"\\r", "\\n", "\r", "\n"} or replacement is None:
            return False
        if any(character in replacement for character in ("\\r", "\\n", "\r", "\n")):
            return False
        controls.add(control)
        current = args[0]
    return controls in ({"\\r", "\\n"}, {"\r", "\n"})


def _go_header_log_sink(function: _Function, call, tainted: set[str]) -> str | None:
    qualified = _text(function.source, call.child_by_field_name("function"))
    method = _go_call_name(call, function.source).casefold()
    args = _go_arguments(call)
    if not args:
        return None
    receiver = qualified.rsplit(".", 1)[0].casefold() if "." in qualified else ""
    is_logger = (
        receiver in {"log", "slog"}
        or bool(re.search(r"(?:^|\.)(?:log|logger|logging)$", receiver))
    )
    if method in _GO_LOG_METHODS and is_logger:
        offset = 2 if method in {"log", "logattrs"} else 1 if method.endswith("context") else 0
        values = args[offset:]
        return "log" if any(
            not _go_header_log_sanitized(value, function.source)
            and (_go_is_source(value, function.source) or _contains_identifier(value, function.source, tainted))
            for value in values
        ) else None
    if method not in {"set", "add"} or len(args) < 2 or not re.search(r"\.Header(?:\(\))?\.(?:Set|Add)$", qualified):
        return None
    value = args[1]
    return "header" if (
        not _go_header_log_sanitized(value, function.source)
        and (_go_is_source(value, function.source) or _contains_identifier(value, function.source, tainted))
    ) else None


_GO_ORIGIN_SOURCE = re.compile(
    r"\b(?:r|req|request)\s*\.\s*Header\s*(?:\.\s*Get\s*\(\s*['\"]Origin['\"]\s*\)|\[\s*['\"]Origin['\"]\s*\])",
    re.IGNORECASE,
)


def _go_is_origin_source(node, source: bytes) -> bool:
    return bool(_GO_ORIGIN_SOURCE.search(_text(source, node)))


def _go_origin_names_at(function: _Function, seeds: set[str], before_byte: int | None, fx=None) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if not hasattr(assignment, "child_by_field_name"):
            continue
        left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        if left is None or right is None:
            continue
        targets = list(left.named_children) if left.type == "expression_list" else [left]
        values = list(right.named_children) if right.type == "expression_list" else [right]
        for target, value in zip(targets, values):
            if target.type != "identifier":
                continue
            name = _text(function.source, target)
            flows = _go_is_origin_source(value, function.source) or (
                fx.flows(value, names) if fx is not None else _contains_identifier_base(value, function.source, names)
            )
            if flows or name in names and conditional_write_may_skip(assignment, function.node):
                names.add(name)
            else:
                names.discard(name)
    return names


def _go_cors_reflection_sink(function: _Function, call, origin_names: set[str], origin_fx=None) -> bool:
    """Match request Origin aliases and credential flag on one Go writer."""
    if call.type != "call_expression":
        return False
    qualified = _text(function.source, call.child_by_field_name("function"))
    args = _go_arguments(call)
    if not re.search(r"\.Header\(\)\.Set$", qualified) or len(args) != 2:
        return False
    header_name = _go_string_literal(args[0], function.source)
    origin_value = _text(function.source, args[1])
    if header_name is None or header_name.casefold() != "access-control-allow-origin":
        return False
    if not re.search(
        r"\b(?:r|req|request)\s*\.\s*Header\s*(?:\.\s*Get\s*\(\s*['\"]Origin['\"]\s*\)|\[\s*['\"]Origin['\"]\s*\])",
        origin_value,
        re.IGNORECASE,
    ) and not _contains_identifier_base(args[1], function.source, origin_names) and not (
        origin_fx is not None and origin_fx.flows(args[1], origin_names)
    ):
        return False
    receiver = qualified.rsplit(".Header().Set", 1)[0].casefold()
    for other in function.calls:
        if other == call:
            continue
        other_function = _text(function.source, other.child_by_field_name("function"))
        other_args = _go_arguments(other)
        if (
            not other_function.casefold().endswith(".header().set")
            or other_function.rsplit(".Header().Set", 1)[0].casefold() != receiver
            or len(other_args) != 2
            or _go_string_literal(other_args[0], function.source) is None
            or _go_string_literal(other_args[0], function.source).casefold() != "access-control-allow-credentials"
        ):
            continue
        if _text(function.source, other_args[1]).strip().casefold() in {'"true"', '`true`', "true"}:
            return True
    return False




def _go_is_sql_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _go_call_name(call, function.source) not in _GO_SQL_SINKS:
        return False
    args = _go_arguments(call)
    name = _go_call_name(call, function.source)
    query_index = 1 if name.endswith("Context") else 0
    if len(args) <= query_index:
        return False
    query = args[query_index]
    if _go_is_sanitized(query, function.source):
        return False
    if not (_go_is_source(query, function.source) or _contains_identifier(query, function.source, tainted)):
        return False
    return any(node.type in {"interpreted_string_literal", "raw_string_literal"} and _SQL_LITERAL.search(_text(function.source, node)) for node in _walk(query))


def _go_is_nosql_sink(function: _Function, call, tainted: set[str]) -> bool:
    """Detect tainted map/document values passed as MongoDB filters or updates."""
    source_text = function.source.decode("utf-8", errors="replace")
    if "go.mongodb.org/mongo-driver" not in source_text:
        return False
    indexes = _GO_NOSQL_QUERY_ARGUMENTS.get(_go_call_name(call, function.source))
    if indexes is None:
        return False
    args = _go_arguments(call)
    for index in indexes:
        if index >= len(args):
            continue
        query = args[index]
        if query.type != "identifier":
            continue
        name = _text(function.source, query)
        if name not in tainted:
            continue
        for declaration in _walk(function.node):
            declared_names = declaration.children_by_field_name("name")
            type_node = declaration.child_by_field_name("type")
            if declaration.type == "composite_literal":
                constructed = _go_constructed_variable(declaration, function.source)
                declared_names = ()
                if constructed == name:
                    type_node = declaration.child_by_field_name("type")
                    declared_names = (query,)
            if not any(_text(function.source, item) == name for item in declared_names) or type_node is None:
                continue
            normalized = re.sub(r"\s+", "", _text(function.source, type_node))
            if normalized in {
                "bson.M", "bson.D", "bson.A", "bson.Raw",
                "map[string]any", "map[string]interface{}",
                "[]bson.M", "[]bson.D", "[]bson.A", "[]mongo.WriteModel",
            }:
                return True
    return False


def _go_is_ldap_sink(
    function: _Function, call, tainted: set[str],
    safe_helpers: frozenset[tuple[str, str]] = frozenset(),
) -> bool:
    """Detect tainted go-ldap filters and distinguished-name arguments."""
    if "go-ldap/ldap" not in function.source.decode("utf-8", errors="replace"):
        return False
    name = _go_call_name(call, function.source)
    args = _go_arguments(call)
    if name == "NewSearchRequest":
        if len(args) <= 6:
            return False
        base_dn, filter_value = args[0], args[6]
        # EscapeFilter is only valid for the filter assertion value; it does
        # not make a distinguished name safe.
        dn_tainted = _go_is_source(base_dn, function.source) or _contains_identifier(
            base_dn, function.source, tainted,
        )
        filter_tainted = _go_is_source(filter_value, function.source) or _go_ldap_expression_has_unescaped_taint(
            filter_value, function, tainted, call.start_byte, safe_helpers,
        )
        return dn_tainted or filter_tainted
    if name not in {"NewAddRequest", "NewModifyRequest", "NewDelRequest", "NewModifyDNRequest", "NewCompareRequest"}:
        return False
    if not args:
        return False
    dn_value = args[0]
    return _go_is_source(dn_value, function.source) or _contains_identifier(
        dn_value, function.source, tainted,
    )


def _go_is_ssrf_sink(function: _Function, call, tainted: set[str]) -> bool:
    function_node = call.child_by_field_name("function")
    qualified = _text(function.source, function_node)
    name = _go_call_name(call, function.source)
    if qualified.startswith("http.") and name in _GO_HTTP_METHODS:
        url_index = 0
    elif qualified.startswith("http.") and name == "NewRequest":
        url_index = 1
    elif qualified.startswith("http.") and name == "NewRequestWithContext":
        url_index = 2
    else:
        return False
    args = _go_arguments(call)
    return len(args) > url_index and not _go_is_sanitized(args[url_index], function.source) and (
        _go_is_source(args[url_index], function.source) or _contains_identifier(args[url_index], function.source, tainted)
    )


def _go_is_command_sink(function: _Function, call, tainted: set[str]) -> bool:
    qualified = _text(function.source, call.child_by_field_name("function"))
    if qualified not in {"exec.Command", "exec.CommandContext"}:
        return False
    args = _go_arguments(call)
    offset = 1 if qualified.endswith("CommandContext") else 0
    if len(args) <= offset + 2:
        return False
    executable = _text(function.source, args[offset]).strip().strip('`"\'').casefold()
    shell_flag = _text(function.source, args[offset + 1]).strip().strip('`"\'').casefold()
    return executable in {"sh", "bash", "zsh", "cmd", "powershell"} and shell_flag in {"-c", "/c", "-command"} and any(
        _contains_identifier(arg, function.source, tainted) for arg in args[offset + 2:]
    )


def _go_is_open_redirect_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _text(function.source, call.child_by_field_name("function")) != "http.Redirect":
        return False
    args = _go_arguments(call)
    if len(args) < 3:
        return False
    destination = args[2]
    return _go_is_source(destination, function.source) or _contains_identifier(destination, function.source, tainted)


# -- return-value and alias flow adapter ---------------------------------------

_GO_SCOPE_BOUNDARIES = {"function_declaration", "method_declaration", "func_literal", "function_literal"}
_GO_MUTATORS = frozenset({
    "WriteString", "Write", "WriteByte", "WriteRune", "Add", "Set", "Push", "Append", "Store", "Put",
    "Insert", "PushBack", "PushFront", "AddQuery",
})
_go_path = make_path_of({"selector_expression"}, {"identifier"})
_go_base = make_base_of(
    {"identifier"},
    {"selector_expression": "operand", "index_expression": "operand", "unary_expression": "operand",
     "call_expression": "function", "parenthesized_expression": None, "slice_expression": "operand",
     "type_assertion_expression": "operand"},
    path_of=_go_path,
)


def _walk_go_scope(node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        if current is not node and current.type in _GO_SCOPE_BOUNDARIES:
            continue
        stack.extend(reversed(current.named_children))


def _go_receiver_name(function: _Function) -> str:
    receiver = function.node.child_by_field_name("receiver")
    if receiver is None:
        return ""
    for item in receiver.named_children:
        if item.type == "parameter_declaration":
            name = item.child_by_field_name("name")
            if name is not None:
                return _text(function.source, name)
    return ""


def _go_call_parts(call, source: bytes):
    function = call.child_by_field_name("function")
    if function is None:
        return "", None
    if function.type == "selector_expression":
        return _text(source, function.child_by_field_name("field")), function.child_by_field_name("operand")
    return _text(source, function), None


def _go_return_expressions(function: _Function):
    body = function.node.child_by_field_name("body")
    if body is None:
        return None
    result = function.node.child_by_field_name("result")
    # The Go grammar represents both input and named-result lists as
    # ``parameters`` nodes. Accepting only ``parameter_list`` silently drops
    # bare returns such as ``func f(x string) (out string) { out = x; return }``.
    named_results = result is not None and result.type in {"parameter_list", "parameters"} and any(
        item.child_by_field_name("name") is not None for item in result.named_children
    )
    expressions = []
    for node in _walk_go_scope(body):
        if node.type != "return_statement":
            continue
        if not node.named_children:
            if named_results:
                # a bare return hands back the named results as they stand
                expressions.extend(
                    (name, node.start_byte) for item in result.named_children for name in item.children_by_field_name("name")
                    if _text(function.source, name) != "_"
                )
            continue
        expressions.append(node.named_children[0])
    return expressions


def _go_store_targets(left, source: bytes) -> list[tuple[str, bool]]:
    if left.type == "identifier":
        return [(_text(source, left), False)] if _text(source, left) != "_" else []
    if left.type == "selector_expression":
        path = _go_path(left, source)
        if path is not None:
            return [(path, True)]
    base = _go_base(left, source)
    return [(base, False)] if base else []


def _go_bindings(function: _Function) -> list[Binding]:
    body = function.node.child_by_field_name("body")
    if body is None:
        return []
    source = function.source
    found: list[Binding] = []
    for node in _walk_go_scope(body):
        kind = node.type
        if kind == "composite_literal" and (parent := node.parent) is not None and parent.type != "composite_literal":
            fields = _go_object_fields(node, source)
            variable = _go_constructed_variable(node, source)
            if fields and variable:
                for field, value in fields.items():
                    found.append(Binding(node.start_byte, (f"{variable}.{field}",), (value,), strong=True))
        if kind in {"assignment", "assignment_statement"}:
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            if left is None or right is None:
                continue
            compound = _go_compound(node, source)
            targets: list[tuple[str, bool]] = []
            for target in (left.named_children if left.type == "expression_list" else [left]):
                if target.type == "identifier" and not compound:
                    continue
                targets.extend(_go_store_targets(target, source))
            if targets:
                found.append(Binding(
                    node.start_byte, tuple(name for name, _ in targets), (right,),
                    strong=not compound and len(targets) == 1 and targets[0][1],
                ))
        elif kind == "var_spec":
            names = [_text(source, item) for item in node.children_by_field_name("name")]
            value = node.child_by_field_name("value")
            if names and value is not None:
                found.append(Binding(node.start_byte, tuple(names), (value,), strong=len(names) == 1))
        elif kind == "range_clause":
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            if left is not None and right is not None:
                names = [
                    _text(source, item) for item in (left.named_children if left.type == "expression_list" else [left])
                    if item.type == "identifier" and _text(source, item) != "_"
                ]
                if names:
                    found.append(Binding(node.start_byte, tuple(names), (right,)))
        elif kind == "call_expression":
            name, receiver = _go_call_parts(node, source)
            arguments = _go_arguments(node)
            owner = _text(source, receiver) if receiver is not None else ""
            if not owner and name == "copy" and len(arguments) == 2:
                base = _go_base(arguments[0], source)
                if base:
                    found.append(Binding(node.start_byte, (base,), (arguments[1],)))
            elif owner == "fmt" and name in {"Fprintf", "Fprint", "Fprintln"} and len(arguments) >= 2:
                base = _go_base(arguments[0], source)
                if base:
                    found.append(Binding(node.start_byte, (base,), tuple(arguments[1:])))
    return found


def _go_plain_targets(function: _Function) -> frozenset[str]:
    names = set()
    for item in function.assignments:
        left = item.child_by_field_name("left")
        if left is None or _go_compound(item, function.source):
            continue
        for target in (left.named_children if left.type == "expression_list" else [left]):
            if target.type == "identifier":
                names.add(_text(function.source, target))
    return frozenset(names)


def _go_literal(node):
    """Strip ``&``/parentheses around a composite literal; None when the node is not one."""
    while node is not None and node.type in {"unary_expression", "parenthesized_expression", "expression_list"} \
            and len(node.named_children) == 1:
        node = node.named_children[-1]
    return node if node is not None and node.type == "composite_literal" else None


def _go_object_fields(node, source: bytes):
    literal = _go_literal(node)
    # tree-sitter-go calls the composite literal's value ``value`` (other
    # supported grammars expose analogous nodes as ``body``). Without this,
    # constructor summaries fall back to object-wide taint and can mark a
    # constant sibling field as tainted when one field carries request data.
    body = (
        (literal.child_by_field_name("body") or literal.child_by_field_name("value"))
        if literal is not None else None
    )
    if body is None:
        return None
    fields = {}
    for item in body.named_children:
        if item.type != "keyed_element" or len(item.named_children) < 2:
            continue
        key, value = item.named_children[0], item.named_children[-1]
        key_node = key.named_children[0] if key.type == "literal_element" and key.named_children else key
        value_node = value.named_children[0] if value.type == "literal_element" and value.named_children else value
        if key_node.type in {"identifier", "field_identifier"}:
            fields[_text(source, key_node)] = value_node
    return fields


def _go_constructed_variable(node, source: bytes):
    """The variable a literal or constructor call is stored into (``b := NewBox(x)``)."""
    parent = node.parent
    while parent is not None and parent.type in {"unary_expression", "parenthesized_expression"}:
        parent = parent.parent
    if parent is None or parent.type != "expression_list" or len(parent.named_children) != 1:
        return None
    statement = parent.parent
    if statement is None:
        return None
    if statement.type == "var_spec":
        name = statement.child_by_field_name("name")
        return _text(source, name) if name is not None else None
    if statement.type in {"short_var_declaration", "assignment_statement"} and statement.child_by_field_name("right") == parent:
        left = statement.child_by_field_name("left")
        if left is None or len(left.named_children) != 1:
            return None
        return _go_path(left.named_children[0], source)
    return None


def _go_type_name(node, source: bytes):
    """``Box`` out of ``*Box``, ``pkg.Box``, ``*pkg.Box``; None for slices, maps, and the like."""
    while node is not None and node.type in {"pointer_type", "parenthesized_type"} and node.named_children:
        node = node.named_children[-1]
    if node is None:
        return None
    if node.type == "qualified_type":
        node = node.child_by_field_name("name")
    return _text(source, node) if node is not None and node.type == "type_identifier" else None


def _go_declared_types(function: _Function) -> dict[str, str]:
    source = function.source
    found: dict[str, str] = {}
    receiver = function.node.child_by_field_name("receiver")
    for holder in (receiver, function.node.child_by_field_name("parameters")):
        for declaration in holder.named_children if holder is not None else ():
            kind = _go_type_name(declaration.child_by_field_name("type"), source)
            if kind:
                for name in declaration.children_by_field_name("name"):
                    found[_text(source, name)] = kind
    body = function.node.child_by_field_name("body")
    for node in _walk(body) if body is not None else ():
        if node.type == "var_spec":
            kind = _go_type_name(node.child_by_field_name("type"), source)
            if kind:
                for name in node.children_by_field_name("name"):
                    found[_text(source, name)] = kind
        elif node.type == "composite_literal":
            variable = _go_constructed_variable(node, source)
            kind = _go_type_name(node.child_by_field_name("type"), source)
            if variable and kind:
                found[variable] = kind
    return found


def _go_object_type(node, source: bytes):
    literal = _go_literal(node)
    return _go_type_name(literal.child_by_field_name("type"), source) if literal is not None else None


def _go_literal_bound(node, source: bytes) -> bool:
    literal = _go_literal(node)
    return literal is not None and _go_constructed_variable(node, source) is not None


_GO_ADAPTER = LanguageAdapter(
    language="go",
    walk_scope=_walk_go_scope,
    return_expressions=_go_return_expressions,
    arguments=lambda call, source: (_go_arguments(call), {}),
    edge_call=lambda function, edge: _go_edge_call(function, edge),
    bindings=_go_bindings,
    call_parts=_go_call_parts,
    path_types=frozenset({"selector_expression"}),
    identifier_types=frozenset({"identifier"}),
    mutators=_GO_MUTATORS,
    state_pattern=re.compile(r"(?!x)x"),
    state_reads=True,
    constructed_variable=_go_constructed_variable,
    object_fields=_go_object_fields,
    declared_types=_go_declared_types,
    object_type=_go_object_type,
    receiver_parameters=lambda function: frozenset({name}) if (name := _go_receiver_name(function)) and name != "_" else frozenset(),
    path_of=_go_path,
    base_of=_go_base,
    plain_targets=_go_plain_targets,
    transparent_types=frozenset({"unary_expression", "parenthesized_expression"}),
)


def _go_path_clean(node, source: bytes) -> bool:
    return node.type == "call_expression" and _go_is_path_sanitizer(node, source)


def _go_models() -> dict[str, ClassModel]:
    return {
        "general": ClassModel(
            "general", _go_tainted_names_at, _go_is_source, _contains_identifier_base,
            lambda node, source: _go_is_sanitized(node, source) or _go_literal_bound(node, source),
        ),
        "sensitive": ClassModel(
            "sensitive", _go_sensitive_names_at, _go_sensitive_request_source,
            _contains_identifier_base, lambda _node, _source: False,
        ),
        "html": ClassModel(
            "html", _go_html_tainted_names_at, _go_is_source, _contains_identifier_base,
            lambda node, source: _go_is_html_sanitized(node, source) or _go_literal_bound(node, source),
        ),
        "path": ClassModel(
            "path", _go_path_tainted_names_at, _go_is_source, _contains_identifier_base,
            lambda node, source: _go_path_clean(node, source) or _go_literal_bound(node, source),
        ),
    }


def find_go_graph_sql_candidates(repo_path: Path, call_graph: CallGraph | None, endpoints: list[dict]) -> tuple[list[dict], list[dict]]:
    if call_graph is None:
        return [], [{"reason": "Aletheore call graph is unavailable for Go graph-taint analysis"}]
    if "go" in set(getattr(call_graph, "failed_languages", ())):
        return [], [{"reason": "Aletheore Go call-graph extraction failed"}]
    edges = trusted_call_edges(call_graph)
    if len(edges) > _MAX_CALL_EDGES:
        return [], [{"reason": f"Go graph-taint pass exceeded its {_MAX_CALL_EDGES}-edge limit"}]
    functions, skipped = _go_functions(repo_path)
    edges = [*edges, *_go_interface_dispatch_edges(repo_path, edges, functions)]
    if len(edges) > _MAX_CALL_EDGES:
        return [], [{"reason": f"Go graph-taint pass exceeded its {_MAX_CALL_EDGES}-edge limit after interface dispatch expansion"}]
    unique = {key: values[0] for key, values in functions.items() if len(values) == 1}
    safe_ldap_filter_helpers = _go_ldap_filter_helpers(unique)
    outgoing: dict[tuple[str, str], list[CallEdge]] = {}
    for edge in edges:
        outgoing.setdefault((edge.caller_file, edge.caller), []).append(edge)
    models = _go_models()
    origin_model = ClassModel(
        "request_origin", _go_origin_names_at, _go_is_origin_source,
        _contains_identifier_base, lambda _node, _source: False,
    )
    models[origin_model.name] = origin_model
    flow = Flow(_GO_ADAPTER, unique, outgoing, models)
    attach_inferred(flow, call_graph)
    findings: list[dict] = []
    seen: dict[tuple[str, int, str], int] = {}
    states_seen = set()
    production_endpoints = [
        endpoint for endpoint in endpoints
        if isinstance(endpoint, dict)
        and isinstance(endpoint.get("file"), str)
        and not _go_is_test_path(endpoint["file"])
    ]
    route_endpoints = _route_endpoint_index(production_endpoints)
    cross_file_route_endpoints = _go_cross_file_route_endpoints(functions, production_endpoints)
    route_roots = _route_functions(functions, production_endpoints)
    route_roots.extend(_go_route_reachable_source_roots(functions, production_endpoints, edges))
    roots_by_key = {root.key: root for root in route_roots}
    for root in roots_by_key.values():
        body = root.node.child_by_field_name("body")
        sources = [node for node in _walk(body) if node.type in {"call_expression", "selector_expression", "index_expression"} and _go_is_source(node, root.source)] if body is not None else []
        sensitive_sources = [
            node for node in _walk(body)
            if node.type in {"call_expression", "selector_expression", "index_expression"}
            and _go_sensitive_request_source(node, root.source)
        ] if body is not None else []
        root_endpoints = [
            *route_endpoints.get(root.path, []),
            *cross_file_route_endpoints.get(root.key, []),
        ]
        route_params = _route_parameter_names(root, root_endpoints)
        framework_params, framework_source_lines = _go_framework_parameter_sources(root, root_endpoints)
        seeds = route_params | framework_params
        returned_sources = flow.returned_sources(root)
        if not sources and not seeds and not returned_sources:
            continue
        source_line = min(
            (node.start_point[0] + 1 for node in sources),
            default=min(framework_source_lines, default=root.line),
        )
        sensitive_source_line = min(
            (node.start_point[0] + 1 for node in sensitive_sources), default=root.line,
        )
        flow_source_file = root.path
        if not sources and not seeds and returned_sources:
            flow_source_file = returned_sources[0].source_file or root.path
            source_line = returned_sources[0].source_line or root.line
        root_origin_names = _go_origin_names_at(root, set(), None, flow.effects(root, origin_model))
        pending: list[tuple[_Function, frozenset[str], frozenset[str], frozenset[str], frozenset[str], frozenset[str], tuple[dict, ...]]] = [
            (root, frozenset(seeds), frozenset(seeds), frozenset(seeds), frozenset(root_origin_names), frozenset(), flow.returned_source_hops(root, flow_source_file))
        ]
        while pending and len(states_seen) < _MAX_FLOW_STATES:
            current, seed_names, html_seed_names, path_seed_names, origin_names, sensitive_seed_names, hops = pending.pop()
            fx = {name: flow.effects(current, model) for name, model in models.items()}
            state = (current.key, seed_names, html_seed_names, path_seed_names, origin_names, sensitive_seed_names, root.path, source_line)
            if state in states_seen:
                continue
            states_seen.add(state)
            cross_file = flow_source_file != root.path or current.path != root.path or any(hop["file"] != root.path for hop in hops)
            if cross_file or current.key == root.key or bool(hops):
                for sink in current.calls:
                    cors_flow = _go_cors_reflection_sink(
                        current, sink, set(origin_names), flow.effects(current, origin_model),
                    )
                    tainted = _go_tainted_names_at(current, set(seed_names), sink.start_byte, fx["general"])
                    sensitive_names = _go_sensitive_names_at(
                        current, set(sensitive_seed_names), sink.start_byte, fx["sensitive"],
                    )
                    html_tainted = _go_html_tainted_names_at(current, set(html_seed_names), sink.start_byte, fx["html"])
                    with use_fx(fx["general"]):
                        sql_flow = (cross_file or current.key == root.key) and _go_is_sql_sink(current, sink, tainted)
                        nosql_flow = cross_file and _go_is_nosql_sink(current, sink, tainted)
                        ldap_flow = (cross_file or current.key == root.key) and _go_is_ldap_sink(
                            current, sink, tainted, safe_ldap_filter_helpers,
                        )
                        ssrf_flow = cross_file and _go_is_ssrf_sink(current, sink, tainted)
                        command_flow = (cross_file or current.key == root.key) and _go_is_command_sink(
                            current, sink, tainted,
                        )
                        redirect_flow = (
                            cross_file or current.key == root.key or bool(hops)
                        ) and _go_is_open_redirect_sink(current, sink, tainted)
                    path_tainted = _go_path_tainted_names_at(current, set(path_seed_names), sink.start_byte, fx["path"])
                    with use_fx(fx["path"]):
                        path_flow = (cross_file or current.key == root.key) and _go_is_path_sink(
                            current, sink, path_tainted,
                        )
                    with use_fx(fx["html"]):
                        xss_flow = cross_file and _go_is_xss_sink(current, sink, html_tainted)
                    header_log_flow = _go_header_log_sink(current, sink, tainted) if cross_file else None
                    with use_fx(fx["sensitive"]):
                        sensitive_log_flow = _go_sensitive_log_sink(current, sink, sensitive_names)
                    if not sql_flow and not nosql_flow and not ldap_flow and not ssrf_flow and not command_flow and not path_flow and not xss_flow and not redirect_flow and not header_log_flow and not cors_flow and not sensitive_log_flow:
                        continue
                    line = sink.start_point[0] + 1
                    cors_value = _go_arguments(sink)[1] if cors_flow else None
                    candidate_source_file = current.path if cors_flow else flow_source_file
                    candidate_source_line = cors_value.start_point[0] + 1 if cors_value is not None else source_line
                    if sensitive_log_flow:
                        candidate_source_file = root.path
                        candidate_source_line = sensitive_source_line
                    elif sources:
                        resolved_source_line = _go_first_hop_request_source_line(
                            root, hops, outgoing, unique, flow, models["general"], set(seeds),
                        )
                        if resolved_source_line is not None:
                            candidate_source_file = root.path
                            candidate_source_line = resolved_source_line
                    rule_id = (
                        "go-graph-sensitive-data-in-logs" if sensitive_log_flow else
                        "go-graph-cors-origin-reflection" if cors_flow else
                        "go-graph-cross-file-ssrf" if ssrf_flow else
                        ("go-graph-cross-file-command-injection" if cross_file else "go-graph-route-command-injection") if command_flow else
                        ("go-graph-cross-file-path-traversal" if cross_file else "go-graph-route-path-traversal") if path_flow else
                        "go-graph-cross-file-reflected-xss" if xss_flow else
                        ("go-graph-cross-file-open-redirect" if cross_file else "go-graph-route-open-redirect") if redirect_flow else
                        "go-graph-cross-file-header-log-injection" if header_log_flow else
                        "go-graph-cross-file-nosql-injection" if nosql_flow else
                        ("go-graph-cross-file-ldap-injection" if cross_file else "go-graph-route-ldap-injection") if ldap_flow else
                        ("go-graph-cross-file-sql-injection" if cross_file else "go-graph-route-sql-injection")
                    )
                    identity = (current.path, line, rule_id)
                    if identity in seen:
                        existing = findings[seen[identity]]
                        alternate = {
                            "file": candidate_source_file,
                            "line": candidate_source_line,
                            "hops": [] if cors_flow else list(hops),
                        }
                        sources_for_finding = existing.setdefault("alternate_flow_sources", [])
                        primary = existing.get("flow_source")
                        if alternate != {"file": primary.get("file"), "line": primary.get("line"), "hops": existing.get("flow_hops", [])} and alternate not in sources_for_finding:
                            sources_for_finding.append(alternate)
                        continue
                    seen[identity] = len(findings)
                    guard = guard_annotation("go", flow, root, hops, current, sink, set(tainted | html_tainted | path_tainted), rule_id)
                    findings.append({
                        "tool": "aletheore_graph", "rule_id": rule_id,
                        "rule_name": (
                            "Sensitive request data may reach a Go logger through Aletheore's resolved call graph"
                            if sensitive_log_flow else
                            "Request Origin may be reflected into Access-Control-Allow-Origin while credentials are enabled"
                            if cors_flow else
                            "Request input may reach an outbound HTTP URL through a resolved cross-file call path"
                            if ssrf_flow else "Request input may reach a go-ldap filter or distinguished name through Aletheore's native Go graph"
                            if ldap_flow else "Request input may reach shell execution through Aletheore's route-reachable call graph"
                            if command_flow else "Request input may reach a filesystem operation through the native Go graph"
                            if path_flow else "Request input may reach Go's raw HTML type through a resolved cross-file call path"
                            if xss_flow else "Request input may reach a redirect destination through a resolved cross-file call path"
                            if redirect_flow else "Request input may reach a response header or logger through a resolved cross-file call path"
                            if header_log_flow else "Request input may reach a request-controlled MongoDB document operation through a resolved cross-file call path"
                            if nosql_flow else "Request input may reach dynamic SQL through Aletheore's native Go graph"
                        ),
                        "severity": "info", "type": "vulnerability", "category": "security",
                        "cwe": ["CWE-532" if sensitive_log_flow else "CWE-942" if cors_flow else "CWE-918" if ssrf_flow else "CWE-78" if command_flow else "CWE-22" if path_flow else "CWE-79" if xss_flow else "CWE-601" if redirect_flow else "CWE-90" if ldap_flow else "CWE-943" if nosql_flow else "CWE-113" if header_log_flow == "header" else "CWE-117" if header_log_flow else "CWE-89"],
                        "confidence": "LOW", "hint": True, "evidence_type": "internal_graph_taint_candidate",
                        "request_input_flow": True, "path": current.path, "line": line,
                        "column": sink.start_point[1] + 1,
                        "message": (
                            "Sensitive request data reaches a Go logger through Aletheore's resolved call graph; redact credentials and avoid logging request bodies."
                            if sensitive_log_flow else
                            "Request-derived Origin is reflected into Access-Control-Allow-Origin while Access-Control-Allow-Credentials is enabled; validate Origin against an explicit allowlist and return only an approved origin."
                            if cors_flow else
                            "Request-derived Go input reaches an outbound HTTP URL through Aletheore's resolved cross-file call graph; validate the destination against an explicit allowlist."
                            if ssrf_flow else "Request-derived Go input reaches a go-ldap filter or distinguished name through Aletheore's resolved call graph; escape filter assertion values and build distinguished names from validated components."
                            if ldap_flow else "Request-derived Go input reaches shell execution through Aletheore's route-reachable call graph; avoid shell interpreters or pass validated arguments separately."
                            if command_flow else "Request-derived Go input reaches a filesystem operation through Aletheore's native Go call graph; constrain it to an approved base directory."
                            if path_flow else "Request-derived Go input reaches template.HTML through Aletheore's resolved cross-file call graph; keep html/template autoescaping or escape input before marking it as trusted HTML."
                            if xss_flow else "Request-derived Go input reaches a redirect destination through Aletheore's resolved cross-file call graph; accept only local paths or validate against an explicit origin allowlist."
                            if redirect_flow else "Request-derived Go input reaches a response header through Aletheore's resolved cross-file call graph; remove CR and LF before writing the header."
                            if header_log_flow == "header" else "Request-derived Go input reaches a logger through Aletheore's resolved cross-file call graph; remove CR and LF before logging and prefer structured fields."
                            if header_log_flow else "Request-derived Go input reaches a MongoDB filter or update document through Aletheore's resolved call graph; construct filters with server-owned operators and validated scalar values."
                            if nosql_flow else "Request-derived Go input reaches dynamic SQL through Aletheore's native graph; bind values as query parameters."
                        ),
                        "flow_source": {"file": candidate_source_file, "line": candidate_source_line},
                        "flow_hops": [] if cors_flow else list(hops),
                    })
                    findings[-1]["guard"] = guard
            for edge in outgoing.get(current.key, ()):
                target = unique.get((edge.callee_file, edge.callee))
                if target is None or target.line != edge.callee_line:
                    continue
                call = _go_edge_call(current, edge)
                if call is None:
                    continue
                tainted = _go_tainted_names_at(current, set(seed_names), call.start_byte, fx["general"])
                sensitive_names = _go_sensitive_names_at(
                    current, set(sensitive_seed_names), call.start_byte, fx["sensitive"],
                )
                html_tainted = _go_html_tainted_names_at(current, set(html_seed_names), call.start_byte, fx["html"])
                path_tainted = _go_path_tainted_names_at(current, set(path_seed_names), call.start_byte, fx["path"])
                origin_fx = flow.effects(current, origin_model)
                origin_tainted = _go_origin_names_at(current, set(origin_names), call.start_byte, origin_fx)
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
            skipped.append({"reason": f"Go graph-taint pass reached its {_MAX_FLOW_STATES}-state limit"})
            break
    return findings, skipped

