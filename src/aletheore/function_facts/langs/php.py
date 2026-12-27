"""PHP. Attributes are the decorators; Laravel's `abort(404)` is a raise and `response()->json($x, 201)` a response.

A route file is not a function: Laravel routes are read by the endpoint scanner, not here."""
from __future__ import annotations

import re

from tree_sitter import Node

from aletheore.scanner import graph as _g

from ..spec import LanguageSpec, register
from ._common import children_of_type, leading_doc, squash, text


def _decorator_nodes(node: Node) -> list[Node]:
    return children_of_type(node, "attribute_list")


def _decorators(node: Node, src: bytes) -> tuple[str, ...]:
    return tuple(squash(text(d, src)) for d in _decorator_nodes(node))


def _name(node: Node, src: bytes) -> str:
    return text(node.child_by_field_name("name"), src)


def _call_parts(node: Node, src: bytes):
    args = node.child_by_field_name("arguments")
    if node.type == "function_call_expression":
        fn = node.child_by_field_name("function")
        return (squash(text(fn, src), 120), fn.end_point, args) if fn is not None else None
    if node.type == "object_creation_expression":
        cls = next((c for c in node.named_children if c.type in ("name", "qualified_name")), None)
        args = next((c for c in node.named_children if c.type == "arguments"), None)
        return (f"new {squash(text(cls, src), 100)}", cls.end_point, args) if cls is not None else None
    name = node.child_by_field_name("name")
    if name is None:
        return None
    start = (node.child_by_field_name("object") or node.child_by_field_name("scope") or name).start_byte
    callee = squash(src[start:name.end_byte].decode("utf-8", errors="replace"), 120)
    return callee, name.end_point, args


SPEC = register(LanguageSpec(
    name="php",
    suffixes=(".php", ".phtml"),
    language_for=lambda path: _g.PHP_LANGUAGE,
    function_nodes=frozenset({"function_definition", "method_declaration", "anonymous_function"}),
    class_nodes=frozenset({"class_declaration", "interface_declaration", "trait_declaration", "enum_declaration"}),
    call_nodes=frozenset({"function_call_expression", "member_call_expression", "nullsafe_member_call_expression", "scoped_call_expression", "object_creation_expression"}),
    return_nodes=frozenset({"return_statement"}),
    raise_nodes=frozenset({"throw_expression"}),
    branch_nodes=frozenset({"if_statement", "else_if_clause"}),
    exit_nodes=frozenset({"return_statement", "throw_expression", "continue_statement", "break_statement"}),
    catch_nodes=frozenset({"catch_clause"}),
    case_nodes=frozenset({"case_statement", "default_statement"}),
    assign_nodes=frozenset({"assignment_expression"}),
    decorators=_decorators,
    decorator_nodes=_decorator_nodes,
    function_name=_name,
    status_literals=re.compile(
        r"abort\(\s*(\d{3})|abort_(?:if|unless)\([^;]*?,\s*(\d{3})"
        r"|->json\(.*?,\s*(\d{3})\s*\)|response\([^)]*,\s*(\d{3})\s*\)|setStatusCode\(\s*(\d{3})|\bResponse::(HTTP_\w+)"
    ),
    self_names=frozenset({"$this"}),
    field_nodes=frozenset({"member_access_expression"}),
    docstring=lambda node, src: leading_doc(node, src),
    exit_call=re.compile(r"^(?:(?:abort|abort_if|abort_unless|die)\s*\(|exit\b)"),
    response_types=frozenset({"expression_statement", "exit_statement"}),
    call_parts=_call_parts,
))
