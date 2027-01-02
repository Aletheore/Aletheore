"""Names for functions that have none: told by where they are written, so that they stay when lines move or code is reformatted."""
from __future__ import annotations

import re

from tree_sitter import Node

from .cut import one_line
from .forms import string_form
from .settings import DECLARES, sides
from .spec import LanguageSpec

_WRAPPERS = frozenset({"parenthesized_expression", "expression_list", "argument", "value_argument", "await_expression", "unary_expression"})
_ARGUMENTS = frozenset({"arguments", "argument_list", "value_arguments"})
_ARROW_BODIES = frozenset({"arrow_function", "return_statement"})


def quoted(raw: str) -> str:
    """A string in a name, in single quotes whenever that needs no escape."""
    text = string_form(raw, "typescript")
    return f"'{text[1:-1]}'" if text[:1] == '"' and "'" not in text and "\\" not in text else text


def called(text: str) -> str:
    """The callee in a name: `q.a(x).then` is `q.a(…).then`, whatever is passed on the way."""
    text = re.sub(r"\s*(\??\.)\s*", r"\1", one_line(text.encode()))
    first, last = text.find("("), text.rfind(")")
    return f"{text[:first]}(…){text[last + 1:]}" if 0 <= first < last else text


def name_by_place(node: Node, spec: LanguageSpec, src: bytes) -> str:
    child, parent = node, node.parent
    while parent is not None and parent.type in _WRAPPERS:
        child, parent = parent, parent.parent
    if parent is None:
        return "<anonymous>"
    if parent.type in spec.call_nodes:
        return "<called>"
    if parent.type in _ARGUMENTS and parent.parent is not None:
        whole = src[parent.parent.start_byte:parent.start_byte].decode("utf-8", errors="replace")
        return f"{called(whole)}(...)"
    if parent.type in DECLARES:
        for left, value in sides(parent, src):
            if value.start_byte <= node.start_byte and node.end_byte <= value.end_byte:
                return one_line(src[left.start_byte:left.end_byte])[:80]
    if parent.type == "export_statement":
        return "default"
    if parent.type in _ARROW_BODIES:
        return "<returned>"
    return "<anonymous>"
