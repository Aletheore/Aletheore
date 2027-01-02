"""Go. `if err != nil { return err }` is a guard; net/http, gin and echo response calls carry their status."""
from __future__ import annotations

import re

from tree_sitter import Node

from aletheore.scanner import graph as _g

from ..spec import LanguageSpec, register
from ._common import leading_doc, text


def _name(node: Node, src: bytes) -> str:
    name = text(node.child_by_field_name("name"), src)
    if node.type == "method_declaration":
        recv = node.child_by_field_name("receiver")
        m = re.search(r"\*?\s*([A-Za-z_]\w*)(?:\[[^\]]*\])?\s*\)?\s*$", text(recv, src).strip()) if recv is not None else None
        if m:
            return f"{m.group(1)}.{name}"
    return name


_RESPONDER = r"(?:c|ctx|w|rw|resp|writer|e|echoCtx|ginCtx)"
_RESPOND = r"(?:JSON|String|HTML|XML|YAML|IndentedJSON|AbortWithStatus|AbortWithStatusJSON|Status|SendStatus|Send|WriteHeader|Render|Redirect|NoContent|Blob|File)"

SPEC = register(LanguageSpec(
    name="go",
    suffixes=(".go",),
    language_for=lambda path: _g.GO_LANGUAGE,
    function_nodes=frozenset({"function_declaration", "method_declaration", "func_literal"}),
    class_nodes=frozenset(),
    call_nodes=frozenset({"call_expression"}),
    return_nodes=frozenset({"return_statement"}),
    raise_nodes=frozenset(),
    branch_nodes=frozenset({"if_statement"}),
    exit_nodes=frozenset({"return_statement", "continue_statement", "break_statement"}),
    case_nodes=frozenset({"expression_case", "default_case", "type_case"}),
    assign_nodes=frozenset(),
    decorators=lambda node, src: (),
    function_name=_name,
    status_literals=re.compile(
        r"http\.(?:Error|Redirect)\([^,]*,[^,]*,\s*([\w.]+)\s*\)"
        rf"|\b{_RESPONDER}\.{_RESPOND}\(\s*([\w.]+)"
    ),
    docstring=lambda node, src: None,
    response_stmt=re.compile(rf"^(?:http\.(?:Error|Redirect|NotFound)\(|{_RESPONDER}\.{_RESPOND}\()"),
    exit_call=re.compile(r"^panic\("),
))
