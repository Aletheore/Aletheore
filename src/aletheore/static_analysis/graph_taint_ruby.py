"""Bounded Aletheore-native Ruby cross-file SQL candidates."""

from __future__ import annotations

import re
from pathlib import Path

from tree_sitter import Parser

from aletheore.call_edges.model import CallEdge, CallGraph
from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import RUBY_LANGUAGE, _iter_source_files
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

_RUBY_FUNCTIONS = {"method", "singleton_method"}
_RUBY_SQL_SINKS = {"execute", "exec_query", "exec_insert", "exec_update", "exec_delete", "select_all", "find_by_sql"}
_RUBY_HTTP_METHODS = {"get", "post", "get_response"}


def _ruby_name(node, source: bytes) -> str:
    name = node.child_by_field_name("name") or node.child_by_field_name("method")
    return _text(source, name) if name is not None else ""


def _ruby_qualified_name(node, source: bytes) -> str:
    method = _ruby_name(node, source)
    current = node.parent
    while current is not None:
        if current.type in {"class", "module"}:
            name = current.child_by_field_name("name")
            if name is not None:
                return f"{_text(source, name).replace('::', '.')}.{method}"
        current = current.parent
    return method


def _ruby_parameters(node, source: bytes) -> tuple[str, ...]:
    params = node.child_by_field_name("parameters")
    if params is None:
        return ()
    return tuple(
        _text(source, item).lstrip("*")
        for item in _walk(params)
        if item.type == "identifier" and item.parent is not None
        and item.parent.type in {"method_parameters", "optional_parameter", "keyword_parameter", "splat_parameter", "hash_splat_parameter", "block_parameter"}
    )


def _ruby_functions(repo_path: Path):
    indexed: dict[tuple[str, str], list[_Function]] = {}
    skipped: list[dict] = []
    parser = Parser(RUBY_LANGUAGE)
    files_seen = 0
    for path in _iter_source_files(repo_path):
        if path.suffix != ".rb":
            continue
        files_seen += 1
        relative = path.relative_to(repo_path).as_posix()
        if files_seen > _MAX_PYTHON_FILES:
            skipped.append({"reason": f"Ruby graph-taint pass reached its {_MAX_PYTHON_FILES}-file limit"})
            break
        source = read_bytes_or_none(path)
        if source is None:
            skipped.append({"path": relative, "reason": "Ruby file was unreadable"})
            continue
        tree = parser.parse(source)
        if tree.root_node.has_error:
            skipped.append({"path": relative, "reason": "Ruby file did not parse cleanly for graph-taint analysis"})
            continue
        if sum(1 for _ in _walk(tree.root_node)) > _MAX_AST_NODES_PER_FILE:
            skipped.append({"path": relative, "reason": f"Ruby AST exceeded its {_MAX_AST_NODES_PER_FILE}-node graph-taint limit"})
            continue
        for node in _walk(tree.root_node):
            if node.type not in _RUBY_FUNCTIONS:
                continue
            body = node.child_by_field_name("body")
            scoped = tuple(_walk(body)) if body is not None else ()
            fn = _Function(
                relative, _ruby_qualified_name(node, source), node.start_point[0] + 1,
                node, source, _ruby_parameters(node, source),
                tuple(sorted((item for item in scoped if item.type in {"assignment", "operator_assignment"}), key=lambda item: item.start_byte)),
                tuple(sorted((item for item in scoped if item.type == "call"), key=lambda item: item.start_byte)),
            )
            indexed.setdefault(fn.key, []).append(fn)
    return indexed, skipped


def _ruby_is_source(node, source: bytes) -> bool:
    return request_source_text("ruby", _text(source, node))


def _ruby_call_name(call, source: bytes) -> str:
    method = call.child_by_field_name("method")
    return _text(source, method).lstrip(":") if method is not None else ""


def _ruby_arguments(call):
    arguments = call.child_by_field_name("arguments")
    return list(arguments.named_children) if arguments is not None else []


def _ruby_is_ssrf_sink(function: _Function, call, tainted: set[str]) -> bool:
    method = _ruby_call_name(call, function.source).casefold()
    receiver = _text(function.source, call.child_by_field_name("receiver")).casefold()
    if method == "open" and receiver.endswith("uri"):
        url_index = 0
    elif method in _RUBY_HTTP_METHODS and "net::http" in receiver:
        url_index = 0
    else:
        return False
    args = _ruby_arguments(call)
    return len(args) > url_index and (
        _ruby_is_source(args[url_index], function.source) or _contains_identifier(args[url_index], function.source, tainted)
    )


def _ruby_is_command_sink(function: _Function, call, tainted: set[str]) -> bool:
    method = _ruby_call_name(call, function.source).casefold()
    receiver = _text(function.source, call.child_by_field_name("receiver")).casefold()
    args = _ruby_arguments(call)
    if method in {"system", "exec"} and receiver not in {"", "kernel", "::kernel"}:
        return False
    if method == "popen" and receiver not in {"io", "::io"}:
        return False
    if method not in {"system", "exec", "popen"} or not args:
        return False
    command = args[0]
    if not (_ruby_is_source(command, function.source) or _contains_identifier(command, function.source, tainted)):
        return False
    text = _text(function.source, command)
    text = re.sub(
        r"(?:Shellwords(?:::|\.)\s*)?(?:shell)?escape\s*\(\s*[A-Za-z_]\w*\s*\)|\b[A-Za-z_]\w*\.shellescape\b",
        "",
        text,
        flags=re.IGNORECASE,
    )
    return request_source_text("ruby", text) or any(
        re.search(rf"\b{re.escape(name)}\b", text) for name in tainted
    )


def _ruby_is_open_redirect_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _ruby_call_name(call, function.source).casefold() != "redirect_to":
        return False
    args = _ruby_arguments(call)
    return bool(args) and (
        _ruby_is_source(args[0], function.source) or _contains_identifier(args[0], function.source, tainted)
    )


def _ruby_is_template_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _ruby_call_name(call, function.source).casefold() not in {"new", "compile"}:
        return False
    receiver = call.child_by_field_name("receiver")
    qualified = _text(function.source, receiver).casefold() if receiver is not None else ""
    if qualified not in {"erb", "haml::engine"}:
        return False
    args = _ruby_arguments(call)
    return bool(args) and (
        _ruby_is_source(args[0], function.source)
        or _contains_identifier(args[0], function.source, tainted)
    )


def _ruby_tainted_names_at(function: _Function, seeds: set[str], before_byte: int | None = None) -> set[str]:
    names = set(seeds)
    for assignment in function.assignments:
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        if _ruby_is_source(right, function.source) or _contains_identifier(right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _ruby_is_html_sanitized(node, source: bytes) -> bool:
    if node.type != "call":
        return False
    receiver = node.child_by_field_name("receiver")
    qualified = _text(source, receiver) + "." if receiver is not None else ""
    return is_html_sanitizer("ruby", qualified + _ruby_call_name(node, source))


def _ruby_html_tainted_names_at(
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
        if _ruby_is_html_sanitized(right, function.source) or (
            right.type == "call" and right.start_byte in sanitized_call_bytes
        ):
            names.discard(name)
        elif _ruby_is_source(right, function.source) or _contains_identifier(right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _ruby_html_sanitized_return_parameters(function: _Function) -> frozenset[str]:
    body = function.node.child_by_field_name("body")
    if body is None:
        return frozenset()
    returns = [node for node in _walk(body) if node.type == "return"]
    values = []
    for statement in returns:
        if len(statement.named_children) != 1:
            return frozenset()
        values.append(statement.named_children[0])
    if body.named_children:
        tail = body.named_children[-1]
        if tail.type != "return":
            values.append(tail)
    if not values:
        return frozenset()
    parameters = set()
    for value in values:
        if not _ruby_is_html_sanitized(value, function.source):
            return frozenset()
        arguments = _ruby_arguments(value)
        if len(arguments) != 1 or arguments[0].type != "identifier":
            return frozenset()
        parameter = _text(function.source, arguments[0])
        if parameter not in function.parameters:
            return frozenset()
        parameters.add(parameter)
    return frozenset(parameters) if len(parameters) == 1 else frozenset()


def _ruby_is_xss_sink(function: _Function, call, tainted: set[str]) -> bool:
    method = _ruby_call_name(call, function.source).casefold()
    receiver = call.child_by_field_name("receiver")
    args = _ruby_arguments(call)
    if method == "html_safe" and receiver is not None:
        return not _ruby_is_html_sanitized(receiver, function.source) and (
            _ruby_is_source(receiver, function.source) or _contains_identifier(receiver, function.source, tainted)
        )
    if method == "raw" and receiver is None and args:
        value = args[0]
        return not _ruby_is_html_sanitized(value, function.source) and (
            _ruby_is_source(value, function.source) or _contains_identifier(value, function.source, tainted)
        )
    return False


def _ruby_path_tainted_names_at(function: _Function, seeds: set[str], before_byte: int) -> set[str]:
    names = set(seeds)
    for assignment in function.assignments:
        if assignment.start_byte >= before_byte:
            break
        left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        if right.type == "call" and is_path_sanitizer("ruby", _ruby_call_name(right, function.source)):
            names.discard(name)
        elif _ruby_is_source(right, function.source) or _contains_identifier(right, function.source, names):
            names.add(name)
        else:
            names.discard(name)
    return names


def _ruby_is_path_sink(function: _Function, call, tainted: set[str]) -> bool:
    method = _ruby_call_name(call, function.source).casefold()
    receiver = _text(function.source, call.child_by_field_name("receiver")).casefold()
    if method not in {"read", "binread", "open", "write", "binwrite", "delete", "unlink", "chmod", "chown"}:
        return False
    if receiver not in {"file", "::file", "pathname"}:
        return False
    args = _ruby_arguments(call)
    if not args:
        return False
    path = args[0]
    if path.type == "call" and is_path_sanitizer("ruby", _ruby_call_name(path, function.source)):
        return False
    return _ruby_is_source(path, function.source) or _contains_identifier(path, function.source, tainted)


def _ruby_edge_call(function: _Function, edge: CallEdge):
    possible = []
    for call in function.calls:
        method = call.child_by_field_name("method")
        if method is None or method.start_point[0] + 1 != edge.line or _text(function.source, method) != edge.callee.rsplit(".", 1)[-1]:
            continue
        if edge.col and method.start_point[1] != edge.col:
            continue
        possible.append(call)
    return possible[0] if len(possible) == 1 else None


def _ruby_sanitized_html_calls(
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
        call = _ruby_edge_call(function, edge)
        if call is None:
            continue
        arguments = _ruby_arguments(call)
        if any(index < len(arguments) for index, parameter in enumerate(target.parameters) if parameter in summaries[target.key]):
            sanitized.add(call.start_byte)
    return frozenset(sanitized)


def _ruby_is_sql_sink(function: _Function, call, tainted: set[str]) -> bool:
    if _ruby_call_name(call, function.source).lower() not in _RUBY_SQL_SINKS:
        return False
    args = _ruby_arguments(call)
    if not args or not _contains_identifier(args[0], function.source, tainted):
        return False
    return any(node.type in {"string", "string_content", "interpolation"} and _SQL_LITERAL.search(_text(function.source, node)) for node in _walk(args[0]))


def find_ruby_graph_sql_candidates(repo_path: Path, call_graph: CallGraph | None, endpoints: list[dict]) -> tuple[list[dict], list[dict]]:
    if call_graph is None:
        return [], [{"reason": "Aletheore call graph is unavailable for Ruby graph-taint analysis"}]
    if "ruby" in set(getattr(call_graph, "failed_languages", ())):
        return [], [{"reason": "Aletheore Ruby call-graph extraction failed"}]
    edges = trusted_call_edges(call_graph)
    if len(edges) > _MAX_CALL_EDGES:
        return [], [{"reason": f"Ruby graph-taint pass exceeded its {_MAX_CALL_EDGES}-edge limit"}]
    functions, skipped = _ruby_functions(repo_path)
    unique = {key: values[0] for key, values in functions.items() if len(values) == 1}
    html_return_summaries = {
        key: summary
        for key, function in unique.items()
        if (summary := _ruby_html_sanitized_return_parameters(function))
    }
    outgoing: dict[tuple[str, str], list[CallEdge]] = {}
    for edge in edges:
        outgoing.setdefault((edge.caller_file, edge.caller), []).append(edge)
    findings: list[dict] = []
    seen = set()
    states_seen = set()
    for root in _route_functions(functions, endpoints):
        body = root.node.child_by_field_name("body")
        sources = [node for node in _walk(body) if node.type in {"call", "element_reference", "identifier", "call_with_block"} and _ruby_is_source(node, root.source)] if body is not None else []
        route_params = _route_parameter_names(root, endpoints)
        if not sources and not route_params:
            continue
        source_line = min((node.start_point[0] + 1 for node in sources), default=root.line)
        pending: list[tuple[_Function, frozenset[str], frozenset[str], tuple[dict, ...]]] = [
            (root, frozenset(route_params), frozenset(route_params), ())
        ]
        while pending and len(states_seen) < _MAX_FLOW_STATES:
            current, seed_names, html_seed_names, hops = pending.pop()
            html_sanitized_calls = _ruby_sanitized_html_calls(
                current, outgoing, unique, html_return_summaries,
            )
            state = (current.key, seed_names, html_seed_names, root.path, source_line)
            if state in states_seen:
                continue
            states_seen.add(state)
            if current.path != root.path or any(hop["file"] != root.path for hop in hops):
                for sink in current.calls:
                    tainted = _ruby_tainted_names_at(current, set(seed_names), sink.start_byte)
                    html_tainted = _ruby_html_tainted_names_at(
                        current, set(html_seed_names), sink.start_byte, html_sanitized_calls,
                    )
                    sql_flow = _ruby_is_sql_sink(current, sink, tainted)
                    ssrf_flow = _ruby_is_ssrf_sink(current, sink, tainted)
                    command_flow = _ruby_is_command_sink(current, sink, tainted)
                    path_tainted = _ruby_path_tainted_names_at(current, set(seed_names), sink.start_byte)
                    path_flow = _ruby_is_path_sink(current, sink, path_tainted)
                    xss_flow = _ruby_is_xss_sink(current, sink, html_tainted)
                    redirect_flow = _ruby_is_open_redirect_sink(current, sink, tainted)
                    template_flow = _ruby_is_template_sink(current, sink, tainted)
                    if not sql_flow and not ssrf_flow and not command_flow and not path_flow and not xss_flow and not redirect_flow and not template_flow:
                        continue
                    line = sink.start_point[0] + 1
                    rule_id = (
                        "ruby-graph-cross-file-ssrf" if ssrf_flow else
                        "ruby-graph-cross-file-command-injection" if command_flow else
                        "ruby-graph-cross-file-path-traversal" if path_flow else
                        "ruby-graph-cross-file-reflected-xss" if xss_flow else
                        "ruby-graph-cross-file-open-redirect" if redirect_flow else
                        "ruby-graph-cross-file-template-injection" if template_flow else
                        "ruby-graph-cross-file-sql-injection"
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
                            if xss_flow else "Request input may reach an HTTP redirect destination through a resolved cross-file call path"
                            if redirect_flow else "Request input may reach dynamic template source through a resolved cross-file call path"
                            if template_flow else "Request input may reach dynamic SQL through a resolved cross-file call path"
                        ),
                        "severity": "info", "type": "vulnerability", "category": "security",
                        "cwe": ["CWE-918" if ssrf_flow else "CWE-78" if command_flow else "CWE-22" if path_flow else "CWE-79" if xss_flow else "CWE-601" if redirect_flow else "CWE-1336" if template_flow else "CWE-89"],
                        "confidence": "LOW", "hint": True, "evidence_type": "internal_graph_taint_candidate",
                        "request_input_flow": True, "path": current.path, "line": line,
                        "message": (
                            "Request-derived Ruby input reaches an outbound HTTP URL through Aletheore's resolved cross-file call graph; validate the destination against an explicit allowlist."
                            if ssrf_flow else "Request-derived Ruby input reaches shell execution through Aletheore's resolved cross-file call graph; use Shellwords escaping or pass validated arguments separately."
                            if command_flow else "Request-derived Ruby input reaches a filesystem operation through Aletheore's resolved cross-file call graph; constrain it to an approved base directory."
                            if path_flow else "Request-derived Ruby input reaches html_safe or raw through Aletheore's resolved cross-file call graph; HTML-escape it before marking it safe."
                            if xss_flow else "Request-derived Ruby input reaches an HTTP redirect destination through Aletheore's resolved cross-file call graph; accept only local paths or validate against an explicit origin allowlist."
                            if redirect_flow else "Request-derived Ruby input reaches dynamic template source through Aletheore's resolved cross-file call graph; keep template source static and pass untrusted values as context data."
                            if template_flow else "Request-derived Ruby input reaches dynamic SQL through Aletheore's resolved cross-file call graph; bind values as query parameters."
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
                call = _ruby_edge_call(current, edge)
                if call is None:
                    continue
                args = _ruby_arguments(call)
                tainted = _ruby_tainted_names_at(current, set(seed_names), call.start_byte)
                html_tainted = _ruby_html_tainted_names_at(
                    current, set(html_seed_names), call.start_byte, html_sanitized_calls,
                )
                transferred = {
                    parameter for index, parameter in enumerate(target.parameters)
                    if index < len(args) and (_ruby_is_source(args[index], current.source) or _contains_identifier(args[index], current.source, tainted))
                }
                html_transferred = {
                    parameter for index, parameter in enumerate(target.parameters)
                    if index < len(args) and not _ruby_is_html_sanitized(args[index], current.source)
                    and not (args[index].type == "call" and args[index].start_byte in html_sanitized_calls)
                    and (_ruby_is_source(args[index], current.source) or _contains_identifier(args[index], current.source, html_tainted))
                }
                if transferred:
                    pending.append((target, frozenset(transferred), frozenset(html_transferred), (*hops, {"file": current.path, "line": edge.line, "callee": edge.callee})))
        if len(states_seen) >= _MAX_FLOW_STATES:
            skipped.append({"reason": f"Ruby graph-taint pass reached its {_MAX_FLOW_STATES}-state limit"})
            break
    return findings, skipped
