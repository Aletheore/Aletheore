"""Per-language tables that drive the shared extraction walk (engine.py)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from tree_sitter import Language, Node

from .model import Guard

# Library helpers that answer with a fixed HTTP status, as (pattern, status). They are matched against the text of a
# return, a raise or a response statement when no status literal is written there. Listed per language in
# docs/function-facts.md so a reader can see exactly what is assumed.
STATUS_HELPERS: dict[str, tuple[tuple[str, str], ...]] = {
    "java": (
        (r"ResponseEntity\s*\.\s*ok\s*\(", "200"), (r"ResponseEntity\s*\.\s*created\s*\(", "201"),
        (r"ResponseEntity\s*\.\s*accepted\s*\(", "202"), (r"ResponseEntity\s*\.\s*noContent\s*\(", "204"),
        (r"ResponseEntity\s*\.\s*badRequest\s*\(", "400"), (r"ResponseEntity\s*\.\s*notFound\s*\(", "404"),
        (r"ResponseEntity\s*\.\s*unprocessableEntity\s*\(", "422"),
    ),
    "csharp": (
        (r"\bOk\s*\(", "200"), (r"\bCreated(?:AtAction|AtRoute)?\s*\(", "201"), (r"\bAccepted\s*\(", "202"),
        (r"\bNoContent\s*\(", "204"), (r"\bBadRequest\s*\(", "400"), (r"\bUnauthorized\s*\(", "401"),
        (r"\bForbid\s*\(", "403"), (r"\bNotFound\s*\(", "404"), (r"\bConflict\s*\(", "409"),
        (r"\bUnprocessableEntity\s*\(", "422"),
    ),
    "rust": (
        (r"HttpResponse::Ok\s*\(", "200"), (r"HttpResponse::Created\s*\(", "201"), (r"HttpResponse::NoContent\s*\(", "204"),
        (r"HttpResponse::BadRequest\s*\(", "400"), (r"HttpResponse::Unauthorized\s*\(", "401"),
        (r"HttpResponse::Forbidden\s*\(", "403"), (r"HttpResponse::NotFound\s*\(", "404"),
        (r"HttpResponse::Conflict\s*\(", "409"), (r"HttpResponse::InternalServerError\s*\(", "500"),
    ),
}


@dataclass(frozen=True)
class LanguageSpec:
    name: str
    suffixes: tuple[str, ...]
    language_for: Callable[[str], Language]       # parser grammar for a path (TSX differs from TS)
    function_nodes: frozenset[str]
    class_nodes: frozenset[str]
    call_nodes: frozenset[str]
    return_nodes: frozenset[str]
    raise_nodes: frozenset[str]
    branch_nodes: frozenset[str]
    assign_nodes: frozenset[str]
    decorators: Callable[[Node, bytes], tuple[str, ...]]
    function_name: Callable[[Node, bytes], str]   # name inside its scope; "" when the function has none
    status_literals: re.Pattern                   # first non-empty group is a status code or constant as written
    exit_nodes: frozenset[str] = frozenset()      # statements that leave the function or loop: a branch that holds one is a guard
    catch_nodes: frozenset[str] = frozenset()     # `except` / `catch` clauses
    case_nodes: frozenset[str] = frozenset()      # `case X:` / `default:` clauses of a switch: each is recorded with its action
    self_names: frozenset[str] = frozenset()      # `self` / `this`: receivers whose fields are tracked
    docstring: Callable[[Node, bytes], str | None] = lambda node, src: None
    response_stmt: re.Pattern | None = None       # a statement matching this sends a response (a return)
    exit_call: re.Pattern | None = None           # a statement matching this ends the request or process (a raise)
    response_types: frozenset[str] = frozenset({"expression_statement"})   # node types `response_stmt` / `exit_call` apply to
    field_nodes: frozenset[str] = frozenset({"attribute", "member_expression", "member_access_expression"})
    status_helpers: tuple[tuple[re.Pattern, str], ...] = ()
    tail_returns: bool = False                    # the last expression of a function body is its return value (Rust)
    class_scopes: bool = False                    # a class body runs code (Ruby DSL calls such as before_action)
    # Hooks for grammars whose nodes do not use the common field names. Each returns None when the node does not apply.
    call_parts: Callable[[Node, bytes], tuple[str, tuple[int, int], Node | None] | None] | None = None   # (callee text, callee end (row, col), args node)
    branch_parts: Callable[[Node, bytes], tuple[Node | str, Node | None] | None] | None = None           # (condition, consequence)
    class_name: Callable[[Node, bytes], str] | None = None
    stmt_kind: Callable[[Node, bytes], str | None] | None = None            # "return" | "raise" | "jump" for nodes the tables cannot tell apart
    field_target: Callable[[Node, bytes], str | None] | None = None         # text of a tracked field access, else None
    assign_left: Callable[[Node], Node | None] | None = None
    guard_nodes: dict[str, Callable[[Node, bytes], Guard | None]] = field(default_factory=dict)
    decorator_nodes: Callable[[Node], list[Node]] | None = None             # nodes inside the function node that are decorators
    extra: dict = field(default_factory=dict)


def helpers(language: str) -> tuple[tuple[re.Pattern, str], ...]:
    return tuple((re.compile(p), code) for p, code in STATUS_HELPERS.get(language, ()))


_REGISTRY: dict[str, LanguageSpec] = {}


def register(spec: LanguageSpec) -> LanguageSpec:
    for suffix in spec.suffixes:
        _REGISTRY[suffix] = spec
    return spec


def spec_for(path: str) -> LanguageSpec | None:
    _load_languages()
    dot = path.rfind(".")
    return _REGISTRY.get(path[dot:].lower()) if dot != -1 else None


def spec_named(name: str) -> LanguageSpec | None:
    _load_languages()
    return next((s for s in _REGISTRY.values() if s.name == name), None)


_loaded = False


def _load_languages() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    from . import langs  # noqa: F401  (importing registers every language module)
