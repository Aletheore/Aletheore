from __future__ import annotations

import re

from tree_sitter import Node

from aletheore.scanner import graph as _g

from ..spec import LanguageSpec, register


def _text(n: Node, src: bytes) -> str:
    return src[n.start_byte:n.end_byte].decode("utf-8", errors="replace")


def _decorators(node: Node, src: bytes) -> tuple[str, ...]:
    parent = node.parent
    if parent is None or parent.type != "decorated_definition":
        return ()
    return tuple(" ".join(_text(c, src).split())[:200] for c in parent.children if c.type == "decorator")


def _name(node: Node, src: bytes) -> str:
    n = node.child_by_field_name("name")
    return _text(n, src) if n is not None else ""


def _docstring(node: Node, src: bytes) -> str | None:
    body = node.child_by_field_name("body")
    if body is None or not body.named_children:
        return None
    first = body.named_children[0]
    if first.type != "expression_statement" or not first.named_children or first.named_children[0].type != "string":
        return None
    raw = _text(first.named_children[0], src).strip()
    raw = re.sub(r"^[rRuUbBfF]*(\"\"\"|'''|\"|')", "", raw)
    raw = re.sub(r"(\"\"\"|'''|\"|')$", "", raw)
    return " ".join(raw.split()) or None


SPEC = register(LanguageSpec(
    name="python",
    suffixes=(".py", ".pyi"),
    language_for=lambda path: _g.PY_LANGUAGE,
    function_nodes=frozenset({"function_definition"}),
    class_nodes=frozenset({"class_definition"}),
    call_nodes=frozenset({"call"}),
    return_nodes=frozenset({"return_statement"}),
    raise_nodes=frozenset({"raise_statement"}),
    branch_nodes=frozenset({"if_statement", "elif_clause"}),
    exit_nodes=frozenset({"return_statement", "raise_statement", "continue_statement", "break_statement"}),
    catch_nodes=frozenset({"except_clause", "except_group_clause"}),
    assign_nodes=frozenset({"assignment", "augmented_assignment"}),
    decorators=_decorators,
    function_name=_name,
    status_literals=re.compile(r"status_code\s*=\s*([\w.]+)|HTTPException\(\s*(\d{3})\b|\bstatus\.(HTTP_\d{3}_\w+)"),
    self_names=frozenset({"self", "cls"}),
    docstring=_docstring,
))
