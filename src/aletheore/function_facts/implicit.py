"""What a function returns without a `return`: the last expression in Ruby, the one expression of a short body elsewhere."""
from __future__ import annotations

from typing import Iterator

from tree_sitter import Node

from .members import body_of

_COMMENTS = frozenset({"comment", "line_comment", "block_comment", "multiline_comment"})
_THROWS = frozenset({"throw_expression", "throw_statement", "return_expression"})
_RUBY_CHOICES = frozenset({"if", "unless", "case", "case_match", "begin", "then", "else", "elsif", "when", "in_clause", "body_statement", "rescue"})
_RUBY_NO_VALUE = frozenset({
    "return", "assignment", "operator_assignment", "while", "until", "for", "next", "break", "redo", "retry", "if_modifier", "unless_modifier", "while_modifier", "until_modifier",
    "method", "singleton_method", "class", "module", "ensure", "empty_statement",
})
_SWIFT_NO_VALUE = frozenset({
    "control_transfer_statement", "property_declaration", "assignment", "for_statement", "while_statement", "repeat_while_statement", "guard_statement", "do_statement",
    "function_declaration", "class_declaration", "if_statement", "switch_statement",
})


def _named(node: Node) -> list[Node]:
    return [c for c in node.named_children if c.type not in _COMMENTS and c.type != "heredoc_body"]


def _ruby(node: Node) -> Iterator[Node]:
    """The expressions a statement can end in: one for each branch of an `if` or `case`."""
    kind = node.type
    if kind in _RUBY_NO_VALUE:
        return
    if kind == "call" and node.child_by_field_name("receiver") is None:
        method = node.child_by_field_name("method")
        if method is not None and method.text in (b"raise", b"fail"):
            return
    if kind not in _RUBY_CHOICES:
        if not (kind == "identifier" and node.text == b"raise"):
            yield node
        return
    kids = _named(node)
    if kind in ("body_statement", "begin", "then", "else"):
        clauses = [k for k in kids if k.type in ("rescue", "else")]
        plain = [k for k in kids if k not in clauses and k.type != "ensure"]
        if plain:
            yield from _ruby(plain[-1])
        for clause in clauses:
            yield from _ruby(clause)
        return
    if kind in ("case", "case_match"):
        parts = [k for k in kids if k.type in ("when", "in_clause", "else")]
    else:
        parts = [k for name in ("consequence", "body", "alternative") if (k := node.child_by_field_name(name)) is not None]
    for part in parts:
        yield from _ruby(part)


def implicit_returns(node: Node, language: str) -> list[Node]:
    body = body_of(node)
    if body is None:
        return []
    if language == "ruby":
        name = node.child_by_field_name("name")
        return [] if name is not None and name.text == b"initialize" else list(_ruby(body))
    if language == "typescript":
        return [body] if node.type == "arrow_function" and body.type != "statement_block" else []
    kids = _named(body)
    if len(kids) != 1 or kids[0].type in _THROWS:
        return []
    if language == "csharp":
        return kids if body.type == "arrow_expression_clause" else []
    if language == "kotlin":
        return kids if body.type == "function_body" and kids[0].type != "block" else []
    if language == "swift":
        if body.type == "function_body":
            kids = _named(kids[0])
        typed = node.type != "function_declaration" or any(c.type == "->" for c in node.children)
        return kids if typed and node.type not in ("init_declaration", "deinit_declaration", "computed_setter", "didset_clause", "willset_clause") and len(kids) == 1 and kids[0].type not in _SWIFT_NO_VALUE else []
    return []
