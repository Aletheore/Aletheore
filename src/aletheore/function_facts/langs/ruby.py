"""Ruby. `render json: x, status: 201` and `head 404` are responses; `unless`/`if` modifiers and `rescue` clauses are
guards; a class body's DSL calls (`before_action`, `rescue_from`) are recorded under `Class.<class body>`."""
from __future__ import annotations

import re

from tree_sitter import Node

from aletheore.scanner import graph as _g

from ..spec import LanguageSpec, register
from ._common import squash, text


def _name(node: Node, src: bytes) -> str:
    return text(node.child_by_field_name("name"), src)


def _call_parts(node: Node, src: bytes):
    method = node.child_by_field_name("method")
    if method is None:
        return None
    recv = node.child_by_field_name("receiver")
    callee = squash(src[(recv.start_byte if recv is not None else method.start_byte):method.end_byte].decode("utf-8", errors="replace"), 120)
    return callee, method.end_point, node.child_by_field_name("arguments")


def _stmt_kind(node: Node, src: bytes) -> str | None:
    if node.type == "call" and node.child_by_field_name("receiver") is None:
        method = node.child_by_field_name("method")
        if method is not None and text(method, src) in ("raise", "fail"):
            return "raise"
    return None


def _branch_parts(node: Node, src: bytes):
    cond = node.child_by_field_name("condition")
    if cond is None:
        return None
    body = node.child_by_field_name("consequence") or node.child_by_field_name("body")
    if node.type in ("unless", "unless_modifier"):
        return f"not ({squash(text(cond, src), 400)})", body
    return cond, body


SPEC = register(LanguageSpec(
    name="ruby",
    suffixes=(".rb", ".rake", ".jbuilder"),
    language_for=lambda path: _g.RUBY_LANGUAGE,
    function_nodes=frozenset({"method", "singleton_method"}),
    class_nodes=frozenset({"class", "module"}),
    call_nodes=frozenset({"call"}),
    return_nodes=frozenset({"return"}),
    raise_nodes=frozenset(),
    branch_nodes=frozenset({"if", "unless", "elsif", "if_modifier", "unless_modifier"}),
    exit_nodes=frozenset({"return", "next", "break"}),
    catch_nodes=frozenset({"rescue"}),
    assign_nodes=frozenset({"assignment", "operator_assignment"}),
    decorators=lambda node, src: (),
    function_name=_name,
    status_literals=re.compile(r"status:\s*(\d{3}|:\w+)|\bhead\s+(\d{3}|:\w+)"),
    field_nodes=frozenset({"instance_variable"}),
    field_target=lambda node, src: text(node, src) if node.type == "instance_variable" else None,
    response_stmt=re.compile(r"^(?:render|head|redirect_to|send_data|send_file)\b"),
    response_types=frozenset({"call"}),
    class_scopes=True,
    call_parts=_call_parts,
    branch_parts=_branch_parts,
    stmt_kind=_stmt_kind,
))
