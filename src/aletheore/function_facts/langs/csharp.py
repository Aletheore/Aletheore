"""C#. Attribute lists are the decorators; `Ok()`, `NotFound()`, `StatusCode(409)` and friends carry statuses through
spec.STATUS_HELPERS["csharp"]."""
from __future__ import annotations

import re

from tree_sitter import Node

from aletheore.scanner import graph as _g

from ..spec import LanguageSpec, helpers, register
from ._common import children_of_type, leading_doc, squash, text


def _decorator_nodes(node: Node) -> list[Node]:
    return children_of_type(node, "attribute_list")


def _decorators(node: Node, src: bytes) -> tuple[str, ...]:
    return tuple(squash(text(d, src)) for d in _decorator_nodes(node))


def _name(node: Node, src: bytes) -> str:
    return text(node.child_by_field_name("name"), src)


def _call_parts(node: Node, src: bytes):
    if node.type == "object_creation_expression":
        t = node.child_by_field_name("type")
        return (f"new {squash(text(t, src), 100)}", t.end_point, node.child_by_field_name("arguments")) if t is not None else None
    fn = node.child_by_field_name("function")
    if fn is None:
        return None
    return squash(text(fn, src), 120), fn.end_point, node.child_by_field_name("arguments")


SPEC = register(LanguageSpec(
    name="csharp",
    suffixes=(".cs",),
    language_for=lambda path: _g.CSHARP_LANGUAGE,
    function_nodes=frozenset({"method_declaration", "constructor_declaration", "local_function_statement"}),
    class_nodes=frozenset({"class_declaration", "interface_declaration", "struct_declaration", "record_declaration"}),
    call_nodes=frozenset({"invocation_expression", "object_creation_expression"}),
    return_nodes=frozenset({"return_statement"}),
    raise_nodes=frozenset({"throw_statement", "throw_expression"}),
    branch_nodes=frozenset({"if_statement"}),
    exit_nodes=frozenset({"return_statement", "throw_statement", "continue_statement", "break_statement"}),
    catch_nodes=frozenset({"catch_clause"}),
    case_nodes=frozenset({"switch_section"}),
    assign_nodes=frozenset({"assignment_expression"}),
    decorators=_decorators,
    decorator_nodes=_decorator_nodes,
    function_name=_name,
    status_literals=re.compile(r"StatusCode\s*\(\s*(\d{3})|(HttpStatusCode\.\w+)|(StatusCodes\.Status\w+)"),
    status_helpers=helpers("csharp"),
    self_names=frozenset({"this"}),
    field_nodes=frozenset({"member_access_expression"}),
    docstring=lambda node, src: leading_doc(node, src),
    call_parts=_call_parts,
))
