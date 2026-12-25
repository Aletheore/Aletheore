"""Conservatively recognize Java sink flows that exclude their tainted inputs.

This supplements Semgrep's taint results with proofs for constant-dead
assignments and unique same-file helpers whose returned value excludes their
tainted arguments. It covers SQL, LDAP, HTML-response, and filesystem sinks.
Unknown expressions, side effects and ambiguous assignments do not change
findings.
"""

from __future__ import annotations

import ast
import operator
from functools import lru_cache
from pathlib import Path

import tree_sitter_java
from tree_sitter import Language, Node, Parser

_BINARY_OPERATORS = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "/": operator.floordiv,
    "%": operator.mod,
    "==": operator.eq,
    "!=": operator.ne,
    ">": operator.gt,
    ">=": operator.ge,
    "<": operator.lt,
    "<=": operator.le,
    "&&": lambda left, right: bool(left) and bool(right),
    "||": lambda left, right: bool(left) or bool(right),
    "&": operator.and_,
    "|": operator.or_,
    "^": operator.xor,
}
# Keep request methods aligned with the shared servlet source model. Header
# names are attacker-controlled too; `_source_variables` propagates those
# values through enumerator and enhanced-for loop bindings.
_SOURCE_METHODS = {
    "getParameter",
    "getParameterValues",
    "getParameterMap",
    "getParameterNames",
    "getHeader",
    "getHeaderNames",
    "getHeaders",
    "getQueryString",
    "getRequestURI",
    "getPathInfo",
    "getServletPath",
}


def _children(node: Node) -> list[Node]:
    return list(node.named_children)


def _text(source: bytes, node: Node | None) -> str:
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace") if node else ""


def _identifier(node: Node | None) -> str | None:
    return node.text.decode("utf-8", errors="replace") if node is not None and node.type == "identifier" else None


def _eval_constant(node: Node | None, source: bytes, constants: dict[str, object]) -> object:
    if node is None:
        return _UNKNOWN
    kind = node.type
    value = _text(source, node).strip()
    if kind == "parenthesized_expression":
        named = _children(node)
        return _eval_constant(named[0], source, constants) if len(named) == 1 else _UNKNOWN
    if kind in {"true", "false", "boolean_literal"}:
        return value == "true"
    if kind == "null_literal":
        return None
    if kind == "string_literal":
        try:
            return ast.literal_eval(value)
        except (SyntaxError, ValueError):
            return _UNKNOWN
    if kind == "character_literal":
        try:
            result = ast.literal_eval(value)
            return result if isinstance(result, str) and len(result) == 1 else _UNKNOWN
        except (SyntaxError, ValueError):
            return _UNKNOWN
    if kind in {"decimal_integer_literal", "hex_integer_literal", "octal_integer_literal", "binary_integer_literal"}:
        if value.endswith(("l", "L")):
            return _UNKNOWN
        cleaned = value.replace("_", "")
        try:
            return int(cleaned, 0 if cleaned.lower().startswith(("0x", "0b")) else 10)
        except ValueError:
            return _UNKNOWN
    if kind == "identifier":
        return constants.get(value, _UNKNOWN)
    if kind == "unary_expression":
        named = _children(node)
        if not named:
            return _UNKNOWN
        operand = _eval_constant(named[-1], source, constants)
        operator_text = source[node.start_byte : named[-1].start_byte].decode("utf-8", errors="replace").strip()
        if operand is _UNKNOWN:
            return _UNKNOWN
        try:
            return {"!": operator.not_, "-": operator.neg, "+": operator.pos, "~": operator.invert}[operator_text](operand)
        except (KeyError, TypeError, ValueError):
            return _UNKNOWN
    if kind == "binary_expression":
        left = node.child_by_field_name("left")
        right = node.child_by_field_name("right")
        left_value = _eval_constant(left, source, constants)
        right_value = _eval_constant(right, source, constants)
        if left_value is _UNKNOWN or right_value is _UNKNOWN:
            return _UNKNOWN
        operator_text = source[left.end_byte : right.start_byte].decode("utf-8", errors="replace").strip()
        function = _BINARY_OPERATORS.get(operator_text)
        if function is None:
            return _UNKNOWN
        numeric = (
            isinstance(left_value, int)
            and not isinstance(left_value, bool)
            and isinstance(right_value, int)
            and not isinstance(right_value, bool)
        )
        if operator_text in {"+", "-", "*", "/", "%", "&", "|", "^", ">", ">=", "<", "<="} and not numeric:
            if operator_text not in {"&&", "||"}:
                return _UNKNOWN
        if operator_text in {"==", "!="}:
            supported = numeric or (
                isinstance(left_value, bool) and isinstance(right_value, bool)
            ) or (
                isinstance(left_value, str) and len(left_value) == 1
                and isinstance(right_value, str) and len(right_value) == 1
            )
            if not supported:
                return _UNKNOWN
        try:
            if operator_text == "/":
                if right_value == 0:
                    return _UNKNOWN
                result = abs(left_value) // abs(right_value)
                return -result if (left_value < 0) != (right_value < 0) else result
            if operator_text == "%":
                if right_value == 0:
                    return _UNKNOWN
                quotient = abs(left_value) // abs(right_value)
                quotient = -quotient if (left_value < 0) != (right_value < 0) else quotient
                return left_value - quotient * right_value
            result = function(left_value, right_value)
            if numeric and operator_text in {"+", "-", "*", "&", "|", "^"}:
                if not -(2**31) <= result <= (2**31 - 1):
                    return _UNKNOWN
            return result
        except (ArithmeticError, TypeError, ValueError):
            return _UNKNOWN
    if kind == "method_invocation" and node.child_by_field_name("name") is not None:
        name = _identifier(node.child_by_field_name("name"))
        obj = node.child_by_field_name("object")
        arguments = node.child_by_field_name("arguments")
        args = _children(arguments) if arguments is not None else []
        if name == "charAt" and len(args) == 1:
            text_value = _eval_constant(obj, source, constants)
            index = _eval_constant(args[0], source, constants)
            if isinstance(text_value, str) and isinstance(index, int) and 0 <= index < len(text_value):
                return text_value[index]
    return _UNKNOWN


_UNKNOWN = object()


def _constant_environment_before(method: Node, source: bytes, offset: int) -> dict[str, object]:
    events: list[tuple[int, str, Node]] = []
    stack = [method]
    while stack:
        node = stack.pop()
        if node is not method and node.type in {"method_declaration", "constructor_declaration", "lambda_expression"}:
            continue
        if node.type == "variable_declarator":
            events.append((node.start_byte, "declaration", node))
        elif node.type == "assignment_expression":
            events.append((node.start_byte, "assignment", node))
        stack.extend(reversed(_children(node)))
    constants: dict[str, object] = {}
    declaration_counts: dict[str, int] = {}
    for event_offset, event_type, node in sorted(events, key=lambda item: item[0]):
        if event_offset >= offset:
            break
        if event_type == "declaration":
            name = _identifier(node.child_by_field_name("name"))
            initializer = node.child_by_field_name("value")
            if not name:
                continue
            declaration_counts[name] = declaration_counts.get(name, 0) + 1
            if declaration_counts[name] > 1:
                constants.pop(name, None)
                continue
            value = _eval_constant(initializer, source, constants)
            if value is _UNKNOWN:
                constants.pop(name, None)
            else:
                constants[name] = value
        else:
            name = _identifier(node.child_by_field_name("left"))
            if name:
                constants.pop(name, None)
    return constants


def _assignment_pairs(root: Node) -> list[tuple[str, Node]]:
    pairs: list[tuple[str, Node]] = []
    stack = [root]
    while stack:
        node = stack.pop()
        if node is not root and node.type in {"method_declaration", "constructor_declaration", "lambda_expression"}:
            continue
        if node.type == "variable_declarator":
            name = _identifier(node.child_by_field_name("name"))
            value = node.child_by_field_name("value")
            if name and value is not None:
                pairs.append((name, value))
        elif node.type == "assignment_expression":
            name = _identifier(node.child_by_field_name("left"))
            value = node.child_by_field_name("right")
            if name and value is not None:
                pairs.append((name, value))
        stack.extend(reversed(_children(node)))
    return pairs


@lru_cache(maxsize=512)
def _request_wrapper_names(method: Node, source: bytes) -> set[str]:
    """Find local objects constructed from an HTTP request, plus direct aliases.

    A few frameworks wrap the servlet request before exposing its values. Treat
    calls on such wrappers as sources in this conservative post-filter so it
    cannot discard a finding merely because the wrapper's getter has a custom
    name.
    """
    request_names = set()
    parameters = method.child_by_field_name("parameters")
    for parameter in _children(parameters) if parameters is not None else ():
        name = _identifier(parameter.child_by_field_name("name"))
        type_text = _text(source, parameter.child_by_field_name("type")).casefold()
        if name and ("request" in type_text or name.casefold() in {"request", "req", "httprequest"}):
            request_names.add(name)
    if not request_names:
        return set()

    wrappers: set[str] = set()
    assignments = _assignment_pairs(method)
    changed = True
    while changed:
        changed = False
        for name, expression in assignments:
            if name in wrappers:
                continue
            if expression.type == "object_creation_expression":
                arguments = expression.child_by_field_name("arguments")
                if arguments is not None and _expression_identifiers(arguments) & (request_names | wrappers):
                    wrappers.add(name)
                    changed = True
            elif expression.type == "identifier" and _identifier(expression) in wrappers:
                wrappers.add(name)
                changed = True
    return wrappers


def _is_request_wrapper_call(node: Node, wrappers: set[str]) -> bool:
    return (
        node.type == "method_invocation"
        and _identifier(node.child_by_field_name("object")) in wrappers
    )


def _source_variables(
    method: Node,
    source: bytes,
    cookie_source_present: bool,
    seeded_names: set[str] | None = None,
) -> set[str]:
    assignments = _assignment_pairs(method)
    request_wrappers = _request_wrapper_names(method, source)
    names: set[str] = set(seeded_names or ())
    changed = True
    while changed:
        changed = False
        for name, expression in assignments:
            if name in names:
                continue
            stack = [expression]
            while stack:
                node = stack.pop()
                if node.type == "method_invocation":
                    method_name = _identifier(node.child_by_field_name("name"))
                    if (
                        method_name in _SOURCE_METHODS
                        or (method_name == "getValue" and cookie_source_present)
                        or _is_request_wrapper_call(node, request_wrappers)
                    ):
                        names.add(name)
                        changed = True
                        break
                if node.type == "identifier" and node.text.decode("utf-8", errors="replace") in names:
                    names.add(name)
                    changed = True
                    break
                stack.extend(_children(node))
        for loop in _walk(method):
            if loop.type != "enhanced_for_statement":
                continue
            name = _identifier(loop.child_by_field_name("name"))
            value = loop.child_by_field_name("value")
            if (
                name and name not in names and value is not None
                and _is_tainted_expression(value, names, source, cookie_source_present)
            ):
                names.add(name)
                changed = True
    return names


def _expression_identifiers(node: Node) -> set[str]:
    names: set[str] = set()
    stack = [node]
    while stack:
        current = stack.pop()
        if current.type == "identifier":
            names.add(current.text.decode("utf-8", errors="replace"))
        stack.extend(_children(current))
    return names


def _is_tainted_expression(node: Node, tainted_names: set[str], source: bytes, cookie_source_present: bool) -> bool:
    if _expression_identifiers(node) & tainted_names:
        return True
    method = next(
        (ancestor for ancestor in _ancestors(node) if ancestor.type in {"method_declaration", "constructor_declaration"}),
        None,
    )
    request_wrappers = _request_wrapper_names(method, source) if method is not None else set()
    stack = [node]
    while stack:
        current = stack.pop()
        if current.type == "method_invocation":
            method_name = _identifier(current.child_by_field_name("name"))
            if (
                method_name in _SOURCE_METHODS
                or (method_name == "getValue" and cookie_source_present)
                or _is_request_wrapper_call(current, request_wrappers)
            ):
                return True
        stack.extend(_children(current))
    return False


def _sink_variables(
    method: Node,
    source: bytes,
    line: int,
    sink_method_names: set[str] | None = None,
    xss_output_only: bool = False,
) -> set[str]:
    variables: set[str] = set()
    default_sink_names = {
        "execute", "executeQuery", "executeUpdate", "executeBatch", "addBatch",
        "prepareStatement", "prepareCall", "batchUpdate", "query", "queryForObject",
        "queryForList", "queryForMap", "queryForRowSet", "queryForLong", "queryForInt",
        "update", "createNativeQuery", "createQuery", "search",
        "print", "println", "write", "append", "printf", "format",
        "newInputStream", "newOutputStream", "readString", "getResource", "getResourceAsStream",
        "exec", "command",
        "exists", "isFile", "isDirectory", "canRead", "canWrite",
        "delete", "deleteOnExit", "createNewFile", "mkdir", "mkdirs",
        "length", "list", "listFiles", "renameTo",
    }
    for node in _walk(method):
        if not (node.start_point.row + 1 <= line <= node.end_point.row + 1):
            continue
        if node.type == "method_invocation":
            name = _identifier(node.child_by_field_name("name"))
            if name in default_sink_names or name in (sink_method_names or set()):
                arguments = node.child_by_field_name("arguments")
                if arguments is not None:
                    args = _children(arguments)
                    if xss_output_only and name in {"write", "print", "println", "append"}:
                        args = args[:1]
                    elif xss_output_only and name in {"printf", "format"}:
                        format_index = 1 if args and "Locale" in _text(source, args[0]) else 0
                        args = args[format_index:]
                    for argument in args:
                        variables.update(_expression_identifiers(argument))
                # File metadata and mutation methods consume the path stored
                # on their receiver (for example, `file.exists()`). Include
                # that receiver in the dependency walk so constant-returning
                # helpers used to construct the File can be proven safe too.
                if name in {
                    "exists", "isFile", "isDirectory", "canRead", "canWrite",
                    "delete", "deleteOnExit", "createNewFile", "mkdir", "mkdirs",
                    "length", "list", "listFiles", "renameTo",
                }:
                    receiver = node.child_by_field_name("object")
                    if receiver is not None:
                        variables.update(_expression_identifiers(receiver))
        elif sink_method_names is None and node.type == "object_creation_expression":
            type_node = node.child_by_field_name("type")
            arguments = node.child_by_field_name("arguments")
            if type_node is None or arguments is None:
                continue
            type_name = _text(source, type_node).split("<", 1)[0].rsplit(".", 1)[-1]
            if type_name in {
                "File", "FileInputStream", "FileOutputStream", "FileReader", "FileWriter",
                "RandomAccessFile",
                "ProcessBuilder",
            }:
                variables.update(_expression_identifiers(arguments))
    return variables


def _walk(root: Node):
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(_children(node)))


def _dead_assignments(
    method: Node,
    source: bytes,
    cookie_source_present: bool,
    seeded_names: set[str] | None = None,
) -> list[tuple[str, int, int]]:
    tainted_names = _source_variables(method, source, cookie_source_present, seeded_names)
    dead: list[tuple[str, int, int]] = []
    for node in _walk(method):
        if node.type == "if_statement":
            condition = node.child_by_field_name("condition")
            consequence = node.child_by_field_name("consequence")
            alternative = node.child_by_field_name("alternative")
            value = _eval_constant(condition, source, _constant_environment_before(method, source, node.start_byte))
            if value is _UNKNOWN or alternative is None:
                continue
            live, unreachable = (consequence, alternative) if value else (alternative, consequence)
            live_values: dict[str, list[Node]] = {}
            for name, expression in _assignment_pairs(live):
                live_values.setdefault(name, []).append(expression)
            tainted_dead_names = {
                name
                for name, expression in _assignment_pairs(unreachable)
                if _is_tainted_expression(expression, tainted_names, source, cookie_source_present)
            }
            for name in tainted_dead_names:
                values = live_values.get(name, [])
                if values and all(
                    _eval_constant(expression, source, _constant_environment_before(method, source, node.start_byte))
                    is not _UNKNOWN
                    for expression in values
                ):
                    dead.append((name, node.end_byte, node.end_point.row + 1))
        elif node.type == "ternary_expression":
            condition = node.child_by_field_name("condition")
            consequence = node.child_by_field_name("consequence")
            alternative = node.child_by_field_name("alternative")
            value = _eval_constant(condition, source, _constant_environment_before(method, source, node.start_byte))
            if value is _UNKNOWN:
                continue
            live, unreachable = (consequence, alternative) if value else (alternative, consequence)
            parent = node.parent
            if parent is not None and parent.type == "assignment_expression":
                name = _identifier(parent.child_by_field_name("left"))
            elif parent is not None and parent.type == "variable_declarator":
                name = _identifier(parent.child_by_field_name("name"))
            else:
                name = None
            if name and _eval_constant(live, source, _constant_environment_before(method, source, node.start_byte)) is not _UNKNOWN:
                if _is_tainted_expression(unreachable, tainted_names, source, cookie_source_present):
                    dead.append((name, node.end_byte, node.end_point.row + 1))
        elif node.type in {"switch_expression", "switch_statement"}:
            selector = node.child_by_field_name("condition")
            body = node.child_by_field_name("body")
            selected = _eval_constant(selector, source, _constant_environment_before(method, source, node.start_byte))
            if selected is _UNKNOWN or body is None:
                continue
            groups = [child for child in _children(body) if child.type == "switch_block_statement_group"]
            selected_index: int | None = None
            default_index: int | None = None
            for index, group in enumerate(groups):
                for label in (child for child in _children(group) if child.type == "switch_label"):
                    label_values = _children(label)
                    if not label_values:
                        default_index = index
                    elif any(
                        _eval_constant(label_value, source, {}) == selected
                        for label_value in label_values
                    ):
                        selected_index = index
            if selected_index is None:
                selected_index = default_index
            if selected_index is None:
                continue
            live_groups: list[Node] = []
            for group in groups[selected_index:]:
                live_groups.append(group)
                if any(
                    child.type in {"break_statement", "yield_statement", "return_statement", "throw_statement"}
                    for child in _children(group)
                ):
                    break
            live_assignments: dict[str, list[Node]] = {}
            dead_candidates: list[tuple[str, Node]] = []
            for index, group in enumerate(groups):
                for name, expression in _assignment_pairs(group):
                    if group in live_groups:
                        live_assignments.setdefault(name, []).append(expression)
                    elif _is_tainted_expression(expression, tainted_names, source, cookie_source_present):
                        dead_candidates.append((name, expression))
            constants = _constant_environment_before(method, source, node.start_byte)
            for name, _expression in dead_candidates:
                values = live_assignments.get(name, [])
                if values and all(_eval_constant(expression, source, constants) is not _UNKNOWN for expression in values):
                    dead.append((name, node.end_byte, node.end_point.row + 1))
    return dead


@lru_cache(maxsize=16)
def proven_dead_java_assignment_offsets(source: bytes) -> frozenset[int]:
    """Assignment offsets that lie in a branch proven unreachable by constants.

    This is the flow-side counterpart of ``_dead_assignments``: it lets a
    taint walk ignore the dead write itself, so a later live write does not
    erase taint merely because the syntax tree visits branches in source order.
    """
    root = Parser(Language(tree_sitter_java.language())).parse(source).root_node
    if root.has_error:
        return frozenset()
    dead_offsets: set[int] = set()
    for method in (node for node in _walk(root) if node.type in {"method_declaration", "constructor_declaration"}):
        for node in _walk(method):
            if node.type == "if_statement":
                condition = node.child_by_field_name("condition")
                consequence = node.child_by_field_name("consequence")
                alternative = node.child_by_field_name("alternative")
                if condition is None or consequence is None or alternative is None:
                    continue
                value = _eval_constant(condition, source, _constant_environment_before(method, source, node.start_byte))
                if value is _UNKNOWN:
                    continue
                unreachable = alternative if value else consequence
                stack = [unreachable]
                while stack:
                    current = stack.pop()
                    if current is not unreachable and current.type in {"method_declaration", "constructor_declaration", "lambda_expression"}:
                        continue
                    if current.type in {"assignment_expression", "variable_declarator"}:
                        dead_offsets.add(current.start_byte)
                    stack.extend(reversed(_children(current)))
            elif node.type in {"switch_expression", "switch_statement"}:
                selector = node.child_by_field_name("condition")
                body = node.child_by_field_name("body")
                selected = _eval_constant(
                    selector, source, _constant_environment_before(method, source, node.start_byte),
                ) if selector is not None else _UNKNOWN
                if selected is _UNKNOWN or body is None:
                    continue
                groups = [child for child in _children(body) if child.type == "switch_block_statement_group"]
                selected_index: int | None = None
                default_index: int | None = None
                for index, group in enumerate(groups):
                    for label in (child for child in _children(group) if child.type == "switch_label"):
                        label_values = _children(label)
                        if not label_values:
                            default_index = index
                        elif any(_eval_constant(label_value, source, {}) == selected for label_value in label_values):
                            selected_index = index
                if selected_index is None:
                    selected_index = default_index
                if selected_index is None:
                    continue
                live_groups = []
                for group in groups[selected_index:]:
                    live_groups.append(group)
                    if any(child.type in {"break_statement", "yield_statement", "return_statement", "throw_statement"} for child in _children(group)):
                        break
                for index, group in enumerate(groups):
                    if group in live_groups:
                        continue
                    stack = [group]
                    while stack:
                        current = stack.pop()
                        if current.type in {"assignment_expression", "variable_declarator"}:
                            dead_offsets.add(current.start_byte)
                        stack.extend(reversed(_children(current)))
    return frozenset(dead_offsets)


def _method_parameters(method: Node) -> list[str] | None:
    parameters = method.child_by_field_name("parameters")
    if parameters is None:
        return None
    names = []
    for parameter in _children(parameters):
        if parameter.type not in {"formal_parameter", "spread_parameter", "receiver_parameter"}:
            continue
        name = _identifier(parameter.child_by_field_name("name"))
        if name is None:
            return None
        names.append(name)
    return names


def _owner_class(method: Node) -> tuple[str | None, Node | None]:
    for parent in _ancestors(method):
        if parent.type in {"class_declaration", "enum_declaration", "record_declaration"}:
            return _identifier(parent.child_by_field_name("name")), parent
    return None, None


def _helper_call_is_constant_after_tainted_branch(
    call: Node,
    caller: Node,
    source: bytes,
    tainted_names: set[str],
    methods: list[Node],
) -> bool:
    """Prove a unique same-file helper returns a constant despite a dead tainted arm."""
    call_name = _identifier(call.child_by_field_name("name"))
    arguments = call.child_by_field_name("arguments")
    call_args = _children(arguments) if arguments is not None else []
    receiver = call.child_by_field_name("object")
    if not call_name:
        return False
    caller_owner, _caller_class = _owner_class(caller)
    candidates = []
    for method in methods:
        if _identifier(method.child_by_field_name("name")) != call_name:
            continue
        params = _method_parameters(method)
        if params is None or len(params) != len(call_args):
            continue
        owner_name, _owner = _owner_class(method)
        if receiver is None:
            modifiers = next((child for child in _children(method) if child.type == "modifiers"), None)
            receiver_is_owner = bool(
                owner_name
                and caller_owner == owner_name
                and "static" in _text(source, modifiers).split()
            )
        else:
            receiver_text = _text(source, receiver)
            receiver_is_owner = bool(
                owner_name
                and (
                    receiver_text.strip().startswith(f"new {owner_name}(")
                    or (receiver_text.strip() in {"this", "super"} and caller_owner == owner_name)
                )
            )
        if not receiver_is_owner:
            continue
        candidates.append((method, params))
    if len(candidates) != 1:
        return False

    helper, parameters = candidates[0]
    constants = _constant_environment_before(caller, source, call.start_byte)
    seeded = {
        parameter
        for parameter, argument in zip(parameters, call_args)
        if (
            _expression_identifiers(argument) & tainted_names
            or _eval_constant(argument, source, constants) is _UNKNOWN
        )
    }
    if not seeded:
        return False
    if _helper_returns_safe_literal_list_value(helper, source, seeded):
        return True
    if _helper_returns_safe_literal_map_value(helper, source, seeded):
        return True
    cookie_source_present = "getCookies(" in _text(source, helper) and "getValue(" in _text(source, helper)
    dead = _dead_assignments(helper, source, cookie_source_present, seeded)
    if not dead:
        return False

    returns = [
        node
        for node in _walk(helper)
        if node.type == "return_statement" and node.named_children
    ]
    if len(returns) != 1:
        return False
    return_node = returns[0]
    expression = return_node.named_children[0]
    returned_name = _identifier(expression)
    if returned_name is None:
        return False
    return any(
        name == returned_name
        and branch_line < return_node.start_point.row + 1
        and not any(
            assigned_name == returned_name
            and branch_end < assigned_expression.start_byte < return_node.start_byte
            for assigned_name, assigned_expression in _assignment_pairs(helper)
        )
        for name, branch_end, branch_line in dead
    )


def _helper_call_returns_independent_value(
    call: Node,
    caller: Node,
    source: bytes,
    tainted_names: set[str],
    methods: list[Node],
) -> bool:
    """Prove a unique local helper's returned value excludes its tainted args."""
    call_name = _identifier(call.child_by_field_name("name"))
    arguments = call.child_by_field_name("arguments")
    call_args = _children(arguments) if arguments is not None else []
    receiver = call.child_by_field_name("object")
    if not call_name:
        return False

    caller_owner, _ = _owner_class(caller)
    candidates: list[tuple[Node, list[str]]] = []
    for candidate in methods:
        if _identifier(candidate.child_by_field_name("name")) != call_name:
            continue
        parameters = _method_parameters(candidate)
        if parameters is None or len(parameters) != len(call_args):
            continue
        owner_name, _ = _owner_class(candidate)
        if receiver is None:
            modifiers = next((child for child in _children(candidate) if child.type == "modifiers"), None)
            receiver_is_owner = bool(
                owner_name and owner_name == caller_owner and "static" in _text(source, modifiers).split()
            )
        else:
            receiver_text = _text(source, receiver).strip()
            receiver_is_owner = bool(
                owner_name and (
                    receiver_text.startswith(f"new {owner_name}(")
                    or (receiver_text in {"this", "super"} and caller_owner == owner_name)
                )
            )
        if receiver_is_owner:
            candidates.append((candidate, parameters))
    if len(candidates) != 1:
        return False

    helper, parameters = candidates[0]
    seeded = {
        parameter
        for parameter, argument in zip(parameters, call_args)
        if _is_tainted_expression(argument, tainted_names, source, False)
    }
    if not seeded:
        return False
    returns = [
        node for node in _walk(helper)
        if node.type == "return_statement" and node.named_children
    ]
    if len(returns) != 1:
        return False
    helper_text = _text(source, helper)
    if _helper_returns_html_sanitized_value(helper, source, seeded):
        return True
    cookie_source_present = "getCookies(" in helper_text and "getValue(" in helper_text
    helper_tainted = _source_variables(helper, source, cookie_source_present, seeded)
    returned_expression = returns[0].named_children[0]
    if _is_tainted_expression(returned_expression, helper_tainted, source, cookie_source_present):
        return False

    # Container and builder state needs value-sensitive reasoning. Reject the
    # proof only when such state contributes to the returned value; unrelated
    # mutation of a separate local does not invalidate an independent return.
    dependencies = _expression_identifiers(returned_expression)
    assignments = _assignment_pairs(helper)
    changed = True
    while changed:
        changed = False
        for assigned_name, assigned_expression in assignments:
            if assigned_name in dependencies:
                new_dependencies = _expression_identifiers(assigned_expression) - dependencies
                if new_dependencies:
                    dependencies.update(new_dependencies)
                    changed = True
    for node in _walk(helper):
        if node.type == "method_invocation":
            receiver = node.child_by_field_name("object")
            arguments = node.child_by_field_name("arguments")
            call_args = _children(arguments) if arguments is not None else []
            has_tainted_argument = any(
                _is_tainted_expression(argument, helper_tainted, source, cookie_source_present)
                for argument in call_args
            )
            if has_tainted_argument and (
                receiver is None or _expression_identifiers(receiver) & dependencies
            ):
                return False
        elif node.type == "assignment_expression":
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            if (
                left is not None and right is not None
                and _expression_identifiers(left) & dependencies
                and _is_tainted_expression(right, helper_tainted, source, cookie_source_present)
            ):
                return False
    return True


def _helper_returns_safe_literal_list_value(
    helper: Node,
    source: bytes,
    seeded_names: set[str],
    target_name: str | None = None,
) -> bool:
    """Prove a local ArrayList lookup safe inside one no-else guard.

    The only modeled control flow is a single ``if`` with no ``else``. Its
    skipped path keeps the prior return value; its executed path is evaluated
    in statement order. Loops, nested guards, aliases, and unknown mutations
    are rejected.
    """
    returns = [node for node in _walk(helper) if node.type == "return_statement" and node.named_children]
    if target_name is None and len(returns) != 1:
        return False
    returned_name = target_name or _identifier(returns[0].named_children[0])
    if returned_name is None:
        return False

    list_names = {
        name
        for node in _walk(helper)
        if node.type == "variable_declarator"
        and (value := node.child_by_field_name("value")) is not None
        and (name := _identifier(node.child_by_field_name("name")))
        and ("ArrayList" in _text(source, value) or "LinkedList" in _text(source, value))
        and "(" in _text(source, value)
    }
    events: list[tuple[int, str, Node]] = []
    for node in _walk(helper):
        if node is not helper and node.type in {"method_declaration", "constructor_declaration", "lambda_expression"}:
            continue
        if node.type == "variable_declarator":
            value = node.child_by_field_name("value")
            name = _identifier(node.child_by_field_name("name"))
            events.append((node.start_byte, "declaration", node))
        elif node.type == "assignment_expression":
            events.append((node.start_byte, "assignment", node))
        elif node.type == "method_invocation" and _identifier(node.child_by_field_name("name")) in {"add", "remove"}:
            if _identifier(node.child_by_field_name("object")) in list_names:
                events.append((node.start_byte, "list_mutation", node))
    if not list_names:
        return False

    for node in _walk(helper):
        if node.type == "method_invocation" and _identifier(node.child_by_field_name("object")) in list_names:
            if _identifier(node.child_by_field_name("name")) not in {"add", "remove", "get"}:
                return False
        if node.type == "argument_list" and _expression_identifiers(node) & list_names:
            return False

    control_owner: Node | None = None
    for _offset, event_type, node in events:
        relevant = event_type == "list_mutation" or (
            event_type in {"declaration", "assignment"}
            and _identifier(node.child_by_field_name("name" if event_type == "declaration" else "left")) in list_names | {returned_name}
        )
        if not relevant:
            continue
        controls = [
            parent for parent in _ancestors(node)
            if parent is not helper and parent.type in {
                "if_statement", "switch_expression", "switch_statement", "for_statement",
                "enhanced_for_statement", "while_statement", "do_statement", "try_statement",
            }
        ]
        if not controls:
            continue
        if len(controls) != 1 or controls[0].type != "if_statement" or controls[0].child_by_field_name("alternative") is not None:
            return False
        if control_owner is None:
            control_owner = controls[0]
        elif control_owner.id != controls[0].id:
            return False

    values: dict[str, str] = {name: "tainted" for name in seeded_names}
    lists: dict[str, list[str]] = {name: [] for name in list_names}
    for _offset, event_type, node in sorted(events, key=lambda item: item[0]):
        if event_type == "list_mutation":
            receiver = _identifier(node.child_by_field_name("object"))
            args_node = node.child_by_field_name("arguments")
            args = _children(args_node) if args_node is not None else []
            method_name = _identifier(node.child_by_field_name("name"))
            if receiver not in lists or not args:
                return False
            if method_name == "add":
                if len(args) == 1:
                    insertion_index = len(lists[receiver])
                    arg = args[0]
                elif len(args) == 2:
                    insertion_index = _eval_constant(args[0], source, {})
                    if not isinstance(insertion_index, int) or not 0 <= insertion_index <= len(lists[receiver]):
                        return False
                    arg = args[1]
                else:
                    return False
                tainted_names = {name for name, status in values.items() if status == "tainted"}
                if _is_tainted_expression(arg, tainted_names, source, False):
                    status = "tainted"
                elif _eval_constant(arg, source, {}) is not _UNKNOWN:
                    status = "safe"
                else:
                    status = values.get(_identifier(arg) or "", "unknown")
                lists[receiver].insert(insertion_index, status)
            else:
                index = _eval_constant(args[0], source, {})
                if not isinstance(index, int) or not 0 <= index < len(lists[receiver]):
                    return False
                lists[receiver].pop(index)
            continue

        if event_type == "declaration":
            name = _identifier(node.child_by_field_name("name"))
            expression = node.child_by_field_name("value")
        else:
            name = _identifier(node.child_by_field_name("left"))
            expression = node.child_by_field_name("right")
        if not name or expression is None:
            continue
        get_call = next(
            (
                call for call in _walk(expression)
                if call.type == "method_invocation"
                and _identifier(call.child_by_field_name("name")) == "get"
                and _identifier(call.child_by_field_name("object")) in lists
            ),
            None,
        )
        if get_call is not None:
            args_node = get_call.child_by_field_name("arguments")
            args = _children(args_node) if args_node is not None else []
            index = _eval_constant(args[0], source, {}) if args else _UNKNOWN
            receiver = _identifier(get_call.child_by_field_name("object"))
            values[name] = lists[receiver][index] if isinstance(index, int) and 0 <= index < len(lists[receiver]) else "unknown"
        elif _is_tainted_expression(
            expression, {key for key, status in values.items() if status == "tainted"}, source, False
        ):
            values[name] = "tainted"
        elif _eval_constant(expression, source, {}) is not _UNKNOWN:
            values[name] = "safe"
        else:
            identifiers = _expression_identifiers(expression)
            if identifiers and all(values.get(identifier) == "safe" for identifier in identifiers):
                values[name] = "safe"
            else:
                values[name] = values.get(_identifier(expression) or "", "unknown")
        if (
            values.get(name) == "safe"
            and any(
                parent.type in {
                    "if_statement", "switch_expression", "switch_statement", "for_statement",
                    "enhanced_for_statement", "while_statement", "do_statement", "try_statement",
                }
                for parent in _ancestors(node)
                if parent is not helper
            )
            and name in seeded_names
        ):
            # A conditional safe overwrite cannot erase the tainted value from
            # paths where the assignment does not execute.
            values[name] = "tainted"

    return values.get(returned_name) == "safe"


def _helper_returns_safe_literal_map_value(
    helper: Node,
    source: bytes,
    seeded_names: set[str],
    target_name: str | None = None,
) -> bool:
    """Prove a helper returns a literal-key map value not written from input.

    Only straight-line local HashMap operations are accepted. Conditional
    writes, loops, aliases, unknown keys, and non-literal values stay findings.
    """
    returns = [node for node in _walk(helper) if node.type == "return_statement" and node.named_children]
    if target_name is None and len(returns) != 1:
        return False
    returned_name = target_name or _identifier(returns[0].named_children[0])
    if returned_name is None:
        return False

    map_names: set[str] = set()
    events: list[tuple[int, str, Node]] = []
    for node in _walk(helper):
        if node is not helper and node.type in {"method_declaration", "constructor_declaration", "lambda_expression"}:
            continue
        if node.type == "variable_declarator":
            events.append((node.start_byte, "declaration", node))
            name = _identifier(node.child_by_field_name("name"))
            value = node.child_by_field_name("value")
            if name and value is not None and "HashMap" in _text(source, value):
                map_names.add(name)
        elif node.type == "assignment_expression":
            events.append((node.start_byte, "assignment", node))
        elif node.type == "method_invocation" and _identifier(node.child_by_field_name("name")) == "put":
            events.append((node.start_byte, "put", node))
    if not map_names:
        return False

    def inside_control(node: Node) -> bool:
        return any(
            parent.type in {
                "if_statement", "switch_expression", "switch_statement", "for_statement",
                "enhanced_for_statement", "while_statement", "do_statement", "try_statement",
            }
            for parent in _ancestors(node)
            if parent is not helper
        )

    maps: dict[str, dict[str, str]] = {name: {} for name in map_names}
    values: dict[str, str] = {name: "tainted" for name in seeded_names}
    for _offset, event_type, node in sorted(events, key=lambda item: item[0]):
        if event_type == "put":
            if inside_control(node):
                return False
            receiver = _identifier(node.child_by_field_name("object"))
            arguments = node.child_by_field_name("arguments")
            args = _children(arguments) if arguments is not None else []
            if receiver not in maps or len(args) < 2:
                continue
            key = _eval_constant(args[0], source, {})
            if not isinstance(key, str):
                return False
            value = args[1]
            tainted_names = {variable for variable, status in values.items() if status == "tainted"}
            if _is_tainted_expression(value, tainted_names, source, False):
                status = "tainted"
            elif _eval_constant(value, source, {}) is not _UNKNOWN:
                status = "safe"
            else:
                status = values.get(_identifier(value) or "", "unknown")
            maps[receiver][key] = status
            continue

        if event_type == "declaration":
            name = _identifier(node.child_by_field_name("name"))
            expression = node.child_by_field_name("value")
        else:
            name = _identifier(node.child_by_field_name("left"))
            expression = node.child_by_field_name("right")
        if not name or expression is None:
            continue
        if name == returned_name and inside_control(node):
            return False
        get_call = next(
            (
                call for call in _walk(expression)
                if call.type == "method_invocation"
                and _identifier(call.child_by_field_name("name")) == "get"
                and _identifier(call.child_by_field_name("object")) in maps
            ),
            None,
        )
        if get_call is not None:
            receiver = _identifier(get_call.child_by_field_name("object"))
            arguments = get_call.child_by_field_name("arguments")
            args = _children(arguments) if arguments is not None else []
            key = _eval_constant(args[0], source, {}) if args else _UNKNOWN
            values[name] = maps[receiver].get(key, "safe") if isinstance(key, str) else "unknown"
            continue
        tainted_names = {variable for variable, status in values.items() if status == "tainted"}
        if _is_tainted_expression(expression, tainted_names, source, False):
            values[name] = "tainted"
        elif _eval_constant(expression, source, {}) is not _UNKNOWN:
            values[name] = "safe"
        else:
            values[name] = values.get(_identifier(expression) or "", "unknown")
    return values.get(returned_name) == "safe"


def _is_safe_alias(expression: Node, safe_names: set[str]) -> bool:
    identifiers = _expression_identifiers(expression)
    calls = [
        _identifier(node.child_by_field_name("name"))
        for node in _walk(expression)
        if node.type == "method_invocation"
    ]
    alias_dependencies = identifiers - set(calls)
    return bool(
        alias_dependencies
        and alias_dependencies <= safe_names
        and all(call in {"toCharArray", "toString", "length"} for call in calls)
    )


def finding_uses_only_proven_dead_java_input(
    path: Path,
    line: int,
    seeded_names: set[str] | None = None,
    sink_method_names: set[str] | None = None,
    xss_output_only: bool = False,
    xss_sink_line_proof: bool = False,
) -> bool:
    """Return true when a supported Java sink only receives proven-dead input."""
    try:
        source = Path(path).read_bytes()
    except OSError:
        return False
    parser = Parser(Language(tree_sitter_java.language()))
    root = parser.parse(source).root_node
    method = next(
        (
            ancestor
            for node in _walk(root)
            if node.start_point.row + 1 <= line <= node.end_point.row + 1
            for ancestor in _ancestors(node)
            if ancestor.type in {"method_declaration", "constructor_declaration"}
        ),
        None,
    )
    if method is None or root.has_error:
        return False
    if xss_output_only and not xss_sink_line_proof:
        sink_names = {"write", "print", "println", "append", "printf", "format"}
        writer_names = {
            _identifier(node.child_by_field_name("name"))
            for node in _walk(method)
            if node.type == "variable_declarator"
            and (type_node := node.parent.child_by_field_name("type")) is not None
            and _text(source, type_node).rsplit(".", 1)[-1] in {"Writer", "PrintWriter"}
            and _identifier(node.child_by_field_name("name"))
        }
        sink_lines = sorted({
            node.start_point.row + 1
            for node in _walk(method)
            if node.type == "method_invocation"
            and _identifier(node.child_by_field_name("name")) in sink_names
            and (
                ".getWriter()" in _text(source, node.child_by_field_name("object"))
                or _identifier(node.child_by_field_name("object")) in writer_names
            )
        })
        if not any(sink_line == line for sink_line in sink_lines):
            if not sink_lines:
                return False
            return all(
                finding_uses_only_proven_dead_java_input(
                    path,
                    sink_line,
                    seeded_names=seeded_names,
                    sink_method_names=sink_method_names,
                    xss_output_only=True,
                    xss_sink_line_proof=True,
                )
                for sink_line in sink_lines
            )
    method_text = _text(source, method)
    cookie_source_present = "getCookies(" in method_text and "getValue(" in method_text
    dead = _dead_assignments(method, source, cookie_source_present, seeded_names)

    sink_names = _sink_variables(method, source, line, sink_method_names, xss_output_only)
    if not sink_names:
        if xss_output_only:
            output_calls = [
                node for node in _walk(method)
                if node.type == "method_invocation"
                and node.start_point.row + 1 <= line <= node.end_point.row + 1
                and _identifier(node.child_by_field_name("name"))
                in {"write", "print", "println", "append", "printf", "format"}
            ]
            if output_calls:
                tainted_names = _source_variables(method, source, cookie_source_present, seeded_names)
                return all(
                    not _is_tainted_expression(argument, tainted_names, source, cookie_source_present)
                    for call in output_calls
                    for argument in _children(call.child_by_field_name("arguments"))
                )
        return False
    before_sink: dict[str, list[tuple[int, Node]]] = {}
    for name, expression in _assignment_pairs(method):
        if expression.end_point.row + 1 < line:
            before_sink.setdefault(name, []).append((expression.end_byte, expression))
    dependencies: set[str] = set()
    pending = list(sink_names)
    while pending:
        name = pending.pop()
        if name in dependencies:
            continue
        dependencies.add(name)
        assignments = before_sink.get(name, [])
        if assignments:
            _offset, expression = max(assignments, key=lambda item: item[0])
            pending.extend(_expression_identifiers(expression) - dependencies)

    # Semgrep correctly carries taint through collections but conservatively
    # taints the whole collection after any mutation. Prove direct get() values
    # from local collection models before dropping such a finding.
    tainted_names = _source_variables(method, source, cookie_source_present, seeded_names)
    safe_collection_outputs = {
        name
        for name in before_sink
        if (
            _helper_returns_safe_literal_list_value(method, source, tainted_names, target_name=name)
            or _helper_returns_safe_literal_map_value(method, source, tainted_names, target_name=name)
        )
    }
    safe_outputs = set(safe_collection_outputs)
    if xss_output_only:
        for name, assignments in before_sink.items():
            if not assignments:
                continue
            _offset, expression = max(assignments, key=lambda item: item[0])
            if any(
                parent.type in {
                    "if_statement", "switch_statement", "switch_expression", "try_statement",
                    "for_statement", "enhanced_for_statement", "while_statement", "do_statement",
                }
                for parent in _ancestors(expression)
                if parent is not method
            ):
                continue
            if any(
                call.type == "method_invocation"
                and _identifier(call.child_by_field_name("name")) == "get"
                for call in _walk(expression)
            ):
                continue
            if not _is_tainted_expression(expression, tainted_names, source, cookie_source_present):
                safe_outputs.add(name)
    # Preserve the proof through local aliases such as `Object[] args = {value,
    # "constant"}` or `String output = value.toString()`. Only propagate from
    # already-proven-safe locals; unknown expressions remain untouched.
    changed = True
    while changed:
        changed = False
        for name, assignments in before_sink.items():
            if name in safe_outputs:
                continue
            # Every assignment before the sink must be a safe alias: the last
            # one may sit in a branch that does not run.
            if all(_is_safe_alias(expression, safe_outputs) for _offset, expression in assignments):
                safe_outputs.add(name)
                changed = True
    if safe_outputs:
        list_names = {
            name
            for node in _walk(method)
            if node.type == "variable_declarator"
            and (value := node.child_by_field_name("value")) is not None
            and (name := _identifier(node.child_by_field_name("name")))
            and ("ArrayList" in _text(source, value) or "LinkedList" in _text(source, value))
        }
        map_names = {
            name
            for node in _walk(method)
            if node.type == "variable_declarator"
            and (value := node.child_by_field_name("value")) is not None
            and (name := _identifier(node.child_by_field_name("name")))
            and "HashMap" in _text(source, value)
        }
        tainted_lists = {
            _identifier(node.child_by_field_name("object"))
            for node in _walk(method)
            if node.type == "method_invocation"
            and _identifier(node.child_by_field_name("name")) == "add"
            and _identifier(node.child_by_field_name("object")) in list_names
            and (arguments := node.child_by_field_name("arguments")) is not None
            and _children(arguments)
            # The item is the last argument, also for add(index, item).
            and _is_tainted_expression(_children(arguments)[-1], tainted_names, source, cookie_source_present)
        }
        tainted_maps = {
            _identifier(node.child_by_field_name("object"))
            for node in _walk(method)
            if node.type == "method_invocation"
            and _identifier(node.child_by_field_name("name")) == "put"
            and _identifier(node.child_by_field_name("object")) in map_names
            and (arguments := node.child_by_field_name("arguments")) is not None
            and len(_children(arguments)) >= 2
            and _is_tainted_expression(_children(arguments)[-1], tainted_names, source, cookie_source_present)
        }

        def depends_on_tainted_list_get(name: str, visited: set[str] | None = None) -> bool:
            if name in safe_collection_outputs:
                return False
            visited = set() if visited is None else visited
            if name in visited:
                return False
            visited.add(name)
            for _offset, expression in before_sink.get(name, []):
                if any(
                    call.type == "method_invocation"
                    and _identifier(call.child_by_field_name("name")) == "get"
                    and _identifier(call.child_by_field_name("object")) in tainted_lists | tainted_maps
                    for call in _walk(expression)
                ):
                    return True
                if any(depends_on_tainted_list_get(dep, visited) for dep in _expression_identifiers(expression)):
                    return True
            return False

        # An opaque call can appear locally untainted even though one of its
        # arguments was derived through a tainted collection read. Keep that
        # collection uncertainty out of the generic overwrite proof; exact
        # locally proven safe collection outputs remain eligible.
        safe_outputs = safe_collection_outputs | {
            name for name in safe_outputs - safe_collection_outputs
            if not depends_on_tainted_list_get(name)
        }
        potentially_tainted_outputs = {
            name for name in sink_names
            if name in tainted_names or depends_on_tainted_list_get(name)
        }
        proven_safe_sink_outputs = set(sink_names) & safe_outputs
        graph_tainted_sink_values = set(sink_names) & set(seeded_names or ())
        if (
            proven_safe_sink_outputs
            and potentially_tainted_outputs <= safe_outputs
            and not graph_tainted_sink_values
        ):
            return True

    if dependencies:
        methods = [
            node for node in _walk(root)
            if node.type == "method_declaration"
        ]
        for assigned_name, assigned_expression in _assignment_pairs(method):
            if assigned_name not in dependencies or assigned_expression.start_byte >= _line_offset(source, line):
                continue
            for call in _walk(assigned_expression):
                if call.type == "method_invocation" and _helper_call_is_constant_after_tainted_branch(
                    call, method, source, tainted_names, methods
                ):
                    dead.append((
                        assigned_name,
                        assigned_expression.end_byte,
                        assigned_expression.end_point.row + 1,
                    ))
                    break
                if (
                    call.type == "method_invocation"
                    and call.start_byte == assigned_expression.start_byte
                    and call.end_byte == assigned_expression.end_byte
                    and _helper_call_returns_independent_value(call, method, source, tainted_names, methods)
                ):
                    dead.append((
                        assigned_name,
                        assigned_expression.end_byte,
                        assigned_expression.end_point.row + 1,
                    ))
                    break

    for name, branch_end, branch_line in dead:
        if name not in dependencies or branch_line >= line:
            continue
        reassigned = any(
            assigned_name == name and branch_end < expression.start_byte < _line_offset(source, line)
            for assigned_name, expression in _assignment_pairs(method)
        )
        if not reassigned:
            return True
    return False


_JAVA_HTML_SANITIZERS = {
    "forHtml",
    "htmlEscape",
    "escapeHtml",
    "escapeHtml4",
    "encodeForHTML",
}


def _helper_returns_html_sanitized_value(helper: Node, source: bytes, seeded_names: set[str]) -> bool:
    """Prove a single-return helper encodes its tainted parameter for HTML."""
    returns = [
        node for node in _walk(helper)
        if node.type == "return_statement" and node.named_children
    ]
    if len(returns) != 1:
        return False
    return_node = returns[0]
    returned = return_node.named_children[0]
    if returned.type == "identifier":
        returned_name = _identifier(returned)
        assignments = [
            (name, expression)
            for name, expression in _assignment_pairs(helper)
            if name == returned_name and expression.start_byte < return_node.start_byte
        ]
        if len(assignments) != 1:
            return False
        expression = assignments[0][1]
        if any(
            parent.type in {"if_statement", "switch_statement", "switch_expression", "try_statement", "for_statement", "while_statement", "do_statement"}
            for parent in _ancestors(expression)
            if parent is not helper
        ):
            return False
    else:
        expression = returned

    # The whole value must be the sanitizer's result. A sanitizer call that
    # only forms part of it (concatenation, a ternary, another call's
    # argument) can still pass raw input through.
    while expression.type == "parenthesized_expression" and len(_children(expression)) == 1:
        expression = _children(expression)[0]
    if (
        expression.type != "method_invocation"
        or _identifier(expression.child_by_field_name("name")) not in _JAVA_HTML_SANITIZERS
    ):
        return False
    arguments = expression.child_by_field_name("arguments")
    sanitizer_args = _children(arguments) if arguments is not None else []
    return bool(
        len(sanitizer_args) == 1
        and _expression_identifiers(sanitizer_args[0]) & seeded_names
    )


def _ancestors(node: Node):
    current = node.parent
    while current is not None:
        yield current
        current = current.parent


def _line_offset(source: bytes, line: int) -> int:
    if line <= 1:
        return 0
    parts = source.splitlines(keepends=True)
    return sum(len(part) for part in parts[: line - 1])
