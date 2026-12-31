"""Cross-file data-flow edges for the code graph: argument-to-parameter and return-to-caller, with provenance.

A call edge (``aletheore.call_edges``) says *which definition* a call reaches. This module adds *which values* cross
that edge, for every call site the graph-taint function index can read, in all 13 graph languages:

``argument``   the expression written at the call initializes one parameter of the callee
               (``from`` = the argument at the call site, ``to`` = the parameter in the callee);
``receiver``   the object a method is called on becomes the callee's ``self`` / ``this`` / Go receiver;
``return``     a value the callee returns reaches the caller at the call site
               (``from`` = the return expression in the callee, ``to`` = where the caller puts the result:
               assigned to names, returned again, passed as an argument, tested, or discarded).

Every edge carries ``status``:

``exact``      the call edge is ``resolved`` or ``exact`` and the binding follows from the source alone;
``inferred``   the binding is exact but the call edge needed a type step (``confidence: inferred``);

and ``provenance``: the call edge it rests on (caller, callee, line, column, confidence) and the binding rule.

Anything that cannot be decided is an ``unknown`` record, never a guessed edge:

``ambiguous_dispatch``    several repository definitions are candidates for one call (an interface, an override, a
                          dynamic receiver) and the call graph pinned none;
``unresolved_dispatch``   one repository definition shares the called name but the call graph could not pin it;
``callee_not_indexed``    the call graph names a callee the function index did not read (an unparsed file, a
                          name defined twice);
``call_site_not_located`` the call graph has an edge whose call expression could not be found again;
``binding``               the call is resolved but an argument or parameter binding is not static (a spread, a
                          keyword splat, an arity or label mismatch, a multi-value call);
``returns_not_modeled``   the callee's returned values could not be enumerated.

Calls whose name no repository definition has are counted as ``external`` and not listed. The shape is documented in
``docs/graph-dataflow-edges.md``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from tree_sitter import Node

from aletheore.call_edges.model import CallEdge, CallGraph
from aletheore.safe_io import read_bytes_or_none
from aletheore.static_analysis.graph_dataflow_binding import (
    GROUPS,
    LANGUAGES,
    Arg,
    ArgBinding,
    CallBinding,
    Param,
    bind_call,
    parameter_specs,
)

SCHEMA = "aletheore.graph-dataflow-edges/1"
MAX_RECORDS = 200_000
MAX_EXPRESSION = 160
MAX_CANDIDATES = 8
TRUSTED = frozenset({"resolved", "exact"})

_RESULT_WRAPPERS = {
    "parenthesized_expression", "await_expression", "await", "try_expression", "try", "non_null_assertion",
    "as_expression", "cast_expression", "type_assertion_expression", "parenthesized_statements", "force_unwrap",
    "postfix_unary_expression", "postfix_expression", "type_cast_expression", "satisfies_expression",
    "non_null_expression",
}
_RETURNS = {"return_statement", "return_expression", "return", "control_transfer_statement", "jump_expression"}
_DISCARD = {"expression_statement"}
_CONDITIONS = {
    "if_statement", "while_statement", "if_expression", "while_expression", "if", "unless", "while", "until",
    "guard_statement", "do_while_statement", "if_modifier", "unless_modifier", "conditional_expression",
    "ternary_expression", "condition_clause",
}
_ASSIGN_VALUE_FIELDS = ("right", "value", "result", "initializer")
_ASSIGN_TARGET_FIELDS = ("left", "name", "pattern", "declarator", "target")
_ASSIGNMENTS = {
    "assignment", "augmented_assignment", "named_expression", "variable_declarator", "assignment_expression",
    "augmented_assignment_expression", "short_var_declaration", "assignment_statement", "var_spec", "const_spec",
    "operator_assignment", "let_declaration", "compound_assignment_expr", "property_declaration", "init_declarator",
    "local_variable_declaration", "variable_declaration", "lexical_declaration", "equals_value_clause",
}
_ARGUMENT_CONTAINERS = {
    "argument_list", "arguments", "value_arguments", "value_argument", "argument", "keyword_argument", "pair",
    "spread_element", "list_splat", "splat_argument", "variadic_argument",
}
_CALL_TYPES = {
    "call", "call_expression", "method_invocation", "object_creation_expression", "invocation_expression",
    "function_call_expression", "member_call_expression", "scoped_call_expression", "nullsafe_member_call_expression",
    "new_expression", "macro_invocation", "constructor_invocation", "method_call",
}
_TUPLE_RETURNS = {"expression_list", "tuple", "tuple_expression", "pattern_list"}
_IDENT = re.compile(r"[$@]{0,2}[A-Za-z_][A-Za-z0-9_]*")
_KEYWORDS = {
    "self", "this", "true", "false", "null", "nil", "None", "True", "False", "return", "new", "await", "try", "let",
    "var", "val", "const", "mut", "ref", "out", "in", "as", "is", "not", "and", "or", "if", "else", "fn", "func",
}


def _text(source: bytes, node: Node | None) -> str:
    if node is None:
        return ""
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _short(source: bytes, node: Node | None) -> str:
    text = " ".join(_text(source, node).split())
    return text if len(text) <= MAX_EXPRESSION else text[:MAX_EXPRESSION - 1] + "\u2026"


def _mentions(source: bytes, node: Node | None) -> list[str]:
    """Identifiers an expression reads (``$x`` -> ``x``, ``@x`` -> ``@x``), in order, without keywords."""
    if node is None:
        return []
    found: list[str] = []
    stack = [node]
    while stack:
        current = stack.pop()
        if current.type in {"string", "string_literal", "comment", "line_comment", "block_comment", "string_content",
                            "interpreted_string_literal", "raw_string_literal", "template_string"} and current is not node:
            # interpolations inside strings still read names
            stack.extend(reversed([c for c in current.named_children if "interpolation" in c.type or "substitution" in c.type]))
            continue
        if not current.named_children and _IDENT.fullmatch(_text(source, current) or ""):
            name = _text(source, current).lstrip("$")
            if name not in _KEYWORDS and name not in found:
                found.append(name)
        stack.extend(reversed(current.named_children))
    return found


_HEADER_LANGUAGES: dict[tuple[str, int], str] = {}


def file_language(path: str, group: str, source: bytes | None = None) -> str:
    from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION

    suffix = Path(path).suffix
    if suffix == ".h" and group == "c_cpp" and source is not None:
        key = (path, hash(source))
        if key not in _HEADER_LANGUAGES:
            from aletheore.static_analysis.graph_taint_c_cpp import header_language

            if len(_HEADER_LANGUAGES) > 4096:
                _HEADER_LANGUAGES.clear()
            _HEADER_LANGUAGES[key] = header_language(source)
        return _HEADER_LANGUAGES[key]
    if suffix in LANGUAGE_BY_EXTENSION:
        language = LANGUAGE_BY_EXTENSION[suffix][0]
        if language in LANGUAGES:
            return language
    return GROUPS[group][0]


def _point(node: Node | None) -> dict:
    if node is None:
        return {"line": 0, "col": 0}
    return {"line": node.start_point[0] + 1, "col": node.start_point[1]}


def _edge_provenance(edge: CallEdge, rule: str | None = None) -> dict:
    found = {
        "call_edge": {
            "caller_file": edge.caller_file, "caller": edge.caller, "line": edge.line, "col": edge.col,
            "callee_file": edge.callee_file, "callee": edge.callee, "callee_line": edge.callee_line,
            "confidence": edge.confidence,
        },
        "source": "scip" if edge.confidence == "exact" else "tree-sitter",
    }
    if rule is not None:
        found["rule"] = rule
    return found


# ------------------------------------------------------------------------------------------------ result use site


def result_use(group: str, call: Node, source: bytes, caller_returns: set[tuple[int, int]]) -> dict:
    """Where the caller puts the value a call returns."""
    node = call
    for _ in range(8):
        parent = node.parent
        if parent is None or parent.type not in _RESULT_WRAPPERS:
            break
        node = parent
    if (node.start_byte, node.end_byte) in caller_returns:
        return {"binding": "returned", "targets": []}
    parent = node.parent
    if parent is not None and parent.type == "expression_list" and len(parent.named_children) == 1:
        node, parent = parent, parent.parent  # Go keeps a lone right-hand value in a list
    if parent is None:
        return {"binding": "expression", "targets": []}
    if parent.type in _RETURNS:
        return {"binding": "returned", "targets": []}
    if parent.type in {"expression_list"} and parent.parent is not None:
        # Go/Python ``a, b = f(), g()``: one element of a right-hand list
        holder = parent.parent
        if holder.type in _RETURNS:
            return {"binding": "returned", "targets": [], "element_index": parent.named_children.index(node)}
        targets = _assignment_targets(holder, parent, source)
        if targets is not None:
            index = [c.start_byte for c in parent.named_children].index(node.start_byte)
            return {"binding": "assigned", "targets": [targets[index]] if index < len(targets) else [],
                    "augmented": holder.type in {"augmented_assignment", "operator_assignment"}}
    targets = _assignment_targets(parent, node, source)
    if targets is not None:
        return {"binding": "assigned", "targets": targets,
                "augmented": parent.type in {"augmented_assignment", "augmented_assignment_expression",
                                             "operator_assignment", "compound_assignment_expr"}}
    if parent.type in _ARGUMENT_CONTAINERS:
        outer = parent
        for _ in range(4):
            if outer is None or outer.type in _CALL_TYPES:
                break
            outer = outer.parent
        if outer is not None and outer.type in _CALL_TYPES:
            return {"binding": "argument", "targets": [], "call": _point(outer)}
    if parent.type in _DISCARD:
        return {"binding": "discarded", "targets": []}
    if parent.type in _CONDITIONS and (parent.child_by_field_name("condition") == node or parent.type == "condition_clause"):
        return {"binding": "condition", "targets": []}
    statement = parent
    while statement is not None and statement.parent is not None and statement.type not in _DISCARD | _ASSIGNMENTS | _RETURNS:
        statement = statement.parent
    return {"binding": "expression", "targets": [], "statement_line": (statement or parent).start_point[0] + 1}


def _assignment_targets(parent: Node, value: Node, source: bytes) -> list[str] | None:
    """The names a declaration or assignment stores ``value`` into, ``None`` when ``value`` is not its right side."""
    if parent.type not in _ASSIGNMENTS:
        return None
    is_value = any(parent.child_by_field_name(name) == value for name in _ASSIGN_VALUE_FIELDS)
    if not is_value and parent.type in {"property_declaration", "assignment", "variable_declarator", "equals_value_clause"}:
        # Kotlin/Swift/C# keep the value as a positional child after "="
        children = list(parent.children)
        eq = next((i for i, child in enumerate(children) if child.type == "="), None)
        is_value = eq is not None and any(child == value for child in children[eq + 1:])
    if not is_value:
        return None
    holder = parent
    if parent.type == "equals_value_clause" and parent.parent is not None:
        holder = parent.parent
    target = None
    for name in _ASSIGN_TARGET_FIELDS:
        target = holder.child_by_field_name(name)
        if target is not None and target != value:
            break
        target = None
    if target is None:
        target = next((child for child in holder.named_children if child != value and child.type in {
            "variable_declaration", "directly_assignable_expression", "identifier", "simple_identifier", "pattern",
            "multi_variable_declaration", "value_binding_pattern"}), None)
    if target is None:
        return []
    if target.type in {"expression_list", "pattern_list", "tuple_pattern", "tuple", "left_assignment_list",
                       "multi_variable_declaration", "array_pattern", "list_pattern"}:
        return [_text(source, child).strip() for child in target.named_children if child.type not in {"comment"}]
    while target.type in {"pointer_declarator", "reference_declarator", "array_declarator", "parenthesized_declarator",
                          "rvalue_reference_declarator"} and target.named_children:
        inner = target.child_by_field_name("declarator") or target.named_children[-1]
        if inner is target:
            break
        target = inner
    if target.type == "variable_declaration":
        inner = next((child for child in target.named_children if child.type in {"identifier", "simple_identifier"}), target)
        return [_text(source, inner).strip()]
    return [" ".join(_text(source, target).split())]


# ------------------------------------------------------------------------------------------------------- export


class _Collector:
    def __init__(self, limit: int, languages: set[str] | None = None) -> None:
        self.edges: list[dict] = []
        self.unknown: list[dict] = []
        self.limit = limit
        # a group can cover more languages than were asked for (c_cpp is C and C++): their records take no room
        self.languages = languages
        self.truncated = False
        self.stats: dict[str, dict] = {}

    def stat(self, language: str) -> dict:
        return self.stats.setdefault(language, {
            "functions": 0, "call_sites": 0, "call_sites_with_edges": 0, "external_call_sites": 0,
            "argument_edges": {"exact": 0, "inferred": 0}, "receiver_edges": {"exact": 0, "inferred": 0},
            "return_edges": {"exact": 0, "inferred": 0}, "default_parameters": 0, "unknown": {},
        })

    def add(self, record: dict, bucket: str) -> None:
        if self.languages is not None and record["language"] not in self.languages:
            return
        stat = self.stat(record["language"])
        if bucket == "unknown":
            stat["unknown"][record["reason"]] = stat["unknown"].get(record["reason"], 0) + 1
        else:
            stat[f"{record['kind']}_edges"][record["status"]] += 1
        if len(self.edges) + len(self.unknown) >= self.limit:
            self.truncated = True
            return
        (self.unknown if bucket == "unknown" else self.edges).append(record)


_BODIES = {"function_body", "block", "compound_statement", "statement_block", "arrow_expression_clause",
           "constructor_body", "method_body"}


def _declaration_only(group: str, function) -> bool:
    """An interface, abstract or protocol method: a signature with no body, which runs only through an override."""
    node = function.node
    if node.type in {"protocol_function_declaration", "function_signature_item"}:
        return True  # a Swift protocol requirement or a Rust trait method without a default body
    if group not in {"java", "kotlin", "csharp", "php", "javascript"}:
        return False
    if node.child_by_field_name("body") is not None:
        return False
    return not any(child.type in _BODIES for child in node.children)


def _returns_void(group: str, function) -> bool:
    """A C, C++, Java or C# function declared ``void``: a ``return f();`` in it hands no value back."""
    node = function.node
    if group == "c_cpp":
        kind = node.child_by_field_name("type")
        declarator = node.child_by_field_name("declarator")
        return (kind is not None and _text(function.source, kind) == "void"
                and declarator is not None and declarator.type == "function_declarator")
    if group in {"java", "csharp"}:
        kind = node.child_by_field_name("type") or node.child_by_field_name("returns")
        return kind is not None and (kind.type == "void_type" or _text(function.source, kind) == "void")
    return False


def _identity(function) -> tuple[str, str, int]:
    """One definition, overloads apart: the function index keys overloads by name alone."""
    return (function.path, function.name, function.line)


def _function_ref(function) -> dict:
    return {"file": function.path, "function": function.name, "line": function.line}


def _call_ref(function, call: Node) -> dict:
    return {"file": function.path, **_point(call), "function": function.name, "function_line": function.line}


def _candidates(group: str, name: str, index: dict[str, list], limit: int = MAX_CANDIDATES) -> list[dict]:
    found = index.get(name, [])
    return [{"file": item.path, "function": item.name, "line": item.line} for item in found[:limit]]


def _definition_index(group: str, flow, unique) -> dict[str, list]:
    functions = getattr(flow, "functions_index", None) or {key: [value] for key, value in unique.items()}
    index: dict[str, list] = {}
    for (_path, name), items in functions.items():
        last = name.replace("::", ".").rsplit(".", 1)[-1].split("/", 1)[0]
        if group == "php":
            last = last.lstrip("$")
        for item in items:
            if not _declaration_only(group, item):
                index.setdefault(last, []).append(item)
    for items in index.values():
        items.sort(key=lambda item: (item.path, item.line))
    return index


def _call_name(group: str, adapter, call: Node, source: bytes) -> str:
    try:
        name, _receiver = adapter.call_parts(call, source)
    except Exception:  # noqa: BLE001 - a malformed node only loses its name
        name = ""
    if not name and call.type == "new_expression":
        constructor = call.child_by_field_name("constructor")
        name = _text(source, constructor).rsplit(".", 1)[-1]
    name = (name or "").split("<", 1)[0].strip()  # ``new Box<>(..)``, ``make<T>(..)``
    name = name.replace("::", ".").rsplit(".", 1)[-1]
    return name.lstrip("$")


def _returns(adapter, function) -> list[tuple[Node, int]] | None:
    try:
        found = adapter.return_expressions(function)
    except Exception:  # noqa: BLE001
        return None
    if found is None:
        return None
    return [item if isinstance(item, tuple) else (item, item.start_byte) for item in found]


def _binding_status(item: ArgBinding, edge_confidence: str) -> str:
    if item.status != "exact":
        return item.status
    return "exact" if edge_confidence in TRUSTED else "inferred"


def _emit_call(collector: _Collector, group: str, flow, caller, call: Node, edge: CallEdge, target,
               caller_returns: set[tuple[int, int]], params_cache: dict) -> None:
    adapter = flow.adapter
    source = caller.source
    language = file_language(caller.path, group, caller.source)
    call_ref = _call_ref(caller, call)
    callee_ref = _function_ref(target)
    key = _identity(target)
    if key not in params_cache:
        params_cache[key] = parameter_specs(group, target)
    binding: CallBinding = bind_call(group, caller, call, target, adapter.call_parts, params_cache[key])
    if not binding.params_readable:
        collector.add({
            "kind": "argument", "status": "unknown", "reason": "binding", "language": language, "call": call_ref,
            "callee": callee_ref, "detail": "; ".join(binding.reasons), "provenance": _edge_provenance(edge),
        }, "unknown")
    if binding.receiver is not None:
        param, node, rule = binding.receiver
        status = "exact" if edge.confidence in TRUSTED else "inferred"
        collector.add({
            "kind": "receiver", "status": status, "language": language, "call": call_ref,
            "from": {**_call_ref(caller, node), "expression": _short(source, node), "mentions": _mentions(source, node)},
            "to": {**callee_ref, "parameter": param.name if param is not None else adapter.this_names and min(adapter.this_names) or "this",
                   "parameter_kind": "receiver", **({"parameter_line": param.line} if param is not None and param.node is not None else {})},
            "provenance": _edge_provenance(edge, rule),
        }, "edge")
    for item in binding.bindings:
        status = _binding_status(item, edge.confidence)
        if status == "default":
            collector.stat(language)["default_parameters"] += 1
            continue
        to = {**callee_ref, "parameter": item.param.name, "parameter_index": item.param.index,
              "parameter_kind": item.param.kind, "parameter_line": item.param.line}
        if isinstance(target, ImplicitConstructor):
            to["implicit_constructor"] = target.kind
        if item.param.by_reference:
            to["by_reference"] = True
        if item.param.destructured:
            to["destructured"] = True
        if status == "unknown":
            record = {"kind": "argument", "status": "unknown", "reason": "binding", "language": language,
                      "call": call_ref, "to": to, "detail": item.reason, "provenance": _edge_provenance(edge, item.rule)}
            if item.arg is not None:
                record["from"] = {**_call_ref(caller, item.arg.node), "expression": _short(source, item.arg.node),
                                  "mentions": _mentions(source, item.arg.node), "argument_index": item.arg.index}
            collector.add(record, "unknown")
            continue
        arg: Arg = item.arg  # exact bindings always carry their argument
        frm = {**_call_ref(caller, arg.node), "expression": _short(source, arg.node), "mentions": _mentions(source, arg.node),
               "argument_index": arg.index}
        if arg.label:
            frm["label"] = arg.label
        if arg.spread:
            frm["spread"] = arg.spread
        if arg.by_reference:
            frm["by_reference"] = True
        record = {"kind": "argument", "status": status, "language": language, "call": call_ref, "from": frm, "to": to,
                  "provenance": _edge_provenance(edge, item.rule)}
        if item.element:
            record["element"] = True
        collector.add(record, "edge")
    for arg, reason in binding.leftover:
        collector.add({
            "kind": "argument", "status": "unknown", "reason": "binding", "language": language, "call": call_ref,
            "from": {**_call_ref(caller, arg.node), "expression": _short(source, arg.node),
                     "mentions": _mentions(source, arg.node), "argument_index": arg.index},
            "callee": callee_ref, "detail": reason, "provenance": _edge_provenance(edge),
        }, "unknown")
    if isinstance(target, ImplicitConstructor) or _returns_void(group, target):
        return  # a constructor with no body returns the new object, which no return statement names
    returns = _returns(adapter, target)
    if returns is None:
        collector.add({
            "kind": "return", "status": "unknown", "reason": "returns_not_modeled", "language": language,
            "call": call_ref, "callee": callee_ref,
            "detail": "the callee's returned values could not be enumerated (exception handlers, generator, or too many)",
            "provenance": _edge_provenance(edge),
        }, "unknown")
        return
    if not returns:
        return
    use = result_use(group, call, source, caller_returns)
    status = "exact" if edge.confidence in TRUSTED else "inferred"
    for expression, _at in returns:
        elements = [expression]
        if expression.type in _TUPLE_RETURNS and len(use.get("targets", [])) == len(expression.named_children) > 1:
            elements = list(expression.named_children)
        for element_index, element in enumerate(elements):
            to = {**call_ref, **use}
            if len(elements) > 1:
                to = {**to, "targets": [use["targets"][element_index]], "target_index": element_index}
            frm = {"file": target.path, **_point(element), "function": target.name, "function_line": target.line,
                   "expression": _short(target.source, element), "mentions": _mentions(target.source, element)}
            if len(elements) > 1:
                frm["element_index"] = element_index
            collector.add({"kind": "return", "status": status, "language": language, "call": call_ref, "from": frm,
                           "to": to, "provenance": _edge_provenance(edge, "return")}, "edge")


_CONSTRUCTOR_NAMES = {"__init__", "<init>", "constructor", "init", "__construct", "initialize", "new"}


def _callee_parts(callee: str) -> list[str]:
    """``A.B`1.<init>/2:int`` -> ``["A", "B", "<init>"]``: the dotted path without overload keys or C# generic arity."""
    return [part.split("`", 1)[0] for part in callee.replace("::", ".").split("/", 1)[0].split(".")]


def _callee_name(callee: str) -> tuple[str, bool]:
    """The name a call to ``callee`` is written with, and whether ``callee`` is a constructor."""
    parts = _callee_parts(callee)
    last = parts[-1].lstrip("$")
    if last in _CONSTRUCTOR_NAMES - {"new"} and len(parts) > 1:
        return parts[-2], True
    if len(parts) > 1 and last == parts[-2]:
        return last, True
    return last, False


def _arguments_present(group: str, call: Node, source: bytes) -> bool:
    from aletheore.static_analysis.graph_dataflow_binding import argument_specs

    try:
        return bool(argument_specs(group, call, source))
    except Exception:  # noqa: BLE001
        return True


def _locate(group: str, adapter, caller, edge: CallEdge) -> Node | None:
    """The call expression an edge stands for: the innermost call at the edge's position whose written name fits the
    callee, else the adapter's own match when its name fits; a match whose name does not fit is used only when it is
    the only one."""
    def fits(call: Node) -> bool:
        name = _call_name(group, adapter, call, caller.source)
        if not name:
            return True
        last, _constructor = _callee_name(edge.callee)
        parts = _callee_parts(edge.callee)
        return name in {last, parts[-1].lstrip("$")} or (len(parts) > 1 and name == parts[-2])

    enclosing = _calls_at(caller, edge)
    by_position = next((call for call in enclosing if fits(call)), None)
    if by_position is not None:
        return by_position
    try:
        by_name = adapter.edge_call(caller, edge)
    except Exception:  # noqa: BLE001
        by_name = None
    if by_name is not None and (fits(by_name) or not enclosing):
        return by_name
    # a call whose written name does not fit counts only when it starts exactly where the edge points (an aliased
    # import); in C and C++ that is a macro the call graph expanded, whose arguments are not the callee's
    if group == "c_cpp":
        return None
    point = (edge.line - 1, edge.col)
    return next((call for call in enclosing if call.start_point == point), None)


def _calls_at(caller, edge: CallEdge) -> list[Node]:
    """The calls of ``caller`` that enclose the edge's line and column, innermost first.

    The adapters match a call by the callee's name, which misses calls whose written name is not the callee's
    (``Class(...)`` reaching ``Class.__init__``, ``new Foo()`` reaching a constructor, an aliased import). Calls
    inside a lambda or closure are not in ``caller.calls``, so any call node on the way up counts.
    """
    spans = {(call.start_byte, call.end_byte): call for call in caller.calls}
    point = (edge.line - 1, edge.col)
    node = caller.node.descendant_for_point_range(point, (point[0], point[1] + 1))
    found: list[Node] = []
    while node is not None:
        call = spans.get((node.start_byte, node.end_byte))
        if call is None and node.type in _CALL_TYPES:
            call = node
        if call is not None and call not in found:
            found.append(call)
        if node == caller.node:
            break
        node = node.parent
    return found


def _resolve(flow, edge: CallEdge, unique: dict):
    """The definition an edge reaches.

    The adapter's own resolution stands unless the call graph's definition line falls in another definition of a
    fitting name (the adapters fall back to a match by last name, which can pick a different function of the same
    file); overloads, which the function index keys by name alone, are told apart by that line the same way.
    """
    resolver = flow.adapter.resolve_target
    try:
        found = resolver(edge, unique) if resolver is not None else unique.get((edge.callee_file, edge.callee))
    except Exception:  # noqa: BLE001
        found = None
    if not edge.callee_line:
        return found
    wanted = _callee_name(edge.callee)
    last = _callee_parts(edge.callee)[-1].lstrip("$")
    functions = getattr(flow, "functions_index", None) or {}
    by_path = getattr(flow, "_functions_by_path", None)
    if by_path is None:  # built once: walking the whole index for every edge is quadratic on a large repository
        by_path = {}
        for (path, _name), items in functions.items():
            by_path.setdefault(path, []).extend(items)
        flow._functions_by_path = by_path
    holding = [
        item for item in by_path.get(edge.callee_file, ())
        if item.node.start_point[0] + 1 <= edge.callee_line <= item.node.end_point[0] + 1
        and (_callee_name(item.name) == wanted or _callee_parts(item.name)[-1].lstrip("$") == last)
    ]
    if not holding:
        # the definition at the call graph's line is not indexed (a protocol requirement, a compiled-out branch); an
        # adapter's match elsewhere is another function, so nothing is bound
        if found is not None and (found.path != edge.callee_file or not _declared_at(found, edge.callee_line)):
            return None
        return found
    innermost = max(holding, key=lambda item: item.node.start_byte)
    if found is not None and _identity(found) == _identity(innermost):
        return found
    return innermost


def _pick_overloads(group: str, flow, caller, call: Node, edge: CallEdge, target, params_cache: dict) -> list:
    """The definitions a call can reach when its callee's name is defined more than once (overloads).

    The call graph names a callee by name and gives one definition line; the arguments decide between overloads. A
    single overload the arguments fit wins; when several fit, the call graph's own line stands only for a proven edge,
    and an inferred edge keeps every fitting overload, which reads as ambiguous dispatch.
    """
    functions = getattr(flow, "functions_index", None) or {}
    items = functions.get((edge.callee_file, edge.callee)) or functions.get((edge.callee_file, edge.callee.replace("::", ".")))
    if not items:
        return [target]
    if target is not None and all(item is not target for item in items):
        if target.path == edge.callee_file or len(items) < 2:
            return [target]
        # the adapter matched a same-named function in another file; the overloads the call graph names come first
    elif len(items) < 2:
        return [target]
    fitting = []
    for item in items:
        if _declaration_only(group, item):
            continue
        if _identity(item) not in params_cache:
            params_cache[_identity(item)] = parameter_specs(group, item)
        if _fits(group, caller, call, item, flow.adapter.call_parts, params_cache[_identity(item)]):
            fitting.append(item)
    if len(fitting) == 1:
        return fitting
    if not fitting:
        return [target]
    if target is not None and any(item is target for item in fitting) and edge.confidence in TRUSTED:
        return [target]
    return fitting


@dataclass(frozen=True)
class ImplicitConstructor:
    """A constructor the language writes for a type with no constructor body; its parameters are the type's."""

    path: str
    name: str
    line: int
    node: Node
    source: bytes
    params: tuple
    kind: str  # kotlin_primary_constructor | rust_tuple_struct | swift_memberwise_init
    parameters: tuple = ()
    calls: tuple = ()

    @property
    def key(self) -> tuple[str, str]:
        return (self.path, self.name)


_TYPE_NODES = {"kotlin": ("class_declaration", "kotlin_primary_constructor"),
               "rust": ("struct_item", "rust_tuple_struct"), "swift": ("class_declaration", "swift_memberwise_init")}


def _implicit_constructor(group: str, repo_path: Path, edge: CallEdge, cache: dict) -> ImplicitConstructor | None:
    """The type the call graph names at ``edge.callee_line`` when it constructs through an implicit constructor."""
    from aletheore.static_analysis.graph_dataflow_binding import (
        implicit_constructor_params,
    )

    if group not in _TYPE_NODES or not edge.callee_line:
        return None
    node_type, kind = _TYPE_NODES[group]
    if edge.callee_file not in cache:
        cache[edge.callee_file] = _parse(repo_path / edge.callee_file)
    parsed = cache[edge.callee_file]
    if parsed is None:
        return None
    root, source = parsed
    lines = source.split(b"\n")
    if edge.callee_line > len(lines):
        return None
    text = lines[edge.callee_line - 1]
    point = (edge.callee_line - 1, len(text) - len(text.lstrip()))
    # a zero-width point at a node's first byte can resolve to the file node, so ask for its first character
    node = root.descendant_for_point_range(point, (point[0], point[1] + 1))
    def declared_here(item: Node) -> bool:  # the type starts on the line, or its name sits there after attributes
        named = item.child_by_field_name("name")
        return item.start_point[0] == edge.callee_line - 1 or (named is not None and named.start_point[0] == edge.callee_line - 1)

    while node is not None and not (node.type == node_type and declared_here(node)):
        node = node.parent
    if node is None:
        return None
    name_node = node.child_by_field_name("name")
    type_name = _text(source, name_node) if name_node is not None else ""
    if not type_name or type_name != _callee_name(edge.callee)[0]:
        return None
    params = implicit_constructor_params(group, node, source)
    if params is None:
        return None
    return ImplicitConstructor(edge.callee_file, edge.callee, edge.callee_line, node, source, tuple(params), kind)


def _parse(path: Path):
    from tree_sitter import Parser

    from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION

    entry = LANGUAGE_BY_EXTENSION.get(path.suffix)
    source = read_bytes_or_none(path)
    if entry is None or source is None:
        return None
    return Parser(entry[1]).parse(source).root_node, source


def _fits(group: str, caller, call: Node, target, call_parts, params) -> bool:
    """Whether the written arguments bind completely to ``target``; an overload the binder cannot read is no fit."""
    try:
        return bind_call(group, caller, call, target, call_parts, params).complete
    except Exception:  # noqa: BLE001
        return False


def _declared_at(function, line: int) -> bool:
    """``line`` lies in ``function`` or is where a type that holds it starts (call graphs give a constructor the line
    of its class or struct)."""
    node = function.node
    if node.start_point[0] + 1 <= line <= node.end_point[0] + 1:
        return True
    node = node.parent
    # only a type declaration counts: the file root and a namespace or module also start on some line, but a call
    # graph never names a callee by them
    while node is not None and node.parent is not None:
        if (any(word in node.type for word in _TYPE_DECLARATION_WORDS) and not node.type.endswith(("body", "list"))
                and line in {node.start_point[0] + 1, _name_line(node)}):
            return True
        node = node.parent
    return False


def _name_line(node) -> int | None:
    """The line of a declaration's name, which a call graph gives when attributes or annotations come first."""
    name = node.child_by_field_name("name") or next(
        (child for child in node.children if child.type.endswith("identifier")), None)
    return name.start_point[0] + 1 if name is not None else None


_TYPE_DECLARATION_WORDS = ("class", "struct", "object", "record", "enum", "interface", "protocol", "trait", "impl",
                           "extension")


def _encloses(function, edge: CallEdge) -> bool:
    point = (edge.line - 1, edge.col)
    return function.node.start_point <= point <= function.node.end_point


def _callers(flow, unique, resolved, unresolved):
    """(caller, its edges) for every indexed function, plus edges of a repeated name that no definition encloses.

    The call graph names a caller only by its name, so the edges of overloads and same-named functions in one file
    are split by the definition whose span holds the call.
    """
    functions = getattr(flow, "functions_index", None) or {key: [value] for key, value in unique.items()}
    stray: list[CallEdge] = []
    pairs = []
    for key in sorted(functions):
        edges = sorted([*resolved.get(key, ()), *unresolved.get(key, ())], key=lambda e: (e.line, e.col, e.callee))
        items = functions[key]
        if len(items) == 1:
            pairs.append((items[0], edges))
            continue
        for item in sorted(items, key=lambda function: function.node.start_byte):
            pairs.append((item, [edge for edge in edges if _encloses(item, edge)]))
        stray.extend(edge for edge in edges if not any(_encloses(item, edge) for item in items))
    return pairs, stray


def export_group(repo_path: Path, call_graph: CallGraph, group: str, collector: _Collector) -> list[dict]:
    """Add one extractor group's records to ``collector``; returns the files the function index skipped."""
    from aletheore.static_analysis.graph_taint_return_export import build_flow

    flow, unique, resolved, unresolved, skipped, _models = build_flow(repo_path, call_graph, group)
    adapter = flow.adapter
    names = _definition_index(group, flow, unique)
    params_cache: dict = {}
    type_cache: dict = {}
    pairs, stray = _callers(flow, unique, resolved, unresolved)
    for edge in stray:
        collector.add({
            "kind": "call", "status": "unknown", "reason": "call_site_not_located",
            "language": file_language(edge.caller_file, group, read_bytes_or_none(repo_path / edge.caller_file)),
            "call": {"file": edge.caller_file, "line": edge.line, "col": edge.col, "function": edge.caller},
            "detail": "the call graph names a caller that is defined more than once, and no indexed definition holds "
                      "this line (a preprocessor branch or a definition the parser could not read)",
            "provenance": _edge_provenance(edge),
        }, "unknown")
    for caller, caller_edges in pairs:
        language = file_language(caller.path, group, caller.source)
        stat = collector.stat(language)
        stat["functions"] += 1
        caller_returns = {(node.start_byte, node.end_byte) for node, _at in (_returns(adapter, caller) or [])}
        by_call: dict[tuple[int, int], tuple[Node, list[tuple[CallEdge, object]]]] = {}
        for edge in caller_edges:
            call = _locate(group, adapter, caller, edge)
            if call is None:
                written = next((call for call in _calls_at(caller, edge)
                                if call.start_point == (edge.line - 1, edge.col)), None)
                collector.add({
                    "kind": "call", "status": "unknown", "reason": "call_site_not_located", "language": language,
                    "call": {"file": caller.path, "line": edge.line, "col": edge.col, "function": caller.name,
                             "function_line": caller.line},
                    "detail": (f"the call written here is {_call_name(group, adapter, written, caller.source)!r}, which "
                               f"the call graph reads as a call to {edge.callee} (a macro expansion); its arguments are "
                               "not bound to that callee" if written is not None else
                               "the call graph has this edge but the call expression could not be matched in the parsed "
                               "source"),
                    "provenance": _edge_provenance(edge),
                }, "unknown")
                continue
            target = _resolve(flow, edge, unique)
            if target is None:
                try:  # an overloaded constructor the call graph names only by its class
                    target = adapter.constructor_target(call, caller, unique)
                except Exception:  # noqa: BLE001
                    target = None
            for picked in _pick_overloads(group, flow, caller, call, edge, target, params_cache):
                by_call.setdefault((call.start_byte, call.end_byte), (call, []))[1].append((edge, picked))
        seen_calls = set(by_call)
        for span in sorted(by_call):
            call, entries = by_call[span]
            stat["call_sites"] += 1
            stat["call_sites_with_edges"] += 1
            targets = {}
            for edge, target in entries:
                identity = _identity(target) if target is not None else (edge.callee_file, edge.callee)
                targets.setdefault(identity, (edge, target))
            if len(targets) > 1:
                collector.add({
                    "kind": "call", "status": "unknown", "reason": "ambiguous_dispatch", "language": language,
                    "call": _call_ref(caller, call), "expression": _short(caller.source, call),
                    "candidates": [{"file": t.path, "function": t.name, "line": t.line, "confidence": e.confidence}
                                   if t is not None else
                                   {"file": e.callee_file, "function": e.callee, "line": e.callee_line,
                                    "confidence": e.confidence} for e, t in list(targets.values())[:MAX_CANDIDATES]],
                    "candidate_count": len(targets),
                    "detail": "several repository definitions can receive this call; no argument or return edge is asserted",
                }, "unknown")
                continue
            edge, target = next(iter(targets.values()))
            if target is None:
                # an edge to a body-less declaration (an interface, protocol, trait or abstract method) dispatches to
                # whichever implementation the receiver holds at run time
                # (or a constructor overload the arguments do not pin)
                last, constructor = _callee_name(edge.callee)
                implementations = [item for item in names.get(last, []) if item.key != (edge.callee_file, edge.callee)]
                if len(implementations) > 1:
                    collector.add({
                        "kind": "call", "status": "unknown", "reason": "ambiguous_dispatch", "language": language,
                        "call": _call_ref(caller, call), "expression": _short(caller.source, call), "name": last,
                        "candidates": _candidates(group, last, names), "candidate_count": len(implementations),
                        "detail": (f"{len(implementations)} constructors of {last} fit this call and the arguments do not "
                                   "pick one" if constructor else
                                   f"the call reaches the declaration {edge.callee}, and {len(implementations)} repository "
                                   f"definitions named {last!r} can run for it"),
                        "provenance": _edge_provenance(edge),
                    }, "unknown")
                    continue
                if constructor and not _arguments_present(group, call, caller.source):
                    continue  # an implicit no-argument constructor: no value crosses the call
                implicit = _implicit_constructor(group, repo_path, edge, type_cache)
                if implicit is not None:
                    params_cache[_identity(implicit)] = implicit.params
                    _emit_call(collector, group, flow, caller, call, edge, implicit, caller_returns, params_cache)
                    continue
                collector.add({
                    "kind": "call", "status": "unknown", "reason": "callee_not_indexed", "language": language,
                    "call": _call_ref(caller, call), "expression": _short(caller.source, call),
                    "candidates": [{"file": edge.callee_file, "function": edge.callee, "line": edge.callee_line,
                                    "confidence": edge.confidence}],
                    "detail": ("the class has no constructor body in the repository (an inherited or implicit "
                               "constructor receives the arguments)" if constructor else
                               "the callee has no body the function index read (a declaration, a skipped file or a "
                               "duplicated name)"),
                    "provenance": _edge_provenance(edge),
                }, "unknown")
                continue
            if _declaration_only(group, target):
                last = target.name.replace("::", ".").rsplit(".", 1)[-1].lstrip("$")
                implementations = names.get(last, [])
                collector.add({
                    "kind": "call", "status": "unknown",
                    "reason": "ambiguous_dispatch" if len(implementations) > 1 else "unresolved_dispatch",
                    "language": language, "call": _call_ref(caller, call), "expression": _short(caller.source, call),
                    "name": last, "declaration": _function_ref(target),
                    "candidates": _candidates(group, last, names), "candidate_count": len(implementations),
                    "detail": (f"the call reaches the abstract declaration {target.name}; {len(implementations)} repository "
                               f"definitions named {last!r} can run for it" if implementations else
                               f"the call reaches the abstract declaration {target.name} and no repository definition "
                               "implements it"),
                    "provenance": _edge_provenance(edge),
                }, "unknown")
                continue
            _emit_call(collector, group, flow, caller, call, edge, target, caller_returns, params_cache)
        for call in caller.calls:
            if (call.start_byte, call.end_byte) in seen_calls:
                continue
            stat["call_sites"] += 1
            name = _call_name(group, adapter, call, caller.source)
            found = names.get(name, []) if name else []
            if not found:
                stat["external_call_sites"] += 1
                continue
            collector.add({
                "kind": "call", "status": "unknown",
                "reason": "ambiguous_dispatch" if len(found) > 1 else "unresolved_dispatch",
                "language": language, "call": _call_ref(caller, call), "expression": _short(caller.source, call),
                "name": name, "candidates": _candidates(group, name, names), "candidate_count": len(found),
                "detail": (f"{len(found)} repository definitions are named {name!r}; the call graph pinned none of them"
                           if len(found) > 1 else
                           f"a repository definition is named {name!r} but the call graph could not prove this call reaches it"),
            }, "unknown")
    return skipped


def export_dataflow_edges(
    repo_path: str | Path,
    call_graph: CallGraph | None = None,
    languages: list[str] | tuple[str, ...] | None = None,
    limit: int = MAX_RECORDS,
) -> dict:
    """Every argument, receiver and return edge across resolved calls, plus the unknowns, for the given languages."""
    repo = Path(repo_path).resolve()
    wanted_languages = set(languages) if languages else set(LANGUAGES)
    unknown_languages = wanted_languages - set(LANGUAGES)
    if unknown_languages:
        raise ValueError(f"unsupported language(s) {', '.join(sorted(unknown_languages))}; choose from {', '.join(LANGUAGES)}")
    if call_graph is None:
        from aletheore.call_edges import build_call_graph

        call_graph = build_call_graph(repo, sorted(wanted_languages))
    collector = _Collector(limit, wanted_languages)
    skipped: list[dict] = []
    failed: list[str] = []
    for group, covered in GROUPS.items():
        if not wanted_languages & set(covered):
            continue
        try:
            skipped.extend({"group": group, **item} for item in export_group(repo, call_graph, group, collector))
        except Exception as error:  # noqa: BLE001 - one language failing must not drop the others
            failed.append(group)
            skipped.append({"group": group, "reason": f"data-flow export failed: {type(error).__name__}"})
    edges = [item for item in collector.edges if item["language"] in wanted_languages]
    unknown = [item for item in collector.unknown if item["language"] in wanted_languages]
    stats = {language: collector.stats[language] for language in sorted(collector.stats) if language in wanted_languages}
    return {
        "schema": SCHEMA,
        "languages": sorted(wanted_languages),
        "edges": edges,
        "unknown": unknown,
        "coverage": {
            "by_language": stats,
            "call_graph_failed_languages": list(getattr(call_graph, "failed_languages", []) or []),
            "failed_groups": failed,
            "truncated": collector.truncated,
            "limit": limit,
        },
        "skipped": skipped,
    }


# ------------------------------------------------------------------------------------------------------- queries


def _matches(record: dict, needle: str) -> bool:
    needle = needle.replace("\\", "/")
    file_part, _, line_part = needle.rpartition(":")
    if line_part.isdigit() and file_part:
        line = int(line_part)
        places = [record.get("call") or {}, record.get("from") or {}, record.get("to") or {}]
        return any(place.get("file", "").endswith(file_part) and place.get("line") == line for place in places)
    places = [record.get("call") or {}, record.get("from") or {}, record.get("to") or {}, record.get("callee") or {}]
    lowered = needle.casefold()
    return any(lowered in place.get("file", "").casefold() or lowered == str(place.get("function", "")).casefold()
               or lowered == str(place.get("function", "")).rsplit(".", 1)[-1].casefold() for place in places)


def filter_records(document: dict, target: str | None = None, status: str | None = None, kind: str | None = None) -> dict:
    def keep(record: dict) -> bool:
        return ((target is None or _matches(record, target)) and (status is None or record.get("status") == status)
                and (kind is None or record.get("kind") == kind))
    return {**document, "edges": [r for r in document["edges"] if keep(r)],
            "unknown": [r for r in document["unknown"] if keep(r)], "query": {"target": target, "status": status, "kind": kind}}


def _weakest(statuses: list[str]) -> str:
    order = {"exact": 0, "inferred": 1, "unknown": 2}
    return max(statuses, key=lambda item: order.get(item, 2)) if statuses else "exact"


def trace(document: dict, start: str, max_hops: int = 12, max_paths: int = 50) -> dict:
    """Follow argument and return edges across functions from the call sites at ``start`` (``FILE:LINE``).

    Each hop crosses one call edge exactly as the edge records it. Inside a function the next hop is taken when the
    argument or returned expression names a value the previous hop delivered (a parameter, or the names a result was
    assigned to): that inner step is syntactic and is labelled ``intra: "name"``. A path stops at an unknown record
    that names the same value, and the stop is reported.
    """
    file_part, _, line_part = start.replace("\\", "/").rpartition(":")
    if not file_part or not line_part.isdigit():
        raise ValueError("start must be FILE:LINE")
    line = int(line_part)
    edges = document["edges"]
    # a function is its file, name and definition line, so overloads of one name stay apart
    by_caller: dict[tuple, list[dict]] = {}
    returns_from: dict[tuple, list[dict]] = {}
    for record in edges:
        if record["kind"] in {"argument", "receiver"}:
            by_caller.setdefault(_where(record["call"], "function_line"), []).append(record)
        elif record["kind"] == "return":
            returns_from.setdefault(_where(record["from"], "function_line"), []).append(record)
    unknown_by_caller: dict[tuple, list[dict]] = {}
    for record in document["unknown"]:
        unknown_by_caller.setdefault(_where(record.get("call") or {}, "function_line"), []).append(record)
    starts = [r for r in edges if r["kind"] in {"argument", "receiver"} and r["call"]["file"].endswith(file_part)
              and r["call"]["line"] == line]
    paths: list[dict] = []
    stops: list[dict] = []
    pending: list[tuple[dict, tuple[dict, ...]]] = [(record, ()) for record in starts]
    seen: set[tuple] = set()
    while pending and len(paths) < max_paths:
        record, prefix = pending.pop(0)
        hops = (*prefix, record)
        identity = tuple((h["call"]["file"], h["call"]["line"], h["call"]["col"], h["kind"],
                          (h.get("to") or {}).get("parameter"), (h.get("from") or {}).get("line")) for h in hops)
        if identity in seen:
            continue
        seen.add(identity)
        if record["kind"] in {"argument", "receiver"}:
            where = _where(record["to"], "line")
            carried = {record["to"]["parameter"]}
        else:
            where = _where(record["to"], "function_line")
            carried = {name for target in record["to"].get("targets", []) for name in _IDENT.findall(target)[:1]}
            if record["to"].get("binding") == "returned":
                carried = {"<return>"}
        followers = []
        if len(hops) < max_hops:
            for nxt in by_caller.get(where, ()):
                if carried & set(nxt["from"].get("mentions", [])) and _after(nxt, record):
                    followers.append(nxt)
            for nxt in returns_from.get(where, ()):
                if carried & set(nxt["from"].get("mentions", [])):
                    followers.append(nxt)
            if record["kind"] == "return" and record["to"].get("binding") == "returned":
                caller_key = _where(record["to"], "function_line")
                followers.extend(nxt for nxt in returns_from.get(caller_key, ())
                                 if (nxt["from"]["line"], nxt["from"]["col"]) == (record["call"]["line"], record["call"]["col"])
                                 or nxt["from"]["line"] == record["call"]["line"])
            for unknown in unknown_by_caller.get(where, ()):
                if carried & set((unknown.get("from") or {}).get("mentions", [])) or (
                    unknown["kind"] == "call" and carried & set(_IDENT.findall(unknown.get("expression", "")))
                ):
                    stops.append({"after": _hop(record), "unknown": unknown})
        if not followers:
            statuses = [h["status"] for h in hops]
            paths.append({"hops": [_hop(h) for h in hops], "weakest": _weakest(statuses),
                          "crosses_files": len({h["call"]["file"] for h in hops} | {(h.get("to") or {}).get("file") for h in hops}) > 1})
            continue
        for nxt in followers:
            pending.append((nxt, hops))
    return {"schema": SCHEMA, "start": start, "paths": paths, "stops": stops,
            "truncated": bool(pending) and len(paths) >= max_paths,
            "note": "hops across calls are the recorded edges; the step inside a function follows a value by name"}


def _where(ref: dict, line_field: str) -> tuple:
    return (ref.get("file", ""), ref.get("function", ""), ref.get(line_field))


def _after(nxt: dict, record: dict) -> bool:
    """A call inside the callee is a follower of an argument edge wherever it sits; inside the caller (after a
    return edge) it must come after the call that produced the value."""
    if record["kind"] != "return":
        return True
    return (nxt["call"]["line"], nxt["call"]["col"]) > (record["call"]["line"], record["call"]["col"])


def _hop(record: dict) -> dict:
    hop = {"kind": record["kind"], "status": record["status"], "call": record["call"],
           "from": {k: v for k, v in record["from"].items() if k != "mentions"},
           "to": record["to"], "rule": record["provenance"].get("rule"),
           "confidence": record["provenance"]["call_edge"]["confidence"]}
    if record["kind"] != "return":
        hop["intra"] = "name"
    return hop


def hop_bindings(group: str, flow, caller, call: Node, target, edge: CallEdge | None = None) -> dict:
    """The data-flow evidence for one hop of a reported call path, as findings and guard facts carry it."""
    binding = bind_call(group, caller, call, target, flow.adapter.call_parts)
    confidence = edge.confidence if edge is not None else "resolved"
    source = caller.source
    items = []
    for item in binding.bindings:
        status = _binding_status(item, confidence)
        if status == "default":
            continue
        entry = {"parameter": item.param.name, "parameter_kind": item.param.kind, "status": status, "rule": item.rule}
        if item.arg is not None:
            entry["argument"] = _short(source, item.arg.node)
            entry["argument_line"] = item.arg.node.start_point[0] + 1
        if item.reason and status == "unknown":
            entry["reason"] = item.reason
        items.append(entry)
    for arg, reason in binding.leftover:
        items.append({"parameter": None, "status": "unknown", "argument": _short(source, arg.node), "reason": reason})
    if binding.receiver is not None:
        param, node, rule = binding.receiver
        items.insert(0, {"parameter": param.name if param is not None else "this", "parameter_kind": "receiver",
                         "status": "exact" if confidence in TRUSTED else "inferred", "rule": rule,
                         "argument": _short(source, node), "argument_line": node.start_point[0] + 1})
    return {
        "schema": SCHEMA,
        "callee": {"file": target.path, "function": target.name, "line": target.line},
        "bindings": items,
        "complete": binding.complete,
        **({"reason": "; ".join(binding.reasons)} if binding.reasons else {}),
    }


__all__ = [
    "GROUPS",
    "LANGUAGES",
    "SCHEMA",
    "Arg",
    "Param",
    "export_dataflow_edges",
    "file_language",
    "filter_records",
    "hop_bindings",
    "result_use",
    "trace",
]
