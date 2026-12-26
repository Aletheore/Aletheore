"""Code that runs without a function around it: accessors, initialiser blocks, destructors and operators get a name of their own
(`A.x.get`, `A.<init>`, `A.~A`); what runs when a file or class is loaded belongs to the file (`<module>`)."""
from __future__ import annotations

from tree_sitter import Node

_ACCESSORS = {
    "getter": "get", "setter": "set",                                                # Kotlin
    "computed_getter": "get", "computed_setter": "set", "computed_modify": "modify",  # Swift
    "didset_clause": "didSet", "willset_clause": "willSet",
}
_OWNERS = frozenset({"property_declaration", "indexer_declaration", "event_declaration", "subscript_declaration"})
_BODIES = frozenset({"block", "function_body", "statements", "compound_statement", "arrow_expression_clause", "statement_block"})

_NODES: dict[str, frozenset[str]] = {
    "kotlin": frozenset({"anonymous_initializer", "getter", "setter"}),
    "csharp": frozenset({"accessor_declaration", "destructor_declaration", "operator_declaration", "conversion_operator_declaration", "property_declaration", "indexer_declaration"}),
    "swift": frozenset({"computed_property", "computed_getter", "computed_setter", "computed_modify", "didset_clause", "willset_clause", "deinit_declaration"}),
    "php": frozenset({"property_hook"}),
    "java": frozenset({"block", "compact_constructor_declaration"}),
}
NO_MEMBERS: frozenset[str] = frozenset()

# Nodes of a class body that run when the class is loaded.
_ON_LOAD = frozenset({"static_initializer", "class_static_block", "const_item", "static_item"})
_PYTHON_ON_LOAD = frozenset({"if_statement", "for_statement", "while_statement", "with_statement", "try_statement"})


def member_nodes(language: str) -> frozenset[str]:
    return _NODES.get(language, NO_MEMBERS)


def _text(node: Node | None, src: bytes) -> str:
    return src[node.start_byte:node.end_byte].decode("utf-8", errors="replace") if node is not None else ""


def _owner_name(node: Node, src: bytes) -> str:
    cur = node.parent
    while cur is not None and cur.type not in _OWNERS and "class_body" not in cur.type and cur.type != "declaration_list":
        cur = cur.parent
    if cur is None or cur.type not in _OWNERS:
        return "<property>"
    if cur.type == "indexer_declaration":
        return "this[]"
    if cur.type == "subscript_declaration":
        return "subscript"
    name = cur.child_by_field_name("name")
    if name is None:            # Kotlin, PHP
        holder = next((c for c in cur.named_children if c.type in ("variable_declaration", "property_element")), None)
        name = holder.named_children[0] if holder is not None and holder.named_children else None
    return _text(name, src).lstrip("$") or "<property>"


def body_of(node: Node) -> Node | None:
    return node.child_by_field_name("body") or next((c for c in node.named_children if c.type in _BODIES), None)


def member_name(node: Node, src: bytes) -> str | None:
    """The local name of a member that holds code, or None when the node holds none (`get;`) or is something else."""
    kind = node.type
    if kind == "block":          # Java: `{ ... }` straight inside a class
        body = node.parent
        named = body is not None and body.type in ("class_body", "enum_body_declarations") and body.parent is not None
        return "<init>" if named and body.parent.type != "object_creation_expression" else None        # `new HashMap() {{ put(1); }}` runs in its method
    if kind == "anonymous_initializer":
        return "<init>"
    if kind == "deinit_declaration":
        return "deinit"
    if body_of(node) is None:
        return None
    if kind == "compact_constructor_declaration":
        return _text(node.child_by_field_name("name"), src)
    if kind == "destructor_declaration":
        return "~" + _text(node.child_by_field_name("name"), src)
    if kind == "operator_declaration":
        return "operator " + _text(node.child_by_field_name("operator"), src)
    if kind == "conversion_operator_declaration":
        return "operator " + _text(node.child_by_field_name("type"), src)
    if kind == "property_declaration":          # C#: `int X => f();`
        return _text(node.child_by_field_name("name"), src) + ".get"
    if kind == "indexer_declaration":
        return "this[].get"
    if kind == "computed_property":
        return _owner_name(node, src) + ".get"
    accessor = _ACCESSORS.get(kind) or _text(node.child_by_field_name("name") or next((c for c in node.named_children if c.type == "name"), None), src)
    return f"{_owner_name(node, src)}.{accessor or 'get'}"


def runs_on_load(node: Node, language: str) -> bool:
    """Whether a node inside a class, but outside its methods, runs when the class is loaded."""
    if node.type in _ON_LOAD:
        return True
    if language != "python" or node.parent is None or node.parent.type != "block" or node.parent.parent is None or node.parent.parent.type != "class_definition":
        return False
    return node.type in _PYTHON_ON_LOAD or (node.type == "expression_statement" and bool(node.named_children) and node.named_children[0].type == "call")
