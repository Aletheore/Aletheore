"""Bounded Aletheore-native C# cross-file SQL candidates."""

from __future__ import annotations

import re
from pathlib import Path

from tree_sitter import Parser

from aletheore.call_edges.model import CallEdge, CallGraph
from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import CSHARP_LANGUAGE, _iter_source_files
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
    is_html_sanitizer, is_numeric_sanitizer, is_path_sanitizer, request_source_text,
)

_CSHARP_FUNCTIONS = {"method_declaration", "constructor_declaration"}
_CSHARP_SQL_SINKS = {"ExecuteSqlRaw", "FromSqlRaw", "ExecuteSqlCommand", "ExecuteSqlCommandAsync", "SqlQueryRaw"}
_CSHARP_HTTP_SINKS = {"GetAsync", "GetStringAsync", "GetByteArrayAsync", "GetStreamAsync", "PostAsync", "PutAsync", "PatchAsync", "DeleteAsync"}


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
            if node.type not in _CSHARP_FUNCTIONS:
                continue
            body = node.child_by_field_name("body")
            scoped = tuple(_walk(body)) if body is not None else ()
            fn = _Function(
                relative, _csharp_qualified_name(node, source), node.start_point[0] + 1,
                node, source, _csharp_parameters(node, source),
                tuple(sorted((item for item in scoped if item.type in {"variable_declaration", "assignment_expression"}), key=lambda item: item.start_byte)),
                tuple(sorted((item for item in scoped if item.type in {"invocation_expression", "object_creation_expression"}), key=lambda item: item.start_byte)),
            )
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


def _csharp_argument_expression(argument):
    return argument.named_children[-1] if argument.type == "argument" and argument.named_children else argument


def _csharp_tainted_names_at(function: _Function, seeds: set[str], before_byte: int | None = None) -> set[str]:
    names = set(seeds)
    for item in function.assignments:
        if before_byte is not None and item.start_byte >= before_byte:
            break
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
            if _csharp_is_sanitized(right, function.source):
                names.discard(name)
            elif _csharp_is_source(right, function.source) or _contains_identifier(right, function.source, names):
                names.add(name)
            else:
                names.discard(name)
    return names


def _csharp_html_tainted_names_at(
    function: _Function,
    seeds: set[str],
    before_byte: int | None = None,
    sanitized_call_bytes: frozenset[int] = frozenset(),
) -> set[str]:
    names = set(seeds)
    for item in function.assignments:
        if before_byte is not None and item.start_byte >= before_byte:
            break
        declarations = [node for node in _walk(item) if node.type == "variable_declarator"] if item.type == "variable_declaration" else [item]
        for assignment in declarations:
            left = assignment.child_by_field_name("left") or assignment.child_by_field_name("name")
            right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value")
            name = _taint_binding_name(left, function.source) if left is not None else None
            if name is None or right is None:
                continue
            if _csharp_is_html_sanitized(right, function.source) or (
                right.type == "invocation_expression" and right.start_byte in sanitized_call_bytes
            ):
                names.discard(name)
            elif _csharp_is_source(right, function.source) or _contains_identifier(right, function.source, names):
                names.add(name)
            else:
                names.discard(name)
    return names


def _csharp_html_sanitized_return_parameters(function: _Function) -> frozenset[str]:
    body = function.node.child_by_field_name("body")
    if body is None:
        return frozenset()
    returns = [node for node in _walk(body) if node.type == "return_statement"]
    if not returns or any(len(node.named_children) != 1 for node in returns):
        return frozenset()
    parameters = set()
    for statement in returns:
        value = statement.named_children[0]
        if not _csharp_is_html_sanitized(value, function.source):
            return frozenset()
        arguments = _csharp_arguments(value)
        if not arguments:
            return frozenset()
        input_value = _csharp_argument_expression(arguments[0])
        if input_value.type != "identifier":
            return frozenset()
        parameter = _text(function.source, input_value)
        if parameter not in function.parameters:
            return frozenset()
        parameters.add(parameter)
    return frozenset(parameters) if len(parameters) == 1 else frozenset()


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


def _csharp_path_tainted_names_at(function: _Function, seeds: set[str], before_byte: int) -> set[str]:
    names = set(seeds)
    for item in function.assignments:
        if item.start_byte >= before_byte:
            break
        declarations = [node for node in _walk(item) if node.type == "variable_declarator"] if item.type == "variable_declaration" else [item]
        for assignment in declarations:
            left = assignment.child_by_field_name("left") or assignment.child_by_field_name("name")
            right = assignment.child_by_field_name("right") or assignment.child_by_field_name("value")
            name = _taint_binding_name(left, function.source) if left is not None else None
            if name is None or right is None:
                continue
            if right.type == "invocation_expression" and is_path_sanitizer("csharp", _csharp_name(right, function.source)):
                names.discard(name)
            elif _csharp_is_source(right, function.source) or _contains_identifier(right, function.source, names):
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
    }:
        return False
    if not (qualified.startswith("file.") or qualified.startswith("directory.") or ".file." in qualified or ".directory." in qualified):
        return False
    args = _csharp_arguments(call)
    if not args:
        return False
    path = args[0]
    if path.type == "invocation_expression" and is_path_sanitizer("csharp", _csharp_name(path, function.source)):
        return False
    return _csharp_is_source(path, function.source) or _contains_identifier(path, function.source, tainted)


def _csharp_is_sql_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _csharp_name(call, function.source) not in _CSHARP_SQL_SINKS:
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


def _csharp_sanitized_html_calls(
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
        call = _csharp_edge_call(function, edge)
        if call is None:
            continue
        arguments = _csharp_arguments(call)
        if any(index < len(arguments) for index, parameter in enumerate(target.parameters) if parameter in returned):
            sanitized.add(call.start_byte)
    return frozenset(sanitized)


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
    html_return_summaries = {
        key: summary
        for key, function in unique.items()
        if (summary := _csharp_html_sanitized_return_parameters(function))
    }
    outgoing: dict[tuple[str, str], list[CallEdge]] = {}
    for edge in edges:
        outgoing.setdefault((edge.caller_file, edge.caller), []).append(edge)
    findings: list[dict] = []
    seen = set()
    states_seen = set()
    for root in _route_functions(functions, endpoints):
        body = root.node.child_by_field_name("body")
        sources = [node for node in _walk(body) if node.type in {"invocation_expression", "member_access_expression", "element_access_expression"} and _csharp_is_source(node, root.source)] if body is not None else []
        route_params = _route_parameter_names(root, endpoints)
        annotated = set()
        params = root.node.child_by_field_name("parameters")
        if params is not None:
            for parameter in params.named_children:
                name = parameter.child_by_field_name("name")
                if name is not None and request_source_text("csharp", _text(root.source, parameter)):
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
            html_sanitized_calls = _csharp_sanitized_html_calls(
                current, outgoing, unique, html_return_summaries,
            )
            state = (current.key, seed_names, html_seed_names, root.path, source_line)
            if state in states_seen:
                continue
            states_seen.add(state)
            if current.path != root.path or any(hop["file"] != root.path for hop in hops):
                for sink in current.calls:
                    tainted = _csharp_tainted_names_at(current, set(seed_names), sink.start_byte)
                    html_tainted = _csharp_html_tainted_names_at(
                        current, set(html_seed_names), sink.start_byte, html_sanitized_calls,
                    )
                    sql_flow = _csharp_is_sql_sink(current, sink, tainted)
                    ssrf_flow = _csharp_is_ssrf_sink(current, sink, tainted)
                    command_flow = _csharp_is_command_sink(current, sink, tainted)
                    path_tainted = _csharp_path_tainted_names_at(current, set(seed_names), sink.start_byte)
                    path_flow = _csharp_is_path_sink(current, sink, path_tainted)
                    xss_flow = _csharp_is_xss_sink(current, sink, html_tainted)
                    if not sql_flow and not ssrf_flow and not command_flow and not path_flow and not xss_flow:
                        continue
                    line = sink.start_point[0] + 1
                    rule_id = (
                        "csharp-graph-cross-file-ssrf" if ssrf_flow else
                        "csharp-graph-cross-file-command-injection" if command_flow else
                        "csharp-graph-cross-file-path-traversal" if path_flow else
                        "csharp-graph-cross-file-reflected-xss" if xss_flow else
                        "csharp-graph-cross-file-sql-injection"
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
                            if path_flow else "Request input may reach raw HTML output through a resolved cross-file call path"
                            if xss_flow else "Request input may reach dynamic SQL through a resolved cross-file call path"
                        ),
                        "severity": "info", "type": "vulnerability", "category": "security",
                        "cwe": ["CWE-918" if ssrf_flow else "CWE-78" if command_flow else "CWE-22" if path_flow else "CWE-79" if xss_flow else "CWE-89"],
                        "confidence": "LOW", "hint": True, "evidence_type": "internal_graph_taint_candidate",
                        "request_input_flow": True, "path": current.path, "line": line,
                        "message": (
                            "Request-derived C# input reaches an outbound HTTP URL through Aletheore's resolved cross-file call graph; validate the destination against an explicit allowlist."
                            if ssrf_flow else "Request-derived C# input reaches shell execution through Aletheore's resolved cross-file call graph; avoid shell interpreters or strictly validate command arguments."
                            if command_flow else "Request-derived C# input reaches a filesystem operation through Aletheore's resolved cross-file call graph; constrain it to an approved base directory."
                            if path_flow else "Request-derived C# input reaches raw HTML output through Aletheore's resolved cross-file call graph; preserve Razor encoding or encode for HTML before writing."
                            if xss_flow else "Request-derived C# input reaches dynamic SQL through Aletheore's resolved cross-file call graph; use query parameters."
                        ),
                        "flow_source": {"file": root.path, "line": source_line}, "flow_hops": list(hops),
                    })
            for edge in outgoing.get(current.key, ()):
                target = unique.get((edge.callee_file, edge.callee))
                if target is None or target.line != edge.callee_line:
                    continue
                call = _csharp_edge_call(current, edge)
                if call is None:
                    continue
                args = _csharp_arguments(call)
                tainted = _csharp_tainted_names_at(current, set(seed_names), call.start_byte)
                html_tainted = _csharp_html_tainted_names_at(
                    current, set(html_seed_names), call.start_byte, html_sanitized_calls,
                )
                transferred = {
                    parameter for index, parameter in enumerate(target.parameters)
                    if index < len(args) and not _csharp_is_sanitized(args[index], current.source)
                    and (_csharp_is_source(args[index], current.source) or _contains_identifier(args[index], current.source, tainted))
                }
                html_transferred = {
                    parameter for index, parameter in enumerate(target.parameters)
                    if index < len(args) and not _csharp_is_html_sanitized(args[index], current.source)
                    and not (
                        _csharp_argument_expression(args[index]).type == "invocation_expression"
                        and _csharp_argument_expression(args[index]).start_byte in html_sanitized_calls
                    )
                    and (_csharp_is_source(args[index], current.source) or _contains_identifier(args[index], current.source, html_tainted))
                }
                if transferred:
                    pending.append((target, frozenset(transferred), frozenset(html_transferred), (*hops, {"file": current.path, "line": edge.line, "callee": edge.callee})))
        if len(states_seen) >= _MAX_FLOW_STATES:
            skipped.append({"reason": f"C# graph-taint pass reached its {_MAX_FLOW_STATES}-state limit"})
            break
    return findings, skipped
