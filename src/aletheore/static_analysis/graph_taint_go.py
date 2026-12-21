"""Bounded Aletheore-native Go cross-file SQL candidates."""

from __future__ import annotations

from pathlib import Path

from tree_sitter import Parser

from aletheore.call_edges.model import CallEdge, CallGraph
from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import GO_LANGUAGE, _iter_source_files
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
from aletheore.static_analysis.graph_taint_models import (
    is_html_sanitizer, is_numeric_sanitizer, is_path_sanitizer, request_source_text,
)

_GO_FUNCTIONS = {"function_declaration", "method_declaration"}
_GO_SQL_SINKS = {"Query", "QueryContext", "QueryRow", "QueryRowContext", "Exec", "ExecContext", "Prepare", "PrepareContext", "Raw"}
_GO_HTTP_METHODS = {"Get", "Post", "PostForm"}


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
    parser = Parser(GO_LANGUAGE)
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
        if tree.root_node.has_error:
            skipped.append({"path": relative, "reason": "Go file did not parse cleanly for graph-taint analysis"})
            continue
        if sum(1 for _ in _walk(tree.root_node)) > _MAX_AST_NODES_PER_FILE:
            skipped.append({"path": relative, "reason": f"Go AST exceeded its {_MAX_AST_NODES_PER_FILE}-node graph-taint limit"})
            continue
        for node in _walk(tree.root_node):
            if node.type not in _GO_FUNCTIONS:
                continue
            body = node.child_by_field_name("body")
            scoped = tuple(_walk(body)) if body is not None else ()
            fn = _Function(
                relative, _go_function_name(node, source), node.start_point[0] + 1,
                node, source, _go_parameters(node, source),
                tuple(sorted((item for item in scoped if item.type in {"short_var_declaration", "assignment_statement"}), key=lambda item: item.start_byte)),
                tuple(sorted((item for item in scoped if item.type == "call_expression"), key=lambda item: item.start_byte)),
            )
            indexed.setdefault(fn.key, []).append(fn)
    return indexed, skipped


def _go_is_source(node, source: bytes) -> bool:
    return request_source_text("go", _text(source, node))


def _go_is_sanitized(node, source: bytes) -> bool:
    if node.type != "call_expression":
        return False
    function = node.child_by_field_name("function")
    return is_numeric_sanitizer("go", _text(source, function).rsplit(".", 1)[-1])


def _go_is_html_sanitized(node, source: bytes) -> bool:
    if node.type != "call_expression":
        return False
    function = node.child_by_field_name("function")
    return is_html_sanitizer("go", _text(source, function))


def _go_tainted_names_at(function: _Function, seeds: set[str], before_byte: int | None = None) -> set[str]:
    names = set(seeds)
    for assignment in function.assignments:
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        left = assignment.child_by_field_name("left")
        right = assignment.child_by_field_name("right")
        if left is None or right is None:
            continue
        lhs = list(left.named_children) if left.type == "expression_list" else [left]
        rhs = list(right.named_children) if right.type == "expression_list" else [right]
        for index, target in enumerate(lhs):
            if target.type != "identifier" or _text(function.source, target) == "_":
                continue
            name = _text(function.source, target)
            value = rhs[index] if index < len(rhs) else None
            if value is None:
                continue
            if _go_is_sanitized(value, function.source):
                names.discard(name)
            elif _go_is_source(value, function.source) or _contains_identifier(value, function.source, names):
                names.add(name)
            else:
                names.discard(name)
    return names


def _go_html_tainted_names_at(
    function: _Function,
    seeds: set[str],
    before_byte: int | None = None,
    sanitized_call_bytes: frozenset[int] = frozenset(),
) -> set[str]:
    names = set(seeds)
    for assignment in function.assignments:
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        left = assignment.child_by_field_name("left")
        right = assignment.child_by_field_name("right")
        if left is None or right is None:
            continue
        lhs = list(left.named_children) if left.type == "expression_list" else [left]
        rhs = list(right.named_children) if right.type == "expression_list" else [right]
        for index, target in enumerate(lhs):
            if target.type != "identifier" or _text(function.source, target) == "_":
                continue
            value = rhs[index] if index < len(rhs) else None
            if value is None:
                continue
            name = _text(function.source, target)
            if _go_is_html_sanitized(value, function.source) or (
                value.type == "call_expression" and value.start_byte in sanitized_call_bytes
            ):
                names.discard(name)
            elif _go_is_source(value, function.source) or _contains_identifier(value, function.source, names):
                names.add(name)
            else:
                names.discard(name)
    return names


def _walk_go_scope(node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        if current is not node and current.type in {"function_literal", "function_declaration", "method_declaration"}:
            continue
        stack.extend(reversed(current.named_children))


def _go_html_sanitized_return_parameters(function: _Function) -> frozenset[str]:
    body = function.node.child_by_field_name("body")
    if body is None:
        return frozenset()
    returns = [node for node in _walk_go_scope(body) if node.type == "return_statement"]
    if not returns:
        return frozenset()
    parameters = set()
    for statement in returns:
        values = list(statement.named_children)
        if len(values) == 1 and values[0].type == "expression_list":
            values = list(values[0].named_children)
        if len(values) != 1:
            return frozenset()
        value = values[0]
        if not _go_is_html_sanitized(value, function.source):
            return frozenset()
        arguments = _go_arguments(value)
        if len(arguments) != 1 or arguments[0].type != "identifier":
            return frozenset()
        parameter = _text(function.source, arguments[0])
        if parameter not in function.parameters:
            return frozenset()
        parameters.add(parameter)
    return frozenset(parameters) if len(parameters) == 1 else frozenset()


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


def _go_path_tainted_names_at(function: _Function, seeds: set[str], before_byte: int) -> set[str]:
    names = set(seeds)
    for assignment in function.assignments:
        if assignment.start_byte >= before_byte:
            break
        left = assignment.child_by_field_name("left")
        right = assignment.child_by_field_name("right")
        if left is None or right is None:
            continue
        lhs = list(left.named_children) if left.type == "expression_list" else [left]
        rhs = list(right.named_children) if right.type == "expression_list" else [right]
        for index, target in enumerate(lhs):
            if target.type != "identifier" or _text(function.source, target) == "_":
                continue
            value = rhs[index] if index < len(rhs) else None
            if value is None:
                continue
            name = _text(function.source, target)
            if value.type == "call_expression" and is_path_sanitizer(
                "go", _go_call_name(value, function.source),
            ):
                names.discard(name)
            elif _go_is_source(value, function.source) or _contains_identifier(value, function.source, names):
                names.add(name)
            else:
                names.discard(name)
    return names


def _go_is_path_sink(function: _Function, call, tainted: set[str]) -> bool:
    qualified = _text(function.source, call.child_by_field_name("function"))
    if qualified not in {
        "os.Open", "os.OpenFile", "os.ReadFile", "ioutil.ReadFile", "ioutil.WriteFile",
        "os.Create", "os.Mkdir", "os.MkdirAll", "os.Remove", "os.RemoveAll",
        "os.Stat", "os.Lstat", "os.Chmod", "os.Chown",
    }:
        return False
    args = _go_arguments(call)
    if not args:
        return False
    path = args[0]
    if path.type == "call_expression" and is_path_sanitizer("go", _go_call_name(path, function.source)):
        return False
    return _go_is_source(path, function.source) or _contains_identifier(path, function.source, tainted)


def _go_call_name(call, source: bytes) -> str:
    function = call.child_by_field_name("function")
    return _text(source, function).rsplit(".", 1)[-1]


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


def _go_sanitized_html_calls(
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
        call = _go_edge_call(function, edge)
        if call is None:
            continue
        arguments = _go_arguments(call)
        if any(index < len(arguments) for index, parameter in enumerate(target.parameters) if parameter in returned):
            sanitized.add(call.start_byte)
    return frozenset(sanitized)


def _go_arguments(call):
    arguments = call.child_by_field_name("arguments")
    return list(arguments.named_children) if arguments is not None else []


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


def find_go_graph_sql_candidates(repo_path: Path, call_graph: CallGraph | None, endpoints: list[dict]) -> tuple[list[dict], list[dict]]:
    if call_graph is None:
        return [], [{"reason": "Aletheore call graph is unavailable for Go graph-taint analysis"}]
    if "go" in set(getattr(call_graph, "failed_languages", ())):
        return [], [{"reason": "Aletheore Go call-graph extraction failed"}]
    edges = [edge for edge in call_graph.edges if edge.confidence == "resolved"]
    if len(edges) > _MAX_CALL_EDGES:
        return [], [{"reason": f"Go graph-taint pass exceeded its {_MAX_CALL_EDGES}-edge limit"}]
    functions, skipped = _go_functions(repo_path)
    unique = {key: values[0] for key, values in functions.items() if len(values) == 1}
    html_return_summaries = {
        key: summary
        for key, function in unique.items()
        if (summary := _go_html_sanitized_return_parameters(function))
    }
    outgoing: dict[tuple[str, str], list[CallEdge]] = {}
    for edge in edges:
        outgoing.setdefault((edge.caller_file, edge.caller), []).append(edge)
    findings: list[dict] = []
    seen = set()
    states_seen = set()
    for root in _route_functions(functions, endpoints):
        body = root.node.child_by_field_name("body")
        sources = [node for node in _walk(body) if node.type in {"call_expression", "selector_expression", "index_expression"} and _go_is_source(node, root.source)] if body is not None else []
        route_params = _route_parameter_names(root, endpoints)
        if not sources and not route_params:
            continue
        source_line = min((node.start_point[0] + 1 for node in sources), default=root.line)
        pending: list[tuple[_Function, frozenset[str], frozenset[str], tuple[dict, ...]]] = [
            (root, frozenset(route_params), frozenset(route_params), ())
        ]
        while pending and len(states_seen) < _MAX_FLOW_STATES:
            current, seed_names, html_seed_names, hops = pending.pop()
            html_sanitized_calls = _go_sanitized_html_calls(
                current, outgoing, unique, html_return_summaries,
            )
            state = (current.key, seed_names, html_seed_names, root.path, source_line)
            if state in states_seen:
                continue
            states_seen.add(state)
            if current.path != root.path or any(hop["file"] != root.path for hop in hops):
                for sink in current.calls:
                    tainted = _go_tainted_names_at(current, set(seed_names), sink.start_byte)
                    html_tainted = _go_html_tainted_names_at(
                        current, set(html_seed_names), sink.start_byte, html_sanitized_calls,
                    )
                    sql_flow = _go_is_sql_sink(current, sink, tainted)
                    ssrf_flow = _go_is_ssrf_sink(current, sink, tainted)
                    command_flow = _go_is_command_sink(current, sink, tainted)
                    path_tainted = _go_path_tainted_names_at(current, set(seed_names), sink.start_byte)
                    path_flow = _go_is_path_sink(current, sink, path_tainted)
                    xss_flow = _go_is_xss_sink(current, sink, html_tainted)
                    redirect_flow = _go_is_open_redirect_sink(current, sink, tainted)
                    if not sql_flow and not ssrf_flow and not command_flow and not path_flow and not xss_flow and not redirect_flow:
                        continue
                    line = sink.start_point[0] + 1
                    rule_id = (
                        "go-graph-cross-file-ssrf" if ssrf_flow else
                        "go-graph-cross-file-command-injection" if command_flow else
                        "go-graph-cross-file-path-traversal" if path_flow else
                        "go-graph-cross-file-reflected-xss" if xss_flow else
                        "go-graph-cross-file-open-redirect" if redirect_flow else
                        "go-graph-cross-file-sql-injection"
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
                            if path_flow else "Request input may reach Go's raw HTML type through a resolved cross-file call path"
                            if xss_flow else "Request input may reach a redirect destination through a resolved cross-file call path"
                            if redirect_flow else "Request input may reach dynamic SQL through a resolved cross-file call path"
                        ),
                        "severity": "info", "type": "vulnerability", "category": "security",
                        "cwe": ["CWE-918" if ssrf_flow else "CWE-78" if command_flow else "CWE-22" if path_flow else "CWE-79" if xss_flow else "CWE-601" if redirect_flow else "CWE-89"],
                        "confidence": "LOW", "hint": True, "evidence_type": "internal_graph_taint_candidate",
                        "request_input_flow": True, "path": current.path, "line": line,
                        "message": (
                            "Request-derived Go input reaches an outbound HTTP URL through Aletheore's resolved cross-file call graph; validate the destination against an explicit allowlist."
                            if ssrf_flow else "Request-derived Go input reaches shell execution through Aletheore's resolved cross-file call graph; avoid shell interpreters or pass validated arguments separately."
                            if command_flow else "Request-derived Go input reaches a filesystem operation through Aletheore's resolved cross-file call graph; constrain it to an approved base directory."
                            if path_flow else "Request-derived Go input reaches template.HTML through Aletheore's resolved cross-file call graph; keep html/template autoescaping or escape input before marking it as trusted HTML."
                            if xss_flow else "Request-derived Go input reaches a redirect destination through Aletheore's resolved cross-file call graph; accept only local paths or validate against an explicit origin allowlist."
                            if redirect_flow else "Request-derived Go input reaches dynamic SQL through Aletheore's resolved cross-file call graph; bind values as query parameters."
                        ),
                        "flow_source": {"file": root.path, "line": source_line}, "flow_hops": list(hops),
                    })
            for edge in outgoing.get(current.key, ()):
                target = unique.get((edge.callee_file, edge.callee))
                if target is None or target.line != edge.callee_line:
                    continue
                call = _go_edge_call(current, edge)
                if call is None:
                    continue
                args = _go_arguments(call)
                tainted = _go_tainted_names_at(current, set(seed_names), call.start_byte)
                html_tainted = _go_html_tainted_names_at(
                    current, set(html_seed_names), call.start_byte, html_sanitized_calls,
                )
                transferred = {
                    parameter for index, parameter in enumerate(target.parameters)
                    if index < len(args) and not _go_is_sanitized(args[index], current.source)
                    and (_go_is_source(args[index], current.source) or _contains_identifier(args[index], current.source, tainted))
                }
                html_transferred = {
                    parameter for index, parameter in enumerate(target.parameters)
                    if index < len(args) and not _go_is_html_sanitized(args[index], current.source)
                    and not (args[index].type == "call_expression" and args[index].start_byte in html_sanitized_calls)
                    and (_go_is_source(args[index], current.source) or _contains_identifier(args[index], current.source, html_tainted))
                }
                if transferred:
                    pending.append((target, frozenset(transferred), frozenset(html_transferred), (*hops, {"file": current.path, "line": edge.line, "callee": edge.callee})))
        if len(states_seen) >= _MAX_FLOW_STATES:
            skipped.append({"reason": f"Go graph-taint pass reached its {_MAX_FLOW_STATES}-state limit"})
            break
    return findings, skipped
