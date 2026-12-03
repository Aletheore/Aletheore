"""Resolved symbol-level call edges.

An edge says: this call site, inside this caller, invokes this exact definition. A call
whose target cannot be pinned to one definition from the source alone is left out and
counted as unresolved. A name-only match is never an edge, because a wrong arrow looks
the same as a right one once it is stored.

Every edge carries `confidence`:
  - "resolved": the target follows from scoping and imports alone.
  - "inferred": the target also needs a light type step, such as `x = Foo()` then `x.run()`.
"""
from __future__ import annotations

from .model import CallEdge, CallGraph

__all__ = ["CallEdge", "CallGraph", "build_call_graph"]


def build_call_graph(repo_path, languages=None, csharp_defines=(), ignored_paths=None) -> CallGraph:
    from pathlib import Path

    from . import model

    token = model.IGNORED_PATHS.set(ignored_paths)
    try:
        return _build(Path(repo_path), languages, csharp_defines)
    finally:
        model.IGNORED_PATHS.reset(token)


def _build(repo_path, languages, csharp_defines) -> CallGraph:
    from pathlib import Path

    repo = Path(repo_path).resolve()
    graph = CallGraph()
    wanted = set(languages) if languages else {"python", "go", "typescript", "java", "csharp", "rust", "c", "cpp", "kotlin", "swift"}
    if "python" in wanted:
        from .python import extract_python

        extract_python(repo, graph)
    if "go" in wanted:
        from .go import extract_go

        extract_go(repo, graph)
    if wanted & {"typescript", "javascript"}:
        from .typescript import extract_typescript

        extract_typescript(repo, graph)
    if "java" in wanted:
        from .java import extract_java

        extract_java(repo, graph)
    if "csharp" in wanted:
        from .csharp import extract_csharp

        extract_csharp(repo, graph, csharp_defines)
    if "rust" in wanted:
        from .rust import extract_rust

        extract_rust(repo, graph)
    if "c" in wanted:
        from .c import extract_c

        extract_c(repo, graph)
    if "cpp" in wanted:
        from .cpp import extract_cpp

        extract_cpp(repo, graph)
    if "kotlin" in wanted:
        from .kotlin import extract_kotlin

        extract_kotlin(repo, graph)
    if "swift" in wanted:
        from .swift import extract_swift

        extract_swift(repo, graph)
    return graph
