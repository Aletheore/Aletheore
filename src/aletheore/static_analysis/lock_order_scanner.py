"""Find directly evidenced opposite lock acquisition orders across functions.

This deliberately emits review hints: it matches simple lock identifiers,
bounded local aliases, bounded helper-summary chains, and lexically overlapping
critical sections, without claiming arbitrary alias or path conditions.
"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

from tree_sitter import Parser

from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION, _iter_source_files

_MAX_FILES = 5_000
_MAX_FILE_BYTES = 2 * 1024 * 1024
_MAX_TOTAL_BYTES = 32 * 1024 * 1024
_MAX_FINDINGS = 200
_MAX_HELPER_SUMMARY_DEPTH = 4
_MAX_HELPER_SUMMARIES_PER_NAME = 32
_FUNCTION_NODES = {
    "function_definition", "function_declaration", "function_item", "method_declaration",
    "method", "arrow_function", "function_expression", "function", "constructor_declaration",
}
_BODY_NODES = {
    "function_body", "block_body", "body_statement", "compound_statement", "statement_block", "block",
}
_LAMBDA_NODES = {"lambda_expression", "lambda_literal", "lambda"}
_CALL_NODES = {
    "call", "call_expression", "method_invocation", "invocation_expression",
    "function_call_expression", "member_call_expression", "scoped_call_expression",
}
_ASSIGNMENT_NODES = {
    "assignment", "assignment_expression", "named_expression", "variable_declarator",
    "short_var_declaration", "init_declarator", "let_declaration",
    "property_declaration",
}
_CONTROL_FLOW_NODES = {
    "if_statement", "if_expression", "conditional_expression", "conditional",
    "switch_statement", "switch_expression", "match_expression", "match_statement",
    "case_statement", "case_expression", "for_statement", "for_in_statement",
    "while_statement", "do_statement", "try_statement", "catch_clause",
    "when_expression", "binary_expression", "boolean_operator",
    "logical_and_expression", "logical_or_expression", "and_expression", "or_expression",
}
_ACQUIRE = {"acquire", "acquirelock", "lock", "lockinterruptibly"}
_RELEASE = {"release", "releaselock", "unlock"}
_IDENTIFIER = re.compile(r"^[\w$]+(?:\s*(?:\.|->|::)\s*[\w$]+)*$", re.UNICODE)


def _text(node, source: bytes) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace").strip()


def _lock_path(value: str) -> str | None:
    value = value.strip().strip("`()[]{}")
    value = value.lstrip("&*").strip()
    if not _IDENTIFIER.fullmatch(value):
        return None
    return re.sub(r"\s+", "", value)


def _first_expression(node):
    if node is None:
        return None
    if node.type in {"expression_list", "variable_declaration_list"}:
        children = node.named_children
        return children[0] if len(children) == 1 else None
    return node


def _binding_name(node, source: bytes) -> str | None:
    """Return a simple local variable name, ignoring pointer/type wrappers."""
    if node is None:
        return None
    if node.type in {"identifier", "field_identifier", "simple_identifier", "variable_name"}:
        return _text(node, source)
    # C/C++ declarators wrap the identifier in pointer/reference nodes.
    identifiers = [
        child for child in node.named_children
        if child.type in {"identifier", "field_identifier", "simple_identifier"}
    ]
    if len(identifiers) == 1:
        return _text(identifiers[0], source)
    return None


def _assignment_parts(node):
    if node.type not in _ASSIGNMENT_NODES:
        return None
    left = node.child_by_field_name("left")
    right = node.child_by_field_name("right")
    if node.type in {"variable_declarator", "named_expression"}:
        left = node.child_by_field_name("name") or left
        right = node.child_by_field_name("value") or right
    elif node.type == "init_declarator":
        left = node.child_by_field_name("declarator")
        right = node.child_by_field_name("value")
    elif node.type == "let_declaration":
        left = node.child_by_field_name("pattern")
        right = node.child_by_field_name("value")
    elif node.type == "property_declaration":
        left = node.child_by_field_name("name")
        right = node.child_by_field_name("value")
        if left is None or right is None:
            children = node.named_children
            left = left or (children[0] if len(children) > 1 else None)
            right = right or (children[-1] if len(children) > 1 else None)
    if right is None and node.type == "variable_declarator":
        children = node.named_children
        right = children[-1] if len(children) > 1 else None
    return _first_expression(left), _first_expression(right)


def _assignment_binding_name(node, source: bytes) -> str | None:
    parts = _assignment_parts(node)
    return _binding_name(parts[0], source) if parts else None


def _alias_assignment(node, source: bytes) -> tuple[str, str] | None:
    parts = _assignment_parts(node)
    if parts is None:
        return None
    left, right = parts
    name = _binding_name(left, source)
    value = _lock_path(_text(right, source)) if right is not None else None
    if name and value:
        return name, value
    return None


def _conditional_alias_name(node, body, source: bytes) -> str | None:
    """Return a written binding below control flow, where lexical order is unsafe."""
    name = _assignment_binding_name(node, source)
    if name is None:
        return None
    parent = node.parent
    while parent is not None and parent is not body:
        if parent.type in _CONTROL_FLOW_NODES:
            return name
        parent = parent.parent
    return None


def _body_alias_assignments(body, source: bytes) -> list[tuple[int, str, str | None]]:
    assignments = []
    stack = [body]
    while stack:
        node = stack.pop()
        if node is not body and node.type in _FUNCTION_NODES:
            continue
        alias = _alias_assignment(node, source)
        binding_name = _assignment_binding_name(node, source)
        conditional_name = _conditional_alias_name(node, body, source)
        if conditional_name:
            # Forget any prior identity after this conditional write. Applying
            # the branch-local value globally would invent a lock identity.
            assignments.append((node.start_byte, conditional_name, None))
        elif alias:
            assignments.append((node.start_byte, *alias))
        elif binding_name:
            assignments.append((node.start_byte, binding_name, None))
        stack.extend(reversed(node.named_children))
    return sorted(assignments)


def _resolve_alias(value: str, aliases: dict[str, str]) -> str:
    return aliases.get(value, value)


def _instantiated_helper_edges(
    body,
    source: bytes,
    summaries: dict[str, list[tuple[tuple[str, ...], set[tuple[str, str]]]]],
) -> set[tuple[str, str]]:
    """Instantiate bounded callee lock summaries in one function body."""
    calls = []
    stack = [body]
    while stack:
        node = stack.pop()
        if node is not body and node.type in _FUNCTION_NODES:
            continue
        if node.type in _CALL_NODES:
            calls.append(node)
        stack.extend(reversed(node.named_children))

    aliases: dict[str, str] = {}
    assignments = _body_alias_assignments(body, source)
    assignment_index = 0
    edges: set[tuple[str, str]] = set()
    for node in sorted(calls, key=lambda call_node: call_node.start_byte):
        while assignment_index < len(assignments) and assignments[assignment_index][0] < node.start_byte:
            _position, alias_name, target = assignments[assignment_index]
            if target is None:
                aliases.pop(alias_name, None)
            elif alias_name != target:
                aliases[alias_name] = _resolve_alias(target, aliases)
            else:
                aliases.pop(alias_name, None)
            assignment_index += 1
        call = _call_name_and_arguments(node, source)
        if not call:
            continue
        callee, arguments = call
        for params, helper_edges in summaries.get(callee, []):
            if len(arguments) != len(params):
                continue
            actuals = {}
            for parameter, argument in zip(params, arguments):
                actual = _lock_path(argument)
                actuals[parameter] = _resolve_alias(actual, aliases) if actual else None
            for left, right in helper_edges:
                actual_left = actuals.get(left, left)
                actual_right = actuals.get(right, right)
                if actual_left is None or actual_right is None or actual_left == actual_right:
                    continue
                edges.add((actual_left, actual_right))
    return edges


def _body(function):
    body = function.child_by_field_name("body")
    if body is None:
        body = next((child for child in function.named_children if child.type in _BODY_NODES), None)
    return body


def _function_name(function, source: bytes) -> str:
    name = function.child_by_field_name("name")
    if name is not None:
        return _text(name, source)
    declarator = function.child_by_field_name("declarator")
    if declarator is not None:
        nested = declarator.child_by_field_name("declarator")
        if nested is not None:
            return _text(nested, source)
    return _text(declarator, source) if declarator is not None else "<anonymous>"


def _function_parameters(function, source: bytes) -> tuple[str, ...]:
    parameters = function.child_by_field_name("parameters")
    if parameters is None:
        parameters = next(
            (child for child in function.named_children if child.type in {
                "parameters", "formal_parameters", "parameter_list",
                "function_value_parameters", "method_parameters",
            }),
            None,
        )
    if parameters is None:
        stack = list(reversed(function.named_children))
        while stack:
            candidate = stack.pop()
            if candidate.type in {
                "parameters", "formal_parameters", "parameter_list",
                "function_value_parameters", "method_parameters",
            }:
                parameters = candidate
                break
            stack.extend(reversed(candidate.named_children))
    if parameters is None and function.type in {"function_declaration", "function_definition"}:
        parameters = [child for child in function.named_children if child.type in {"parameter", "function_parameter"}]
    children = parameters if isinstance(parameters, list) else (parameters.named_children if parameters else [])
    names: list[str] = []
    for parameter in children:
        name = (
            parameter.child_by_field_name("name")
            or parameter.child_by_field_name("pattern")
            or parameter.child_by_field_name("declarator")
        )
        if name is None:
            if parameter.type == "parameter" and parameter.named_children:
                name = _binding_name(parameter.named_children[0], source)
            else:
                name = _binding_name(parameter, source)
        else:
            name = _binding_name(name, source)
        if name:
            names.append(name)
    return tuple(names)


def _call_name_and_arguments(node, source: bytes) -> tuple[str, list[str]] | None:
    callee = (
        node.child_by_field_name("function")
        or node.child_by_field_name("name")
        or node.child_by_field_name("method")
    )
    arguments = node.child_by_field_name("arguments")
    if callee is None:
        match = re.match(r"\s*([\w$]+)\s*\(", _text(node, source))
        name = match.group(1) if match else None
    else:
        name = _lock_path(_text(callee, source))
    if name is None or "." in name or "->" in name or "::" in name:
        return None
    if arguments is None:
        argument_nodes = {"argument_list", "arguments", "value_arguments"}
        stack = list(reversed(node.named_children))
        while stack:
            candidate = stack.pop()
            if candidate.type in argument_nodes:
                arguments = candidate
                break
            stack.extend(reversed(candidate.named_children))
    if arguments is None:
        return None
    actuals = []
    for argument in arguments.named_children:
        value = argument.child_by_field_name("value") or argument
        actuals.append(_text(value, source))
    return name, actuals


def _call_lock_event(node, source: bytes) -> tuple[str, bool] | None:
    value = _text(node, source)
    # C and PHP use named lock functions, while most languages use methods.
    named = re.match(r"(?P<callee>pthread_mutex_(?:lock|unlock))\s*\(\s*(?P<lock>[^,\s)]+)", value)
    if named:
        lock = _lock_path(named.group("lock"))
        if lock:
            return lock, named.group("callee").endswith("_lock")
    named = re.match(r"flock\s*\(\s*(?P<lock>[^,\s)]+)\s*,\s*LOCK_(?P<mode>EX|UN)\s*\)", value)
    if named:
        lock = _lock_path(named.group("lock"))
        if lock:
            return lock, named.group("mode") == "EX"

    match = re.match(r"(?P<receiver>[\w$]+(?:\s*(?:\.|->|::)\s*[\w$]+)*)\s*\.\s*(?P<method>\w+)\s*\(", value)
    if not match:
        return None
    method = match.group("method").lower()
    if method not in _ACQUIRE | _RELEASE:
        return None
    receiver = _lock_path(match.group("receiver"))
    if receiver is None:
        return None
    return receiver, method in _ACQUIRE


def _critical_scope(node, source: bytes) -> tuple[str, list[str]] | None:
    """Return lock name and nested body for structured critical sections."""
    if node.type in {"with_statement", "synchronized_statement", "lock_statement"}:
        expression = node.child_by_field_name("condition") or node.child_by_field_name("value")
        body = node.child_by_field_name("body")
        if expression is None:
            # Python's with_clause has no named field on some grammar versions.
            expression = next((
                child for child in node.named_children
                if child.type in {"with_clause", "parenthesized_expression", "identifier", "field_identifier"}
            ), None)
        if body is None:
            body = next((child for child in reversed(node.named_children) if child.type in _BODY_NODES), None)
        if expression is not None and body is not None:
            raw = _text(expression, source)
            if node.type == "with_statement":
                names = [_lock_path(part) for part in re.split(r",\s*", raw.removeprefix("with ").rstrip(":"))]
                names = [name for name in names if name]
                if names:
                    return names[0], names
            name = _lock_path(raw.removeprefix("synchronized").strip())
            if name:
                return name, [name]

    if node.type in _CALL_NODES:
        value = _text(node, source)
        match = re.match(r"(?P<lock>[\w$]+(?:\s*(?:\.|->|::)\s*[\w$]+)*)\s*\.\s*synchronize\s*\{", value)
        if match:
            name = _lock_path(match.group("lock"))
            if name:
                return name, [name]
        # Kotlin's synchronized(lock) { ... } is represented as nested calls.
        if re.match(r"synchronized\s*\(", value):
            match = re.match(r"synchronized\s*\(\s*([^)]*)\s*\)", value)
            name = _lock_path(match.group(1)) if match else None
            if name:
                return name, [name]
    return None


def _body_lock_order(body, source: bytes) -> set[tuple[str, str]]:
    events: list[tuple[int, str, bool]] = []
    scopes: list[tuple[object, str, list[str]]] = []
    aliases: list[tuple[int, str, str | None]] = []
    stack = [(body, False)]
    while stack:
        node, inside_structured_lock = stack.pop()
        if node is not body and node.type in _FUNCTION_NODES:
            continue
        if node.type in _LAMBDA_NODES and not inside_structured_lock:
            continue
        alias = _alias_assignment(node, source)
        binding_name = _assignment_binding_name(node, source)
        conditional_name = _conditional_alias_name(node, body, source)
        if conditional_name:
            aliases.append((node.start_byte, conditional_name, None))
        elif alias:
            aliases.append((node.start_byte, *alias))
        elif binding_name:
            aliases.append((node.start_byte, binding_name, None))
        critical = _critical_scope(node, source)
        if critical:
            name, names = critical
            scopes.append((node, name, names))
        if node.type in _CALL_NODES:
            event = _call_lock_event(node, source)
            if event:
                lock, acquire = event
                events.append((node.start_byte, lock, acquire))
        child_lock_context = inside_structured_lock or bool(critical)
        stack.extend((child, child_lock_context) for child in reversed(node.named_children))

    # Resolve local direct aliases in source order. Each scope and API event
    # records the resolved lock identity at that point, so later reassignment
    # does not retroactively change earlier acquisitions.
    resolved_events: list[tuple[int, str, bool]] = []
    resolved_scopes: list[tuple[object, str, list[str]]] = []
    timeline = [
        (position, 0, "alias" if target is not None else "invalidate", name, target or "")
        for position, name, target in aliases
    ]
    timeline.extend(
        (position, 1, "event", lock, acquire)
        for position, lock, acquire in events
    )
    for node, lock, names in scopes:
        timeline.append((node.start_byte, 1, "scope", node, lock, names))
    current_aliases: dict[str, str] = {}
    for item in sorted(timeline, key=lambda value: (value[0], value[1])):
        kind = item[2]
        if kind == "alias":
            _position, _order, _kind, name, target = item
            if name != target:
                current_aliases[name] = _resolve_alias(target, current_aliases)
            else:
                current_aliases.pop(name, None)
        elif kind == "invalidate":
            _position, _order, _kind, name, _unused = item
            current_aliases.pop(name, None)
        elif kind == "event":
            position, _order, _kind, lock, acquire = item
            resolved_events.append((position, _resolve_alias(lock, current_aliases), acquire))
        else:
            _position, _order, _kind, node, lock, names = item
            resolved_lock = _resolve_alias(lock, current_aliases)
            resolved_names = [_resolve_alias(name, current_aliases) for name in names]
            resolved_scopes.append((node, resolved_lock, resolved_names))

    events = resolved_events
    scopes = resolved_scopes
    edges: set[tuple[str, str]] = set()
    # Structured scopes are direct evidence that the outer lock remains held
    # while the nested critical section begins.
    for outer_node, outer, names in scopes:
        for left, right in zip(names, names[1:]):
            if left != right:
                edges.add((left, right))
        outer_body = outer_node.child_by_field_name("body")
        if outer_body is None:
            outer_body = next((child for child in reversed(outer_node.named_children) if child.type in _BODY_NODES or child.type in {"lambda_literal", "annotated_lambda", "do_block"}), None)
        if outer_body is None:
            continue
        descendants = [entry for entry in scopes if entry[0] is not outer_node and outer_body.start_byte <= entry[0].start_byte and entry[0].end_byte <= outer_body.end_byte]
        for inner_node, inner, _inner_names in descendants:
            if outer != inner:
                edges.add((outer, inner))

    # For explicit acquire/release APIs, only retain an edge when source spans
    # prove that one lock is still held at the other's acquisition.
    active: dict[str, list[int]] = defaultdict(list)
    intervals: list[tuple[int, int, str]] = []
    end_byte = body.end_byte
    for position, lock, acquire in sorted(events):
        if acquire:
            active[lock].append(position)
        elif active[lock]:
            intervals.append((active[lock].pop(), position, lock))
    for lock, starts in active.items():
        intervals.extend((start, end_byte, lock) for start in starts)
    for start, end, lock in intervals:
        for position, other, acquire in events:
            if acquire and start < position < end and other != lock:
                edges.add((lock, other))
    return edges


def find_lock_order_inversions(repo_path: Path) -> dict:
    repo = Path(repo_path).resolve()
    parser_by_language: dict[str, Parser] = {}
    functions: dict[tuple[str, str], dict[tuple[str, str, int], tuple[int, str]]] = defaultdict(dict)
    cross_file_helper_summaries: list[
        tuple[str, str, str, tuple[str, ...], set[tuple[str, str]]]
    ] = []
    pending_cross_file_calls: list[
        tuple[tuple[str, str, int], str, tuple[str, ...], str, str, list[str], dict[str, str], int, int]
    ] = []
    skipped: list[str] = []
    checked_languages: set[str] = set()
    files = total_bytes = 0

    for path in _iter_source_files(repo):
        language_info = LANGUAGE_BY_EXTENSION.get(path.suffix.lower())
        if language_info is None:
            continue
        if files >= _MAX_FILES:
            skipped.append(f"lock-order review reached its {_MAX_FILES}-file cap")
            break
        try:
            size = path.stat().st_size
        except OSError:
            skipped.append(f"{path.relative_to(repo).as_posix()}: could not stat source")
            continue
        if size > _MAX_FILE_BYTES or total_bytes + size > _MAX_TOTAL_BYTES:
            skipped.append(f"{path.relative_to(repo).as_posix()}: lock-order source budget exceeded")
            continue
        source = read_bytes_or_none(path, max_bytes=_MAX_FILE_BYTES)
        if source is None:
            skipped.append(f"{path.relative_to(repo).as_posix()}: source could not be read")
            continue
        files += 1
        total_bytes += size
        language, grammar = language_info
        checked_languages.add(language)
        parser = parser_by_language.setdefault(language, Parser(grammar))
        tree = parser.parse(source)
        if tree.root_node.has_error:
            skipped.append(f"{path.relative_to(repo).as_posix()}: syntax errors prevent lock-order analysis")
            continue
        relative = path.relative_to(repo).as_posix()
        file_functions = []
        stack = [tree.root_node]
        while stack:
            node = stack.pop()
            if node.type in _FUNCTION_NODES:
                body = _body(node)
                if body is not None:
                    name = _function_name(node, source)
                    line = node.start_point.row + 1
                    key = (relative, name, line)
                    params = _function_parameters(node, source)
                    edges = _body_lock_order(body, source)
                    file_functions.append((body, key, name, line, params, edges))
                    for left, right in edges:
                        # Parameter-based edges are instantiated at local call
                        # sites below, avoiding collisions between unrelated
                        # functions that happen to use the same parameter names.
                        if left in params or right in params:
                            continue
                        functions[(left, right)][key] = (line, language)
            stack.extend(reversed(node.named_children))

        helper_summaries: dict[str, list[tuple[tuple[str, ...], set[tuple[str, str]]]]] = defaultdict(list)
        for _body_node, _key, name, _line, params, edges in file_functions:
            if params and edges:
                helper_summaries[name].append((params, edges))
                cross_file_helper_summaries.append((relative, language, name, params, edges))

        # Summarize wrappers that acquire locks only by calling another local
        # helper. Each round adds at most one additional call edge, and the
        # fixed depth/name caps keep this proportional to the parsed source.
        summary_signatures = {
            name: {(params, frozenset(edges)) for params, edges in entries}
            for name, entries in helper_summaries.items()
        }
        for _depth in range(_MAX_HELPER_SUMMARY_DEPTH):
            summary_snapshot = {name: list(entries) for name, entries in helper_summaries.items()}
            additions = []
            for _body_node, _key, name, _line, params, _direct_edges in file_functions:
                if not params or len(helper_summaries.get(name, [])) >= _MAX_HELPER_SUMMARIES_PER_NAME:
                    continue
                edges = _instantiated_helper_edges(_body_node, source, summary_snapshot)
                signature = (params, frozenset(edges))
                known = summary_signatures.setdefault(name, set())
                if edges and signature not in known:
                    known.add(signature)
                    additions.append((name, params, edges))
            for name, params, edges in additions:
                helper_summaries[name].append((params, edges))
                cross_file_helper_summaries.append((relative, language, name, params, edges))

        for body, caller_key, caller_name, _line, _params, _edges in file_functions:
            calls = []
            stack = [body]
            while stack:
                node = stack.pop()
                if node is not body and node.type in _FUNCTION_NODES:
                    continue
                if node.type in _CALL_NODES:
                    calls.append(node)
                stack.extend(reversed(node.named_children))
            aliases = {}
            assignments = _body_alias_assignments(body, source)
            assignment_index = 0
            for node in sorted(calls, key=lambda call_node: call_node.start_byte):
                while assignment_index < len(assignments) and assignments[assignment_index][0] < node.start_byte:
                    _position, alias_name, target = assignments[assignment_index]
                    if target is None:
                        aliases.pop(alias_name, None)
                    elif alias_name != target:
                        aliases[alias_name] = _resolve_alias(target, aliases)
                    else:
                        aliases.pop(alias_name, None)
                    assignment_index += 1
                call = _call_name_and_arguments(node, source)
                if not call:
                    continue
                callee, arguments = call
                # Defer cross-file calls until all helper summaries have been
                # collected. Preserve the caller's source-ordered aliases so
                # variables passed by name resolve to the same lock identity.
                pending_cross_file_calls.append((
                    caller_key,
                    caller_name,
                    _params,
                    language,
                    callee,
                    arguments,
                    dict(aliases),
                    node.start_point.row + 1,
                    node.start_point.column,
                ))
                for params, helper_edges in helper_summaries.get(callee, []):
                    if len(arguments) != len(params):
                        continue
                    actuals = {}
                    for parameter, argument in zip(params, arguments):
                        actual = _lock_path(argument)
                        actuals[parameter] = _resolve_alias(actual, aliases) if actual else None
                    for left, right in helper_edges:
                        actual_left = actuals.get(left) or left
                        actual_right = actuals.get(right) or right
                        if actual_left == left and left in params:
                            continue
                        if actual_right == right and right in params:
                            continue
                        if actual_left in _params or actual_right in _params:
                            continue  # Keep parameter-dependent edges in the caller's summary.
                        site = (
                            caller_key[0],
                            f"{caller_name} via {callee}@{node.start_point.column}",
                            node.start_point.row + 1,
                        )
                        functions[(actual_left, actual_right)][site] = (
                            node.start_point.row + 1,
                            language,
                        )

    for (
        caller_key, caller_name, caller_params, language, callee, arguments,
        aliases, call_line, call_column,
    ) in pending_cross_file_calls:
        candidates = [
            (params, edges)
            for helper_path, helper_language, helper_name, params, edges in cross_file_helper_summaries
            if helper_path != caller_key[0]
            and helper_language == language
            and helper_name == callee
            and len(params) == len(arguments)
        ]
        # Same-name helpers in multiple files or overload sets are ambiguous;
        # keep this bounded analysis quiet rather than guessing which body runs.
        if len(candidates) != 1:
            continue
        params, helper_edges = candidates[0]
        actuals = {}
        for parameter, argument in zip(params, arguments):
            actual = _lock_path(argument)
            actuals[parameter] = _resolve_alias(actual, aliases) if actual else None
        for left, right in helper_edges:
            actual_left = actuals.get(left) or left
            actual_right = actuals.get(right) or right
            if actual_left == left and left in params:
                continue
            if actual_right == right and right in params:
                continue
            if actual_left in caller_params or actual_right in caller_params:
                continue  # Do not chain helper summaries interprocedurally.
            site = (
                caller_key[0],
                f"{caller_name} via {callee}@{call_column}",
                call_line,
            )
            functions[(actual_left, actual_right)][site] = (call_line, language)

    findings: list[dict] = []
    seen: set[tuple[str, str, int, str, str]] = set()
    for (left, right), forward_sites in sorted(functions.items()):
        if left >= right:
            continue  # Emit each unordered lock pair once.
        reverse_sites = functions.get((right, left), {})
        if not reverse_sites:
            continue
        for reverse_site, (line, language) in sorted(reverse_sites.items()):
            forward_site = next((site for site in sorted(forward_sites) if site != reverse_site), None)
            if forward_site is None:
                continue
            identity = (*reverse_site, left, right)
            if identity in seen:
                continue
            seen.add(identity)
            findings.append({
                "tool": "lock_order",
                "rule_id": "opposite-lock-order",
                "severity": "minor",
                "type": "code_smell",
                "path": reverse_site[0],
                "line": line,
                "message": (
                    f"{reverse_site[1]} acquires {right} before {left}, while "
                    f"{forward_site[1]} acquires {left} before {right}; review whether both locks "
                    "can be held concurrently."
                ),
                "hint": True,
            })
            if len(findings) >= _MAX_FINDINGS:
                skipped.append(f"lock-order results capped at {_MAX_FINDINGS} findings")
                break
        if len(findings) >= _MAX_FINDINGS:
            break

    return {
        "checked": True,
        "findings": sorted(findings, key=lambda item: (item["path"], item["line"], item["message"])),
        "files_scanned": files,
        "bytes_scanned": total_bytes,
        "languages_checked": sorted(checked_languages),
        "tools_skipped": skipped[:100],
    }
