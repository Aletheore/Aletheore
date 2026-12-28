"""Cross-file Java request-to-response checks backed by Aletheore call edges."""

from __future__ import annotations

from pathlib import Path

import tree_sitter_java
from tree_sitter import Language, Node, Parser

from aletheore.call_edges import build_call_graph
from aletheore.scanner.graph import _iter_source_files
from aletheore.static_analysis.native_file_cache import cached_findings
from .java_constant_branch import (
    _assignment_pairs,
    _ancestors,
    _children,
    _dead_assignments,
    _eval_constant,
    _helper_returns_html_sanitized_value,
    _helper_returns_safe_literal_list_value,
    _helper_returns_safe_literal_map_value,
    _identifier,
    _is_tainted_expression,
    _method_parameters,
    _owner_class,
    _text,
    _UNKNOWN,
    _walk,
)

_JAVA_WRITER_METHODS = {"print", "println", "write", "append", "printf", "format"}
_JAVA_HTML_SANITIZERS = {"forHtml", "htmlEscape", "escapeHtml", "escapeHtml4", "encodeForHTML"}
_JAVA_RAW_RENDERING_SANITIZERS = _JAVA_HTML_SANITIZERS | {"escapeMacroClosingSyntax", "escapeWikiMacroTerminator"}
# List methods whose last argument is the item that goes into the list.
_LIST_ITEM_METHODS = {"add", "set", "addAll", "addFirst", "addLast", "offer", "offerFirst", "offerLast", "push"}
# List methods that change a list without putting a new item in it.
_LIST_NON_INSERTING_METHODS = {
    "clear", "remove", "removeAll", "removeIf", "retainAll", "sort", "ensureCapacity", "trimToSize",
    "removeFirst", "removeLast", "poll", "pollFirst", "pollLast", "pop", "reversed", "lastIndexOf",
    "containsAll", "iterator", "listIterator", "stream", "forEach", "toArray", "subList", "equals", "hashCode",
}


def java_graph_xss_findings(repo_path: Path) -> list[dict]:
    """Return Java XSS candidates where an exact local call edge carries a wrapper source.

    The wrapper must return a direct servlet request source. The caller-side
    flow is limited to local assignments and the response writer sinks already
    used by the Java XSS rule. Unresolved and inferred call edges are ignored.
    """
    root = Path(repo_path).resolve()
    try:
        graph = build_call_graph(root, languages=["java"])
    except Exception:  # noqa: BLE001 - an unavailable graph must not fail static analysis
        return []

    parser = Parser(Language(tree_sitter_java.language()))
    parsed: dict[str, tuple[bytes, Node] | None] = {}

    def parsed_file(relative: str) -> tuple[bytes, Node] | None:
        if relative not in parsed:
            candidate = root / relative
            try:
                source = candidate.read_bytes()
                tree = parser.parse(source)
                parsed[relative] = None if tree.root_node.has_error else (source, tree.root_node)
            except (OSError, ValueError):
                parsed[relative] = None
        return parsed[relative]

    def containing_method(source: bytes, tree: Node, line: int, start_line: int | None = None) -> Node | None:
        candidates = [
            node for node in _walk(tree)
            if node.type == "method_declaration"
            and node.start_point.row + 1 <= line <= node.end_point.row + 1
            and (start_line is None or node.start_point.row + 1 == start_line)
        ]
        return min(candidates, key=lambda item: item.end_byte - item.start_byte) if candidates else None

    def source_return(method: Node, source: bytes) -> bool:
        method_text = _text(source, method)
        cookie_source = "getCookies(" in method_text and "getValue(" in method_text
        local_sources: set[str] = set()
        for node in _walk(method):
            if node.type == "variable_declarator":
                value = node.child_by_field_name("value")
                name = _identifier(node.child_by_field_name("name"))
                if name and value is not None and _is_tainted_expression(value, local_sources, source, cookie_source):
                    local_sources.add(name)
        returns = [node for node in _walk(method) if node.type == "return_statement" and node.named_children]
        return any(
            _return_expression_is_unsanitized(node.named_children[0], method, source, local_sources, cookie_source)
            for node in returns
        )

    def _return_expression_is_unsanitized(
        expression: Node,
        method: Node,
        source: bytes,
        local_sources: set[str],
        cookie_source: bool,
    ) -> bool:
        sanitizer_calls = [
            node for node in _walk(expression)
            if node.type == "method_invocation"
            and _identifier(node.child_by_field_name("name")) in _JAVA_HTML_SANITIZERS
        ]
        if sanitizer_calls and sanitizer_calls[0] == expression:
            return False
        returned_name = _identifier(expression)
        if returned_name:
            prior_assignments = [
                value for name, value in _assignment_pairs(method)
                if name == returned_name and value.start_byte < expression.start_byte
            ]
            if prior_assignments:
                last = max(prior_assignments, key=lambda value: value.start_byte)
                if last.type == "method_invocation" and _identifier(last.child_by_field_name("name")) in _JAVA_HTML_SANITIZERS:
                    return False
        return _is_tainted_expression(expression, local_sources, source, cookie_source)

    def assignment_target(method: Node, call: Node) -> str | None:
        matches: list[tuple[int, str]] = []
        for node in _walk(method):
            if node.type == "variable_declarator":
                expression = node.child_by_field_name("value")
                target = _identifier(node.child_by_field_name("name"))
            elif node.type == "assignment_expression":
                expression = node.child_by_field_name("right")
                target = _identifier(node.child_by_field_name("left"))
            else:
                continue
            if (
                expression is not None and target is not None
                and expression.start_byte <= call.start_byte <= call.end_byte <= expression.end_byte
            ):
                matches.append((expression.end_byte - expression.start_byte, target))
        return min(matches)[1] if matches else None

    def writer_names(method: Node, source: bytes) -> set[str]:
        names: set[str] = set()
        for node in _walk(method):
            if node.type != "variable_declarator":
                continue
            name = _identifier(node.child_by_field_name("name"))
            value = node.child_by_field_name("value")
            if name and value is not None and "getWriter(" in _text(source, value):
                names.add(name)
        return names

    findings: dict[tuple[str, int], dict] = {}
    target_kinds: dict[tuple[str, int], str] = {}

    def target_kind(file_name: str, definition_line: int) -> str:
        key = (file_name, definition_line)
        if key in target_kinds:
            return target_kinds[key]
        data = parsed_file(file_name)
        method = containing_method(*data, definition_line, definition_line) if data is not None else None
        if method is None or data is None:
            target_kinds[key] = "unknown"
            return "unknown"
        source, _tree = data
        if source_return(method, source):
            target_kinds[key] = "source"
            return "source"
        parameters = _method_parameters(method) or []
        if parameters and _helper_returns_html_sanitized_value(method, source, set(parameters)):
            target_kinds[key] = "sanitizer"
            return "sanitizer"
        if parameters and _helper_returns_independent_value(method, source, set(parameters)):
            target_kinds[key] = "safe"
            return "safe"
        target_kinds[key] = "unknown"
        return "unknown"

    def _helper_returns_independent_value(method: Node, source: bytes, parameters: set[str]) -> bool:
        if _helper_returns_safe_literal_list_value(method, source, parameters):
            return True
        if _helper_returns_safe_literal_map_value(method, source, parameters):
            return True
        returns = [node for node in _walk(method) if node.type == "return_statement" and node.named_children]
        if returns and _helper_return_is_independent_of_parameters(method, source, parameters, returns):
            # Do not carry a caller's request taint through a helper unless
            # that argument can reach one of its returns. Other source-return
            # edges are still analyzed independently. The dependency walk is
            # a may-flow union across writes, so overwrites can keep a hint
            # alive but cannot erase a possible parameter-to-return flow.
            return True
        cookie_source = "getCookies(" in _text(source, method) and "getValue(" in _text(source, method)
        dead = _dead_assignments(method, source, cookie_source, parameters)
        if len(returns) != 1:
            return False
        returned = _identifier(returns[0].named_children[0])
        if returned is None:
            return False
        return any(
            name == returned
            and branch_line < returns[0].start_point.row + 1
            and not any(
                assigned_name == returned
                and branch_end < assigned_expression.start_byte < returns[0].start_byte
                for assigned_name, assigned_expression in _assignment_pairs(method)
            )
            for name, branch_end, branch_line in dead
        )

    def _helper_return_is_independent_of_parameters(
        method: Node,
        source: bytes,
        parameters: set[str],
        returns: list[Node],
    ) -> bool:
        nodes = list(_walk(method))
        if any(
            node.type == "assignment_expression"
            and (left := node.child_by_field_name("left")) is not None
            and left.type in {"array_access", "field_access"}
            for node in nodes
        ):
            # Without a heap model, field and array writes can carry a value
            # to a later read that has no local assignment edge.
            return False
        dependencies: dict[str, set[str]] = {name: {name} for name in parameters}
        assignments = _assignment_pairs(method)
        local_names = set(parameters)
        local_names.update(
            name
            for node in nodes
            if node.type == "variable_declarator"
            and (name := _identifier(node.child_by_field_name("name"))) is not None
        )
        changed = True
        while changed:
            changed = False
            for name, expression in assignments:
                stack = [expression]
                names: set[str] = set()
                while stack:
                    current = stack.pop()
                    if current.type == "identifier":
                        names.add(current.text.decode("utf-8", errors="replace"))
                    stack.extend(_children(current))
                propagated = set().union(*(dependencies.get(item, set()) for item in names))
                target = dependencies.setdefault(name, set())
                before = len(target)
                target.update(propagated)
                changed |= len(target) != before
            for call in (node for node in nodes if node.type == "method_invocation"):
                arguments = call.child_by_field_name("arguments")
                argument_names: set[str] = set()
                for argument in _children(arguments) if arguments is not None else ():
                    stack = [argument]
                    while stack:
                        current = stack.pop()
                        if current.type == "identifier":
                            argument_names.add(current.text.decode("utf-8", errors="replace"))
                        stack.extend(_children(current))
                propagated = set().union(*(dependencies.get(item, set()) for item in argument_names))
                if not propagated:
                    continue
                receiver_node = call.child_by_field_name("object")
                receiver = _identifier(receiver_node)
                method_name = _identifier(call.child_by_field_name("name"))
                if receiver in local_names:
                    target = dependencies.setdefault(receiver, set())
                    before = len(target)
                    target.update(propagated)
                    changed |= len(target) != before
                elif not (
                    method_name in {"decodeBase64", "encodeBase64"}
                    and "org.apache.commons.codec.binary.Base64" in _text(source, receiver_node)
                ):
                    # A tainted argument passed to an opaque receiver or
                    # static helper may escape through ambient state.
                    return False
            for creation in (node for node in nodes if node.type == "object_creation_expression"):
                arguments = creation.child_by_field_name("arguments")
                argument_names: set[str] = set()
                for argument in _children(arguments) if arguments is not None else ():
                    stack = [argument]
                    while stack:
                        current = stack.pop()
                        if current.type == "identifier":
                            argument_names.add(current.text.decode("utf-8", errors="replace"))
                        stack.extend(_children(current))
                propagated = set().union(*(dependencies.get(item, set()) for item in argument_names))
                if not propagated:
                    continue
                type_node = creation.child_by_field_name("type")
                type_name = _text(source, type_node).split("<", 1)[0]
                if type_name not in {
                    "String", "StringBuilder", "StringBuffer",
                    "java.lang.String", "java.lang.StringBuilder", "java.lang.StringBuffer",
                    "java.util.ArrayList", "java.util.LinkedList", "java.util.HashMap", "java.util.HashSet",
                }:
                    return False

        for returned in returns:
            stack = [returned.named_children[0]]
            while stack:
                current = stack.pop()
                if current.type == "identifier":
                    name = current.text.decode("utf-8", errors="replace")
                    if dependencies.get(name):
                        return False
                stack.extend(_children(current))
        return True

    sanitizer_call_sites = {
        (edge.caller_file, edge.caller, edge.line)
        for edge in graph.edges
        if edge.confidence in {"resolved", "exact"}
        and target_kind(edge.callee_file, edge.callee_line) in {"sanitizer", "safe"}
    }
    for edge in graph.edges:
        if edge.confidence not in {"resolved", "exact"}:
            continue
        target_key = (edge.callee_file, edge.callee_line)
        if target_kind(*target_key) != "source":
            continue

        caller_data = parsed_file(edge.caller_file)
        if caller_data is None:
            continue
        source, tree = caller_data
        method = containing_method(source, tree, edge.line)
        if method is None:
            continue
        call_name = edge.callee.rsplit(".", 1)[-1]
        candidates = [
            node for node in _walk(method)
            if node.type == "method_invocation"
            and (name_node := node.child_by_field_name("name")) is not None
            and name_node.start_point.row + 1 == edge.line
            and _identifier(name_node) == call_name
        ]
        if len(candidates) > 1:
            # Several calls of the same name on one line: the edge's column
            # says which one it is, and without a match the flow is unknown.
            candidates = [
                node for node in candidates
                if node.child_by_field_name("name").start_point.column == edge.col
            ]
        if len(candidates) != 1:
            continue
        source_call = candidates[0]
        target_name = assignment_target(method, source_call)
        if target_name is None:
            continue

        def is_sanitizer_call(node: Node, caller_file: str = edge.caller_file, caller_name: str = edge.caller) -> bool:
            if node.type != "method_invocation":
                return False
            if _identifier(node.child_by_field_name("name")) in _JAVA_HTML_SANITIZERS:
                return True
            return (caller_file, caller_name, node.start_point.row + 1) in sanitizer_call_sites

        def unsanitized_identifiers(expression: Node, is_sanitizer_call=is_sanitizer_call) -> set[str]:
            # Names read outside every sanitizer call. A sanitizer that covers
            # only part of the value (escapeHtml(s) + s) leaves the rest raw.
            names: set[str] = set()
            stack = [expression]
            while stack:
                current = stack.pop()
                if is_sanitizer_call(current):
                    continue
                if current.type == "identifier":
                    names.add(current.text.decode("utf-8", errors="replace"))
                stack.extend(current.named_children)
            return names

        tainted = {target_name}
        list_kinds = ("ArrayList", "LinkedList")
        list_names: set[str] = set()
        for node in _walk(method):
            if node.type == "variable_declarator":
                name = _identifier(node.child_by_field_name("name"))
                value = node.child_by_field_name("value")
            elif node.type == "assignment_expression":
                name = _identifier(node.child_by_field_name("left"))
                value = node.child_by_field_name("right")
            else:
                continue
            if name and value is not None and value.type == "object_creation_expression" and any(
                kind in _text(source, value.child_by_field_name("type") or value) for kind in list_kinds
            ):
                list_names.add(name)
        list_values: dict[str, list[str]] = {name: [] for name in list_names}
        # A list whose contents the model can no longer follow exactly. Reads
        # from it are tainted if a tainted item ever went in, unknown if not.
        unmodelled: set[str] = set()
        ever_tainted: set[str] = set()
        list_contexts: dict[str, tuple[int, ...] | None] = {name: None for name in list_names}
        # Names that point at the same list object, so a tainted item put in
        # through one name shows through every other.
        aliases: dict[str, set[str]] = {name: {name} for name in list_names}

        def mark_tainted(name: str, aliases: dict[str, set[str]] = aliases, ever_tainted: set[str] = ever_tainted) -> None:
            ever_tainted.update(aliases.get(name, {name}))

        writers = writer_names(method, source)

        def list_context(node: Node, method: Node = method) -> tuple[int, ...]:
            # Name each control statement on the path by the branch taken
            # through it, so the then and else arms of one if, or two cases of
            # one switch, never share a context.
            path: list[int] = []
            child = node
            for parent in _ancestors(node):
                if parent is method:
                    break
                if parent.type in {
                    "if_statement", "switch_statement", "switch_expression", "for_statement",
                    "enhanced_for_statement", "while_statement", "do_statement", "try_statement",
                    "ternary_expression", "switch_block_statement_group", "switch_rule",
                }:
                    path.append(child.start_byte)
                child = parent
            return tuple(path)

        def list_reads(
            expression: Node, list_values: dict[str, list[str]] = list_values, is_sanitizer_call=is_sanitizer_call,
        ) -> list[Node]:
            reads: list[Node] = []
            stack = [expression]
            while stack:
                current = stack.pop()
                if is_sanitizer_call(current):
                    continue
                if (
                    current.type == "method_invocation"
                    and _identifier(current.child_by_field_name("name")) == "get"
                    and _identifier(current.child_by_field_name("object")) in list_values
                ):
                    reads.append(current)
                stack.extend(current.named_children)
            return reads

        def read_status(
            call: Node,
            list_values: dict[str, list[str]] = list_values,
            unmodelled: set[str] = unmodelled,
            ever_tainted: set[str] = ever_tainted,
            source: bytes = source,
            list_contexts: dict[str, tuple[int, ...] | None] = list_contexts,
            list_context=list_context,
        ) -> str:
            receiver = _identifier(call.child_by_field_name("object"))
            if receiver in unmodelled:
                return "tainted" if receiver in ever_tainted else "unknown"
            if list_contexts[receiver] != list_context(call):
                return "tainted" if receiver in ever_tainted else "unknown"
            arguments = call.child_by_field_name("arguments")
            args = _children(arguments) if arguments is not None else []
            index = _eval_constant(args[0], source, {}) if len(args) == 1 else None
            values = list_values[receiver]
            if isinstance(index, int) and not isinstance(index, bool) and 0 <= index < len(values):
                return values[index]
            return "tainted" if receiver in ever_tainted else "unknown"

        def expression_status(
            expression: Node,
            tainted: set[str] = tainted,
            unsanitized_identifiers=unsanitized_identifiers,
            list_reads=list_reads,
            read_status=read_status,
        ) -> str:
            """Return tainted, safe or unknown for a value read at this point."""
            if unsanitized_identifiers(expression) & tainted:
                return "tainted"
            statuses = [read_status(call) for call in list_reads(expression)]
            if "tainted" in statuses:
                return "tainted"
            if "unknown" in statuses:
                return "unknown"
            return "safe"

        # Walk assignments, list changes and sinks in source order from the
        # end of the source call, so each sink sees the taint that holds where
        # it runs.
        events = sorted(
            (
                node for node in _walk(method)
                if node.start_byte > source_call.end_byte
                and (
                    node.type in {"assignment_expression", "variable_declarator"}
                    or node.type == "method_invocation"
                )
            ),
            key=lambda node: node.start_byte,
        )
        sinks: list[Node] = []
        for event in events:
            if event.type == "method_invocation":
                method_name = _identifier(event.child_by_field_name("name"))
                receiver_node = event.child_by_field_name("object")
                arguments = event.child_by_field_name("arguments")
                args = _children(arguments) if arguments is not None else []
                receiver = _identifier(receiver_node)
                # A list handed to another call may be changed there.
                for arg in args:
                    if _identifier(arg) in list_values:
                        unmodelled.add(_identifier(arg))
                if method_name in _JAVA_WRITER_METHODS and receiver not in list_values:
                    receiver_text = _text(source, receiver_node) if receiver_node is not None else ""
                    if "getWriter(" not in receiver_text and receiver not in writers:
                        continue
                    if arguments is not None and expression_status(arguments) == "tainted":
                        sinks.append(event)
                    continue
                if receiver not in list_values or method_name in {"get", "size", "isEmpty", "contains", "indexOf"}:
                    continue
                # Only the item that goes in can taint the list, never an
                # index, a predicate or a comparator.
                if method_name in _LIST_ITEM_METHODS:
                    item_args = args[-1:]
                elif method_name in _LIST_NON_INSERTING_METHODS:
                    item_args = []
                else:
                    item_args = args
                if any(expression_status(arg) == "tainted" for arg in item_args):
                    mark_tainted(receiver)
                if receiver in unmodelled:
                    continue
                context = list_context(event)
                previous_context = list_contexts[receiver]
                if previous_context is None:
                    list_contexts[receiver] = context
                elif previous_context != context:
                    unmodelled.add(receiver)
                    continue
                values = list_values[receiver]
                if method_name == "clear" and not args:
                    values.clear()
                elif method_name == "add" and len(args) in {1, 2}:
                    index = len(values) if len(args) == 1 else _eval_constant(args[0], source, {})
                    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index <= len(values):
                        unmodelled.add(receiver)
                        continue
                    status = expression_status(args[-1])
                    if status == "safe" and _eval_constant(args[-1], source, {}) is _UNKNOWN:
                        status = "unknown"
                    values.insert(index, status)
                elif method_name == "remove" and len(args) == 1:
                    index = _eval_constant(args[0], source, {})
                    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(values):
                        unmodelled.add(receiver)
                        continue
                    values.pop(index)
                else:
                    # set, addAll, removeIf, sort and the rest are not modelled.
                    unmodelled.add(receiver)
                continue

            conditional = any(parent.type in {
                "if_statement", "switch_statement", "switch_expression", "for_statement", "enhanced_for_statement",
                "while_statement", "do_statement", "try_statement",
            } for parent in _ancestors(event) if parent is not method)
            is_declaration = event.type == "variable_declarator"
            left = _identifier(event.child_by_field_name("name" if is_declaration else "left"))
            right = event.child_by_field_name("value" if is_declaration else "right")
            if not left or right is None:
                continue
            if left in list_values:
                if is_declaration and conditional:
                    # A local declared in a nested block can shadow a field
                    # of the same name, which is what the name means again
                    # once the block ends. Uses outside the block are then
                    # about another list.
                    scope = event.parent.parent if event.parent is not None else None
                    if scope is not None and any(
                        node.type == "identifier"
                        and _identifier(node) == left
                        and not (scope.start_byte <= node.start_byte < scope.end_byte)
                        for node in _walk(method)
                    ):
                        unmodelled.update(aliases[left])
                        continue
                # A new list object starts empty; anything else is not modelled.
                if (is_declaration or not conditional) and right.type == "object_creation_expression" and not (
                    right.child_by_field_name("arguments") is not None
                    and _children(right.child_by_field_name("arguments"))
                ):
                    aliases[left].discard(left)
                    aliases[left] = {left}
                    list_values[left] = []
                    unmodelled.discard(left)
                    ever_tainted.discard(left)
                elif right.type == "identifier" and _identifier(right) in list_values:
                    # Both names now point at one list object. After a
                    # conditional alias either object may be the one read, so
                    # the old contents of the left name still count.
                    was_tainted = conditional and left in ever_tainted
                    aliases[left].discard(left)
                    shared = aliases[_identifier(right)]
                    # Judge the shared object before the left name joins it,
                    # so the left name's old contents don't leak into it.
                    shared_tainted = bool(shared & ever_tainted)
                    shared.add(left)
                    aliases[left] = shared
                    unmodelled.update(shared)
                    if was_tainted or shared_tainted:
                        ever_tainted.update(shared)
                    else:
                        ever_tainted.discard(left)
                else:
                    unmodelled.add(left)
                    if expression_status(right) == "tainted":
                        mark_tainted(left)
                continue
            if right.type == "identifier" and _identifier(right) in list_values and _identifier(right) in ever_tainted:
                # A plain copy of a list that holds a tainted item.
                tainted.add(left)
                continue
            status = expression_status(right)
            if status == "tainted":
                tainted.add(left)
            elif status == "safe" and not conditional:
                tainted.discard(left)

        for node in sinks:
            relative = edge.caller_file.replace("\\", "/")
            key = (relative, node.start_point.row + 1)
            findings[key] = {
                "check_id": "java-xss-taint",
                "path": str(root / relative),
                "start": {"line": node.start_point.row + 1, "col": node.start_point.column + 1},
                "end": {"line": node.end_point.row + 1, "col": node.end_point.column + 1},
                "extra": {
                    "severity": "WARNING",
                    "message": "Request data returned by a local helper reaches a raw response writer.",
                    "metadata": {"category": "security", "confidence": "MEDIUM", "cwe": "CWE-79", "hint": True},
                },
            }
    return list(findings.values())


def java_raw_html_printer_findings(repo_path: Path) -> list[dict]:
    """Find public HTML-printer overrides that forward a String parameter raw.

    This is a dangerous-API candidate, not a route-to-sink proof: callers may
    supply markup that closes an enclosing rendering macro. Keep the check
    narrow to public ``printRaw(String)`` overrides in HTML-named classes and
    suppress a direct parameter forward only when the latest prior assignment
    calls an explicitly modeled HTML or wiki-macro sanitizer.
    """
    root = Path(repo_path).resolve()
    parser_language = Language(tree_sitter_java.language())
    jobs: list[tuple[Path, str]] = []
    for candidate in _iter_source_files(root):
        path = Path(candidate)
        if path.suffix != ".java":
            continue
        jobs.append((path, path.relative_to(root).as_posix()))

    def analyze(path: Path, relative: str) -> tuple[list[dict], str | None]:
        try:
            source = path.read_bytes()
            tree = Parser(parser_language).parse(source)
        except (OSError, ValueError, RecursionError) as error:
            return [], f"Java source could not be parsed ({type(error).__name__})"
        if tree.root_node.has_error:
            return [], "Java syntax errors prevent raw HTML printer analysis"
        findings: list[dict] = []
        for method in _walk(tree.root_node):
            if method.type != "method_declaration" or _identifier(method.child_by_field_name("name")) != "printRaw":
                continue
            owner, _owner_node = _owner_class(method)
            if owner is None or "html" not in owner.casefold():
                continue
            modifiers = next((child for child in method.named_children if child.type == "modifiers"), None)
            if modifiers is None or "public" not in _text(source, modifiers).split():
                continue
            parameters = method.child_by_field_name("parameters")
            if parameters is None:
                continue
            string_parameters = {
                _identifier(parameter.child_by_field_name("name"))
                for parameter in parameters.named_children
                if parameter.type == "formal_parameter"
                and _text(source, parameter.child_by_field_name("type")).rsplit(".", 1)[-1] == "String"
            }
            string_parameters.discard(None)
            if not string_parameters:
                continue
            body = method.child_by_field_name("body")
            if body is None:
                continue
            assignments = [
                node for node in _walk(body)
                if node.type == "assignment_expression"
            ]
            for call in _walk(body):
                if call.type != "method_invocation" or _identifier(call.child_by_field_name("name")) != "printRaw":
                    continue
                receiver = call.child_by_field_name("object")
                if receiver is None or _text(source, receiver) != "super":
                    continue
                arguments = call.child_by_field_name("arguments")
                values = arguments.named_children if arguments is not None else []
                if len(values) != 1:
                    continue
                parameter = _identifier(values[0])
                if parameter not in string_parameters:
                    continue
                prior_assignments = [
                    node for node in assignments
                    if node.start_byte < call.start_byte
                    and _identifier(node.child_by_field_name("left")) == parameter
                ]
                latest = max(prior_assignments, key=lambda node: node.start_byte) if prior_assignments else None
                value = latest.child_by_field_name("right") if latest is not None else None
                sanitizer = (
                    _identifier(value.child_by_field_name("name"))
                    if value is not None and value.type == "method_invocation" else None
                )
                conditional_assignment = latest is not None and any(
                    ancestor.type in {
                        "if_statement", "switch_statement", "switch_expression", "for_statement",
                        "enhanced_for_statement", "while_statement", "do_statement", "try_statement",
                        "catch_clause", "ternary_expression", "lambda_expression",
                    }
                    for ancestor in _ancestors(latest)
                )
                if sanitizer in _JAVA_RAW_RENDERING_SANITIZERS and not conditional_assignment:
                    continue
                line = call.start_point.row + 1
                findings.append({
                    "check_id": "java-raw-html-printer-parameter",
                    "path": relative,
                    "start": {"line": line, "col": call.start_point.column + 1},
                    "end": {"line": line, "col": call.end_point.column + 1},
                    "extra": {
                        "severity": "WARNING",
                        "message": (
                            "A public HTML printer forwards its raw String parameter directly to a superclass raw-output "
                            "method. If callers can supply wiki markup, a closing macro may escape the enclosing output context."
                        ),
                        "metadata": {
                            "category": "security",
                            "confidence": "MEDIUM",
                            "cwe": "CWE-95",
                            "evidence_type": "dangerous_api_variable_input",
                            "fix": "Escape closing macro syntax and dangerous trailing prefixes before forwarding raw content.",
                            "references": ["https://github.com/xwiki/xwiki-rendering/security/advisories/GHSA-26vp-8gxg-v4pg"],
                        },
                    },
                })
        return findings, None

    result = cached_findings(
        root,
        kind="static_java_raw_html_printer",
        module_file=__file__,
        jobs=jobs,
        analyze=analyze,
        failure_label="Java raw HTML printer",
    )
    return result["findings"]
