"""Java. Annotations are the decorators; `ResponseEntity.ok(...)`-style helpers map to statuses through
spec.STATUS_HELPERS["java"]."""
from __future__ import annotations

import re

from tree_sitter import Node

from aletheore.scanner import graph as _g

from ..spec import LanguageSpec, helpers, register
from ._common import children_of_type, leading_doc, squash, text


def _decorator_nodes(node: Node) -> list[Node]:
    out: list[Node] = []
    for mods in children_of_type(node, "modifiers"):
        out += children_of_type(mods, "annotation", "marker_annotation")
    return out


def _decorators(node: Node, src: bytes) -> tuple[str, ...]:
    return tuple(squash(text(d, src)) for d in _decorator_nodes(node))


def _name(node: Node, src: bytes) -> str:
    return text(node.child_by_field_name("name"), src)


def _call_parts(node: Node, src: bytes):
    if node.type == "object_creation_expression":
        t = node.child_by_field_name("type")
        return (f"new {squash(text(t, src), 100)}", t.end_point, node.child_by_field_name("arguments")) if t is not None else None
    name = node.child_by_field_name("name")
    if name is None:
        return None
    obj = node.child_by_field_name("object")
    callee = squash(src[(obj.start_byte if obj is not None else name.start_byte):name.end_byte].decode("utf-8", errors="replace"), 120)
    return callee, name.end_point, node.child_by_field_name("arguments")


SPEC = register(LanguageSpec(
    name="java",
    suffixes=(".java",),
    language_for=lambda path: _g.JAVA_LANGUAGE,
    function_nodes=frozenset({"method_declaration", "constructor_declaration"}),
    class_nodes=frozenset({"class_declaration", "interface_declaration", "enum_declaration", "record_declaration"}),
    call_nodes=frozenset({"method_invocation", "object_creation_expression"}),
    return_nodes=frozenset({"return_statement"}),
    raise_nodes=frozenset({"throw_statement"}),
    branch_nodes=frozenset({"if_statement"}),
    exit_nodes=frozenset({"return_statement", "throw_statement", "continue_statement", "break_statement"}),
    catch_nodes=frozenset({"catch_clause"}),
    case_nodes=frozenset({"switch_block_statement_group", "switch_rule"}),
    assign_nodes=frozenset({"assignment_expression"}),
    decorators=_decorators,
    decorator_nodes=_decorator_nodes,
    function_name=_name,
    status_literals=re.compile(r"(HttpStatus\.\w+)|\.status\(\s*(\d{3})\s*\)|setStatus\(\s*(\d{3})|sendError\(\s*(\d{3})"),
    status_helpers=helpers("java"),
    self_names=frozenset({"this"}),
    field_nodes=frozenset({"field_access"}),
    docstring=lambda node, src: leading_doc(node, src),
    call_parts=_call_parts,
))
