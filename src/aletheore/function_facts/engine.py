"""The shared extraction walk: one pass over a file's syntax tree, driven by a LanguageSpec.

The walk is iterative (a deeply nested file cannot overflow the Python stack) and visits nodes in source order.
Functions nested inside a function get their own entry, and their calls are not counted for the outer one."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from tree_sitter import Node, Parser

from .model import Call, FieldAccess, FileFacts, FunctionFacts, Guard, Raise, Ret
from .spec import LanguageSpec

MAX_CALLS = 40
MAX_GUARDS = 20
MAX_RETURNS = 10
MAX_RAISES = 10
MAX_FIELDS = 30
TEXT_CAP = 160
CONDITION_CAP = 160

_PARSERS: dict[int, Parser] = {}


def _parser(language) -> Parser:
    key = id(language)
    if key not in _PARSERS:
        _PARSERS[key] = Parser(language)
    return _PARSERS[key]


def text_of(node: Node | None, src: bytes, cap: int = TEXT_CAP) -> str:
    if node is None:
        return ""
    raw = " ".join(src[node.start_byte:node.end_byte].decode("utf-8", errors="replace").split())
    return raw if len(raw) <= cap else raw[: cap - 1] + "…"


def status_of(spec: LanguageSpec, text: str) -> str | None:
    m = spec.status_literals.search(text)
    if m is None:
        return None
    return next((g for g in m.groups() if g), None)


@dataclass
class _Collector:
    node: Node
    qual: str
    calls: list[tuple[tuple[int, int], Call]] = field(default_factory=list)
    guards: list[Guard] = field(default_factory=list)
    returns: list[Ret] = field(default_factory=list)
    raises: list[Raise] = field(default_factory=list)
    fields: list[FieldAccess] = field(default_factory=list)
    written: set[int] = field(default_factory=set)       # ids of nodes already counted as field writes
    seen_fields: set[tuple[str, str]] = field(default_factory=set)
    truncated: bool = False


def _call_parts(node: Node, spec: LanguageSpec, src: bytes) -> tuple[str, tuple[int, int], Node | None] | None:
    if spec.call_parts is not None:
        return spec.call_parts(node, src)
    callee = node.child_by_field_name("function") or node.child_by_field_name("constructor")
    if callee is None:
        return None
    return text_of(callee, src, 120), callee.end_point, node.child_by_field_name("arguments")


def _first_string(args: Node | None, src: bytes) -> str | None:
    if args is None:
        return None
    for child in args.named_children:
        if child.type in ("string", "string_literal", "template_string", "interpreted_string_literal", "encapsed_string"):
            return text_of(child, src, 120).strip("\"'`")
        if child.type == "keyword_argument":
            continue
        break
    return None


def _raise_parts(node: Node, spec: LanguageSpec, src: bytes) -> Raise:
    expr = next((c for c in node.named_children), None)
    exc, message = "", None
    if expr is not None:
        parts = _call_parts(expr, spec, src) if expr.type in spec.call_nodes else None
        if parts is not None:
            exc, message = parts[0][:80], _first_string(parts[2], src)
        else:
            exc = text_of(expr, src, 80)
    return Raise(node.start_point[0] + 1, exc, message, status_of(spec, text_of(node, src, 400)))


def _local_name(node: Node, spec: LanguageSpec, src: bytes) -> str:
    return spec.function_name(node, src) or f"<anonymous@L{node.start_point[0] + 1}>"


def _signature(node: Node, src: bytes) -> str:
    body = node.child_by_field_name("body")
    end = body.start_byte if body is not None else node.end_byte
    raw = " ".join(src[node.start_byte:end].decode("utf-8", errors="replace").split())
    raw = raw.rstrip(": ")
    return raw if len(raw) <= 200 else raw[:199] + "…"


def _attr_target(node: Node, spec: LanguageSpec, src: bytes) -> str | None:
    """`self.x` / `this.x` (any depth of the receiver chain) as text, or None when the receiver is not self."""
    if node.type not in _ATTRS:
        return None
    obj = node.child_by_field_name("object")
    if obj is None:
        return None
    if text_of(obj, src, 40) in spec.self_names:
        return text_of(node, src, 80)
    inner = _attr_target(obj, spec, src)
    return text_of(node, src, 80) if inner is not None else None


_ATTRS = ("attribute", "member_expression", "member_access_expression")


def _is_callee(node: Node) -> bool:
    parent = node.parent
    return parent is not None and parent.type in ("call", "call_expression") and parent.child_by_field_name("function") == node


def extract_file(path: str, source: bytes, spec: LanguageSpec) -> FileFacts:
    root = _parser(spec.language_for(path)).parse(source).root_node
    done: list[_Collector] = []
    # (node, class names, collector)
    stack: list[tuple[Node, tuple[str, ...], _Collector | None]] = [(root, (), None)]
    while stack:
        node, classes, coll = stack.pop()
        kind = node.type
        child_classes, child_coll = classes, coll

        if kind in spec.function_nodes:
            local = _local_name(node, spec, source)
            if coll is not None:
                qual = f"{coll.qual}.{local}"
            else:
                qual = ".".join((*classes, local))
            child_coll = _Collector(node, qual)
            done.append(child_coll)
            child_classes = ()
        elif kind in spec.class_nodes:
            name = spec.class_name(node, source) if spec.class_name is not None else text_of(node.child_by_field_name("name"), source, 80)
            child_classes = (*classes, name or "<anonymous>")
        elif kind == "decorator":
            continue
        elif coll is not None:
            _visit(node, spec, source, coll)

        for child in reversed(node.children):
            stack.append((child, child_classes, child_coll))

    functions = tuple(_build(path, c, spec, source) for c in done)
    return FileFacts(path, spec.name, functions, bool(root.has_error))


def _visit(node: Node, spec: LanguageSpec, src: bytes, coll: _Collector) -> None:
    kind = node.type
    line = node.start_point[0] + 1
    if kind in spec.call_nodes:
        parts = _call_parts(node, spec, src)
        if parts is not None:
            callee_text, end, args = parts
            args_text = text_of(args, src, 120)
            if args_text.startswith("(") and args_text.endswith(")"):
                args_text = args_text[1:-1]
            coll.calls.append(((end[0], end[1]), Call(end[0] + 1, callee_text, args_text)))
    elif kind in spec.return_nodes:
        text = text_of(node, src, 400)
        body = text[len("return"):].strip() if text.startswith("return") else text
        coll.returns.append(Ret(line, body[:TEXT_CAP], status_of(spec, text)))
    elif kind in spec.raise_nodes:
        coll.raises.append(_raise_parts(node, spec, src))
    elif kind in spec.assign_nodes:
        left = node.child_by_field_name("left")
        target = _attr_target(left, spec, src) if left is not None else None
        if target is not None and (target, "write") not in coll.seen_fields:
            coll.seen_fields.add((target, "write"))
            coll.fields.append(FieldAccess(line, target, "write"))
            coll.written.add(left.id)
    elif kind in spec.branch_nodes:
        _guard_from_branch(node, spec, src, coll)
    elif kind in spec.catch_nodes:
        _guard_from_catch(node, spec, src, coll)
    elif kind == "expression_statement" and spec.response_stmt is not None:
        text = text_of(node, src, 400)
        if spec.response_stmt.match(text):
            coll.returns.append(Ret(line, text[:TEXT_CAP], status_of(spec, text)))
    elif kind in _ATTRS and node.id not in coll.written and not _is_callee(node):
        target = _attr_target(node, spec, src)
        if target is not None and not _inner_of_longer_field(node) and (target, "read") not in coll.seen_fields:
            coll.seen_fields.add((target, "read"))
            coll.fields.append(FieldAccess(line, target, "read"))


def _is_exit(node: Node, spec: LanguageSpec, src: bytes) -> bool:
    if node.type in spec.exit_nodes:
        return True
    return node.type == "expression_statement" and spec.response_stmt is not None and bool(spec.response_stmt.match(text_of(node, src, 400)))


def _exit_in(block: Node | None, spec: LanguageSpec, src: bytes) -> Node | None:
    """The statement that leaves: the block itself when it is one statement, else its first exiting direct child."""
    if block is None:
        return None
    if _is_exit(block, spec, src):
        return block
    return next((c for c in block.named_children if _is_exit(c, spec, src)), None)


def _guard_from_branch(node: Node, spec: LanguageSpec, src: bytes, coll: _Collector) -> None:
    parts = spec.branch_parts(node, src) if spec.branch_parts is not None else (node.child_by_field_name("condition"), node.child_by_field_name("consequence"))
    if parts is None or parts[0] is None:
        return
    cond, action = parts[0], _exit_in(parts[1], spec, src)
    if action is None:
        return
    text = text_of(cond, src, 400)
    if cond.type == "parenthesized_expression" and text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
    text = text if len(text) <= CONDITION_CAP else text[: CONDITION_CAP - 1] + "…"
    coll.guards.append(Guard(node.start_point[0] + 1, text, text_of(action, src), action.start_point[0] + 1))


def _guard_from_catch(node: Node, spec: LanguageSpec, src: bytes, coll: _Collector) -> None:
    body = node.child_by_field_name("body") or next((c for c in reversed(node.named_children) if c.type in ("block", "statement_block")), None)
    if body is None:
        return
    action = next((c for c in body.named_children if c.type != "comment"), None)
    if action is None:
        return
    exit_stmt = _exit_in(body, spec, src)
    action = exit_stmt or action
    if node.type == "catch_clause":
        param = node.child_by_field_name("parameter")
        cond = f"catch ({text_of(param, src, 60)})" if param is not None else "catch"
    else:
        caught = " ".join(text_of(c, src, 120) for c in node.named_children if c.type != "block")
        cond = f"except {caught}".rstrip()
    coll.guards.append(Guard(node.start_point[0] + 1, cond, text_of(action, src), action.start_point[0] + 1))


def _inner_of_longer_field(node: Node) -> bool:
    """`self.a` inside `self.a.b` (a field read, not a method call): only the longest chain is recorded."""
    parent = node.parent
    return parent is not None and parent.type in _ATTRS and parent.child_by_field_name("object") == node and not _is_callee(parent)


def _build(path: str, c: _Collector, spec: LanguageSpec, src: bytes) -> FunctionFacts:
    node = c.node
    flags: list[str] = []
    calls = [call for _, call in sorted(c.calls, key=lambda t: t[0])]
    omitted = tuple(
        (kind, len(items) - cap)
        for kind, items, cap in (("calls", calls, MAX_CALLS), ("guards", c.guards, MAX_GUARDS), ("returns", c.returns, MAX_RETURNS),
                                 ("raises", c.raises, MAX_RAISES), ("fields", c.fields, MAX_FIELDS))
        if len(items) > cap
    )
    if omitted:
        flags.append("truncated")
    if node.has_error:
        flags.append("partial_parse")
    return FunctionFacts(
        file=path,
        qualified_name=c.qual,
        start_line=node.start_point[0] + 1,
        end_line=node.end_point[0] + 1,
        signature=_signature(node, src),
        decorators=spec.decorators(node, src),
        docstring=spec.docstring(node, src),
        calls=tuple(calls[:MAX_CALLS]),
        guards=tuple(c.guards[:MAX_GUARDS]),
        returns=tuple(c.returns[:MAX_RETURNS]),
        raises=tuple(c.raises[:MAX_RAISES]),
        fields=tuple(c.fields[:MAX_FIELDS]),
        flags=tuple(flags),
        omitted=omitted,
    )
