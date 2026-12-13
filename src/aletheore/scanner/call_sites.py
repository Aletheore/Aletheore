"""Call sites in any supported language, from the tree-sitter parse: where each call is, the name called and, when it is a
plain identifier, the receiver (`this`, `self`, a class name, ...). No resolution happens here."""

from __future__ import annotations

from tree_sitter import Node, Parser

from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION

_IDENT = {"identifier", "simple_identifier", "name", "type_identifier", "constant", "namespace_identifier", "field_identifier", "property_identifier",
          "shorthand_property_identifier", "scoped_identifier"}
_SELF = {"this", "self", "cls", "super", "base", "parent", "static"}


def _text(node: Node | None, src: bytes) -> str:
    return src[node.start_byte:node.end_byte].decode("utf-8", "replace") if node is not None else ""


def _simple(node: Node | None, src: bytes) -> str:
    """The identifier a receiver is, or "?" for anything more complex (a call, an index, a chain)."""
    if node is None:
        return ""
    t = _text(node, src)
    if node.type in ("this_expression", "self", "this", "super", "self_expression", "super_expression") or t in _SELF:
        return t if t in _SELF else "this"
    if node.type in _IDENT or node.type in ("variable_name", "type", "user_type", "generic_type"):
        last = t.replace("::", ".").replace("\\", ".").split(".")[-1]
        return last if last.replace("_", "").isalnum() else "?"
    return "?"


def _callee(fn: Node | None, src: bytes, language: str) -> tuple[str, str] | None:
    """(name, receiver) for a call's function part, or None when it is not a nameable call."""
    if fn is None:
        return None
    t = fn.type
    if t in ("identifier", "simple_identifier", "name", "constant", "type_identifier"):
        return _text(fn, src), ""
    if t in ("member_expression", "attribute", "field_expression", "selector_expression", "member_access_expression",
             "navigation_expression", "scoped_identifier", "qualified_identifier", "scoped_call_expression", "member_call_expression",
             "member_binding_expression", "conditional_access_expression"):
        name_node = (fn.child_by_field_name("property") or fn.child_by_field_name("attribute") or fn.child_by_field_name("field")
                     or fn.child_by_field_name("name"))
        recv_node = (fn.child_by_field_name("object") or fn.child_by_field_name("operand") or fn.child_by_field_name("argument")
                     or fn.child_by_field_name("value") or fn.child_by_field_name("expression") or fn.child_by_field_name("scope")
                     or fn.child_by_field_name("path") or fn.child_by_field_name("target"))
        if t == "navigation_expression":                       # Kotlin / Swift: target + navigation_suffix(identifier)
            suffix = next((c for c in fn.children if c.type == "navigation_suffix"), None)
            if suffix is not None:
                name_node = next((c for c in suffix.children if c.type in ("simple_identifier", "identifier")), None) or suffix.child_by_field_name("suffix")
            recv_node = fn.children[0] if fn.children else None
            if suffix is None and len(fn.named_children) >= 2:  # grammar without a suffix wrapper: (target name)
                name_node, recv_node = fn.named_children[-1], fn.named_children[0]
        if name_node is None:
            return None
        return _text(name_node, src), _simple(recv_node, src)
    if t in ("generic_function", "generic_type", "parenthesized_expression", "non_null_expression"):
        inner = fn.child_by_field_name("function") or (fn.named_children[0] if fn.named_children else None)
        return _callee(inner, src, language)
    return None


def call_sites(path: str, source: bytes) -> list[dict]:
    """[{"line","name","recv","new"}] for every call in one file ("recv" is "" for a bare call, "?" for a complex receiver)."""
    ext = "." + path.rsplit(".", 1)[-1] if "." in path else ""
    entry = LANGUAGE_BY_EXTENSION.get(ext)
    if entry is None:
        return []
    language, grammar = entry
    parser = Parser(grammar)
    tree = parser.parse(source)
    out: list[dict] = []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        stack.extend(reversed(node.children))
        t = node.type
        found = None
        new = False
        if t in ("call_expression", "call", "function_call_expression", "invocation_expression"):
            fn = (node.child_by_field_name("function") or node.child_by_field_name("method")
                  or (node.children[0] if node.children else None))
            if language == "ruby" and t == "call":
                m = node.child_by_field_name("method")
                found = (_text(m, source), _simple(node.child_by_field_name("receiver"), source)) if m is not None else None
            else:
                found = _callee(fn, source, language)
        elif t == "method_invocation":                         # Java
            n = node.child_by_field_name("name")
            if n is not None:
                found = (_text(n, source), _simple(node.child_by_field_name("object"), source))
        elif t in ("member_call_expression", "scoped_call_expression"):   # PHP
            n = node.child_by_field_name("name")
            r = node.child_by_field_name("object") or node.child_by_field_name("scope")
            if n is not None:
                found = (_text(n, source), _simple(r, source))
        elif t in ("object_creation_expression", "new_expression"):
            ty = node.child_by_field_name("type") or node.child_by_field_name("constructor")
            if ty is None:
                ty = next((c for c in node.named_children if c.type in ("type_identifier", "identifier", "name", "qualified_name", "generic_type")), None)
            if ty is not None:
                found = (_simple(ty, source).lstrip("?") or _text(ty, source).split("<")[0].split(".")[-1], "")
                new = True
        if found and found[0] and found[0].replace("_", "").replace("$", "").replace("?", "").replace("!", "").isalnum():
            out.append({"line": node.start_point[0] + 1, "name": found[0], "recv": found[1], "new": new})
    return out
