"""Bounded Aletheore-native Kotlin cross-file SQL candidates."""

from __future__ import annotations

import re
from pathlib import Path

from aletheore.call_edges.model import CallEdge, CallGraph
from aletheore.call_edges.kotlin import _parse_kotlin
from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import _iter_source_files
from aletheore.static_analysis.graph_taint import (
    _Function,
    _MAX_AST_NODES_PER_FILE,
    _MAX_CALL_EDGES,
    _MAX_FLOW_STATES,
    _MAX_PYTHON_FILES,
    _SQL_LITERAL,
    _contains_identifier,
    _route_parameter_names,
    _route_functions,
    _text,
    _walk,
)
from aletheore.static_analysis.graph_taint_models import is_html_sanitizer, is_path_sanitizer, request_source_text

_KOTLIN_SQL_SINKS = {"execSQL", "rawQuery", "query", "executeQuery", "executeUpdate", "prepareStatement", "exec", "createQuery"}
_KOTLIN_HTTP_METHODS = {"get", "post", "put", "patch", "delete"}


def _kotlin_functions(repo_path: Path):
    indexed: dict[tuple[str, str], list[_Function]] = {}
    skipped: list[dict] = []
    files_seen = 0
    for path in _iter_source_files(repo_path):
        if path.suffix != ".kt":
            continue
        files_seen += 1
        relative = path.relative_to(repo_path).as_posix()
        if files_seen > _MAX_PYTHON_FILES:
            skipped.append({"reason": f"Kotlin graph-taint pass reached its {_MAX_PYTHON_FILES}-file limit"})
            break
        source = read_bytes_or_none(path)
        if source is None:
            skipped.append({"path": relative, "reason": "Kotlin file was unreadable"})
            continue
        source, root = _parse_kotlin(source)
        if sum(1 for _ in _walk(root)) > _MAX_AST_NODES_PER_FILE:
            skipped.append({"path": relative, "reason": f"Kotlin AST exceeded its {_MAX_AST_NODES_PER_FILE}-node graph-taint limit"})
            continue
        for node in _walk(root):
            if node.type != "function_declaration":
                continue
            if node.has_error:
                skipped.append({"path": relative, "line": node.start_point[0] + 1, "reason": "Kotlin function did not parse cleanly for graph-taint analysis"})
                continue
            name = node.child_by_field_name("name")
            if name is None:
                continue
            owner = node.parent
            while owner is not None and owner.type not in {"class_declaration", "object_declaration", "source_file"}:
                owner = owner.parent
            function_name = _text(source, name)
            if owner is not None and owner.type in {"class_declaration", "object_declaration"}:
                owner_name = owner.child_by_field_name("name")
                if owner_name is not None:
                    function_name = f"{_text(source, owner_name)}.{function_name}"
            params = next((child for child in node.children if child.type == "function_value_parameters"), None)
            parameters = []
            if params is not None:
                for parameter in params.named_children:
                    ident = next((item for item in parameter.children if item.type == "identifier"), None)
                    if ident is not None:
                        parameters.append(_text(source, ident))
            body = next((child for child in node.children if child.type == "function_body"), None)
            scoped = tuple(_walk(body)) if body is not None else ()
            fn = _Function(
                relative, function_name, node.start_point[0] + 1, node, source, tuple(parameters),
                tuple(sorted((item for item in scoped if item.type in {"property_declaration", "assignment"}), key=lambda item: item.start_byte)),
                tuple(sorted((item for item in scoped if item.type == "call_expression"), key=lambda item: item.start_byte)),
            )
            indexed.setdefault(fn.key, []).append(fn)
    return indexed, skipped


def _kotlin_is_source(node, source: bytes) -> bool:
    return request_source_text("kotlin", _text(source, node))


def _kotlin_call_name(call, source: bytes) -> str:
    function = call.child_by_field_name("function") or (call.named_children[0] if call.named_children else None)
    if function is None:
        return ""
    for item in reversed(list(_walk(function))):
        if item.type == "identifier":
            return _text(source, item)
    return _text(source, function).rsplit(".", 1)[-1]


def _kotlin_arguments(call):
    args = call.child_by_field_name("arguments") or next((item for item in call.named_children if item.type == "value_arguments"), None)
    return list(args.named_children) if args is not None else []


def _kotlin_argument_expression(argument):
    if argument.type == "value_argument" and argument.named_children:
        return argument.named_children[-1]
    return argument


def _kotlin_tainted_names_at(function: _Function, seeds: set[str], before_byte: int | None = None) -> set[str]:
    names = set(seeds)
    for assignment in function.assignments:
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        left = assignment.child_by_field_name("left") or assignment.child_by_field_name("name")
        right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value")
        if left is None or right is None:
            continue
        if left.type != "identifier":
            left = next((item for item in _walk(left) if item.type == "identifier"), None)
        if left is None:
            continue
        name = _text(function.source, left)
        if _kotlin_is_source(right, function.source) or _contains_identifier(right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _kotlin_is_html_sanitized(node, source: bytes) -> bool:
    node = _kotlin_argument_expression(node)
    if node.type != "call_expression":
        return False
    function = node.child_by_field_name("function") or (node.named_children[0] if node.named_children else None)
    return function is not None and is_html_sanitizer("kotlin", _text(source, function))


def _kotlin_html_tainted_names_at(
    function: _Function,
    seeds: set[str],
    before_byte: int | None = None,
    sanitized_call_bytes: frozenset[int] = frozenset(),
) -> set[str]:
    names = set(seeds)
    for assignment in function.assignments:
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        left = assignment.child_by_field_name("left") or assignment.child_by_field_name("name")
        right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value")
        if left is None or right is None:
            continue
        if left.type != "identifier":
            left = next((item for item in _walk(left) if item.type == "identifier"), None)
        if left is None:
            continue
        name = _text(function.source, left)
        if _kotlin_is_html_sanitized(right, function.source) or (
            right.type == "call_expression" and right.start_byte in sanitized_call_bytes
        ):
            names.discard(name)
        elif _kotlin_is_source(right, function.source) or _contains_identifier(right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _kotlin_html_sanitized_return_parameters(function: _Function) -> frozenset[str]:
    body = next((child for child in function.node.children if child.type == "function_body"), None)
    if body is None:
        return frozenset()
    direct = [node for node in body.named_children if node.type == "call_expression"]
    returns = [node for node in _walk(body) if node.type == "return_expression"]
    values = direct if len(direct) == 1 and not returns else []
    for statement in returns:
        if len(statement.named_children) != 1:
            return frozenset()
        values.append(statement.named_children[0])
    if not values:
        return frozenset()
    parameters = set()
    for value in values:
        if not _kotlin_is_html_sanitized(value, function.source):
            return frozenset()
        arguments = _kotlin_arguments(value)
        if not arguments:
            return frozenset()
        value_argument = _kotlin_argument_expression(arguments[0])
        if value_argument.type != "identifier":
            return frozenset()
        parameter = _text(function.source, value_argument)
        if parameter not in function.parameters:
            return frozenset()
        parameters.add(parameter)
    return frozenset(parameters) if len(parameters) == 1 else frozenset()


def _kotlin_is_xss_sink(function: _Function, call, tainted: set[str]) -> bool:
    function_node = call.child_by_field_name("function") or (call.named_children[0] if call.named_children else None)
    qualified = _text(function.source, function_node).casefold()
    if "webview" not in qualified or _kotlin_call_name(call, function.source) not in {"loadData", "loadDataWithBaseURL"}:
        return False
    args = _kotlin_arguments(call)
    if not args or _kotlin_is_html_sanitized(args[0], function.source):
        return False
    return _kotlin_is_source(args[0], function.source) or _contains_identifier(args[0], function.source, tainted)


def _kotlin_path_tainted_names_at(function: _Function, seeds: set[str], before_byte: int) -> set[str]:
    names = set(seeds)
    for assignment in function.assignments:
        if assignment.start_byte >= before_byte:
            break
        left = assignment.child_by_field_name("left") or assignment.child_by_field_name("name")
        right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value")
        if left is None or right is None:
            continue
        if left.type != "identifier":
            left = next((item for item in _walk(left) if item.type == "identifier"), None)
        if left is None:
            continue
        name = _text(function.source, left)
        right_text = _text(function.source, right).casefold()
        if right.type == "call_expression" and is_path_sanitizer("kotlin", _kotlin_call_name(right, function.source)):
            names.discard(name)
        elif any(right_text.endswith("." + sanitizer) for sanitizer in {"name"}):
            names.discard(name)
        elif _kotlin_is_source(right, function.source) or _contains_identifier(right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _kotlin_is_path_sink(function: _Function, call, tainted: set[str]) -> bool:
    function_node = call.child_by_field_name("function") or (call.named_children[0] if call.named_children else None)
    qualified = _text(function.source, function_node).casefold()
    name = _kotlin_call_name(call, function.source)
    if "files." in qualified and name in {
        "readString", "readAllBytes", "newInputStream", "newOutputStream", "write",
        "delete", "deleteIfExists", "exists", "isRegularFile", "isDirectory",
    }:
        args = _kotlin_arguments(call)
        return bool(args) and (_kotlin_is_source(args[0], function.source) or _contains_identifier(args[0], function.source, tainted))
    if name in {"readText", "readBytes", "writeText", "writeBytes", "delete", "deleteRecursively", "exists"}:
        return function_node is not None and _contains_identifier(function_node, function.source, tainted)
    return False


def _kotlin_edge_call(function: _Function, edge: CallEdge):
    possible = []
    for call in function.calls:
        if call.start_point[0] + 1 != edge.line or _kotlin_call_name(call, function.source) != edge.callee.rsplit(".", 1)[-1]:
            continue
        fn = call.child_by_field_name("function") or (call.named_children[0] if call.named_children else None)
        leaf = next((item for item in reversed(list(_walk(fn))) if item.type == "identifier"), None) if fn is not None else None
        if edge.col and leaf is not None and leaf.start_point[1] != edge.col:
            continue
        possible.append(call)
    return possible[0] if len(possible) == 1 else None


def _kotlin_sanitized_html_calls(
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
        call = _kotlin_edge_call(function, edge)
        if call is None:
            continue
        arguments = _kotlin_arguments(call)
        if any(index < len(arguments) for index, parameter in enumerate(target.parameters) if parameter in returned):
            sanitized.add(call.start_byte)
    return frozenset(sanitized)


def _kotlin_is_sql_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _kotlin_call_name(call, function.source) not in _KOTLIN_SQL_SINKS:
        return False
    args = _kotlin_arguments(call)
    if not args or not _contains_identifier(args[0], function.source, tainted):
        return False
    return any(node.type in {"string_literal", "line_string_literal", "multiline_string_literal", "string_content"} and _SQL_LITERAL.search(_text(function.source, node)) for node in _walk(args[0]))


def _kotlin_is_ssrf_sink(function: _Function, call, tainted: set[str]) -> bool:
    function_node = call.child_by_field_name("function") or (call.named_children[0] if call.named_children else None)
    qualified = _text(function.source, function_node).casefold()
    if _kotlin_call_name(call, function.source).casefold() not in _KOTLIN_HTTP_METHODS or "client" not in qualified:
        return False
    args = _kotlin_arguments(call)
    return bool(args) and _contains_identifier(args[0], function.source, tainted)


def _kotlin_is_command_sink(function: _Function, call, tainted: set[str]) -> bool:
    name = _kotlin_call_name(call, function.source).casefold()
    invocation = _text(function.source, call)
    function_node = call.child_by_field_name("function") or (call.named_children[0] if call.named_children else None)
    called = _text(function.source, function_node).casefold()
    process_builder = name == "start" and "processbuilder" in called
    runtime_exec = name == "exec" and "runtime" in called
    if not (process_builder or runtime_exec):
        return False
    shell = re.search(r"\b(?:sh|bash|zsh|cmd|powershell)(?:\.exe)?\b", invocation, re.IGNORECASE)
    mode = re.search(r'"[^\"]*(?:-c|/c|-command)[^\"]*"', invocation, re.IGNORECASE)
    return shell is not None and mode is not None and _contains_identifier(call, function.source, tainted)


def find_kotlin_graph_sql_candidates(repo_path: Path, call_graph: CallGraph | None, endpoints: list[dict]) -> tuple[list[dict], list[dict]]:
    if call_graph is None:
        return [], [{"reason": "Aletheore call graph is unavailable for Kotlin graph-taint analysis"}]
    if "kotlin" in set(getattr(call_graph, "failed_languages", ())):
        return [], [{"reason": "Aletheore Kotlin call-graph extraction failed"}]
    edges = [edge for edge in call_graph.edges if edge.confidence == "resolved"]
    if len(edges) > _MAX_CALL_EDGES:
        return [], [{"reason": f"Kotlin graph-taint pass exceeded its {_MAX_CALL_EDGES}-edge limit"}]
    functions, skipped = _kotlin_functions(repo_path)
    unique = {key: values[0] for key, values in functions.items() if len(values) == 1}
    html_return_summaries = {
        key: summary
        for key, function in unique.items()
        if (summary := _kotlin_html_sanitized_return_parameters(function))
    }
    outgoing: dict[tuple[str, str], list[CallEdge]] = {}
    for edge in edges:
        outgoing.setdefault((edge.caller_file, edge.caller), []).append(edge)
    findings: list[dict] = []
    seen = set()
    states_seen = set()
    for root in _route_functions(functions, endpoints):
        body = next((child for child in root.node.children if child.type == "function_body"), None)
        sources = [node for node in _walk(body) if node.type in {"call_expression", "navigation_expression", "identifier"} and _kotlin_is_source(node, root.source)] if body is not None else []
        route_params = _route_parameter_names(root, endpoints)
        annotated = set()
        params = next((child for child in root.node.children if child.type == "function_value_parameters"), None)
        if params is not None:
            for parameter in params.named_children:
                ident = next((item for item in parameter.children if item.type == "identifier"), None)
                if ident is not None and request_source_text("kotlin", _text(root.source, parameter)):
                    annotated.add(_text(root.source, ident))
        seeds = route_params | annotated
        if not sources and not seeds:
            continue
        source_line = min((node.start_point[0] + 1 for node in sources), default=root.line)
        pending: list[tuple[_Function, frozenset[str], frozenset[str], tuple[dict, ...]]] = [
            (root, frozenset(seeds), frozenset(seeds), ())
        ]
        while pending and len(states_seen) < _MAX_FLOW_STATES:
            current, seed_names, html_seed_names, hops = pending.pop()
            html_sanitized_calls = _kotlin_sanitized_html_calls(
                current, outgoing, unique, html_return_summaries,
            )
            state = (current.key, seed_names, html_seed_names, root.path, source_line)
            if state in states_seen:
                continue
            states_seen.add(state)
            if current.path != root.path or any(hop["file"] != root.path for hop in hops):
                for sink in current.calls:
                    tainted = _kotlin_tainted_names_at(current, set(seed_names), sink.start_byte)
                    html_tainted = _kotlin_html_tainted_names_at(
                        current, set(html_seed_names), sink.start_byte, html_sanitized_calls,
                    )
                    sql_flow = _kotlin_is_sql_sink(current, sink, tainted)
                    ssrf_flow = _kotlin_is_ssrf_sink(current, sink, tainted)
                    command_flow = _kotlin_is_command_sink(current, sink, tainted)
                    path_tainted = _kotlin_path_tainted_names_at(current, set(seed_names), sink.start_byte)
                    path_flow = _kotlin_is_path_sink(current, sink, path_tainted)
                    xss_flow = _kotlin_is_xss_sink(current, sink, html_tainted)
                    if not sql_flow and not ssrf_flow and not command_flow and not path_flow and not xss_flow:
                        continue
                    line = sink.start_point[0] + 1
                    rule_id = (
                        "kotlin-graph-cross-file-ssrf" if ssrf_flow else
                        "kotlin-graph-cross-file-command-injection" if command_flow else
                        "kotlin-graph-cross-file-path-traversal" if path_flow else
                        "kotlin-graph-cross-file-reflected-xss" if xss_flow else
                        "kotlin-graph-cross-file-sql-injection"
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
                            if path_flow else "Request input may reach a browser HTML rendering sink through a resolved cross-file call path"
                            if xss_flow else "Request input may reach dynamic SQL through a resolved cross-file call path"
                        ),
                        "severity": "info", "type": "vulnerability", "category": "security",
                        "cwe": ["CWE-918" if ssrf_flow else "CWE-78" if command_flow else "CWE-22" if path_flow else "CWE-79" if xss_flow else "CWE-89"],
                        "confidence": "LOW", "hint": True, "evidence_type": "internal_graph_taint_candidate",
                        "request_input_flow": True, "path": current.path, "line": line,
                        "message": (
                            "Request-derived Kotlin input reaches an outbound HTTP URL through Aletheore's resolved cross-file call graph; validate the destination against an explicit allowlist."
                            if ssrf_flow else "Request-derived Kotlin input reaches shell execution through Aletheore's resolved cross-file call graph; avoid shell interpreters or validate arguments."
                            if command_flow else "Request-derived Kotlin input reaches a filesystem operation through Aletheore's resolved cross-file call graph; constrain it to an approved base directory."
                            if path_flow else "Request-derived Kotlin input reaches WebView.loadData or loadDataWithBaseURL through Aletheore's resolved cross-file call graph; HTML-escape or sanitize the value first."
                            if xss_flow else "Request-derived Kotlin input reaches dynamic SQL through Aletheore's resolved cross-file call graph; bind values as SQL parameters."
                        ),
                        "flow_source": {"file": root.path, "line": source_line}, "flow_hops": list(hops),
                    })
            for edge in outgoing.get(current.key, ()):
                target = unique.get((edge.callee_file, edge.callee))
                if target is None:
                    matches = [item for (path, name), item in unique.items() if path == edge.callee_file and name.rsplit(".", 1)[-1] == edge.callee.rsplit(".", 1)[-1]]
                    target = matches[0] if len(matches) == 1 else None
                if target is None or target.line != edge.callee_line:
                    continue
                call = _kotlin_edge_call(current, edge)
                if call is None:
                    continue
                args = _kotlin_arguments(call)
                tainted = _kotlin_tainted_names_at(current, set(seed_names), call.start_byte)
                html_tainted = _kotlin_html_tainted_names_at(
                    current, set(html_seed_names), call.start_byte, html_sanitized_calls,
                )
                transferred = {
                    parameter for index, parameter in enumerate(target.parameters)
                    if index < len(args) and (_kotlin_is_source(args[index], current.source) or _contains_identifier(args[index], current.source, tainted))
                }
                html_transferred = {
                    parameter for index, parameter in enumerate(target.parameters)
                    if index < len(args) and not _kotlin_is_html_sanitized(args[index], current.source)
                    and not (
                        _kotlin_argument_expression(args[index]).type == "call_expression"
                        and _kotlin_argument_expression(args[index]).start_byte in html_sanitized_calls
                    )
                    and (_kotlin_is_source(args[index], current.source) or _contains_identifier(args[index], current.source, html_tainted))
                }
                if transferred:
                    pending.append((target, frozenset(transferred), frozenset(html_transferred), (*hops, {"file": current.path, "line": edge.line, "callee": edge.callee})))
        if len(states_seen) >= _MAX_FLOW_STATES:
            skipped.append({"reason": f"Kotlin graph-taint pass reached its {_MAX_FLOW_STATES}-state limit"})
            break
    return findings, skipped
