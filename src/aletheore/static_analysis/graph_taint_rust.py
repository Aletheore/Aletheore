"""Bounded Aletheore-native Rust cross-file SQL candidates."""

from __future__ import annotations

import re
from pathlib import Path

from tree_sitter import Parser

from aletheore.call_edges.model import CallEdge, CallGraph
from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import RUST_LANGUAGE, _iter_source_files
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
from aletheore.static_analysis.graph_taint_models import is_html_sanitizer, is_path_sanitizer, request_source_text

_RUST_FUNCTIONS = {"function_item"}
_RUST_SQL_SINKS = {"query", "query_as", "query_one", "query_opt", "execute", "execute_many", "raw", "from_sql"}
_RUST_HTTP_SINKS = {"get", "post", "put", "patch", "delete"}


def _walk_rust_scope(node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        if current is not node and current.type in {"function_item", "closure_expression", "async_block"}:
            continue
        stack.extend(reversed(current.named_children))


def _rust_function_name(node, source: bytes) -> str:
    name = _text(source, node.child_by_field_name("name"))
    parent = node.parent
    while parent is not None and parent.type not in {"impl_item", "trait_item", "mod_item", "source_file"}:
        parent = parent.parent
    if parent is not None and parent.type in {"impl_item", "trait_item"}:
        owner = parent.child_by_field_name("type") if parent.type == "impl_item" else parent.child_by_field_name("name")
        if owner is not None:
            owner_text = _text(source, owner).split("<", 1)[0].strip()
            owner_text = owner_text.rsplit("::", 1)[-1]
            return f"{owner_text}::{name}"
    return name


def _rust_pattern_bindings(pattern, source: bytes) -> tuple[str, ...]:
    """Collect value bindings from a Rust parameter pattern without treating extractor types as variables."""
    if pattern.type == "identifier":
        return (_text(source, pattern),)
    type_node = pattern.child_by_field_name("type") if pattern.type in {"tuple_struct_pattern", "struct_pattern"} else None
    names: list[str] = []
    stack = [pattern]
    while stack:
        current = stack.pop()
        if current.type == "identifier":
            names.append(_text(source, current))
            continue
        stack.extend(
            child for child in reversed(current.named_children)
            if child is not type_node and not (type_node is not None and type_node.start_byte <= child.start_byte < type_node.end_byte)
        )
    return tuple(dict.fromkeys(names))


def _rust_parameters(node, source: bytes) -> tuple[str, ...]:
    params = node.child_by_field_name("parameters")
    if params is None:
        return ()
    names = []
    for parameter in params.named_children:
        if parameter.type != "parameter":
            continue
        pattern = parameter.child_by_field_name("pattern")
        if pattern is not None and pattern.type == "identifier":
            names.append(_text(source, pattern))
    return tuple(names)


def _rust_request_parameter_sources(function: _Function) -> tuple[set[str], list[int]]:
    params = function.node.child_by_field_name("parameters")
    if params is None:
        return set(), []
    sources: set[str] = set()
    lines: list[int] = []
    for parameter in params.named_children:
        pattern = parameter.child_by_field_name("pattern")
        if parameter.type != "parameter" or pattern is None:
            continue
        if not request_source_text("rust", _text(function.source, parameter)):
            continue
        bindings = set(_rust_pattern_bindings(pattern, function.source))
        if bindings:
            sources.update(bindings)
            lines.append(parameter.start_point[0] + 1)
    return sources, lines


def _rust_functions(repo_path: Path):
    indexed: dict[tuple[str, str], list[_Function]] = {}
    skipped: list[dict] = []
    parser = Parser(RUST_LANGUAGE)
    files_seen = 0
    for path in _iter_source_files(repo_path):
        if path.suffix != ".rs":
            continue
        files_seen += 1
        relative = path.relative_to(repo_path).as_posix()
        if files_seen > _MAX_PYTHON_FILES:
            skipped.append({"reason": f"Rust graph-taint pass reached its {_MAX_PYTHON_FILES}-file limit"})
            break
        source = read_bytes_or_none(path)
        if source is None:
            skipped.append({"path": relative, "reason": "Rust file was unreadable"})
            continue
        tree = parser.parse(source)
        if tree.root_node.has_error:
            skipped.append({"path": relative, "reason": "Rust file did not parse cleanly for graph-taint analysis"})
            continue
        if sum(1 for _ in _walk(tree.root_node)) > _MAX_AST_NODES_PER_FILE:
            skipped.append({"path": relative, "reason": f"Rust AST exceeded its {_MAX_AST_NODES_PER_FILE}-node graph-taint limit"})
            continue
        for node in _walk(tree.root_node):
            if node.type not in _RUST_FUNCTIONS:
                continue
            body = node.child_by_field_name("body")
            scoped = tuple(_walk_rust_scope(body)) if body is not None else ()
            fn = _Function(
                relative, _rust_function_name(node, source), node.start_point[0] + 1,
                node, source, _rust_parameters(node, source),
                tuple(sorted((item for item in scoped if item.type in {"let_declaration", "assignment_expression"}), key=lambda item: item.start_byte)),
                tuple(sorted((item for item in scoped if item.type == "call_expression"), key=lambda item: item.start_byte)),
            )
            indexed.setdefault(fn.key, []).append(fn)
    return indexed, skipped


def _rust_is_source(node, source: bytes) -> bool:
    return request_source_text("rust", _text(source, node))


def _rust_call_name(call, source: bytes) -> str:
    function = call.child_by_field_name("function")
    return _text(source, function).rsplit("::", 1)[-1].rsplit(".", 1)[-1] if function is not None else ""


def _rust_arguments(call):
    arguments = call.child_by_field_name("arguments")
    return list(arguments.named_children) if arguments is not None else []


def _rust_tainted_names_at(function: _Function, seeds: set[str], before_byte: int | None = None) -> set[str]:
    names = set(seeds)
    for assignment in function.assignments:
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if assignment.type == "let_declaration":
            left, right = assignment.child_by_field_name("pattern"), assignment.child_by_field_name("value")
        else:
            left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        if _rust_is_source(right, function.source) or _contains_identifier(right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _rust_is_html_sanitized(node, source: bytes) -> bool:
    if node.type != "call_expression":
        return False
    return is_html_sanitizer("rust", _text(source, node.child_by_field_name("function")))


def _rust_html_tainted_names_at(
    function: _Function,
    seeds: set[str],
    before_byte: int | None = None,
    sanitized_call_bytes: frozenset[int] = frozenset(),
) -> set[str]:
    names = set(seeds)
    for assignment in function.assignments:
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if assignment.type == "let_declaration":
            left, right = assignment.child_by_field_name("pattern"), assignment.child_by_field_name("value")
        else:
            left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        if _rust_is_html_sanitized(right, function.source) or (
            right.type == "call_expression" and right.start_byte in sanitized_call_bytes
        ):
            names.discard(name)
        elif _rust_is_source(right, function.source) or _contains_identifier(right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _rust_html_sanitized_return_parameters(function: _Function) -> frozenset[str]:
    body = function.node.child_by_field_name("body")
    if body is None:
        return frozenset()
    values = []
    returns = [node for node in _walk_rust_scope(body) if node.type == "return_expression"]
    for statement in returns:
        expressions = list(statement.named_children)
        if len(expressions) != 1:
            return frozenset()
        values.append(expressions[0])
    if body.named_children:
        last = body.named_children[-1]
        if last.type not in {"return_expression", "let_declaration", "expression_statement"}:
            values.append(last)
        elif last.type == "expression_statement" and last.named_children:
            values.append(last.named_children[-1])
    if not values:
        return frozenset()
    parameters = set()
    for value in values:
        if not _rust_is_html_sanitized(value, function.source):
            return frozenset()
        arguments = _rust_arguments(value)
        if len(arguments) != 1:
            return frozenset()
        argument = arguments[0]
        if argument.type == "reference_expression" and len(argument.named_children) == 1:
            argument = argument.named_children[0]
        if argument.type != "identifier":
            return frozenset()
        parameter = _text(function.source, argument)
        if parameter not in function.parameters:
            return frozenset()
        parameters.add(parameter)
    return frozenset(parameters) if len(parameters) == 1 else frozenset()


def _rust_is_xss_sink(function: _Function, call, tainted: set[str]) -> bool:
    qualified = _text(function.source, call.child_by_field_name("function")).casefold()
    name = _rust_call_name(call, function.source).casefold()
    if name not in {"html", "rawhtml"} or not (qualified in {"html", "rawhtml"} or qualified.endswith(("::html", "::rawhtml"))):
        return False
    args = _rust_arguments(call)
    if not args or _rust_is_html_sanitized(args[0], function.source):
        return False
    return _rust_is_source(args[0], function.source) or _contains_identifier(args[0], function.source, tainted)


def _rust_path_tainted_names_at(function: _Function, seeds: set[str], before_byte: int) -> set[str]:
    names = set(seeds)
    for assignment in function.assignments:
        if assignment.start_byte >= before_byte:
            break
        if assignment.type == "let_declaration":
            left, right = assignment.child_by_field_name("pattern"), assignment.child_by_field_name("value")
        else:
            left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        if right.type == "call_expression" and is_path_sanitizer("rust", _rust_call_name(right, function.source)):
            names.discard(name)
        elif _rust_is_source(right, function.source) or _contains_identifier(right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _rust_is_path_sink(function: _Function, call, tainted: set[str]) -> bool:
    qualified = _text(function.source, call.child_by_field_name("function")).casefold()
    name = _rust_call_name(call, function.source)
    if name not in {
        "read", "read_to_string", "read_dir", "write", "remove_file", "remove_dir",
        "remove_dir_all", "metadata", "symlink_metadata", "open",
    }:
        return False
    if not any(prefix in qualified for prefix in ("std::fs::", "fs::", "file::", "file.")):
        return False
    args = _rust_arguments(call)
    if not args:
        return False
    path = args[0]
    if path.type == "call_expression" and is_path_sanitizer("rust", _rust_call_name(path, function.source)):
        return False
    return _rust_is_source(path, function.source) or _contains_identifier(path, function.source, tainted)


def _rust_edge_call(function: _Function, edge: CallEdge):
    possible = []
    for call in function.calls:
        fn = call.child_by_field_name("function")
        if fn is None or fn.start_point[0] + 1 != edge.line or _rust_call_name(call, function.source) != edge.callee.rsplit("::", 1)[-1].rsplit(".", 1)[-1]:
            continue
        leaf = fn
        if fn.type == "field_expression":
            leaf = fn.child_by_field_name("field")
        elif fn.type == "scoped_identifier":
            leaf = fn.child_by_field_name("name") or fn.named_children[-1]
        if edge.col and leaf is not None and leaf.start_point[1] != edge.col:
            continue
        possible.append(call)
    return possible[0] if len(possible) == 1 else None


def _rust_sanitized_html_calls(
    function: _Function,
    outgoing: dict[tuple[str, str], list[CallEdge]],
    unique: dict[tuple[str, str], _Function],
    summaries: dict[tuple[str, str], frozenset[str]],
) -> frozenset[int]:
    sanitized: set[int] = set()
    for edge in outgoing.get(function.key, ()):
        target = unique.get((edge.callee_file, edge.callee))
        if target is None:
            matches = [
                candidate for (path, name), candidate in unique.items()
                if path == edge.callee_file and name.rsplit("::", 1)[-1] == edge.callee.rsplit("::", 1)[-1]
            ]
            target = matches[0] if len(matches) == 1 else None
        if target is None or target.line != edge.callee_line or not summaries.get(target.key):
            continue
        call = _rust_edge_call(function, edge)
        if call is None:
            continue
        arguments = _rust_arguments(call)
        if any(index < len(arguments) for index, parameter in enumerate(target.parameters) if parameter in summaries[target.key]):
            sanitized.add(call.start_byte)
    return frozenset(sanitized)


def _rust_is_sql_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _rust_call_name(call, function.source) not in _RUST_SQL_SINKS:
        return False
    args = _rust_arguments(call)
    if not args or not _contains_identifier(args[0], function.source, tainted):
        return False
    return any(node.type in {"string_literal", "raw_string_literal", "string_content"} and _SQL_LITERAL.search(_text(function.source, node)) for node in _walk(args[0]))


def _rust_is_ssrf_sink(function: _Function, call, tainted: set[str]) -> bool:
    function_node = call.child_by_field_name("function")
    qualified = _text(function.source, function_node).casefold()
    if _rust_call_name(call, function.source).casefold() not in _RUST_HTTP_SINKS:
        return False
    if "reqwest" not in qualified and "client." not in qualified:
        return False
    args = _rust_arguments(call)
    return bool(args) and _contains_identifier(args[0], function.source, tainted)


def _rust_is_command_sink(function: _Function, call, tainted: set[str]) -> bool:
    """Match tainted arguments only when the same statement invokes a shell with -c."""
    if _rust_call_name(call, function.source) not in {"arg", "args"}:
        return False
    args = _rust_arguments(call)
    if not args or not any(_contains_identifier(arg, function.source, tainted) for arg in args):
        return False
    statement = call
    while statement is not None and statement.type not in {"expression_statement", "let_declaration"}:
        statement = statement.parent
    text = _text(function.source, statement or call)
    launches_shell = re.search(
        r"(?:Command|ProcessCommand)::new\s*\(\s*\"(?:sh|bash|zsh|cmd|powershell)\"\s*\)",
        text,
        re.IGNORECASE,
    )
    invokes_command_mode = re.search(r"\.arg\s*\(\s*\"(?:-c|/c|-command)\"\s*\)", text, re.IGNORECASE)
    return launches_shell is not None and invokes_command_mode is not None


def find_rust_graph_sql_candidates(repo_path: Path, call_graph: CallGraph | None, endpoints: list[dict]) -> tuple[list[dict], list[dict]]:
    if call_graph is None:
        return [], [{"reason": "Aletheore call graph is unavailable for Rust graph-taint analysis"}]
    if "rust" in set(getattr(call_graph, "failed_languages", ())):
        return [], [{"reason": "Aletheore Rust call-graph extraction failed"}]
    edges = trusted_call_edges(call_graph)
    if len(edges) > _MAX_CALL_EDGES:
        return [], [{"reason": f"Rust graph-taint pass exceeded its {_MAX_CALL_EDGES}-edge limit"}]
    functions, skipped = _rust_functions(repo_path)
    unique = {key: values[0] for key, values in functions.items() if len(values) == 1}
    html_return_summaries = {
        key: summary
        for key, function in unique.items()
        if (summary := _rust_html_sanitized_return_parameters(function))
    }
    outgoing: dict[tuple[str, str], list[CallEdge]] = {}
    for edge in edges:
        outgoing.setdefault((edge.caller_file, edge.caller), []).append(edge)
    findings: list[dict] = []
    seen = set()
    states_seen = set()
    for root in _route_functions(functions, endpoints):
        body = root.node.child_by_field_name("body")
        sources = [node for node in _walk_rust_scope(body) if node.type in {"call_expression", "field_expression", "index_expression"} and _rust_is_source(node, root.source)] if body is not None else []
        route_params = _route_parameter_names(root, endpoints)
        framework_params, framework_source_lines = _rust_request_parameter_sources(root)
        seeds = route_params | framework_params
        if not sources and not seeds:
            continue
        source_line = min(
            [node.start_point[0] + 1 for node in sources] + framework_source_lines,
            default=root.line,
        )
        pending: list[tuple[_Function, frozenset[str], frozenset[str], tuple[dict, ...]]] = [
            (root, frozenset(seeds), frozenset(seeds), ())
        ]
        while pending and len(states_seen) < _MAX_FLOW_STATES:
            current, seed_names, html_seed_names, hops = pending.pop()
            html_sanitized_calls = _rust_sanitized_html_calls(
                current, outgoing, unique, html_return_summaries,
            )
            state = (current.key, seed_names, html_seed_names, root.path, source_line)
            if state in states_seen:
                continue
            states_seen.add(state)
            if current.path != root.path or any(hop["file"] != root.path for hop in hops):
                for sink in current.calls:
                    tainted = _rust_tainted_names_at(current, set(seed_names), sink.start_byte)
                    html_tainted = _rust_html_tainted_names_at(
                        current, set(html_seed_names), sink.start_byte, html_sanitized_calls,
                    )
                    sql_flow = _rust_is_sql_sink(current, sink, tainted)
                    ssrf_flow = _rust_is_ssrf_sink(current, sink, tainted)
                    command_flow = _rust_is_command_sink(current, sink, tainted)
                    path_tainted = _rust_path_tainted_names_at(current, set(seed_names), sink.start_byte)
                    path_flow = _rust_is_path_sink(current, sink, path_tainted)
                    xss_flow = _rust_is_xss_sink(current, sink, html_tainted)
                    if not sql_flow and not ssrf_flow and not command_flow and not path_flow and not xss_flow:
                        continue
                    line = sink.start_point[0] + 1
                    rule_id = (
                        "rust-graph-cross-file-ssrf" if ssrf_flow else
                        "rust-graph-cross-file-command-injection" if command_flow else
                        "rust-graph-cross-file-path-traversal" if path_flow else
                        "rust-graph-cross-file-reflected-xss" if xss_flow else
                        "rust-graph-cross-file-sql-injection"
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
                            if path_flow else "Request input may reach unsafe HTML output through a resolved cross-file call path"
                            if xss_flow else "Request input may reach dynamic SQL through a resolved cross-file call path"
                        ),
                        "severity": "info", "type": "vulnerability", "category": "security",
                        "cwe": ["CWE-918" if ssrf_flow else "CWE-78" if command_flow else "CWE-22" if path_flow else "CWE-79" if xss_flow else "CWE-89"],
                        "confidence": "LOW", "hint": True, "evidence_type": "internal_graph_taint_candidate",
                        "request_input_flow": True, "path": current.path, "line": line,
                        "message": (
                            "Request-derived Rust input reaches an outbound HTTP URL through Aletheore's resolved cross-file call graph; validate the destination against an explicit allowlist."
                            if ssrf_flow else "Request-derived Rust input reaches shell execution through Aletheore's resolved cross-file call graph; avoid shell interpreters or pass validated arguments separately."
                            if command_flow else "Request-derived Rust input reaches a filesystem operation through Aletheore's resolved cross-file call graph; constrain it to an approved base directory."
                            if path_flow else "Request-derived Rust input reaches an Html or RawHtml response wrapper through Aletheore's resolved cross-file call graph; escape it or sanitize markup first."
                            if xss_flow else "Request-derived Rust input reaches dynamic SQL through Aletheore's resolved cross-file call graph; bind values with the database API."
                        ),
                        "flow_source": {"file": root.path, "line": source_line}, "flow_hops": list(hops),
                    })
            for edge in outgoing.get(current.key, ()):
                target = unique.get((edge.callee_file, edge.callee))
                if target is None:
                    matches = [item for (path, name), item in unique.items() if path == edge.callee_file and name.rsplit("::", 1)[-1] == edge.callee.rsplit("::", 1)[-1]]
                    target = matches[0] if len(matches) == 1 else None
                if target is None or target.line != edge.callee_line:
                    continue
                call = _rust_edge_call(current, edge)
                if call is None:
                    continue
                args = _rust_arguments(call)
                tainted = _rust_tainted_names_at(current, set(seed_names), call.start_byte)
                html_tainted = _rust_html_tainted_names_at(
                    current, set(html_seed_names), call.start_byte, html_sanitized_calls,
                )
                transferred = {
                    parameter for index, parameter in enumerate(target.parameters)
                    if index < len(args) and (_rust_is_source(args[index], current.source) or _contains_identifier(args[index], current.source, tainted))
                }
                html_transferred = {
                    parameter for index, parameter in enumerate(target.parameters)
                    if index < len(args) and not _rust_is_html_sanitized(args[index], current.source)
                    and not (args[index].type == "call_expression" and args[index].start_byte in html_sanitized_calls)
                    and (_rust_is_source(args[index], current.source) or _contains_identifier(args[index], current.source, html_tainted))
                }
                if transferred:
                    pending.append((target, frozenset(transferred), frozenset(html_transferred), (*hops, {"file": current.path, "line": edge.line, "callee": edge.callee})))
        if len(states_seen) >= _MAX_FLOW_STATES:
            skipped.append({"reason": f"Rust graph-taint pass reached its {_MAX_FLOW_STATES}-state limit"})
            break
    return findings, skipped
