"""Reading C and C++ files the way the call-edge extractor does.

Two things differ from the other languages:
- `.h` is ambiguous. A header counts as C only in a repository with no C++ sources (the scanner's own rule); otherwise it is
  read with the C++ grammar, which is a superset. Reading a template header with the C grammar loses every template function.
- Macros that only decorate (`FMT_CONSTEXPR`, `__attribute__((...))`, export markers) and conditional directives in the middle
  of a declaration make the grammar give up on the function around them. The call-edge extractor blanks the decoration macros
  (keeping every byte offset and row) and repairs the conditionals; this module reuses those routines."""
from __future__ import annotations

import hashlib

from tree_sitter import Node

from aletheore.call_edges.model import (
    blank_decoration_macros, decoration_macros, parse_with_conditional_repair, type_parameter_macros,
)

from .engine import _parser
from .spec import LanguageSpec, spec_for, spec_named

CPP_SOURCE_SUFFIXES = (".cc", ".cpp", ".cxx", ".c++", ".hpp", ".hh", ".hxx", ".ipp", ".tpp", ".inl")
C_FAMILY = (".c", ".h") + CPP_SOURCE_SUFFIXES

Context = tuple[frozenset, dict]      # (decoration macro names, type-parameter macros)


def has_cpp_sources(paths) -> bool:
    return any(str(p).lower().endswith(CPP_SOURCE_SUFFIXES) for p in paths)


def build_context(sources) -> Context:
    """Decoration and type-parameter macros defined anywhere in the C and C++ sources (an iterable of bytes)."""
    sources = list(sources)
    return frozenset(decoration_macros(sources)), type_parameter_macros(sources)


def _lf(source: bytes) -> bytes:
    """CRLF line ends as a space and a newline: same length and rows, so offsets and line numbers are unchanged.

    The macro routines match `#define NAME` up to the end of a line, and with a trailing \r a decoration macro was
    not recognised, so on a CRLF checkout (Windows with autocrlf, or a file saved that way) every function behind
    `FMT_CONSTEXPR` and the like was lost."""
    return source.replace(b"\r\n", b" \n") if b"\r\n" in source else source


def parse(rel: str, source: bytes, spec: LanguageSpec, ctx: Context | None) -> tuple[bytes, Node]:
    """(source as parsed, root). With a context the file is blanked and repaired when that parses with fewer errors; the
    returned source has the same length and rows as the original, so facts keep their line numbers."""
    source = _lf(source)
    parser = _parser(spec.language_for(rel))
    if ctx is None:
        return source, parser.parse(source).root_node
    decor, type_macros = ctx
    return parse_with_conditional_repair(parser, blank_decoration_macros(source, set(decor)), type_macros)


def plan(sources: dict[str, bytes]) -> tuple[dict[str, LanguageSpec | None], Context | None, str]:
    """For a repository's sources ({path: bytes}): the language spec of each file (a `.h` is C++ when the repository has
    C++ sources), the macro context shared by the C and C++ files (None when there are none), and a digest of that context
    so a changed macro definition invalidates the stored facts of the files it affects."""
    cpp_repo = has_cpp_sources(sources)
    specs: dict[str, LanguageSpec | None] = {}
    for rel in sources:
        spec = spec_for(rel)
        if spec is not None and cpp_repo and rel.lower().endswith(".h"):
            spec = spec_named("cpp")
        specs[rel] = spec
    family = [_lf(src) for rel, src in sources.items() if rel.lower().endswith(C_FAMILY)]
    if not family:
        return specs, None, ""
    ctx = build_context(family)
    digest = hashlib.sha256(repr((sorted(ctx[0]), sorted((k, sorted(v)) for k, v in ctx[1].items()), cpp_repo)).encode()).hexdigest()
    return specs, ctx, digest
