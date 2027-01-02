"""Swift. `guard ... else { ... }` is a guard (its condition is the negation of what must hold); `try` marks a call whose
error propagates; attributes are the decorators."""
from __future__ import annotations

import re

from tree_sitter import Node

from aletheore.scanner import graph as _g

from ..model import Guard
from ..spec import LanguageSpec, register
from ._common import children_of_type, squash, text


def _decorator_nodes(node: Node) -> list[Node]:
    out: list[Node] = []
    for mods in children_of_type(node, "modifiers"):
        out += children_of_type(mods, "attribute")
    return out


def _decorators(node: Node, src: bytes) -> tuple[str, ...]:
    return tuple(squash(text(d, src)) for d in _decorator_nodes(node))


def _name(node: Node, src: bytes) -> str:
    if node.type == "init_declaration":
        return "init"
    return text(node.child_by_field_name("name"), src)


def _call_parts(node: Node, src: bytes):
    if not node.named_children:
        return None
    callee = node.named_children[0]
    suffix = next((c for c in node.children if c.type == "call_suffix"), None)
    args = next((c for c in suffix.children if c.type == "value_arguments"), None) if suffix is not None else None
    return squash(text(callee, src), 120), callee.end_point, args


def _stmt_kind(node: Node, src: bytes) -> str | None:
    if node.type != "control_transfer_statement":
        return None
    first = text(node.children[0], src) if node.children else ""
    if first.startswith("throw"):
        return "raise"
    if first.startswith("return"):
        return "return"
    return "jump"


def _branch_parts(node: Node, src: bytes):
    conds = [c for i, c in enumerate(node.children) if node.field_name_for_child(i) == "condition"]
    body = next((c for c in node.children if c.type == "statements"), None)
    if not conds:
        return None
    span = src[conds[0].start_byte:conds[-1].end_byte].decode("utf-8", errors="replace")
    span = squash(span, 400)
    if node.type == "guard_statement":
        return f"not ({span})", body
    return span, body


def _try_guard(node: Node, src: bytes) -> Guard | None:
    op = next((c for c in node.children if c.type == "try_operator"), None)
    expr = node.child_by_field_name("expr")
    if op is None or expr is None or text(op, src).strip() != "try":
        return None
    line = node.start_point[0] + 1
    return Guard(line, squash(text(expr, src), 160), "propagates the error to the caller (try)", line)


def _assign_left(node: Node) -> Node | None:
    target = node.child_by_field_name("target")
    if target is not None and target.type == "directly_assignable_expression" and target.named_children:
        return target.named_children[0]
    return target


SPEC = register(LanguageSpec(
    name="swift",
    suffixes=(".swift",),
    language_for=lambda path: _g.SWIFT_LANGUAGE,
    function_nodes=frozenset({"function_declaration", "init_declaration"}),
    class_nodes=frozenset({"class_declaration", "protocol_declaration"}),
    call_nodes=frozenset({"call_expression"}),
    return_nodes=frozenset(),
    raise_nodes=frozenset(),
    branch_nodes=frozenset({"if_statement", "guard_statement"}),
    exit_nodes=frozenset(),
    assign_nodes=frozenset({"assignment"}),
    decorators=_decorators,
    decorator_nodes=_decorator_nodes,
    function_name=_name,
    status_literals=re.compile(r"(?!)"),
    self_names=frozenset({"self"}),
    field_nodes=frozenset({"navigation_expression"}),
    call_parts=_call_parts,
    branch_parts=_branch_parts,
    stmt_kind=_stmt_kind,
    assign_left=_assign_left,
    guard_nodes={"try_expression": _try_guard},
))
