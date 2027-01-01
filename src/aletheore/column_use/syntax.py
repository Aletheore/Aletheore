"""Source files, and one small form for the expressions of Python, Ruby and PHP."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import cached_property, lru_cache

import tree_sitter_php
import tree_sitter_python
import tree_sitter_ruby
from tree_sitter import Language, Node, Parser

_GRAMMARS = {"python": tree_sitter_python.language, "ruby": tree_sitter_ruby.language, "php": tree_sitter_php.language_php}
_ERB_CODE = re.compile(rb"<%(?![%#])[-=]*((?:(?!<%).)*?)-?%>", re.S)
_PY_IMPORT = re.compile(rb"^[ \t]*from[ \t]+([.\w]+)[ \t]+import[ \t]+(\([^)]*\)|[^\n]*)|^[ \t]*import[ \t]+([.\w]+)[ \t]+as[ \t]+(\w+)", re.M)
_PHP_IMPORT = re.compile(rb"^use\s+([\w\\]+?)(?:\\\{([^}]*)\}|(?:\s+as\s+(\w+))?)\s*;", re.M)


@lru_cache(maxsize=None)
def _parser(language: str) -> Parser:
    return Parser(Language(_GRAMMARS[language]()))


@dataclass
class SourceFile:
    """A code or template file. `language` is python, ruby, php, erb, blade or html; the last two are never parsed."""

    path: str
    language: str
    source: bytes

    @cached_property
    def code(self) -> bytes:
        """What is parsed: the file itself, or for ERB only the Ruby in it, with every line kept where it was."""
        if self.language != "erb":
            return self.source
        out = bytearray(re.sub(rb"[^\n]", b" ", self.source))
        for m in _ERB_CODE.finditer(self.source):
            out[m.start(1):m.end(1)] = m.group(1)
            out[m.start(1) - 1:m.start(1)] = b";"
        return bytes(out)

    @property
    def grammar(self) -> str:
        return "ruby" if self.language == "erb" else self.language

    @cached_property
    def root(self) -> Node:
        return _parser(self.grammar).parse(self.code).root_node

    def text(self, node: Node | None) -> str:
        return "" if node is None else self.code[node.start_byte:node.end_byte].decode("utf-8", "replace")

    @cached_property
    def imports(self) -> dict[str, list[str]]:
        """What each imported name stands for: `{"User": ["app.models.User"]}`, or `App\\Models\\User` in PHP."""
        out: dict[str, list[str]] = {}
        if self.language == "python":
            for m in _PY_IMPORT.finditer(self.source):
                module, names, whole, alias = ((g or b"").decode("utf-8", "replace") for g in m.groups())
                if whole:
                    out.setdefault(alias, []).append(whole)
                for part in re.sub(r"#[^\n]*", "", names).strip("() \t\r").split(","):
                    word, _, local = part.strip().partition(" as ")
                    if word:
                        out.setdefault((local or word).strip(), []).append(f"{module}.{word.strip()}")
        elif self.language == "php":
            for m in _PHP_IMPORT.finditer(self.source):
                name, group, alias = ((g or b"").decode("utf-8", "replace") for g in m.groups())
                for part in group.split(",") if group else [""]:
                    word, _, local = part.strip().partition(" as ")
                    full = f"{name}\\{word}" if word else name
                    out.setdefault((local or alias).strip() or last_name(full), []).append(full.strip("\\"))
        return out

    @cached_property
    def lines(self) -> list[str]:
        return self.source.decode("utf-8", "replace").split("\n")


@dataclass(slots=True)
class Arg:
    key: str | None
    value: Expr
    node: Node


@dataclass(slots=True)
class Expr:
    """`kind`: name, attr (base.text), call (base.text(args), or text(args)), new, class, str, list, map, index (base[args[0]]) or other.
    `node` is where the name itself stands; `full` is a class's name as written, with its namespace."""

    kind: str
    text: str = ""
    base: Expr | None = None
    args: list[Arg] = field(default_factory=list)
    node: Node | None = None
    full: str = ""


_OTHER = Expr("other")


def last_name(text: str) -> str:
    """`db.Model`, `Account::Entry`, `\\App\\User` and `Base[int]` by their last name."""
    return re.split(r"::|\\|\.", text.split("[")[0].strip())[-1].strip()


def _string(text: str) -> str:
    return re.sub(r"^[rbfuRBFU]*(\"\"\"|'''|[\"'])(.*)\1$", r"\2", text, flags=re.S)


def expr(src: SourceFile, node: Node | None) -> Expr:
    if node is None:
        return _OTHER
    return {"python": _python, "ruby": _ruby, "php": _php}[src.grammar](src, node)


def _inner(src: SourceFile, node: Node) -> Expr:
    return expr(src, node.named_children[0]) if node.named_children else _OTHER


def _python(src: SourceFile, node: Node) -> Expr:
    kind, get, text = node.type, node.child_by_field_name, src.text
    if kind == "identifier":
        return Expr("name", text(node), node=node)
    if kind == "attribute":
        return Expr("attr", text(get("attribute")), expr(src, get("object")), node=get("attribute"))
    if kind == "string":
        return Expr("str", _string(text(node)), node=node)
    if kind in ("parenthesized_expression", "await"):
        return _inner(src, node)
    if kind in ("list", "tuple", "set"):
        return Expr("list", args=[Arg(None, expr(src, c), c) for c in node.named_children], node=node)
    if kind == "dictionary":
        return Expr("map", args=[Arg(_string(text(c.child_by_field_name("key"))), expr(src, c.child_by_field_name("value")), c)
                                 for c in node.named_children if c.type == "pair"], node=node)
    if kind == "subscript":
        sub = get("subscript")
        return Expr("index", base=expr(src, get("value")), args=[Arg(None, expr(src, sub), sub)], node=node)
    if kind == "boolean_operator":
        return expr(src, get("left"))
    if kind == "call":
        function, arguments = get("function"), get("arguments")
        args = []
        for c in arguments.named_children if arguments is not None and arguments.type == "argument_list" else ():
            if c.type == "keyword_argument":
                args.append(Arg(text(c.child_by_field_name("name")), expr(src, c.child_by_field_name("value")), c))
            elif c.type != "comment":
                args.append(Arg(None, expr(src, c), c))
        if function.type == "attribute":
            name = function.child_by_field_name("attribute")
            return Expr("call", text(name), expr(src, function.child_by_field_name("object")), args, name)
        return Expr("call", text(function), None, args, function)
    return _OTHER


def _ruby_args(src: SourceFile, nodes: list[Node]) -> list[Arg]:
    return [Arg(src.text(c.child_by_field_name("key")).strip(":\"'"), expr(src, c.child_by_field_name("value")), c)
            if c.type == "pair" else Arg(None, expr(src, c), c) for c in nodes if c.type != "comment"]


def _ruby(src: SourceFile, node: Node) -> Expr:
    kind, get, text = node.type, node.child_by_field_name, src.text
    if kind in ("identifier", "instance_variable", "self"):
        return Expr("name", text(node), node=node)
    if kind in ("constant", "scope_resolution"):
        return Expr("name", last_name(text(node)), node=node, full=text(node))
    if kind == "simple_symbol":
        return Expr("str", text(node)[1:], node=node)
    if kind == "string":
        return Expr("str", text(node)[1:-1], node=node)
    if kind in ("string_array", "symbol_array"):
        return Expr("list", args=[Arg(None, Expr("str", text(c), node=c), c) for c in node.named_children], node=node)
    if kind == "array":
        return Expr("list", args=[Arg(None, expr(src, c), c) for c in node.named_children], node=node)
    if kind == "hash":
        return Expr("map", args=[a for a in _ruby_args(src, node.named_children) if a.key is not None], node=node)
    if kind == "parenthesized_statements":
        return _inner(src, node)
    if kind == "element_reference":
        inside = node.named_children[-1]
        return Expr("index", base=expr(src, node.named_children[0]), args=[Arg(None, expr(src, inside), inside)], node=node)
    if kind == "call":
        receiver, method, arguments = get("receiver"), get("method"), get("arguments")
        args = _ruby_args(src, arguments.named_children) if arguments is not None else []
        if receiver is None:
            return Expr("call", text(method), None, args, method)
        return Expr("attr" if arguments is None else "call", text(method), expr(src, receiver), args, method or node)
    return _OTHER


def _php(src: SourceFile, node: Node) -> Expr:
    kind, get, text = node.type, node.child_by_field_name, src.text
    if kind == "variable_name":
        return Expr("name", text(node)[1:], node=node)
    if kind in ("name", "qualified_name", "relative_scope"):
        return Expr("name", last_name(text(node)), node=node, full=text(node))
    if kind in ("string", "encapsed_string"):
        return Expr("str", text(node)[1:-1], node=node)
    if kind == "parenthesized_expression":
        return _inner(src, node)
    if kind in ("member_access_expression", "nullsafe_member_access_expression"):
        return Expr("attr", text(get("name")), expr(src, get("object")), node=get("name"))
    if kind == "class_constant_access_expression":
        parts = node.named_children
        return Expr("class", last_name(text(parts[0])), node=node) if parts and text(parts[-1]) == "class" else _OTHER
    if kind == "array_creation_expression":
        pairs, items = [], []
        for c in node.named_children:
            if c.type != "array_element_initializer" or not c.named_children:
                continue
            inside = c.named_children
            if len(inside) == 2:
                if inside[0].type in ("string", "encapsed_string"):
                    pairs.append(Arg(text(inside[0])[1:-1], expr(src, inside[1]), inside[0]))
            else:
                items.append(Arg(None, expr(src, inside[0]), inside[0]))
        return Expr("map", args=pairs + items, node=node) if pairs else Expr("list", args=items, node=node)
    if kind == "subscript_expression" and len(node.named_children) > 1:
        inside = node.named_children[-1]
        return Expr("index", base=expr(src, node.named_children[0]), args=[Arg(None, expr(src, inside), inside)], node=node)
    if kind == "object_creation_expression":
        name = next((c for c in node.named_children if c.type in ("name", "qualified_name")), None)
        return Expr("new", last_name(text(name)), node=node, full=text(name))
    if kind in ("member_call_expression", "nullsafe_member_call_expression", "scoped_call_expression", "function_call_expression"):
        base, name, arguments = get("object") or get("scope"), get("name") or get("function"), get("arguments")
        args = [Arg(None, expr(src, c.named_children[-1]), c) for c in (arguments.named_children if arguments is not None else ())
                if c.type == "argument" and c.named_children]
        return Expr("call", text(name), expr(src, base) if base is not None else None, args, name)
    if kind == "assignment_expression":
        return expr(src, get("right"))
    return _OTHER
