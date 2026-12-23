"""Statements that do something without being a call, an `if` or a `return` in the grammar: an assert, a `yield`, a channel send, PHP's
`echo` and `include`, and what Rust writes inside a macro."""
from __future__ import annotations

import re
from typing import Iterator, NamedTuple

from tree_sitter import Node

from .cut import one_line
from .redact import redact_args, redact_text
from .spec import LanguageSpec

_ASSERTS = {"python": "assert_statement", "java": "assert_statement"}
_YIELDS = {"python": "yield", "typescript": "yield_expression", "php": "yield_expression", "csharp": "yield_statement"}
# PHP: written like statements, but each runs something with a value
_RUNS = {
    "echo_statement": "echo", "print_intrinsic": "print", "include_expression": "include", "include_once_expression": "include_once", "require_expression": "require",
    "require_once_expression": "require_once",
}
_NODES = {language: frozenset(kinds) for language, kinds in {
    "python": ["assert_statement", "yield"], "java": ["assert_statement"], "typescript": ["yield_expression"], "csharp": ["yield_statement"], "ruby": ["yield"],
    "go": ["send_statement", "unary_expression"], "php": ["yield_expression", *_RUNS], "rust": ["macro_invocation"],
}.items()}
_NONE: frozenset[str] = frozenset()
_CHECKS = {"assert": "not ({})", "assert_eq": "{} != {}", "assert_ne": "{} == {}"}
_STOPS = frozenset({"panic", "unreachable", "todo", "unimplemented"})
# Macros whose arguments are ordinary expressions; in any other one, what looks like a call may be the macro's own syntax
_EXPRESSIONS = frozenset({
    "vec", "format", "format_args", "matches", "assert", "assert_eq", "assert_ne", "debug_assert", "debug_assert_eq", "debug_assert_ne", "panic", "unreachable", "todo",
    "unimplemented", "print", "println", "eprint", "eprintln", "write", "writeln", "dbg", "bail", "ensure", "anyhow", "trace", "debug", "info", "warn", "error", "log",
})
_CHAIN = frozenset({"identifier", ".", "::", "self", "super", "crate", "?", "token_tree", "integer_literal"})


class Fact(NamedTuple):
    kind: str                       # "guard", "raise", "yield" or "call"
    text: str                       # the condition, the type raised, or the callee
    detail: str                     # the action, the message, or the arguments
    at: tuple[int, int]             # where a call is looked up: the end of its callee
    code: tuple                     # what its hash covers
    node: Node
    dynamic: bool = False


def statement_nodes(language: str) -> frozenset[str]:
    return _NODES.get(language, _NONE)


def _text(node: Node | None, src: bytes) -> str:
    return one_line(src[node.start_byte:node.end_byte]) if node is not None else ""


def _parts(tree: Node, src: bytes) -> list[str]:
    """The arguments of a macro, split at its own commas."""
    out, at = [], tree.start_byte + 1
    for c in tree.children:
        if src[c.start_byte:c.end_byte] == b",":
            out.append(one_line(src[at:c.start_byte]))
            at = c.end_byte
    out.append(one_line(src[at:tree.end_byte - 1]))
    return [p for p in out if p]


def _calls_within(tree: Node, src: bytes) -> Iterator[Fact]:
    """`g(x)`, `a.b(x)` and `m::n(x)` among the loose tokens of a macro."""
    kids = tree.children
    for i, c in enumerate(kids):
        if c.type != "token_tree":
            continue
        if i and kids[i - 1].type == "identifier" and src[c.start_byte:c.start_byte + 1] == b"(" and not (i > 1 and kids[i - 2].type == "fn"):
            first = i - 1
            while first and kids[first - 1].type in _CHAIN and kids[first - 1].end_byte == kids[first].start_byte:
                first -= 1
            callee = (kids[first].start_byte, kids[i - 1].end_byte)
            name = one_line(src[slice(*callee)])
            yield Fact("call", name, shown_args(c, name, src), kids[i - 1].end_point, (callee, c), c)
        yield from _calls_within(c, src)


def shown_args(node: Node, callee: str, src: bytes) -> str:
    text = redact_args(callee, one_line(src[node.start_byte:node.end_byte]))
    return text[1:-1].strip() if text.startswith("(") and text.endswith(")") else text


def _macro(node: Node, src: bytes) -> Iterator[Fact]:
    name = _text(node.child_by_field_name("macro"), src).rsplit("::", 1)[-1]
    tree = next((c for c in node.children if c.type == "token_tree"), None)
    if tree is None:
        return
    check = _CHECKS.get(name.removeprefix("debug_"))
    parts = _parts(tree, src) if check or name in _STOPS else []
    if check and len(parts) >= check.count("{}"):
        yield Fact("guard", check.format(*parts), _text(node, src), node.end_point, (node,), node)
    elif name in _STOPS:
        yield Fact("raise", name + "!", ", ".join(parts), node.end_point, (node,), node)
    if name in _EXPRESSIONS:
        yield from _calls_within(tree, src)


def facts_of(node: Node, spec: LanguageSpec, src: bytes) -> Iterator[Fact]:
    kind, language = node.type, spec.name
    if language == "rust":
        yield from _macro(node, src)
    elif kind == _ASSERTS.get(language):
        if node.named_children:
            yield Fact("guard", f"not ({_text(node.named_children[0], src).strip()})", _text(node, src).rstrip("; "), node.end_point, (node,), node)
    elif kind == _YIELDS.get(language):
        if node.is_named:                    # Python's token `yield` shares its name
            yield Fact("yield", _text(node, src).rstrip("; "), "", node.end_point, (node,), node)
    elif kind == "yield" and language == "ruby":
        if node.is_named:
            args = node.named_children[0] if node.named_children else None
            yield Fact("call", "yield", shown_args(args, "yield", src) if args is not None else "", node.children[0].end_point, (node,), node, True)
    elif kind == "send_statement":
        channel, value = node.child_by_field_name("channel"), node.child_by_field_name("value")
        if channel is not None and value is not None:
            yield Fact("call", f"{_text(channel, src)} <-", redact_text(_text(value, src)), channel.end_point, (node,), node)
    elif kind == "unary_expression":
        if node.children and node.children[0].type == "<-" and node.named_children:
            yield Fact("call", f"<-{_text(node.named_children[0], src)}", "", node.end_point, (node,), node)
    elif kind in _RUNS:
        value = _text(node, src)[len(_RUNS[kind]):].strip("; ")
        computed = kind.startswith(("include", "require")) and "$" in value
        yield Fact("call", _RUNS[kind], redact_args(_RUNS[kind], value), node.children[0].end_point, (node,), node, computed)
