"""Resolved symbol-level call edges.

An edge says: this call site, inside this caller, invokes this exact definition. A call
whose target cannot be pinned to one definition from the source alone is left out and
counted as unresolved. A name-only match is never an edge, because a wrong arrow looks
the same as a right one once it is stored.

Every edge carries `confidence`:
  - "resolved": the target follows from scoping and imports alone.
  - "inferred": the target also needs a light type step, such as `x = Foo()` then `x.run()`.
  - "exact": the edge came from a compiler-grade SCIP index (see aletheore.scip), not from tree-sitter.
"""
from __future__ import annotations

import importlib

from .model import REF_KINDS, CallEdge, CallGraph, RefEdge

__all__ = ["REF_KINDS", "CallEdge", "CallGraph", "RefEdge", "build_call_graph"]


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
    wanted = set(languages) if languages else {"python", "go", "typescript", "java", "csharp", "rust", "c", "cpp", "kotlin", "swift", "php", "ruby"}
    steps = [
        ("python", {"python"}, "python", "extract_python"),
        ("go", {"go"}, "go", "extract_go"),
        ("typescript", {"typescript", "javascript"}, "typescript", "extract_typescript"),
        ("java", {"java"}, "java", "extract_java"),
        ("csharp", {"csharp"}, "csharp", "extract_csharp"),
        ("rust", {"rust"}, "rust", "extract_rust"),
        ("c", {"c"}, "c", "extract_c"),
        ("cpp", {"cpp"}, "cpp", "extract_cpp"),
        ("kotlin", {"kotlin"}, "kotlin", "extract_kotlin"),
        ("swift", {"swift"}, "swift", "extract_swift"),
        ("php", {"php"}, "php", "extract_php"),
        ("ruby", {"ruby"}, "ruby", "extract_ruby"),
    ]
    for language, triggers, module_name, function_name in steps:
        if not wanted & triggers:
            continue
        # One language failing (a parser bug, a file nested too deeply) must not drop the edges of the others.
        before = (graph.call_sites, len(graph.edges), graph.external, graph.unresolved)
        ref_before = (graph.ref_sites, len(graph.refs), graph.ref_external, graph.ref_unresolved)
        try:
            module = importlib.import_module(f".{module_name}", __package__)
            extract = getattr(module, function_name)
            if language == "csharp":
                extract(repo, graph, csharp_defines)
            else:
                extract(repo, graph)
        except Exception:  # noqa: BLE001
            graph.failed_languages.append(language)
        # Whatever a failed extractor added before it raised stays in the totals, so it stays attributed too.
        graph.by_language[language] = {
            "call_sites": graph.call_sites - before[0],
            "edges": len(graph.edges) - before[1],
            "external": graph.external - before[2],
            "unresolved": graph.unresolved - before[3],
        }
        graph.refs_by_language[language] = {
            "sites": graph.ref_sites - ref_before[0],
            "refs": len(graph.refs) - ref_before[1],
            "external": graph.ref_external - ref_before[2],
            "unresolved": graph.ref_unresolved - ref_before[3],
        }
    return graph
