"""Bounded Aletheore-native PHP cross-file SQL candidates."""

from __future__ import annotations

import re
from pathlib import Path

from tree_sitter import Parser

from aletheore.call_edges.model import CallEdge, CallGraph
from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import PHP_LANGUAGE, _iter_source_files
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
    Binding, ClassModel, Flow, LanguageAdapter, conditional_write_may_skip, fx_contains, fx_event, fx_flows, fx_steps,
    make_base_of, make_path_of, use_fx,
)
from aletheore.static_analysis.graph_taint_models import (
    is_framework_handler_parameter_source, is_header_log_sanitizer, is_html_sanitizer,
    is_path_containment_guard, is_sensitive_request_source, request_source_text,
)

_PHP_FUNCTIONS = {"function_definition", "method_declaration"}
_PHP_CALLS = {
    "function_call_expression", "member_call_expression", "nullsafe_member_call_expression", "scoped_call_expression",
    "object_creation_expression",
}
_PHP_SQL_SINKS = {
    "query", "exec", "prepare", "mysqli_query", "mysqli_multi_query", "mysqli_real_query",
    "pg_query", "sqlite_query", "select",
}
_PHP_HTTP_SINKS = {"file_get_contents", "fopen", "readfile", "curl_init"}
_PHP_NOSQL_QUERY_METHODS = {
    "find", "findone", "countdocuments", "distinct", "aggregate",
    "updateone", "updatemany", "replaceone", "deleteone", "deletemany",
    "findoneandupdate", "findoneandreplace", "findoneanddelete",
}


def _php_name(node, source: bytes) -> str:
    name = node.child_by_field_name("name")
    if name is None:
        function = node.child_by_field_name("function")
        name = function
    if name is None:
        return ""
    raw = _text(source, name).lstrip("\\")
    return raw.rsplit("\\", 1)[-1].rsplit("->", 1)[-1].rsplit("::", 1)[-1].lstrip("$")


def _php_qualified_name(node, source: bytes) -> str:
    simple = _php_name(node, source)
    if node.type != "method_declaration":
        return simple
    current = node.parent
    while current is not None:
        if current.type in {"class_declaration", "trait_declaration", "enum_declaration"}:
            name = current.child_by_field_name("name")
            if name is not None:
                return f"{_text(source, name)}.{simple}"
        current = current.parent
    return simple


def _php_parameters(node, source: bytes) -> tuple[str, ...]:
    params = node.child_by_field_name("parameters")
    if params is None:
        return ()
    names = []
    for parameter in params.named_children:
        name = parameter.child_by_field_name("name")
        if name is not None:
            names.append(_text(source, name).lstrip("$"))
    return tuple(names)


def _php_functions(repo_path: Path):
    indexed: dict[tuple[str, str], list[_Function]] = {}
    skipped: list[dict] = []
    parser = Parser(PHP_LANGUAGE)
    files_seen = 0
    for path in _iter_source_files(repo_path):
        if path.suffix != ".php":
            continue
        files_seen += 1
        relative = path.relative_to(repo_path).as_posix()
        if files_seen > _MAX_PYTHON_FILES:
            skipped.append({"reason": f"PHP graph-taint pass reached its {_MAX_PYTHON_FILES}-file limit"})
            break
        source = read_bytes_or_none(path)
        if source is None:
            skipped.append({"path": relative, "reason": "PHP file was unreadable"})
            continue
        tree = parser.parse(source)
        if sum(1 for _ in _walk(tree.root_node)) > _MAX_AST_NODES_PER_FILE:
            skipped.append({"path": relative, "reason": f"PHP AST exceeded its {_MAX_AST_NODES_PER_FILE}-node graph-taint limit"})
            continue
        nodes = tuple(_walk(tree.root_node))
        function_nodes = tuple(node for node in nodes if node.type in _PHP_FUNCTIONS)
        if tree.root_node.has_error and any(
            not any(function.start_byte <= error.start_byte and error.end_byte <= function.end_byte for function in function_nodes)
            for error in nodes if error.type == "ERROR" or error.is_missing
        ):
            skipped.append({
                "path": relative,
                "reason": "PHP file has syntax errors outside modeled functions; clean functions are still analyzed",
            })
        for node in nodes:
            if node.type not in _PHP_FUNCTIONS:
                continue
            if node.has_error:
                skipped.append({
                    "path": relative,
                    "line": node.start_point[0] + 1,
                    "reason": "PHP function did not parse cleanly for graph-taint analysis",
                })
                continue
            body = node.child_by_field_name("body")
            scoped = tuple(_walk(body)) if body is not None else ()
            fn = _Function(
                relative, _php_qualified_name(node, source), node.start_point[0] + 1,
                node, source, _php_parameters(node, source),
                tuple(sorted((item for item in scoped if item.type == "assignment_expression"), key=lambda item: item.start_byte)),
                tuple(sorted((item for item in scoped if item.type in _PHP_CALLS | {"echo_statement", "print_statement"}), key=lambda item: item.start_byte)),
            )
            indexed.setdefault(fn.key, []).append(fn)
    return indexed, skipped


def _php_is_source(node, source: bytes) -> bool:
    return request_source_text("php", _text(source, node))


def _php_sensitive_request_source(node, source: bytes) -> bool:
    return is_sensitive_request_source("php", _text(source, node))


def _php_sensitive_names_at(
    function: _Function, seeds: set[str], before_byte: int | None = None, fx=None,
) -> set[str]:
    """Track visibly sensitive request fields and complete request bodies."""
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        name = _text(function.source, left).lstrip("$")
        if fx_flows(
            fx, right, function.source, names,
            _php_sensitive_request_source, _php_contains_base,
        ):
            names.add(name)
        else:
            names.discard(name)
    return names


def _php_sensitive_log_sink(function: _Function, call, names: set[str]) -> bool:
    if call.type not in _PHP_CALLS:
        return False
    name = _php_call_name(call, function.source).casefold()
    args = _php_arguments(call)
    if not args:
        return False
    if name == "error_log":
        values = args[:1]
    elif call.type in {"member_call_expression", "nullsafe_member_call_expression"} and name in {
        "debug", "info", "notice", "warning", "error", "critical", "alert", "emergency", "log",
    }:
        receiver = _text(function.source, call.child_by_field_name("object")).casefold()
        if not re.search(r"(?:^|\$)(?:logger|logging|log)(?:$|->|\.)", receiver):
            return False
        values = args[1:2] if name == "log" and len(args) > 1 else args[:1]
    else:
        return False
    return any(
        _php_sensitive_request_source(value, function.source)
        or _php_contains(value, function.source, names)
        for value in values
    )


def _php_contains_base(node, source: bytes, names: set[str]) -> bool:
    for current in _walk(node):
        if current.type in {"variable_name", "member_access_expression", "nullsafe_member_access_expression"}:
            current_name = _text(source, current).lstrip("$")
            if current_name in names:
                return True
    return False


_php_contains = fx_contains(_php_contains_base)


def _php_flows(fx, node, source: bytes, names: set[str]) -> bool:
    if fx is None:
        return _php_is_source(node, source) or _php_contains_base(node, source, names)
    return fx.flows(node, names)


def _php_tainted_names_at(
    function: _Function, seeds: set[str], before_byte: int | None = None, fx=None,
    preserve_conditional: bool = False,
) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        name = _text(function.source, left).lstrip("$")
        if _php_flows(fx, right, function.source, names):
            names.add(name)
        elif not (preserve_conditional and name in names and conditional_write_may_skip(assignment, function.node)):
            names.discard(name)
    return names


def _php_is_structured_source(node, source: bytes) -> bool:
    text = _text(source, node)
    if re.fullmatch(r"\s*\$_(?:POST|REQUEST)\s*", text, re.IGNORECASE):
        return True
    if re.fullmatch(
        r"\s*(?:\$[A-Za-z_]\w*|request\s*\(\s*\))\s*->\s*(?:all|toArray)\s*\([^()]*\)\s*",
        text, re.IGNORECASE,
    ):
        return _php_is_source(node, source)
    if node.type not in _PHP_CALLS:
        return False
    method = _php_call_name(node, source).casefold()
    if method not in {"json_decode", "fromjson"}:
        return False
    arguments = _php_arguments(node)
    if not arguments:
        return False
    return any(_php_is_source(item, source) for item in _walk(arguments[0]))


def _php_structured_names_at(
    function: _Function, seeds: set[str], before_byte: int | None = None, fx=None,
) -> set[str]:
    names = set(seeds)
    for assignment in function.assignments:
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        name = _text(function.source, left).lstrip("$")
        structured = _php_is_structured_source(right, function.source) or _php_contains_base(
            right, function.source, names,
        )
        if structured:
            names.add(name)
        else:
            names.discard(name)
    return names


def _php_is_mongodb_collection_receiver(function: _Function, call) -> bool:
    receiver = call.child_by_field_name("object")
    if receiver is None:
        return False
    source = function.source.decode("utf-8", errors="replace")
    imports = {}
    for match in re.finditer(
        r"(?m)^\s*use\s+\\?MongoDB\\Collection(?:\s+as\s+([A-Za-z_]\w*))?\s*;",
        source,
        re.IGNORECASE,
    ):
        imports[match.group(1) or "Collection"] = "MongoDB\\Collection"
    receiver_text = _text(function.source, receiver)
    property_name = receiver_text.rsplit("->", 1)[-1].lstrip("$").strip()
    variable_names = {property_name}
    variable_names.update(re.findall(r"\$([A-Za-z_]\w*)", receiver_text))
    type_names = set(imports)
    type_names.add("\\MongoDB\\Collection")
    for type_name in type_names:
        for variable_name in variable_names:
            if re.search(rf"\b{re.escape(type_name)}\s+\${re.escape(variable_name)}\b", source):
                return True
    return False


def _php_is_nosql_sink(function: _Function, call, structured_names: set[str]) -> bool:
    method = _php_call_name(call, function.source).casefold()
    if method not in _PHP_NOSQL_QUERY_METHODS or not _php_is_mongodb_collection_receiver(function, call):
        return False
    arguments = _php_arguments(call)
    query_index = 1 if method == "distinct" else 0
    if len(arguments) <= query_index:
        return False
    query = arguments[query_index]
    return _php_is_structured_source(query, function.source) or _php_contains_base(
        query, function.source, structured_names,
    )


def _php_is_html_sanitized(node, source: bytes) -> bool:
    return node.type in _PHP_CALLS and is_html_sanitizer("php", _php_call_name(node, source))


def _php_html_tainted_names_at(function: _Function, seeds: set[str], before_byte: int | None = None, fx=None) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        name = _text(function.source, left).lstrip("$")
        if _php_is_html_sanitized(right, function.source):
            names.discard(name)
        elif _php_flows(fx, right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _php_path_tainted_names_at(function: _Function, seeds: set[str], before_byte: int, fx=None) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        if right.type in _PHP_CALLS and _php_is_path_sanitizer(right, function.source):
            names.discard(name)
        elif _php_flows(fx, right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _php_is_path_sink(function: _Function, call, tainted: set[str]) -> bool:
    name = _php_call_name(call, function.source).casefold()
    if name not in {
        "unlink", "mkdir", "rmdir", "rename", "copy", "chmod", "chown",
        "file_exists", "is_file", "is_dir", "scandir", "glob", "tempnam",
    }:
        return False
    args = _php_arguments(call)
    if not args:
        return False
    paths = args[:2] if name in {"rename", "copy"} else args[:1]
    return any(
        not (arg.type in _PHP_CALLS and _php_is_path_sanitizer(arg, function.source))
        and (_php_is_source(arg, function.source) or _php_contains(arg, function.source, tainted))
        and not _php_path_is_proven_contained(function, arg, call)
        for arg in paths
    )


def _php_path_is_proven_contained(function: _Function, sink_path, sink) -> bool:
    """Prove realpath plus an exact-root-separator prefix guard for a PHP sink."""
    if sink_path.type == "argument" and sink_path.named_children:
        sink_path = sink_path.named_children[0]
    if sink_path.type != "variable_name" or not is_path_containment_guard("php", "realpath"):
        return False
    source = function.source
    candidate_name = _text(source, sink_path).lstrip("$")
    body = function.node.child_by_field_name("body")
    if body is None:
        return False

    def block_statement(node, block):
        current = node
        while current is not None and current.parent != block:
            current = current.parent
        return current if current is not None and current.parent == block else None

    def terminal_exit(node):
        if node is None:
            return False
        if node.type in {"return_statement", "throw_expression"}:
            return True
        return node.type == "compound_statement" and bool(node.named_children) and terminal_exit(node.named_children[-1])

    def is_global_builtin(call, name: str) -> bool:
        function_node = call.child_by_field_name("function")
        return function_node is not None and _text(source, function_node).casefold() == f"\\{name}"

    assignments = [item for item in _walk(body) if item.type == "assignment_expression"]
    for candidate_assignment in assignments:
        candidate_left = candidate_assignment.child_by_field_name("left")
        candidate_right = candidate_assignment.child_by_field_name("right")
        if (
            candidate_left is None or candidate_left.type != "variable_name"
            or _text(source, candidate_left).lstrip("$") != candidate_name
            or candidate_right is None or candidate_right.type != "function_call_expression"
            or _php_call_name(candidate_right, source).casefold() != "realpath"
            or not is_global_builtin(candidate_right, "realpath")
        ):
            continue
        if not is_path_containment_guard("php", "realpath"):
            continue
        candidate_args = _php_arguments(candidate_right)
        if len(candidate_args) != 1:
            continue
        candidate_expr = re.sub(r"\s+", "", _text(source, candidate_args[0]))
        if "DIRECTORY_SEPARATOR" not in candidate_expr:
            continue
        root_names = re.findall(r"\$([A-Za-z_]\w*)", candidate_expr)
        if len(root_names) != 2 or root_names[0] == root_names[1]:
            continue
        root_name = root_names[0]
        root_assignments = []
        for assignment in assignments:
            left = assignment.child_by_field_name("left")
            right = assignment.child_by_field_name("right")
            if (
                left is None or left.type != "variable_name" or _text(source, left).lstrip("$") != root_name
                or right is None or right.type != "function_call_expression"
                or _php_call_name(right, source).casefold() != "realpath"
                or not is_global_builtin(right, "realpath")
            ):
                continue
            args = _php_arguments(right)
            root_arg = args[0].named_children[0] if len(args) == 1 and args[0].type == "argument" and args[0].named_children else args[0] if len(args) == 1 else None
            if root_arg is not None and root_arg.type == "encapsed_string":
                literal = _text(source, root_arg)
                if re.fullmatch(r"['\"]/[A-Za-z0-9_./ -]*['\"]", literal):
                    root_assignments.append(assignment)
        prior_roots = [item for item in root_assignments if item.start_byte < candidate_assignment.start_byte]
        if not prior_roots:
            continue
        root_assignment = max(prior_roots, key=lambda item: item.start_byte)

        for guard in (item for item in _walk(body) if item.type == "if_statement"):
            condition = guard.child_by_field_name("condition")
            consequence = guard.child_by_field_name("body") or guard.child_by_field_name("consequence")
            if condition is None or consequence is None or not terminal_exit(consequence):
                continue
            condition_expression = (
                condition.named_children[0]
                if condition.type == "parenthesized_expression" and condition.named_children
                else condition
            )
            condition_text = re.sub(r"\s+", "", _text(source, condition_expression))
            root_false = re.search(rf"\${re.escape(root_name)}(?:===|==)false", condition_text, re.IGNORECASE)
            candidate_false = re.search(rf"\${re.escape(candidate_name)}(?:===|==)false", condition_text, re.IGNORECASE)
            if not root_false or not candidate_false:
                continue
            root_failed = rf"\${re.escape(root_name)}===false"
            candidate_failed = rf"\${re.escape(candidate_name)}===false"
            prefix_rejected = (
                rf"!\\str_starts_with\(\${re.escape(candidate_name)},"
                rf"\${re.escape(root_name)}\.DIRECTORY_SEPARATOR\)"
            )
            exact_guard = any(
                re.fullmatch(first + r"\|\|" + second + r"\|\|" + prefix_rejected, condition_text) is not None
                for first, second in ((root_failed, candidate_failed), (candidate_failed, root_failed))
            )
            if not exact_guard or not is_path_containment_guard("php", "str_starts_with"):
                continue
            block = guard.parent
            if block != body or guard.end_byte >= sink.start_byte or not block.start_byte <= sink.start_byte < block.end_byte:
                continue
            if not (
                block_statement(root_assignment, block)
                and block_statement(candidate_assignment, block)
                and block_statement(sink, block)
            ):
                continue
            if not (
                root_assignment.end_byte <= candidate_assignment.start_byte
                and candidate_assignment.end_byte <= guard.start_byte
            ):
                continue
            changed = False
            for assignment in assignments:
                if not root_assignment.start_byte < assignment.start_byte < sink.start_byte:
                    continue
                left = assignment.child_by_field_name("left")
                if left is None or left.type != "variable_name":
                    continue
                changed_name = _text(source, left).lstrip("$")
                if (
                    (changed_name == root_name)
                    or (changed_name == candidate_name and assignment.start_byte > candidate_assignment.start_byte)
                ):
                    changed = True
                    break
            if not changed:
                return True
    return False


def _php_arguments(call):
    args = call.child_by_field_name("arguments") or next(
        (child for child in call.named_children if child.type == "arguments"), None,
    )
    return list(args.named_children) if args is not None else []


def _php_call_name(call, source: bytes) -> str:
    name = call.child_by_field_name("name")
    if name is not None:
        return _text(source, name).lstrip("$")
    function = call.child_by_field_name("function")
    return _text(source, function).lstrip("\\").rsplit("\\", 1)[-1].lstrip("$") if function is not None else ""


def _php_is_path_sanitizer(call, source: bytes) -> bool:
    """A basename does not prove path containment for `.` or `..`."""
    return False

def _php_is_open_redirect_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _php_call_name(call, function.source).casefold() != "header":
        return False
    args = _php_arguments(call)
    if not args or not re.search(r"\bLocation\s*:", _text(function.source, args[0]), re.IGNORECASE):
        return False
    return _php_is_source(args[0], function.source) or _php_contains(args[0], function.source, tainted)


def _php_is_ssrf_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _php_call_name(call, function.source).casefold() not in _PHP_HTTP_SINKS:
        return False
    args = _php_arguments(call)
    return bool(args) and (
        _php_is_source(args[0], function.source) or _php_contains(args[0], function.source, tainted)
    )


def _php_is_command_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _php_call_name(call, function.source).casefold() not in {
        "system", "exec", "shell_exec", "passthru", "popen", "proc_open",
    }:
        return False
    args = _php_arguments(call)
    if not args or not (_php_is_source(args[0], function.source) or _php_contains(args[0], function.source, tainted)):
        return False
    text = re.sub(
        r"\b(?:escapeshellarg|escapeshellcmd)\s*\([^()]*\)",
        "",
        _text(function.source, args[0]),
        flags=re.IGNORECASE,
    )
    return request_source_text("php", text) or any(
        re.search(rf"\${re.escape(name)}\b", text) for name in tainted
    )


def _php_contains_html_unsafe(node, function: _Function, tainted: set[str]) -> bool:
    if _php_is_html_sanitized(node, function.source):
        return False
    if node.type in _PHP_CALLS | {"variable_name", "member_access_expression", "subscript_expression"} and _php_is_source(node, function.source):
        return True
    if node.type == "variable_name":
        return _text(function.source, node).lstrip("$") in tainted
    return any(_php_contains_html_unsafe(child, function, tainted) for child in node.named_children)


def _php_is_xss_sink(function: _Function, node, tainted: set[str]) -> bool:
    if node.type not in {"echo_statement", "print_statement"}:
        return False
    return any(_php_contains_html_unsafe(child, function, tainted) for child in node.named_children)


def _php_edge_call(function: _Function, edge: CallEdge):
    possible = []
    for call in function.calls:
        name_node = call.child_by_field_name("name") or call.child_by_field_name("function")
        if name_node is None or name_node.start_point[0] + 1 != edge.line or _php_call_name(call, function.source).lower() != edge.callee.rsplit(".", 1)[-1].lower():
            continue
        if edge.col and name_node.start_point[1] != edge.col:
            continue
        possible.append(call)
    return possible[0] if len(possible) == 1 else None


def _php_is_sql_sink(function: _Function, call, tainted: set[str]) -> bool:
    name = _php_call_name(call, function.source).lower()
    if name not in _PHP_SQL_SINKS:
        return False
    args = _php_arguments(call)
    query_index = 1 if name in {"mysqli_query", "mysqli_multi_query", "mysqli_real_query"} else 0
    if name == "pg_query" and len(args) > 1:
        query_index = 1
    if len(args) <= query_index:
        return False
    query = args[query_index]
    if not (_php_is_source(query, function.source) or _php_contains(query, function.source, tainted)):
        return False
    return any(node.type in {"string", "encapsed_string", "string_content"} and _SQL_LITERAL.search(_text(function.source, node)) for node in _walk(query))


def _php_is_xxe_sink(function: _Function, call, tainted: set[str]) -> bool:
    """Match request-derived XML passed to PHP XML APIs with entity flags enabled."""
    name = _php_call_name(call, function.source).casefold()
    arguments = _php_arguments(call)
    if not arguments:
        return False
    xml_input = arguments[0]
    if not (_php_is_source(xml_input, function.source) or _php_contains(xml_input, function.source, tainted)):
        return False

    unsafe_options = arguments[1:]
    if name == "simplexml_load_string":
        function_node = call.child_by_field_name("function")
        qualified = _text(function.source, function_node).strip()
        source_text = function.source.decode("utf-8", errors="replace")
        if not qualified.startswith("\\") and re.search(r"\bnamespace\s+[\w\\]+\s*;", source_text):
            return False
    elif name == "loadxml" and call.type in {"member_call_expression", "nullsafe_member_call_expression"}:
        receiver = call.child_by_field_name("object")
        receiver_text = _text(function.source, receiver).strip() if receiver is not None else ""
        if receiver is None or not receiver_text.startswith("$"):
            return False
        constructed_as_dom = False
        for assignment in function.assignments:
            if assignment.start_byte >= call.start_byte:
                break
            left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
            if left is None or right is None or _text(function.source, left).strip() != receiver_text:
                continue
            constructed_as_dom = False
            if right.type == "object_creation_expression":
                type_node = next((item for item in right.named_children if item.type in {"name", "qualified_name"}), None)
                type_name = _text(function.source, type_node).strip() if type_node is not None else ""
                source_text = function.source.decode("utf-8", errors="replace")
                imported = re.search(
                    r"\buse\s+\\?DOMDocument(?:\s+as\s+([A-Za-z_]\w*))?\s*;",
                    source_text,
                )
                imported_name = imported.group(1) if imported and imported.group(1) else "DOMDocument"
                constructed_as_dom = type_name.casefold() == "\\domdocument" or (
                    type_name.casefold() == imported_name.casefold()
                    and (bool(imported) or not re.search(r"\bnamespace\s+[\w\\]+\s*;", source_text))
                )
        if not constructed_as_dom:
            return False
        unsafe_options = arguments[1:]
    else:
        return False

    return any(
        re.search(r"\bLIBXML_(?:NOENT|DTDLOAD)\b", _text(function.source, option))
        for option in unsafe_options
    )


def _php_header_log_sanitized(node, source: bytes) -> bool:
    current = node
    while current.type == "argument" and current.named_children:
        current = current.named_children[0]
    if current.type != "function_call_expression" or _php_call_name(current, source).casefold() != "str_replace":
        return False
    if not is_header_log_sanitizer("php", "str_replace"):
        return False
    args = _php_arguments(current)
    if len(args) != 3 or _text(source, args[1]).strip() not in {'""', "''"}:
        return False
    patterns = args[0]
    literals = []
    for item in _walk(patterns):
        if item.type != "encapsed_string":
            continue
        raw = _text(source, item)
        # PHP single-quoted strings do not interpret CR/LF escapes.
        if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
            body = raw[1:-1]
            if body == r"\r":
                literals.append("\r")
            elif body == r"\n":
                literals.append("\n")
    return set(literals) == {"\r", "\n"} and len(literals) == 2


def _php_header_log_sink(function: _Function, call, tainted: set[str]) -> str | None:
    name = _php_call_name(call, function.source).casefold()
    args = _php_arguments(call)
    if not args:
        return None
    if name == "header":
        value = args[0]
        if re.search(r"\bLocation\s*:", _text(function.source, value), re.IGNORECASE):
            return None
        kind = "header"
    elif name == "error_log":
        value, kind = args[0], "log"
    elif call.type in {"member_call_expression", "nullsafe_member_call_expression"} and name in {
        "debug", "info", "notice", "warning", "error", "critical", "alert", "emergency", "log",
    }:
        receiver = _text(function.source, call.child_by_field_name("object")).casefold()
        if not re.search(r"(?:^|\$)(?:logger|logging|log)(?:$|->|\.)", receiver):
            return None
        # PSR-3 log($level, $message, $context) does not log the level as content.
        values = args[1:2] if name == "log" and len(args) > 1 else args[:1]
        if any(
            not _php_header_log_sanitized(value, function.source)
            and (_php_is_source(value, function.source) or _php_contains(value, function.source, tainted))
            for value in values
        ):
            return "log"
        return None
    else:
        return None
    return kind if (
        not _php_header_log_sanitized(value, function.source)
        and (_php_is_source(value, function.source) or _php_contains(value, function.source, tainted))
    ) else None


_PHP_ORIGIN_SOURCE = re.compile(r"\$_SERVER\s*\[\s*['\"]HTTP_ORIGIN['\"]\s*\]", re.IGNORECASE)


def _php_is_origin_source(node, source: bytes) -> bool:
    return bool(_PHP_ORIGIN_SOURCE.search(_text(source, node)))


def _php_cors_reflection_sink(function: _Function, call, origin_names: set[str], origin_fx=None) -> bool:
    """Match HTTP_ORIGIN aliases through PHP's global header API."""
    if _php_call_name(call, function.source).casefold() != "header":
        return False
    args = _php_arguments(call)
    if not args:
        return False
    origin_header = _text(function.source, args[0])
    origin_argument = args[0]
    if not re.match(
        r"^\s*['\"]Access-Control-Allow-Origin\s*:\s*['\"]\s*\.\s*",
        origin_header,
        re.IGNORECASE,
    ) or not (
        _php_is_origin_source(origin_argument, function.source)
        or _php_contains(origin_argument, function.source, origin_names)
        or origin_fx is not None and origin_fx.flows(origin_argument, origin_names)
    ):
        return False
    for other in function.calls:
        if other == call or _php_call_name(other, function.source).casefold() != "header":
            continue
        other_args = _php_arguments(other)
        if not other_args:
            continue
        credential_header = _text(function.source, other_args[0])
        if re.fullmatch(
            r"\s*['\"]Access-Control-Allow-Credentials\s*:\s*true['\"]\s*",
            credential_header,
            re.IGNORECASE,
        ):
            return True
    return False


# -- return-value and alias flow adapter ---------------------------------------

_PHP_SCOPE_BOUNDARIES = {
    "function_definition", "method_declaration", "anonymous_function", "arrow_function", "class_declaration",
}
_PHP_MUTATORS = frozenset({"add", "push", "append", "set", "put", "addItem", "offsetSet", "insert"})
def _php_constructor_target(call, function, by_key):
    if call.type != "object_creation_expression":
        return None
    name_node = next((child for child in call.named_children if child.type in {"name", "qualified_name"}), None)
    if name_node is None:
        return None
    name = _text(function.source, name_node).rsplit("\\", 1)[-1]
    arguments = next((child for child in call.named_children if child.type == "arguments"), None)
    count = len(arguments.named_children) if arguments is not None else 0
    matches = [
        item for (_path, key), item in by_key.items()
        if re.split(r"\.|::", key)[-2:] == [name, "__construct"] and len(item.parameters) >= count
    ]
    return matches[0] if len(matches) == 1 else None


def _php_constructed_variable(call, source: bytes):
    parent = call.parent
    if parent is not None and parent.type == "assignment_expression" and parent.child_by_field_name("right") == call:
        left = parent.child_by_field_name("left")
        return _php_path(left, source) if left is not None else None
    return None


_php_path = make_path_of({"member_access_expression", "nullsafe_member_access_expression"}, {"variable_name"}, strip="$")
_php_base = make_base_of(
    {"variable_name"},
    {"member_access_expression": "object", "nullsafe_member_access_expression": "object",
     "subscript_expression": None, "parenthesized_expression": None, "member_call_expression": "object",
     "function_call_expression": "function", "reference_assignment_expression": None},
    path_of=_php_path,
)


def _walk_php_scope(node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        if current is not node and current.type in _PHP_SCOPE_BOUNDARIES:
            continue
        stack.extend(reversed(current.named_children))


def _php_call_parts(call, source: bytes):
    if call.type not in _PHP_CALLS:
        return "", None
    name = _php_call_name(call, source)
    if call.type in {"member_call_expression", "nullsafe_member_call_expression"}:
        return name, call.child_by_field_name("object")
    return name, None


def _php_adapter_arguments(call):
    positional = []
    for argument in _php_arguments(call):
        if argument.type == "argument" and argument.named_children:
            positional.append(argument.named_children[-1])
        else:
            positional.append(argument)
    return positional, {}


def _php_return_expressions(function: _Function):
    body = function.node.child_by_field_name("body")
    if body is None:
        return None
    return [
        node.named_children[0] for node in _walk_php_scope(body)
        if node.type == "return_statement" and node.named_children
    ]


def _php_variable_names(node, source: bytes) -> list[str]:
    if node is None:
        return []
    if node.type == "variable_name":
        return [_text(source, node).lstrip("$")]
    if node.type in {"list_literal", "array_creation_expression", "array_element_initializer", "by_ref", "pair"}:
        names: list[str] = []
        for child in node.named_children:
            names.extend(_php_variable_names(child, source))
        return names
    return []


def _php_store_targets(left, source: bytes) -> list[tuple[str, bool]]:
    if left.type == "variable_name":
        return [(_text(source, left).lstrip("$"), False)]
    if left.type == "member_access_expression":
        path = _php_path(left, source)
        if path is not None:
            return [(path, True)]
    base = _php_base(left, source)
    if base:
        return [(base, False)]
    return [(name, False) for name in _php_variable_names(left, source)]


def _php_bindings(function: _Function) -> list[Binding]:
    body = function.node.child_by_field_name("body")
    if body is None:
        return []
    source = function.source
    found: list[Binding] = []
    params = function.node.child_by_field_name("parameters")
    for parameter in params.named_children if params is not None else ():
        if parameter.type == "property_promotion_parameter":  # ``__construct(private $p)`` stores $p in $this->p
            name = parameter.child_by_field_name("name")
            if name is not None:
                found.append(Binding(
                    parameter.start_byte, (f"this.{_text(source, name).lstrip('$')}",), (name,), strong=True,
                ))
    for node in _walk_php_scope(body):
        kind = node.type
        if kind in {"assignment_expression", "augmented_assignment_expression", "reference_assignment_expression"}:
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            if left is None or right is None:
                continue
            compound = kind == "augmented_assignment_expression"
            if left.type == "variable_name" and not compound:
                continue
            targets = _php_store_targets(left, source)
            if targets:
                found.append(Binding(
                    node.start_byte, tuple(name for name, _ in targets), (right,),
                    strong=not compound and len(targets) == 1 and targets[0][1],
                ))
        elif kind == "foreach_statement":
            children = [child for child in node.named_children if child.type != "compound_statement" and child.type != "colon_block"]
            if len(children) >= 2:
                iterable, loop_vars = children[0], children[1:]
                names = [name for var in loop_vars for name in _php_variable_names(var, source)]
                if names:
                    found.append(Binding(node.start_byte, tuple(names), (iterable,)))
        elif kind == "function_call_expression":
            name = _php_call_name(node, source).lower()
            arguments = _php_adapter_arguments(node)[0]
            if name in {"array_push", "array_unshift"} and len(arguments) >= 2:
                base = _php_base(arguments[0], source)
                if base:
                    found.append(Binding(node.start_byte, (base,), tuple(arguments[1:])))
            elif name in {"preg_match", "preg_match_all"} and len(arguments) >= 3:
                base = _php_base(arguments[2], source)
                if base:
                    found.append(Binding(node.start_byte, (base,), (arguments[1],)))
            elif name == "parse_str" and len(arguments) >= 2:
                base = _php_base(arguments[1], source)
                if base:
                    found.append(Binding(node.start_byte, (base,), (arguments[0],)))
    return found


def _php_plain_targets(function: _Function) -> frozenset[str]:
    return frozenset(
        _text(function.source, left).lstrip("$")
        for item in function.assignments
        if (left := item.child_by_field_name("left")) is not None and left.type == "variable_name"
    )


def _php_reference_parameters(function: _Function) -> frozenset[str]:
    params = function.node.child_by_field_name("parameters")
    if params is None:
        return frozenset()
    found = set()
    for parameter in params.named_children:
        name = parameter.child_by_field_name("name")
        if name is not None and any(child.type == "reference_modifier" for child in parameter.children):
            found.add(_text(function.source, name).lstrip("$"))
    return frozenset(found)


def _php_resolve(edge: CallEdge, by_key: dict):
    target = by_key.get((edge.callee_file, edge.callee))
    if target is None:
        candidates = [
            item for (file_path, name), item in by_key.items()
            if file_path == edge.callee_file and name.rsplit(".", 1)[-1].lower() == edge.callee.rsplit(".", 1)[-1].lower()
        ]
        target = candidates[0] if len(candidates) == 1 else None
    return target


_PHP_ADAPTER = LanguageAdapter(
    language="php",
    walk_scope=_walk_php_scope,
    return_expressions=_php_return_expressions,
    arguments=lambda call, source: _php_adapter_arguments(call),
    edge_call=lambda function, edge: _php_edge_call(function, edge),
    bindings=_php_bindings,
    call_parts=_php_call_parts,
    path_types=frozenset({"member_access_expression", "nullsafe_member_access_expression"}),
    identifier_types=frozenset({"variable_name"}),
    mutators=_PHP_MUTATORS,
    state_pattern=re.compile(r"\$this\b"),
    this_names=frozenset({"this"}),
    state_reads=True,
    constructor_target=_php_constructor_target,
    constructed_variable=_php_constructed_variable,
    path_of=_php_path,
    base_of=_php_base,
    resolve_target=_php_resolve,
    plain_targets=_php_plain_targets,
    reference_parameters=_php_reference_parameters,
)


def _php_path_clean(node, source: bytes) -> bool:
    return node.type in _PHP_CALLS and _php_is_path_sanitizer(node, source)


def _php_models() -> dict[str, ClassModel]:
    return {
        "general": ClassModel("general", _php_tainted_names_at, _php_is_source, _php_contains_base, lambda node, source: False),
        "structured": ClassModel(
            "structured", _php_structured_names_at, _php_is_structured_source,
            _php_contains_base, lambda _node, _source: False,
        ),
        "sensitive": ClassModel(
            "sensitive", _php_sensitive_names_at, _php_sensitive_request_source,
            _php_contains_base, lambda _node, _source: False,
        ),
        "html": ClassModel("html", _php_html_tainted_names_at, _php_is_source, _php_contains_base, _php_is_html_sanitized),
        "path": ClassModel("path", _php_path_tainted_names_at, _php_is_source, _php_contains_base, _php_path_clean),
    }


def find_php_graph_sql_candidates(repo_path: Path, call_graph: CallGraph | None, endpoints: list[dict]) -> tuple[list[dict], list[dict]]:
    if call_graph is None:
        return [], [{"reason": "Aletheore call graph is unavailable for PHP graph-taint analysis"}]
    if "php" in set(getattr(call_graph, "failed_languages", ())):
        return [], [{"reason": "Aletheore PHP call-graph extraction failed"}]
    edges = trusted_call_edges(call_graph)
    if len(edges) > _MAX_CALL_EDGES:
        return [], [{"reason": f"PHP graph-taint pass exceeded its {_MAX_CALL_EDGES}-edge limit"}]
    functions, skipped = _php_functions(repo_path)
    unique = {key: values[0] for key, values in functions.items() if len(values) == 1}
    outgoing: dict[tuple[str, str], list[CallEdge]] = {}
    for edge in edges:
        outgoing.setdefault((edge.caller_file, edge.caller), []).append(edge)
    models = _php_models()
    origin_model = ClassModel(
        "request_origin", _php_tainted_names_at, _php_is_origin_source,
        _php_contains_base, lambda _node, _source: False,
    )
    models[origin_model.name] = origin_model
    flow = Flow(_PHP_ADAPTER, unique, outgoing, models)
    attach_inferred(flow, call_graph)
    findings: list[dict] = []
    seen = set()
    states_seen = set()
    route_endpoints = _route_endpoint_index(endpoints)
    for root in _route_functions(functions, endpoints):
        body = root.node.child_by_field_name("body")
        sources = [
            node for node in _walk(body)
            if node.type in _PHP_CALLS | {"variable_name", "member_access_expression", "subscript_expression"}
            and (_php_is_source(node, root.source) or _php_is_origin_source(node, root.source))
        ] if body is not None else []
        sensitive_sources = [
            node for node in _walk(body)
            if node.type in _PHP_CALLS | {"variable_name", "member_access_expression", "subscript_expression"}
            and _php_sensitive_request_source(node, root.source)
        ] if body is not None else []
        route_params = _route_parameter_names(root, route_endpoints)
        frameworks = {
            endpoint["framework"] for endpoint in route_endpoints.get(root.path, [])
            if isinstance(endpoint, dict) and endpoint.get("file") == root.path
            and isinstance(endpoint.get("handler"), str)
            and re.split(r"[.#:\\\\]", endpoint["handler"])[-1]
            == re.split(r"[.#:\\\\]", root.name)[-1]
            and isinstance(endpoint.get("framework"), str)
        }
        framework_params = set()
        params = root.node.child_by_field_name("parameters")
        if params is not None:
            for parameter in params.named_children:
                name = parameter.child_by_field_name("name")
                if name is not None and any(
                    is_framework_handler_parameter_source("php", _text(root.source, parameter), framework)
                    for framework in frameworks
                ):
                    framework_params.add(_text(root.source, name).lstrip("$"))
        seeds = route_params | framework_params
        returned_sources = flow.returned_sources(root)
        if not sources and not seeds and not returned_sources:
            continue
        source_line = min((node.start_point[0] + 1 for node in sources), default=root.line)
        sensitive_source_line = min(
            (node.start_point[0] + 1 for node in sensitive_sources), default=root.line,
        )
        flow_source_file = root.path
        if not sources and not seeds and returned_sources:
            flow_source_file = returned_sources[0].source_file or root.path
            source_line = returned_sources[0].source_line or root.line
        root_origin_names = _php_tainted_names_at(
            root, set(), None, flow.effects(root, origin_model), preserve_conditional=True,
        )
        structured_model = models["structured"]
        structured_root_names = _php_structured_names_at(
            root, set(), None, flow.effects(root, structured_model),
        )
        pending: list[tuple[_Function, frozenset[str], frozenset[str], frozenset[str], frozenset[str], frozenset[str], frozenset[str], tuple[dict, ...]]] = [
            (root, frozenset(seeds), frozenset(seeds), frozenset(seeds), frozenset(structured_root_names), frozenset(root_origin_names), frozenset(), flow.returned_source_hops(root, flow_source_file))
        ]
        while pending and len(states_seen) < _MAX_FLOW_STATES:
            current, seed_names, html_seed_names, path_seed_names, structured_seed_names, origin_names, sensitive_seed_names, hops = pending.pop()
            fx = {name: flow.effects(current, model) for name, model in models.items()}
            state = (current.key, seed_names, html_seed_names, path_seed_names, structured_seed_names, origin_names, sensitive_seed_names, root.path, source_line)
            if state in states_seen:
                continue
            states_seen.add(state)
            cross_file = flow_source_file != root.path or current.path != root.path or any(hop["file"] != root.path for hop in hops)
            if cross_file or current.key == root.key or bool(hops):
                for sink in current.calls:
                    cors_flow = _php_cors_reflection_sink(
                        current, sink, set(origin_names), fx["request_origin"],
                    )
                    tainted = _php_tainted_names_at(current, set(seed_names), sink.start_byte, fx["general"])
                    structured_names = _php_structured_names_at(
                        current, set(structured_seed_names), sink.start_byte, fx["structured"],
                    )
                    sensitive_names = _php_sensitive_names_at(
                        current, set(sensitive_seed_names), sink.start_byte, fx["sensitive"],
                    )
                    html_tainted = _php_html_tainted_names_at(current, set(html_seed_names), sink.start_byte, fx["html"])
                    with use_fx(fx["general"]):
                        sql_flow = (cross_file or current.key == root.key) and _php_is_sql_sink(current, sink, tainted)
                        nosql_flow = (cross_file or current.key == root.key) and _php_is_nosql_sink(
                            current, sink, structured_names,
                        )
                        ssrf_flow = cross_file and _php_is_ssrf_sink(current, sink, tainted)
                        command_flow = (cross_file or current.key == root.key) and _php_is_command_sink(
                            current, sink, tainted,
                        )
                        redirect_flow = (
                            cross_file or current.key == root.key or bool(hops)
                        ) and _php_is_open_redirect_sink(current, sink, tainted)
                    path_tainted = _php_path_tainted_names_at(current, set(path_seed_names), sink.start_byte, fx["path"])
                    with use_fx(fx["path"]):
                        path_flow = (cross_file or current.key == root.key) and _php_is_path_sink(
                            current, sink, path_tainted,
                        )
                    with use_fx(fx["html"]):
                        xss_flow = cross_file and _php_is_xss_sink(current, sink, html_tainted)
                    xxe_flow = cross_file and _php_is_xxe_sink(current, sink, tainted)
                    header_log_flow = _php_header_log_sink(current, sink, tainted) if cross_file else None
                    with use_fx(fx["sensitive"]):
                        sensitive_log_flow = _php_sensitive_log_sink(current, sink, sensitive_names)
                    if not sql_flow and not nosql_flow and not ssrf_flow and not command_flow and not path_flow and not xss_flow and not redirect_flow and not xxe_flow and not header_log_flow and not cors_flow and not sensitive_log_flow:
                        continue
                    line = sink.start_point[0] + 1
                    cors_value = _php_arguments(sink)[0] if cors_flow else None
                    candidate_source_file = current.path if cors_flow else flow_source_file
                    candidate_source_line = cors_value.start_point[0] + 1 if cors_value is not None else source_line
                    if sensitive_log_flow:
                        candidate_source_file = root.path
                        candidate_source_line = sensitive_source_line
                    rule_id = (
                        "php-graph-sensitive-data-in-logs" if sensitive_log_flow else
                        "php-graph-cors-origin-reflection" if cors_flow else
                        "php-graph-cross-file-nosql-injection" if nosql_flow else
                        "php-graph-cross-file-ssrf" if ssrf_flow else
                        ("php-graph-cross-file-command-injection" if cross_file else "php-graph-route-command-injection") if command_flow else
                        ("php-graph-cross-file-path-traversal" if cross_file else "php-graph-route-path-traversal") if path_flow else
                        "php-graph-cross-file-reflected-xss" if xss_flow else
                        ("php-graph-cross-file-open-redirect" if cross_file else "php-graph-route-open-redirect") if redirect_flow else
                        "php-graph-cross-file-xxe" if xxe_flow else
                        "php-graph-cross-file-header-log-injection" if header_log_flow else
                        ("php-graph-cross-file-sql-injection" if cross_file else "php-graph-route-sql-injection")
                    )
                    identity = (current.path, line, root.path, source_line, rule_id)
                    if identity in seen:
                        continue
                    seen.add(identity)
                    guard = guard_annotation(
                        "php", flow, root, hops, current, sink,
                        set(tainted | sensitive_names | html_tainted | path_tainted | structured_names), rule_id,
                    )
                    if cors_flow:
                        rule_name = "Request Origin may be reflected into Access-Control-Allow-Origin while credentials are enabled"
                        message = "Request-derived Origin is reflected into Access-Control-Allow-Origin while Access-Control-Allow-Credentials is enabled; validate Origin against an explicit allowlist and return only an approved origin."
                    elif sensitive_log_flow:
                        rule_name = "Sensitive request data may reach a PHP logger through Aletheore's resolved call graph"
                        message = "Sensitive request data reaches a PHP logger through Aletheore's resolved call graph; redact credentials and avoid logging request bodies."
                    elif ssrf_flow:
                        rule_name = "Request input may reach an outbound URL through a resolved cross-file call path"
                        message = "Request-derived PHP input reaches an outbound URL through Aletheore's resolved cross-file call graph; validate the destination against an explicit allowlist."
                    elif nosql_flow:
                        rule_name = "Structured request input may reach a MongoDB query through Aletheore's native PHP graph"
                        message = "Request-controlled structured data reaches a typed MongoDB collection query through Aletheore's native PHP graph; build filters from server-owned operators and validated scalar values."
                    elif command_flow:
                        rule_name = "Request input may reach shell execution through Aletheore's route-reachable call graph"
                        message = "Request-derived PHP input reaches shell execution through Aletheore's route-reachable call graph; use escapeshellarg or avoid shell execution."
                    elif path_flow:
                        rule_name = "Request input may reach a filesystem operation through a resolved cross-file call path"
                        message = "Request-derived PHP input reaches a filesystem operation through Aletheore's resolved cross-file call graph; constrain it to an approved base directory."
                    elif xss_flow:
                        rule_name = "Request input may reach unsafe HTML output through a resolved cross-file call path"
                        message = "Request-derived PHP input reaches raw HTML output through Aletheore's resolved cross-file call graph; escape it with htmlspecialchars or htmlentities."
                    elif redirect_flow:
                        rule_name = "Request input may reach an HTTP redirect destination through a resolved cross-file call path"
                        message = "Request-derived PHP input reaches an HTTP redirect destination through Aletheore's resolved cross-file call graph; accept only local paths or validate against an explicit origin allowlist."
                    elif xxe_flow:
                        rule_name = "Request input may reach a PHP XML parser with entity processing enabled through a resolved cross-file call path"
                        message = "Request-derived PHP XML reaches an XML parser with LIBXML_NOENT or LIBXML_DTDLOAD enabled; remove those options and reject external entity processing."
                    elif header_log_flow:
                        rule_name = "Request input may reach an HTTP response header or log message through a resolved cross-file call path"
                        message = "Request-derived PHP input reaches an HTTP header or log message through Aletheore's resolved cross-file call graph; remove both carriage returns and line feeds before emitting it."
                    else:
                        rule_name = "Request input may reach dynamic SQL through Aletheore's native PHP graph"
                        message = "Request-derived PHP input reaches dynamic SQL through Aletheore's native graph; bind values as query parameters."
                    findings.append({
                        "tool": "aletheore_graph", "rule_id": rule_id,
                        "rule_name": rule_name,
                        "severity": "info", "type": "vulnerability", "category": "security",
                        "cwe": ["CWE-532" if sensitive_log_flow else "CWE-942" if cors_flow else "CWE-943" if nosql_flow else "CWE-918" if ssrf_flow else "CWE-78" if command_flow else "CWE-22" if path_flow else "CWE-79" if xss_flow else "CWE-601" if redirect_flow else "CWE-611" if xxe_flow else "CWE-113" if header_log_flow == "header" else "CWE-117" if header_log_flow else "CWE-89"],
                        "confidence": "LOW", "hint": True, "evidence_type": "internal_graph_taint_candidate",
                        "request_input_flow": True, "path": current.path, "line": line,
                        "column": sink.start_point[1] + 1,
                        "message": message,
                        "flow_source": {"file": candidate_source_file, "line": candidate_source_line},
                        "flow_hops": [] if cors_flow else list(hops),
                    })
                    findings[-1]["guard"] = guard
            for edge in outgoing.get(current.key, ()):
                target = _php_resolve(edge, unique)
                if target is None or target.line != edge.callee_line:
                    continue
                call = _php_edge_call(current, edge)
                if call is None:
                    continue
                tainted = _php_tainted_names_at(current, set(seed_names), call.start_byte, fx["general"])
                structured_names = _php_structured_names_at(
                    current, set(structured_seed_names), call.start_byte, fx["structured"],
                )
                sensitive_names = _php_sensitive_names_at(
                    current, set(sensitive_seed_names), call.start_byte, fx["sensitive"],
                )
                html_tainted = _php_html_tainted_names_at(current, set(html_seed_names), call.start_byte, fx["html"])
                path_tainted = _php_path_tainted_names_at(current, set(path_seed_names), call.start_byte, fx["path"])
                origin_tainted = _php_tainted_names_at(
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
                    pending.append((target, frozenset(transferred), frozenset(html_transferred), frozenset(path_transferred), frozenset(structured_transferred), frozenset(origin_transferred), frozenset(sensitive_transferred), (*hops, {"file": current.path, "line": edge.line, "callee": edge.callee})))
        if len(states_seen) >= _MAX_FLOW_STATES:
            skipped.append({"reason": f"PHP graph-taint pass reached its {_MAX_FLOW_STATES}-state limit"})
            break
    return findings, skipped

