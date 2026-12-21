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
    _route_parameter_names,
    _route_functions,
    _text,
    _walk,
)
from aletheore.static_analysis.graph_taint_models import is_html_sanitizer, is_path_sanitizer, request_source_text

_PHP_FUNCTIONS = {"function_definition", "method_declaration"}
_PHP_CALLS = {"function_call_expression", "member_call_expression", "nullsafe_member_call_expression", "scoped_call_expression"}
_PHP_SQL_SINKS = {"query", "exec", "prepare", "mysqli_query", "pg_query", "sqlite_query", "select"}
_PHP_HTTP_SINKS = {"file_get_contents", "fopen", "readfile", "curl_init"}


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
        if tree.root_node.has_error:
            skipped.append({"path": relative, "reason": "PHP file did not parse cleanly for graph-taint analysis"})
            continue
        if sum(1 for _ in _walk(tree.root_node)) > _MAX_AST_NODES_PER_FILE:
            skipped.append({"path": relative, "reason": f"PHP AST exceeded its {_MAX_AST_NODES_PER_FILE}-node graph-taint limit"})
            continue
        for node in _walk(tree.root_node):
            if node.type not in _PHP_FUNCTIONS:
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


def _php_contains(node, source: bytes, names: set[str]) -> bool:
    for current in _walk(node):
        if current.type in {"variable_name", "member_access_expression", "nullsafe_member_access_expression"}:
            current_name = _text(source, current).lstrip("$")
            if current_name in names:
                return True
    return False


def _php_tainted_names_at(function: _Function, seeds: set[str], before_byte: int | None = None) -> set[str]:
    names = set(seeds)
    for assignment in function.assignments:
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        if _php_is_source(right, function.source) or _php_contains(right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _php_argument_expression(argument):
    return argument.named_children[-1] if argument.type == "argument" and argument.named_children else argument


def _php_is_html_sanitized(node, source: bytes) -> bool:
    node = _php_argument_expression(node)
    return node.type in _PHP_CALLS and is_html_sanitizer("php", _php_call_name(node, source))


def _php_html_tainted_names_at(
    function: _Function,
    seeds: set[str],
    before_byte: int | None = None,
    sanitized_call_bytes: frozenset[int] = frozenset(),
) -> set[str]:
    names = set(seeds)
    for assignment in function.assignments:
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        if _php_is_html_sanitized(right, function.source) or (
            right.type in _PHP_CALLS and right.start_byte in sanitized_call_bytes
        ):
            names.discard(name)
        elif _php_is_source(right, function.source) or _php_contains(right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _php_html_sanitized_return_parameters(function: _Function) -> frozenset[str]:
    body = function.node.child_by_field_name("body")
    if body is None:
        return frozenset()
    returns = [node for node in _walk(body) if node.type == "return_statement"]
    if not returns or any(len(node.named_children) != 1 for node in returns):
        return frozenset()
    parameters = set()
    for statement in returns:
        value = statement.named_children[0]
        if not _php_is_html_sanitized(value, function.source):
            return frozenset()
        arguments = _php_arguments(value)
        if not arguments:
            return frozenset()
        input_value = _php_argument_expression(arguments[0])
        if input_value.type != "variable_name":
            return frozenset()
        parameter = _text(function.source, input_value).lstrip("$")
        if parameter not in function.parameters:
            return frozenset()
        parameters.add(parameter)
    return frozenset(parameters) if len(parameters) == 1 else frozenset()


def _php_path_tainted_names_at(function: _Function, seeds: set[str], before_byte: int) -> set[str]:
    names = set(seeds)
    for assignment in function.assignments:
        if assignment.start_byte >= before_byte:
            break
        left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        if right.type in _PHP_CALLS and is_path_sanitizer("php", _php_call_name(right, function.source)):
            names.discard(name)
        elif _php_is_source(right, function.source) or _php_contains(right, function.source, names):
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
        not (arg.type in _PHP_CALLS and is_path_sanitizer("php", _php_call_name(arg, function.source)))
        and (_php_is_source(arg, function.source) or _php_contains(arg, function.source, tainted))
        for arg in paths
    )


def _php_arguments(call):
    args = call.child_by_field_name("arguments")
    return list(args.named_children) if args is not None else []


def _php_call_name(call, source: bytes) -> str:
    name = call.child_by_field_name("name")
    if name is not None:
        return _text(source, name).lstrip("$")
    function = call.child_by_field_name("function")
    return _text(source, function).lstrip("\\").rsplit("\\", 1)[-1].lstrip("$") if function is not None else ""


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


def _php_sanitized_html_calls(
    function: _Function,
    outgoing: dict[tuple[str, str], list[CallEdge]],
    unique: dict[tuple[str, str], _Function],
    summaries: dict[tuple[str, str], frozenset[str]],
) -> frozenset[int]:
    sanitized: set[int] = set()
    for edge in outgoing.get(function.key, ()):
        target = unique.get((edge.callee_file, edge.callee))
        if target is None:
            candidates = [
                item for (file_path, name), item in unique.items()
                if file_path == edge.callee_file and name.rsplit(".", 1)[-1].lower() == edge.callee.rsplit(".", 1)[-1].lower()
            ]
            target = candidates[0] if len(candidates) == 1 else None
        if target is None or target.line != edge.callee_line or not summaries.get(target.key):
            continue
        call = _php_edge_call(function, edge)
        if call is None:
            continue
        arguments = _php_arguments(call)
        if any(index < len(arguments) for index, parameter in enumerate(target.parameters) if parameter in summaries[target.key]):
            sanitized.add(call.start_byte)
    return frozenset(sanitized)


def _php_is_sql_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _php_call_name(call, function.source).lower() not in _PHP_SQL_SINKS:
        return False
    args = _php_arguments(call)
    if not args:
        return False
    query = args[0]
    if not (_php_is_source(query, function.source) or _php_contains(query, function.source, tainted)):
        return False
    return any(node.type in {"string", "encapsed_string", "string_content"} and _SQL_LITERAL.search(_text(function.source, node)) for node in _walk(query))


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
    html_return_summaries = {
        key: summary
        for key, function in unique.items()
        if (summary := _php_html_sanitized_return_parameters(function))
    }
    outgoing: dict[tuple[str, str], list[CallEdge]] = {}
    for edge in edges:
        outgoing.setdefault((edge.caller_file, edge.caller), []).append(edge)
    findings: list[dict] = []
    seen = set()
    states_seen = set()
    for root in _route_functions(functions, endpoints):
        body = root.node.child_by_field_name("body")
        sources = [node for node in _walk(body) if node.type in _PHP_CALLS | {"variable_name", "member_access_expression"} and _php_is_source(node, root.source)] if body is not None else []
        route_params = _route_parameter_names(root, endpoints)
        if not sources and not route_params:
            continue
        source_line = min((node.start_point[0] + 1 for node in sources), default=root.line)
        pending: list[tuple[_Function, frozenset[str], frozenset[str], tuple[dict, ...]]] = [
            (root, frozenset(route_params), frozenset(route_params), ())
        ]
        while pending and len(states_seen) < _MAX_FLOW_STATES:
            current, seed_names, html_seed_names, hops = pending.pop()
            html_sanitized_calls = _php_sanitized_html_calls(
                current, outgoing, unique, html_return_summaries,
            )
            state = (current.key, seed_names, html_seed_names, root.path, source_line)
            if state in states_seen:
                continue
            states_seen.add(state)
            if current.path != root.path or any(hop["file"] != root.path for hop in hops):
                for sink in current.calls:
                    tainted = _php_tainted_names_at(current, set(seed_names), sink.start_byte)
                    html_tainted = _php_html_tainted_names_at(
                        current, set(html_seed_names), sink.start_byte, html_sanitized_calls,
                    )
                    sql_flow = _php_is_sql_sink(current, sink, tainted)
                    ssrf_flow = _php_is_ssrf_sink(current, sink, tainted)
                    command_flow = _php_is_command_sink(current, sink, tainted)
                    path_tainted = _php_path_tainted_names_at(current, set(seed_names), sink.start_byte)
                    path_flow = _php_is_path_sink(current, sink, path_tainted)
                    xss_flow = _php_is_xss_sink(current, sink, html_tainted)
                    redirect_flow = _php_is_open_redirect_sink(current, sink, tainted)
                    if not sql_flow and not ssrf_flow and not command_flow and not path_flow and not xss_flow and not redirect_flow:
                        continue
                    line = sink.start_point[0] + 1
                    rule_id = (
                        "php-graph-cross-file-ssrf" if ssrf_flow else
                        "php-graph-cross-file-command-injection" if command_flow else
                        "php-graph-cross-file-path-traversal" if path_flow else
                        "php-graph-cross-file-reflected-xss" if xss_flow else
                        "php-graph-cross-file-open-redirect" if redirect_flow else
                        "php-graph-cross-file-sql-injection"
                    )
                    identity = (current.path, line, root.path, source_line, rule_id)
                    if identity in seen:
                        continue
                    seen.add(identity)
                    findings.append({
                        "tool": "aletheore_graph", "rule_id": rule_id,
                        "rule_name": (
                            "Request input may reach an outbound URL through a resolved cross-file call path"
                            if ssrf_flow else "Request input may reach shell execution through a resolved cross-file call path"
                            if command_flow else "Request input may reach a filesystem operation through a resolved cross-file call path"
                            if path_flow else "Request input may reach unsafe HTML output through a resolved cross-file call path"
                            if xss_flow else "Request input may reach an HTTP redirect destination through a resolved cross-file call path"
                            if redirect_flow else "Request input may reach dynamic SQL through a resolved cross-file call path"
                        ),
                        "severity": "info", "type": "vulnerability", "category": "security",
                        "cwe": ["CWE-918" if ssrf_flow else "CWE-78" if command_flow else "CWE-22" if path_flow else "CWE-79" if xss_flow else "CWE-601" if redirect_flow else "CWE-89"],
                        "confidence": "LOW", "hint": True, "evidence_type": "internal_graph_taint_candidate",
                        "request_input_flow": True, "path": current.path, "line": line,
                        "message": (
                            "Request-derived PHP input reaches an outbound URL through Aletheore's resolved cross-file call graph; validate the destination against an explicit allowlist."
                            if ssrf_flow else "Request-derived PHP input reaches shell execution through Aletheore's resolved cross-file call graph; use escapeshellarg or avoid shell execution."
                            if command_flow else "Request-derived PHP input reaches a filesystem operation through Aletheore's resolved cross-file call graph; constrain it to an approved base directory."
                            if path_flow else "Request-derived PHP input reaches raw HTML output through Aletheore's resolved cross-file call graph; escape it with htmlspecialchars or htmlentities."
                            if xss_flow else "Request-derived PHP input reaches an HTTP redirect destination through Aletheore's resolved cross-file call graph; accept only local paths or validate against an explicit origin allowlist."
                            if redirect_flow else "Request-derived PHP input reaches dynamic SQL through Aletheore's resolved cross-file call graph; bind values as query parameters."
                        ),
                        "flow_source": {"file": root.path, "line": source_line}, "flow_hops": list(hops),
                    })
            for edge in outgoing.get(current.key, ()):
                target = unique.get((edge.callee_file, edge.callee))
                if target is None:
                    candidates = [
                        item for (file_path, name), item in unique.items()
                        if file_path == edge.callee_file and name.rsplit(".", 1)[-1].lower() == edge.callee.rsplit(".", 1)[-1].lower()
                    ]
                    target = candidates[0] if len(candidates) == 1 else None
                if target is None or target.line != edge.callee_line:
                    continue
                call = _php_edge_call(current, edge)
                if call is None:
                    continue
                args = _php_arguments(call)
                tainted = _php_tainted_names_at(current, set(seed_names), call.start_byte)
                html_tainted = _php_html_tainted_names_at(
                    current, set(html_seed_names), call.start_byte, html_sanitized_calls,
                )
                transferred = {
                    parameter for index, parameter in enumerate(target.parameters)
                    if index < len(args) and (_php_is_source(args[index], current.source) or _php_contains(args[index], current.source, tainted))
                }
                html_transferred = {
                    parameter for index, parameter in enumerate(target.parameters)
                    if index < len(args) and not _php_is_html_sanitized(args[index], current.source)
                    and not (
                        _php_argument_expression(args[index]).type in _PHP_CALLS
                        and _php_argument_expression(args[index]).start_byte in html_sanitized_calls
                    )
                    and (_php_is_source(args[index], current.source) or _php_contains(args[index], current.source, html_tainted))
                }
                if transferred:
                    pending.append((target, frozenset(transferred), frozenset(html_transferred), (*hops, {"file": current.path, "line": edge.line, "callee": edge.callee})))
        if len(states_seen) >= _MAX_FLOW_STATES:
            skipped.append({"reason": f"PHP graph-taint pass reached its {_MAX_FLOW_STATES}-state limit"})
            break
    return findings, skipped
