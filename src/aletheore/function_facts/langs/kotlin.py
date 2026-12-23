"""Kotlin. Annotations are the decorators; `x ?: throw`, `require(...)`/`check(...)` and `when` branches that leave are
guards; ktor's `call.respond(...)` is a response."""
from __future__ import annotations

import re

from tree_sitter import Node

from aletheore.scanner import graph as _g

from ..model import Guard
from ..spec import LanguageSpec, helpers, register
from ._common import children_of_type, leading_doc, squash, text

_PRECONDITIONS = {
    "require": "IllegalArgumentException",
    "requireNotNull": "IllegalArgumentException",
    "check": "IllegalStateException",
    "checkNotNull": "IllegalStateException",
    "assert": "AssertionError",
}
_EXITS = frozenset({"return_expression", "throw_expression", "continue_expression", "break_expression"})


def _decorator_nodes(node: Node) -> list[Node]:
    out: list[Node] = []
    for mods in children_of_type(node, "modifiers"):
        out += children_of_type(mods, "annotation")
    return out


def _decorators(node: Node, src: bytes) -> tuple[str, ...]:
    return tuple(squash(text(d, src)) for d in _decorator_nodes(node))


def _name(node: Node, src: bytes) -> str:
    return text(node.child_by_field_name("name"), src)


def _call_parts(node: Node, src: bytes):
    if not node.named_children:
        return None
    callee = node.named_children[0]
    args = next((c for c in node.children if c.type == "value_arguments"), None)
    if args is None:
        suffix = next((c for c in node.children if c.type == "call_suffix"), None)
        args = next((c for c in suffix.children if c.type == "value_arguments"), None) if suffix is not None else None
    return squash(text(callee, src), 120), callee.end_point, args


def _branch_parts(node: Node, src: bytes):
    cond = node.child_by_field_name("condition")
    if cond is None:
        return None
    named = node.named_children
    for i, c in enumerate(named):
        if c == cond and i + 1 < len(named):
            return cond, named[i + 1]
    return cond, None


def _call_guard(node: Node, src: bytes) -> Guard | None:
    if not node.named_children:
        return None
    callee = text(node.named_children[0], src)
    exc = _PRECONDITIONS.get(callee)
    args = next((c for c in node.children if c.type == "value_arguments"), None)
    if exc is None or args is None:
        return None
    inner = squash(text(args, src), 400)
    inner = inner[1:-1].strip() if inner.startswith("(") and inner.endswith(")") else inner
    line = node.start_point[0] + 1
    return Guard(line, inner[:160], f"{callee} throws {exc} when this is false", line)


def _elvis_guard(node: Node, src: bytes) -> Guard | None:
    if not any(c.type == "?:" for c in node.children):
        return None
    left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
    if left is None or right is None or right.type not in _EXITS:
        return None
    return Guard(node.start_point[0] + 1, f"{squash(text(left, src), 120)} is null", squash(text(right, src)), right.start_point[0] + 1)


def _when_guard(node: Node, src: bytes) -> Guard | None:
    value = node.named_children[-1] if node.named_children else None
    if value is None or value.type not in _EXITS:
        return None
    subject = None
    parent = node.parent
    if parent is not None:
        subject = next((c for c in parent.children if c.type == "when_subject"), None)
    cond = node.child_by_field_name("condition")
    cond_text = squash(text(cond, src), 100) if cond is not None else "else"
    subj = squash(text(subject, src), 100) if subject is not None else ""
    if subj.startswith("(") and subj.endswith(")"):
        subj = subj[1:-1]
    label = f"when {subj}: {cond_text}" if subj else f"when: {cond_text}"
    return Guard(node.start_point[0] + 1, label, squash(text(value, src)), value.start_point[0] + 1)


SPEC = register(LanguageSpec(
    name="kotlin",
    suffixes=(".kt", ".kts"),
    language_for=lambda path: _g.KOTLIN_LANGUAGE,
    function_nodes=frozenset({"function_declaration", "secondary_constructor"}),
    class_nodes=frozenset({"class_declaration", "object_declaration"}),
    call_nodes=frozenset({"call_expression"}),
    return_nodes=frozenset({"return_expression"}),
    raise_nodes=frozenset({"throw_expression"}),
    branch_nodes=frozenset({"if_expression"}),
    exit_nodes=_EXITS,
    catch_nodes=frozenset({"catch_block"}),
    assign_nodes=frozenset({"assignment"}),
    decorators=_decorators,
    decorator_nodes=_decorator_nodes,
    function_name=_name,
    status_literals=re.compile(r"(HttpStatus(?:Code)?\.\w+)|\.status\(\s*(\d{3})\s*\)"),
    status_helpers=helpers("java"),
    self_names=frozenset({"this"}),
    field_nodes=frozenset({"navigation_expression"}),
    docstring=lambda node, src: leading_doc(node, src),
    response_stmt=re.compile(r"^call\.respond\w*\s*\("),
    response_types=frozenset({"call_expression"}),
    call_parts=_call_parts,
    branch_parts=_branch_parts,
    guard_nodes={"call_expression": _call_guard, "binary_expression": _elvis_guard, "when_entry": _when_guard},
))
