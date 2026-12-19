"""Turn SCIP references into `CallEdge`s with confidence "exact".

A reference to a callable symbol becomes an edge when it sits inside the enclosing range of another callable's
definition (the caller) and the referenced symbol is defined somewhere in the indexed repo. Plain reads, type
references and imports are never edges.
"""
from __future__ import annotations

import re
import time
from functools import lru_cache
from dataclasses import dataclass, field
from pathlib import Path

from ..call_edges.model import CallEdge
from .reader import ROLE_DEFINITION, ROLE_IMPORT, Document, Occurrence, ScipError, ScipIndex

# scip.proto SymbolInformation.Kind: Constructor, Function, Method, StaticMethod, AbstractMethod, ProtocolMethod, plus the
# per-language method kinds MethodSpecification (Go interfaces), PureVirtualMethod, TraitMethod, TypeClassMethod,
# SingletonMethod and MethodAlias
CALLABLE_KINDS = {9, 17, 26, 80, 66, 68, 67, 69, 70, 71, 76, 74}
# Parameter, SelfParameter, ThisParameter, TypeParameter: a reference to one is not a call target inside the repo
_NOT_A_TARGET_KINDS = {37, 44, 52, 58}
_METHOD_SUFFIX = re.compile(r"\)\.$")


@dataclass
class ConvertResult:
    edges: set[CallEdge] = field(default_factory=set)
    external: int = 0
    unresolved: int = 0
    call_sites: int = 0
    # (file, qualified symbol name, "implements", other symbol string)
    inheritance: list[tuple[str, str, str, str]] = field(default_factory=list)
    # file -> (1-based line, byte column) -> (callee file, callee qualified name, callee 1-based line) for every reference
    # the index resolves to a definition inside the repo, whatever its kind; None when it points outside the repo or at
    # a parameter/local. The merge uses it to override a tree-sitter edge at a call site the indexer resolved differently.
    references: dict[str, dict[tuple[int, int], tuple[str, str, int] | None]] = field(default_factory=dict)
    # (file, line, col) of references to a type (descriptor ends in "#"), such as the type name in `new Foo()`. The merge
    # does not let those move a tree-sitter edge to another line of the same file (the constructor is more specific).
    type_sites: set[tuple[str, int, int]] = field(default_factory=set)


@lru_cache(maxsize=None)
def qualified_name(symbol: str) -> str:
    """`Class.method` / `func` from a SCIP symbol string: namespace, parameter and type-parameter descriptors dropped."""
    parts = symbol.split(" ", 4)
    text = parts[4] if len(parts) == 5 else symbol
    names: list[str] = []
    i, n = 0, len(text)
    while i < n:
        if text[i] == "`":
            j = i + 1
            name = []
            while j < n:
                if text[j] == "`":
                    if j + 1 < n and text[j + 1] == "`":
                        name.append("`")
                        j += 2
                        continue
                    break
                name.append(text[j])
                j += 1
            ident, i = "".join(name), j + 1
        elif text[i] in "([":
            close = ")" if text[i] == "(" else "]"
            j = text.find(close, i)
            i = (j if j != -1 else n - 1) + 1
            if i < n and text[i] == ".":  # a parameter `(x)` has no trailing dot; a method's own `().` was consumed below
                i += 1
            continue
        else:
            j = i
            while j < n and text[j] not in "/#.([:!":
                j += 1
            ident, i = text[i:j], j
        if i >= n:
            names.append(ident)
            break
        suffix = text[i]
        if suffix == "(":  # method descriptor: name(disambiguator).
            j = text.find(").", i)
            i = n if j == -1 else j + 2
            names.append(ident)
        elif suffix == "/":
            i += 1  # namespace: not part of the qualified name
        elif suffix in "#.":
            i += 1
            names.append(ident)
        else:  # meta ':' or macro '!'
            i += 1
            names.append(ident)
    return ".".join(n for n in names if n) or symbol


def _is_callable(symbol: str, kind: int) -> bool:
    return kind in CALLABLE_KINDS if kind else bool(_METHOD_SUFFIX.search(symbol))


def _contains(rng: tuple[int, int, int, int], line: int, col: int) -> bool:
    return (rng[0], rng[1]) <= (line, col) < (rng[2], rng[3])


class _Lines:
    """The source lines of one document, with the per-line facts conversion keeps asking for computed once, so a long
    line named by many occurrences costs one pass, not one per occurrence."""

    def __init__(self, lines: list[str]):
        self._lines = lines
        self._ascii: dict[int, bool] = {}
        self._raw: dict[int, bytes] = {}

    def __len__(self) -> int:
        return len(self._lines)

    def __getitem__(self, i: int) -> str:
        return self._lines[i]

    def is_ascii(self, i: int) -> bool:
        if i not in self._ascii:
            self._ascii[i] = self._lines[i].isascii()
        return self._ascii[i]

    def raw(self, i: int) -> bytes:
        if i not in self._raw:
            self._raw[i] = self._lines[i].rstrip("\r").encode("utf-8")
        return self._raw[i]


def _byte_col(lines, line: int, col: int, encoding: int) -> int:
    """Convert a SCIP column to the UTF-8 byte offset tree-sitter would report."""
    if lines is None or line >= len(lines):
        return col
    text = lines[line]
    if encoding == 1:
        return col
    if isinstance(lines, _Lines) and lines.is_ascii(line):
        return col
    # UTF-32 counts code points; UTF-16 (and unspecified) counts 2-byte units
    seen = byte = 0
    for ch in text:
        if seen >= col:
            break
        seen += 1 if encoding == 3 or ord(ch) < 0x10000 else 2
        byte += len(ch.encode("utf-8"))
    return byte


def _followed_by_call(lines: list[str] | None, o: Occurrence, encoding: int) -> bool:
    """True when the source after the occurrence reads as a call: `(`, optionally after generic arguments (`<..>` or
    turbofish `::<..>`). A function named but not called (a vtable entry, a callback argument) is a dependency, not an
    edge. When the line cannot be read the answer is True: the compiler already resolved the reference."""
    if lines is None or o.end_line != o.line or o.line >= len(lines):
        return True
    raw = lines.raw(o.line) if isinstance(lines, _Lines) else lines[o.line].rstrip("\r").encode("utf-8")
    end = _byte_col(lines, o.line, o.end_col, encoding)
    if end > len(raw):
        return True
    rest = raw[end:].decode("utf-8", "ignore").lstrip()
    if rest.startswith("::<"):
        rest = rest[2:]
    if rest.startswith("<"):
        depth = 0
        for i, ch in enumerate(rest):
            depth += ch == "<"
            depth -= ch == ">"
            if depth == 0:
                rest = rest[i + 1 :].lstrip()
                break
        else:
            return False
    return rest.startswith("(")


TIME_BUDGET_SECONDS = 120


def convert_index(index: ScipIndex, repo: Path, accepted: set[str] | None = None, budget: float = TIME_BUDGET_SECONDS) -> ConvertResult:
    """Raises ScipError when the conversion runs past its wall-clock budget (an index is repository-controlled input)."""
    deadline = time.monotonic() + budget
    result = ConvertResult()
    kinds = {s.symbol: s.kind for d in index.documents for s in d.symbols}
    kinds.update({s.symbol: s.kind for s in index.external_symbols if s.symbol not in kinds})
    # symbol -> (file, 0-based definition line)
    definitions: dict[str, tuple[str, int]] = {}
    for d in index.documents:
        for o in d.occurrences:
            if o.roles & ROLE_DEFINITION and o.symbol and o.symbol not in definitions:
                definitions[o.symbol] = (d.path, o.line)

    for d in index.documents:
        if accepted is not None and d.path not in accepted:
            continue
        _convert_document(d, kinds, definitions, repo, result, deadline)
    return result


def _convert_document(d: Document, kinds: dict[str, int], definitions: dict[str, tuple[str, int]], repo: Path, result: ConvertResult,
                      deadline: float = float("inf")) -> None:
    callers = [o for o in d.occurrences if o.roles & ROLE_DEFINITION and o.enclosing and _is_callable(o.symbol, kinds.get(o.symbol, 0))]
    lines: list[str] | None = None
    loaded = False
    for s in d.symbols:
        for rel in s.relationships:
            if rel.is_implementation:
                result.inheritance.append((d.path, qualified_name(s.symbol), "implements", rel.symbol))
    refs = result.references.setdefault(d.path, {})
    for n, o in enumerate(d.occurrences):
        if n % 2048 == 0 and time.monotonic() > deadline:
            raise ScipError("index conversion ran past its time budget")
        if o.roles & (ROLE_DEFINITION | ROLE_IMPORT) or not o.symbol:
            continue
        if not loaded:
            loaded = True
            try:
                lines = _Lines((repo / d.path).read_text(encoding="utf-8", errors="replace").split("\n"))
            except OSError:
                lines = None
        kind = kinds.get(o.symbol, 0)
        target = definitions.get(o.symbol)
        site = (o.line + 1, _byte_col(lines, o.line, o.col, d.position_encoding))
        local = o.symbol.startswith("local ") or kind in _NOT_A_TARGET_KINDS
        refs[site] = (target[0], qualified_name(o.symbol), target[1] + 1) if target is not None and not local else None
        if o.symbol.endswith("#"):
            result.type_sites.add((d.path, site[0], site[1]))
        if not _is_callable(o.symbol, kind) or not _followed_by_call(lines, o, d.position_encoding):
            continue
        result.call_sites += 1
        if target is None:
            result.external += 1
            continue
        enclosing = [c for c in callers if _contains(c.enclosing, o.line, o.col)]  # type: ignore[arg-type]
        if not enclosing:
            result.unresolved += 1
            continue
        caller = max(enclosing, key=lambda c: (c.enclosing[0], c.enclosing[1]))  # type: ignore[index]  # innermost = latest start
        result.edges.add(CallEdge(d.path, qualified_name(caller.symbol), o.line + 1, target[0], qualified_name(o.symbol), "exact", target[1] + 1, site[1]))
