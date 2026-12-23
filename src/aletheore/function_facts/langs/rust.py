"""Rust. `?` and match arms that return are guards; the last expression of a function body is its return value;
actix `HttpResponse::NotFound()` helpers map to statuses through spec.STATUS_HELPERS["rust"]."""
from __future__ import annotations

import re

from tree_sitter import Node

from aletheore.scanner import graph as _g

from ..model import Guard
from ..spec import LanguageSpec, helpers, register
from ._common import squash, text

_EXITS = frozenset({"return_expression", "continue_expression", "break_expression"})


def _name(node: Node, src: bytes) -> str:
    return text(node.child_by_field_name("name"), src)


def _class_name(node: Node, src: bytes) -> str:
    return squash(text(node.child_by_field_name("type") or node.child_by_field_name("name"), src), 80)


def _decorators(node: Node, src: bytes) -> tuple[str, ...]:
    out: list[str] = []
    prev = node.prev_sibling
    while prev is not None and prev.type in ("attribute_item", "line_comment", "block_comment"):
        if prev.type == "attribute_item":
            out.insert(0, squash(text(prev, src)))
        prev = prev.prev_sibling
    return tuple(out)


def _try_guard(node: Node, src: bytes) -> Guard | None:
    inner = next((c for c in node.named_children), None)
    if inner is None:
        return None
    line = node.start_point[0] + 1
    return Guard(line, squash(text(inner, src), 160), "propagates the error to the caller (?)", line)


def _arm_guard(node: Node, src: bytes) -> Guard | None:
    value = node.child_by_field_name("value")
    if value is None or value.type not in _EXITS:
        return None
    pattern = node.child_by_field_name("pattern")
    subject = None
    cur = node.parent
    while cur is not None and cur.type != "match_expression":
        cur = cur.parent
    if cur is not None:
        subject = cur.child_by_field_name("value")
    cond = f"match {squash(text(subject, src), 80)}: {squash(text(pattern, src), 80)}"
    return Guard(node.start_point[0] + 1, cond, squash(text(value, src)), value.start_point[0] + 1)


# Macros that only build a value, check one or stop the program: `statements.py` records what they do and the calls inside them.
_PLAIN_MACROS = frozenset({
    "vec", "format", "format_args", "matches", "concat", "stringify", "include_str", "include_bytes", "env", "option_env", "cfg", "line", "file", "column",
    "module_path", "assert", "assert_eq", "assert_ne", "debug_assert", "debug_assert_eq", "debug_assert_ne", "panic", "unreachable", "todo", "unimplemented",
})


def _call_parts(node: Node, src: bytes):
    if node.type == "macro_invocation":
        name = node.child_by_field_name("macro")
        if name is None or text(name, src) in _PLAIN_MACROS:
            return None
        return squash(text(name, src), 119) + "!", name.end_point, next((c for c in node.children if c.type == "token_tree"), None)
    callee = node.child_by_field_name("function")
    return (squash(text(callee, src), 120), callee.end_point, node.child_by_field_name("arguments")) if callee is not None else None


SPEC = register(LanguageSpec(
    name="rust",
    suffixes=(".rs",),
    language_for=lambda path: _g.RUST_LANGUAGE,
    function_nodes=frozenset({"function_item"}),
    class_nodes=frozenset({"impl_item", "trait_item"}),
    call_nodes=frozenset({"call_expression", "macro_invocation"}),
    call_parts=_call_parts,
    return_nodes=frozenset({"return_expression"}),
    raise_nodes=frozenset(),
    branch_nodes=frozenset({"if_expression"}),
    exit_nodes=_EXITS,
    assign_nodes=frozenset({"assignment_expression"}),
    decorators=_decorators,
    function_name=_name,
    class_name=_class_name,
    status_literals=re.compile(r"(StatusCode::\w+)|\.status\(\s*(\d{3})\s*\)"),
    status_helpers=helpers("rust"),
    self_names=frozenset({"self"}),
    field_nodes=frozenset({"field_expression"}),
    tail_returns=True,
    guard_nodes={"try_expression": _try_guard, "match_arm": _arm_guard},
))
