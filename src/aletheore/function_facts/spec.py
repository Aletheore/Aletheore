"""Per-language tables that drive the shared extraction walk (engine.py)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from tree_sitter import Language, Node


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
    self_names: frozenset[str] = frozenset()      # `self` / `this`: receivers whose fields are tracked
    docstring: Callable[[Node, bytes], str | None] = lambda node, src: None
    response_stmt: re.Pattern | None = None       # an expression statement matching this sends a response (a return)
    # Hooks for grammars whose nodes do not use the common field names. Each returns None when the node does not apply.
    call_parts: Callable[[Node, bytes], tuple[str, tuple[int, int], Node | None] | None] | None = None   # (callee text, callee end (row, col), args node)
    branch_parts: Callable[[Node, bytes], tuple[Node, Node] | None] | None = None                        # (condition, consequence)
    class_name: Callable[[Node, bytes], str] | None = None
    extra: dict = field(default_factory=dict)     # language hooks that do not fit a table


_REGISTRY: dict[str, LanguageSpec] = {}


def register(spec: LanguageSpec) -> LanguageSpec:
    for suffix in spec.suffixes:
        _REGISTRY[suffix] = spec
    return spec


def spec_for(path: str) -> LanguageSpec | None:
    _load_languages()
    dot = path.rfind(".")
    return _REGISTRY.get(path[dot:].lower()) if dot != -1 else None


_loaded = False


def _load_languages() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    from . import langs  # noqa: F401  (importing registers every language module)
