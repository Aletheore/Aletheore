"""C, and the shared pieces for C++ (cpp.py). `exit(...)`/`abort()` are raises; negative returns and early exits are guards."""
from __future__ import annotations

import re

from tree_sitter import Node

from aletheore.scanner import graph as _g

from ..spec import LanguageSpec, register
from ._common import text


def function_name(node: Node, src: bytes) -> str:
    """The name inside a (possibly pointer-wrapped, possibly qualified) function declarator."""
    n = node.child_by_field_name("declarator")
    while n is not None and n.type != "function_declarator":
        n = n.child_by_field_name("declarator")
    if n is None:
        return ""
    inner = n.child_by_field_name("declarator")
    return "".join(text(inner, src).split()) if inner is not None else ""


# Process exits, and the conventional names of a helper whose job is to throw or abort (`throw_format_error(...)`, `FMT_THROW(...)`,
# `fatal(...)`, `die(...)`, `panic(...)`): such a call ends the function, so a branch that holds one is a guard.
EXIT_CALL = re.compile(
    r"^(?:[\w:]+::)?(?:exit|_exit|_Exit|abort|exit_group|quick_exit|FMT_THROW|die|panic|fatal\w*|throw_\w+|\w+_fatal|\w*_?abort\w*|terminate)\s*\("
)

SPEC = register(LanguageSpec(
    name="c",
    suffixes=(".c", ".h"),
    language_for=lambda path: _g.C_LANGUAGE,
    function_nodes=frozenset({"function_definition"}),
    class_nodes=frozenset(),
    call_nodes=frozenset({"call_expression"}),
    return_nodes=frozenset({"return_statement"}),
    raise_nodes=frozenset(),
    branch_nodes=frozenset({"if_statement"}),
    exit_nodes=frozenset({"return_statement", "continue_statement", "break_statement", "goto_statement"}),
    assign_nodes=frozenset(),
    decorators=lambda node, src: (),
    function_name=function_name,
    status_literals=re.compile(r"(?!)"),
    exit_call=EXIT_CALL,
    case_nodes=frozenset({"case_statement"}),
))
