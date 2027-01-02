"""TypeScript and JavaScript (one spec; .tsx uses the TSX grammar, everything else the TypeScript one).

Anonymous handlers get a stable name: `router.post('/users')` for a function passed to a call, the variable name for
`const h = () => {}`, the key for an object property."""
from __future__ import annotations

import re

from tree_sitter import Language, Node

from aletheore.scanner import graph as _g

from ..names import called, quoted
from ..spec import LanguageSpec, register

_ANON = frozenset({"arrow_function", "function_expression", "function", "generator_function"})


def _text(n: Node, src: bytes) -> str:
    return src[n.start_byte:n.end_byte].decode("utf-8", errors="replace")


def _language(path: str) -> Language:
    return _g.TSX_LANGUAGE if path.lower().endswith((".tsx", ".jsx")) else _g.TS_LANGUAGE


def _decorators(node: Node, src: bytes) -> tuple[str, ...]:
    out = [" ".join(_text(c, src).split())[:200] for c in node.children if c.type == "decorator"]
    prev = node.prev_named_sibling
    while prev is not None and prev.type == "decorator":
        out.insert(0, " ".join(_text(prev, src).split())[:200])
        prev = prev.prev_named_sibling
    return tuple(out)


def _name(node: Node, src: bytes) -> str:
    n = node.child_by_field_name("name")
    if n is not None:
        return _text(n, src)
    if node.type not in _ANON:
        return ""
    parent = node.parent
    if parent is None:
        return ""
    if parent.type == "arguments" and parent.parent is not None:
        call = parent.parent
        callee = call.child_by_field_name("function")
        callee_text = called(_text(callee, src)) if callee is not None else "call"
        first = parent.named_children[0] if parent.named_children else None
        if first is not None and first.type in ("string", "template_string"):
            return f"{callee_text}({quoted(_text(first, src))})"
        return f"{callee_text}(...)"
    if parent.type == "variable_declarator":
        n = parent.child_by_field_name("name")
        return _text(n, src) if n is not None else ""
    if parent.type in ("pair", "public_field_definition", "assignment_expression"):
        n = parent.child_by_field_name("key") or parent.child_by_field_name("name") or parent.child_by_field_name("left")
        if n is not None and n.type == "string" and re.fullmatch(r"[A-Za-z_$][\w$]*", _text(n, src)[1:-1]):
            return _text(n, src)[1:-1]                   # `{"a": () => 1}`
        return quoted(_text(n, src)) if n is not None and n.type == "string" else called(_text(n, src)) if n is not None else ""
    return ""


def _docstring(node: Node, src: bytes) -> str | None:
    holder = node
    while holder.parent is not None and holder.parent.type in ("export_statement", "lexical_declaration", "variable_declarator"):
        holder = holder.parent
    prev = holder.prev_sibling
    if prev is not None and prev.type == "comment" and _text(prev, src).startswith("/**"):
        body = re.sub(r"^/\*\*|\*/$", "", _text(prev, src))
        return " ".join(re.sub(r"^\s*\*\s?", "", ln) for ln in body.splitlines()).strip() or None
    return None


SPEC = register(LanguageSpec(
    name="typescript",
    suffixes=(".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"),
    language_for=_language,
    function_nodes=frozenset({"function_declaration", "generator_function_declaration", "method_definition", "arrow_function", "function_expression", "function", "generator_function"}),
    class_nodes=frozenset({"class_declaration", "class", "abstract_class_declaration"}),
    call_nodes=frozenset({"call_expression", "new_expression"}),
    return_nodes=frozenset({"return_statement"}),
    raise_nodes=frozenset({"throw_statement"}),
    branch_nodes=frozenset({"if_statement"}),
    exit_nodes=frozenset({"return_statement", "throw_statement", "continue_statement", "break_statement"}),
    catch_nodes=frozenset({"catch_clause"}),
    case_nodes=frozenset({"switch_case", "switch_default"}),
    assign_nodes=frozenset({"assignment_expression", "augmented_assignment_expression"}),
    decorators=_decorators,
    function_name=_name,
    status_literals=re.compile(r"\.status\(\s*([\w.]+)\s*\)|sendStatus\(\s*([\w.]+)\s*\)|\bstatus(?:Code)?\s*:\s*([\w.]+)|HttpStatus\.(\w+)"),
    self_names=frozenset({"this"}),
    docstring=_docstring,
    response_stmt=re.compile(r"^\s*(?:return\s+)?(?:await\s+)?(?:res|response|reply|ctx|c)\b[\s\S]*\.(?:json|send|end|sendStatus|render|redirect|status)\s*\("),
))
