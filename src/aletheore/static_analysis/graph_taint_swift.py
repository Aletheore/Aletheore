"""Bounded Aletheore-native Swift cross-file SQL candidates."""

from __future__ import annotations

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
    _route_parameter_names,
    _route_functions,
    _text,
    _walk,
)
from aletheore.static_analysis.graph_taint_models import is_html_sanitizer, is_path_sanitizer, request_source_text

_SWIFT_FUNCTIONS = {"function_declaration"}
_SWIFT_SQL_SINKS = {"execute", "query", "executeQuery", "executeUpdate", "prepare", "executeUpdate"}
_SWIFT_HTTP_SINKS = {"data", "download", "upload", "bytes"}


def _swift_functions(repo_path: Path):
    indexed: dict[tuple[str, str], list[_Function]] = {}
    skipped: list[dict] = []
    parser = Parser(SWIFT_LANGUAGE)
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
        tree = parser.parse(source)
        if tree.root_node.has_error:
            skipped.append({"path": relative, "reason": "Swift file did not parse cleanly for graph-taint analysis"})
            continue
        if sum(1 for _ in _walk(tree.root_node)) > _MAX_AST_NODES_PER_FILE:
            skipped.append({"path": relative, "reason": f"Swift AST exceeded its {_MAX_AST_NODES_PER_FILE}-node graph-taint limit"})
            continue
        for node in _walk(tree.root_node):
            if node.type not in _SWIFT_FUNCTIONS:
                continue
            name = node.child_by_field_name("name")
            if name is None:
                continue
            owner = node.parent
            while owner is not None and owner.type not in {"class_declaration", "struct_declaration", "enum_declaration", "protocol_declaration", "actor_declaration", "source_file"}:
                owner = owner.parent
            function_name = _text(source, name)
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
            indexed.setdefault(fn.key, []).append(fn)
    return indexed, skipped


def _swift_is_source(node, source: bytes) -> bool:
    return request_source_text("swift", _text(source, node))


def _swift_contains(node, source: bytes, names: set[str]) -> bool:
    text_bytes = bytearray(source[node.start_byte:node.end_byte])
    string_nodes = {"line_string_literal", "multi_line_string_literal", "string_literal"}
    for item in _walk(node):
        if item.type in string_nodes:
            start = item.start_byte - node.start_byte
            end = item.end_byte - node.start_byte
            text_bytes[start:end] = b" " * (end - start)
    text = text_bytes.decode("utf-8", errors="replace")
    return any(
        re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", text)
        for name in names
    )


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


def _swift_assignment_operands(assignment):
    left = assignment.child_by_field_name("left")
    right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value")
    if assignment.type == "assignment" and len(assignment.named_children) >= 2:
        left = left or assignment.named_children[0]
        right = right or assignment.named_children[-1]
    return left, right


def _swift_argument_expression(argument):
    return argument.named_children[-1] if argument.type == "value_argument" and argument.named_children else argument


def _swift_tainted_names_at(function: _Function, seeds: set[str], before_byte: int | None = None) -> set[str]:
    names = set(seeds)
    for assignment in function.assignments:
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        left, right = _swift_assignment_operands(assignment)
        if left is None or right is None:
            continue
        name = _taint_binding_name(left, function.source)
        if name is None:
            continue
        if _swift_is_source(right, function.source) or _swift_contains(right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _swift_is_html_sanitized(node, source: bytes) -> bool:
    node = _swift_argument_expression(node)
    return node.type == "call_expression" and is_html_sanitizer("swift", _text(source, _swift_called_expression(node)))


def _swift_html_tainted_names_at(
    function: _Function,
    seeds: set[str],
    before_byte: int | None = None,
    sanitized_call_bytes: frozenset[int] = frozenset(),
) -> set[str]:
    names = set(seeds)
    for assignment in function.assignments:
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        left, right = _swift_assignment_operands(assignment)
        if left is None or right is None:
            continue
        name = _taint_binding_name(left, function.source)
        if name is None:
            continue
        if _swift_is_html_sanitized(right, function.source) or (
            right.type == "call_expression" and right.start_byte in sanitized_call_bytes
        ):
            names.discard(name)
        elif _swift_is_source(right, function.source) or _swift_contains(right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _swift_html_sanitized_return_parameters(function: _Function) -> frozenset[str]:
    body = function.node.child_by_field_name("body")
    statements = body.named_children[0] if body is not None and body.named_children else None
    if statements is None:
        return frozenset()
    returned = [
        node for node in _walk(statements)
        if node.type == "control_transfer_statement" and _text(function.source, node).lstrip().startswith("return")
    ]
    values = []
    for statement in returned:
        calls = [node for node in statement.named_children if node.type == "call_expression"]
        if len(calls) != 1:
            return frozenset()
        values.append(calls[0])
    if not returned and len(statements.named_children) == 1 and statements.named_children[0].type == "call_expression":
        values.append(statements.named_children[0])
    if not values:
        return frozenset()
    parameters = set()
    for value in values:
        if not _swift_is_html_sanitized(value, function.source):
            return frozenset()
        arguments = _swift_arguments(value)
        if not arguments:
            return frozenset()
        input_value = _swift_argument_expression(arguments[0])
        if input_value.type not in {"simple_identifier", "identifier"}:
            return frozenset()
        parameter = _text(function.source, input_value)
        if parameter not in function.parameters:
            return frozenset()
        parameters.add(parameter)
    return frozenset(parameters) if len(parameters) == 1 else frozenset()


def _swift_is_xss_sink(function: _Function, call, tainted: set[str]) -> bool:
    called = _swift_called_expression(call)
    qualified = _text(function.source, called).casefold() if called is not None else ""
    if _swift_call_name(call, function.source) != "loadHTMLString" or "webview" not in qualified:
        return False
    args = _swift_arguments(call)
    if not args or _swift_is_html_sanitized(args[0], function.source):
        return False
    return _swift_is_source(args[0], function.source) or _swift_contains(args[0], function.source, tainted)


def _swift_path_tainted_names_at(function: _Function, seeds: set[str], before_byte: int) -> set[str]:
    names = set(seeds)
    for assignment in function.assignments:
        if assignment.start_byte >= before_byte:
            break
        left, right = _swift_assignment_operands(assignment)
        if left is None or right is None:
            continue
        name = _taint_binding_name(left, function.source)
        if name is None:
            continue
        right_text = _text(function.source, right)
        if right.type == "call_expression" and is_path_sanitizer("swift", _swift_call_name(right, function.source)):
            names.discard(name)
        elif right_text.rstrip().endswith(".lastPathComponent"):
            names.discard(name)
        elif _swift_is_source(right, function.source) or _swift_contains(right, function.source, names):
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
    return any(_swift_is_source(arg, function.source) or _swift_contains(arg, function.source, tainted) for arg in args)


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


def _swift_sanitized_html_calls(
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
                item for (path, name), item in unique.items()
                if path == edge.callee_file and name.rsplit(".", 1)[-1] == edge.callee.rsplit(".", 1)[-1]
            ]
            target = matches[0] if len(matches) == 1 else None
        if target is None or target.line != edge.callee_line or not summaries.get(target.key):
            continue
        call = _swift_edge_call(function, edge)
        if call is None:
            continue
        arguments = _swift_arguments(call)
        if any(index < len(arguments) for index, parameter in enumerate(target.parameters) if parameter in summaries[target.key]):
            sanitized.add(call.start_byte)
    return frozenset(sanitized)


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
    html_return_summaries = {
        key: summary
        for key, function in unique.items()
        if (summary := _swift_html_sanitized_return_parameters(function))
    }
    outgoing: dict[tuple[str, str], list[CallEdge]] = {}
    for edge in edges:
        outgoing.setdefault((edge.caller_file, edge.caller), []).append(edge)
    findings: list[dict] = []
    seen = set()
    states_seen = set()
    for root in _route_functions(functions, endpoints):
        body = root.node.child_by_field_name("body")
        sources = [node for node in _walk(body) if node.type in {"call_expression", "navigation_expression", "simple_identifier"} and _swift_is_source(node, root.source)] if body is not None else []
        route_params = _route_parameter_names(root, endpoints)
        annotated = set()
        for parameter in (child for child in root.node.children if child.type == "parameter"):
            name = parameter.child_by_field_name("name")
            if name is not None and request_source_text("swift", _text(root.source, parameter)):
                annotated.add(_text(root.source, name))
        seeds = route_params | annotated
        if not sources and not seeds:
            continue
        source_line = min((node.start_point[0] + 1 for node in sources), default=root.line)
        pending: list[tuple[_Function, frozenset[str], frozenset[str], tuple[dict, ...]]] = [
            (root, frozenset(seeds), frozenset(seeds), ())
        ]
        while pending and len(states_seen) < _MAX_FLOW_STATES:
            current, seed_names, html_seed_names, hops = pending.pop()
            html_sanitized_calls = _swift_sanitized_html_calls(
                current, outgoing, unique, html_return_summaries,
            )
            state = (current.key, seed_names, html_seed_names, root.path, source_line)
            if state in states_seen:
                continue
            states_seen.add(state)
            if current.path != root.path or any(hop["file"] != root.path for hop in hops):
                for sink in current.calls:
                    tainted = _swift_tainted_names_at(current, set(seed_names), sink.start_byte)
                    html_tainted = _swift_html_tainted_names_at(
                        current, set(html_seed_names), sink.start_byte, html_sanitized_calls,
                    )
                    sql_flow = _swift_is_sql_sink(current, sink, tainted)
                    ssrf_flow = _swift_is_ssrf_sink(current, sink, tainted)
                    command_flow = _swift_is_command_sink(current, sink, tainted)
                    path_tainted = _swift_path_tainted_names_at(current, set(seed_names), sink.start_byte)
                    path_flow = _swift_is_path_sink(current, sink, path_tainted)
                    xss_flow = _swift_is_xss_sink(current, sink, html_tainted)
                    if not sql_flow and not ssrf_flow and not command_flow and not path_flow and not xss_flow:
                        continue
                    line = sink.start_point[0] + 1
                    rule_id = (
                        "swift-graph-cross-file-ssrf" if ssrf_flow else
                        "swift-graph-cross-file-command-injection" if command_flow else
                        "swift-graph-cross-file-path-traversal" if path_flow else
                        "swift-graph-cross-file-reflected-xss" if xss_flow else
                        "swift-graph-cross-file-sql-injection"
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
                            if path_flow else "Request input may reach a WebKit HTML rendering sink through a resolved cross-file call path"
                            if xss_flow else "Request input may reach dynamic SQL through a resolved cross-file call path"
                        ),
                        "severity": "info", "type": "vulnerability", "category": "security",
                        "cwe": ["CWE-918" if ssrf_flow else "CWE-78" if command_flow else "CWE-22" if path_flow else "CWE-79" if xss_flow else "CWE-89"],
                        "confidence": "LOW", "hint": True, "evidence_type": "internal_graph_taint_candidate",
                        "request_input_flow": True, "path": current.path, "line": line,
                        "message": (
                            "Request-derived Swift input reaches an outbound HTTP URL through Aletheore's resolved cross-file call graph; validate the destination against an explicit allowlist."
                            if ssrf_flow else "Request-derived Swift input reaches a shell command through Aletheore's resolved cross-file call graph; avoid system/popen or use fixed command arguments."
                            if command_flow else "Request-derived Swift input reaches a filesystem operation through Aletheore's resolved cross-file call graph; constrain it to an approved base directory."
                            if path_flow else "Request-derived Swift input reaches WKWebView.loadHTMLString through Aletheore's resolved cross-file call graph; escape it or sanitize markup first."
                            if xss_flow else "Request-derived Swift input reaches dynamic SQL through Aletheore's resolved cross-file call graph; bind values as query parameters."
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
                call = _swift_edge_call(current, edge)
                if call is None:
                    continue
                args = _swift_arguments(call)
                tainted = _swift_tainted_names_at(current, set(seed_names), call.start_byte)
                html_tainted = _swift_html_tainted_names_at(
                    current, set(html_seed_names), call.start_byte, html_sanitized_calls,
                )
                transferred = {
                    parameter for index, parameter in enumerate(target.parameters)
                    if index < len(args) and (_swift_is_source(args[index], current.source) or _swift_contains(args[index], current.source, tainted))
                }
                html_transferred = {
                    parameter for index, parameter in enumerate(target.parameters)
                    if index < len(args) and not _swift_is_html_sanitized(args[index], current.source)
                    and not (
                        _swift_argument_expression(args[index]).type == "call_expression"
                        and _swift_argument_expression(args[index]).start_byte in html_sanitized_calls
                    )
                    and (_swift_is_source(args[index], current.source) or _swift_contains(args[index], current.source, html_tainted))
                }
                if transferred:
                    pending.append((target, frozenset(transferred), frozenset(html_transferred), (*hops, {"file": current.path, "line": edge.line, "callee": edge.callee})))
        if len(states_seen) >= _MAX_FLOW_STATES:
            skipped.append({"reason": f"Swift graph-taint pass reached its {_MAX_FLOW_STATES}-state limit"})
            break
    return findings, skipped
