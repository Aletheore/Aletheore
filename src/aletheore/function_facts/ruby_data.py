"""Ruby's data: Rails model declarations, configuration blocks and JSON view templates.

Ruby declares fields at run time, so the type extractors have nothing to read in a class body. What carries the facts is
a handful of class-level macros and a few DSL files:

* model macros: `validates :email, uniqueness: {...}`, `has_many :articles, dependent: :destroy`, `belongs_to`, `devise
  :database_authenticatable, ...`, `enum status: {...}`, `attr_accessor`, constants. Each becomes a TypeFacts of kind
  "class" with one field per attribute and the options as its constraints.
* configuration blocks: `Devise.setup do |config| config.password_length = 6..128 end` and top-level constants become a
  TypeFacts of kind "value" with the literal assignments as fields.
* jbuilder views (`*.json.jbuilder`): the keys a JSON response carries, with the expression behind each one, as kind
  "template"."""
from __future__ import annotations

import re

from tree_sitter import Node

from .engine import text_of
from .model import FieldFacts, TypeFacts

_VALIDATORS = re.compile(r"^(validates?|validates_\w+)$")
_ASSOC = {"has_many", "has_one", "belongs_to", "has_and_belongs_to_many"}
_ATTR = {"attr_accessor", "attr_reader", "attr_writer", "attribute", "store_accessor"}
_LITERAL_TYPES = {"string", "integer", "float", "true", "false", "nil", "simple_symbol", "symbol", "range", "rational", "complex", "character"}
_MAX_FIELDS = 200


def _t(node: Node | None, src: bytes, cap: int = 160) -> str:
    return text_of(node, src, cap).replace("\n", " ") if node is not None else ""


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _is_literalish(node: Node | None) -> bool:
    if node is None:
        return False
    if node.type in _LITERAL_TYPES:
        return True
    if node.type in ("array", "hash"):
        return all(_is_literalish(c) or c.type in ("pair", "hash_key_symbol") for c in node.named_children) and node.end_byte - node.start_byte <= 200
    return False


def _call_name(node: Node, src: bytes) -> str:
    m = node.child_by_field_name("method")
    return _t(m, src, 80) if m is not None else ""


def _args(node: Node) -> list[Node]:
    a = node.child_by_field_name("arguments")
    return list(a.named_children) if a is not None else []


def _macro_fields(call: Node, src: bytes) -> tuple[list[FieldFacts], str | None]:
    """(fields, class-level annotation) for one macro call in a class body."""
    name = _call_name(call, src)
    if call.child_by_field_name("receiver") is not None or not name:
        return [], None
    args = _args(call)
    line = call.start_point[0] + 1
    symbols = [a for a in args if a.type in ("simple_symbol", "string") or a.type == "symbol"]
    options = [_squash(_t(a, src, 200)) for a in args if a.type == "pair"]
    if _VALIDATORS.match(name):
        return [FieldFacts(_t(s, src, 80).lstrip(":").strip("'\""), "", (name, *options) if name != "validates" else tuple(options), None, line) for s in symbols], None
    if name in _ASSOC:
        return [FieldFacts(_t(s, src, 80).lstrip(":"), "", (name, *options), None, line) for s in symbols[:1]], None
    if name in _ATTR:
        return [FieldFacts(_t(s, src, 80).lstrip(":"), "", (name,), None, line) for s in symbols], None
    if name == "enum":
        out = []
        for a in args:
            if a.type == "pair" and a.named_children:
                out.append(FieldFacts(_t(a.named_children[0], src, 80).rstrip(":"), "enum", ("enum member",), _squash(_t(a.named_children[-1], src, 200)), line))
        return out, None
    if name in ("scope", "delegate", "has_secure_password", "has_secure_token", "devise", "acts_as_follower", "acts_as_followable", "serialize", "default_scope", "include", "extend", "table_name=", "self.table_name"):
        return [], _squash(_t(call, src, 200))
    if name.startswith("acts_as") or name.startswith("has_") or name.startswith("before_") or name.startswith("after_") or name.startswith("around_"):
        return [], _squash(_t(call, src, 200))
    return [], None


def _class_types(root: Node, path: str, src: bytes) -> list[TypeFacts]:
    out: list[TypeFacts] = []
    stack = [(root, ())]
    while stack:
        node, outer = stack.pop()
        names = outer
        if node.type in ("class", "module"):
            name = _t(node.child_by_field_name("name"), src, 80)
            body = node.child_by_field_name("body") or next((c for c in node.children if c.type == "body_statement"), None)
            fields: list[FieldFacts] = []
            notes: list[str] = []
            bases = (_t(node.child_by_field_name("superclass"), src, 80).lstrip("< ").strip(),) if node.type == "class" and node.child_by_field_name("superclass") is not None else ()
            for stmt in (body.named_children if body is not None else []):
                if stmt.type == "call":
                    f, note = _macro_fields(stmt, src)
                    fields.extend(f)
                    if note:
                        notes.append(note)
                elif stmt.type == "assignment" and stmt.child_by_field_name("left") is not None and stmt.child_by_field_name("left").type == "constant":
                    right = stmt.child_by_field_name("right")
                    if _is_literalish(right):
                        fields.append(FieldFacts(_t(stmt.child_by_field_name("left"), src, 80), "", ("constant",), _squash(_t(right, src, 160)), stmt.start_point[0] + 1))
            if name and (fields or notes):
                cut = max(0, len(fields) - _MAX_FIELDS)
                kept = tuple(fields[:_MAX_FIELDS])
                rel = tuple(f"{f.name}: ({c})" for f in kept for c in f.constraints if c in _ASSOC)
                out.append(TypeFacts(path, ".".join((*outer, name)), "class" if node.type == "class" else "module", node.start_point[0] + 1, kept,
                                     tuple(b for b in bases if b), rel, tuple(notes[:12]), node.end_point[0] + 1, cut))
            names = (*outer, name) if name else outer
        for child in reversed(node.children):
            if child.is_named and child.type in ("class", "module", "body_statement", "program"):
                stack.append((child, names))
    return out


def _config_values(root: Node, path: str, src: bytes) -> list[TypeFacts]:
    """`Devise.setup do |config| config.x = 1 end` blocks and top-level constants."""
    out: list[TypeFacts] = []
    consts: list[FieldFacts] = []
    for stmt in root.named_children:
        if stmt.type == "assignment" and stmt.child_by_field_name("left") is not None and stmt.child_by_field_name("left").type == "constant":
            right = stmt.child_by_field_name("right")
            if _is_literalish(right):
                consts.append(FieldFacts(_t(stmt.child_by_field_name("left"), src, 80), "", (), _squash(_t(right, src, 160)), stmt.start_point[0] + 1))
        if stmt.type != "call":
            continue
        block = next((c for c in stmt.children if c.type in ("do_block", "block")), None)
        if block is None:
            continue
        fields: list[FieldFacts] = []
        for node in _walk(block):
            if node.type != "assignment":
                continue
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            if left is None or left.type != "call" or left.child_by_field_name("receiver") is None or not _is_literalish(right):
                continue
            fields.append(FieldFacts(_t(left, src, 100), "", (), _squash(_t(right, src, 160)), node.start_point[0] + 1))
        if fields:
            callee = _squash(_t(stmt, src, 400).split(" do")[0].split(" {")[0])[:80]
            out.append(TypeFacts(path, callee, "value", stmt.start_point[0] + 1, tuple(fields[:_MAX_FIELDS]), (), (), (), stmt.end_point[0] + 1, max(0, len(fields) - _MAX_FIELDS)))
    if consts:
        out.append(TypeFacts(path, "constants", "value", consts[0].line, tuple(consts[:_MAX_FIELDS]), (), (), (), consts[-1].line, max(0, len(consts) - _MAX_FIELDS)))
    return out


def _walk(node: Node):
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        stack.extend(reversed(n.named_children))


def _template(root: Node, path: str, src: bytes) -> list[TypeFacts]:
    """A jbuilder view: `json.token user.generate_jwt`, `json.(user, :id, :email)`, `json.partial! ...`, nested blocks."""
    fields: list[FieldFacts] = []

    def visit(stmt: Node, prefix: str) -> None:
        if len(fields) >= _MAX_FIELDS * 2:
            return
        if stmt.type != "call":
            for c in stmt.named_children:
                if c.type in ("body_statement", "do_block", "block"):
                    for s in c.named_children:
                        visit(s, prefix)
            return
        recv = stmt.child_by_field_name("receiver")
        method = _call_name(stmt, src)
        block = next((c for c in stmt.children if c.type in ("do_block", "block")), None)
        if recv is not None and _t(recv, src, 20) == "json":
            args = _args(stmt)
            key = {"": "extract", "extract!": "extract"}.get(method, method)
            if block is not None and not args:
                for b in block.named_children:
                    for s in (b.named_children if b.type == "body_statement" else [b]):
                        visit(s, f"{prefix}{key}.")
            else:
                shown = _squash(", ".join(_t(a, src, 100) for a in args))
                if block is not None:
                    shown += " (with block)"
                fields.append(FieldFacts(prefix + key, "", (), shown, stmt.start_point[0] + 1))

    for stmt in root.named_children:
        visit(stmt, "")
    if not fields:
        return []
    name = path.rsplit("/", 1)[-1]
    return [TypeFacts(path, name, "template", fields[0].line, tuple(fields[:_MAX_FIELDS]), (), (), (), root.end_point[0] + 1, max(0, len(fields) - _MAX_FIELDS))]


def extract(path: str, src: bytes, root: Node) -> list[TypeFacts]:
    if path.endswith(".jbuilder"):
        return _template(root, path, src)
    out = _class_types(root, path, src)
    out.extend(_config_values(root, path, src))
    out.sort(key=lambda t: (t.start_line, t.name))
    return out
