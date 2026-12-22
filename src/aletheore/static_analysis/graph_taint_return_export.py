"""Machine-readable export of the graph-taint return-value and alias summaries.

``export_return_flow`` runs the same shared engine the per-language graph-taint
passes use and reports, for every function, what a call to it does to taint of
each class (what it returns, which parameters flow to the return value, which
parameters or fields it writes) plus how every call site inside it resolves.
The shape is documented in ``docs/graph-return-flow.md``.
"""

from __future__ import annotations

import importlib
from pathlib import Path

from aletheore.call_edges.model import CallEdge, CallGraph
from aletheore.static_analysis.graph_taint import trusted_call_edges
from aletheore.static_analysis.graph_taint_flow import Flow

SCHEMA = "aletheore.graph-return-flow/1"

# language -> (module, function loader, adapter, model factory)
_LANGUAGES = {
    "python": ("graph_taint", "_functions", "_PYTHON_ADAPTER", "_python_models"),
    "javascript": ("graph_taint_javascript", "_js_functions", "_JAVASCRIPT_ADAPTER", "_javascript_models"),
    "java": ("graph_taint_java", "_java_functions", "_JAVA_ADAPTER", "_java_models"),
    "kotlin": ("graph_taint_kotlin", "_kotlin_functions", "_KOTLIN_ADAPTER", "_kotlin_models"),
    "csharp": ("graph_taint_csharp", "_csharp_functions", "_CSHARP_ADAPTER", "_csharp_models"),
    "go": ("graph_taint_go", "_go_functions", "_GO_ADAPTER", "_go_models"),
    "php": ("graph_taint_php", "_php_functions", "_PHP_ADAPTER", "_php_models"),
    "ruby": ("graph_taint_ruby", "_ruby_functions", "_RUBY_ADAPTER", "_ruby_models"),
    "rust": ("graph_taint_rust", "_rust_functions", "_RUST_ADAPTER", "_rust_models"),
    "swift": ("graph_taint_swift", "_swift_functions", "_SWIFT_ADAPTER", "_swift_models"),
    "c_cpp": ("graph_taint_c_cpp", "_functions", "_C_ADAPTER", "_c_model"),
}


def supported_languages() -> list[str]:
    return sorted(_LANGUAGES)


def build_flow(repo_path: Path, call_graph: CallGraph | None, language: str):
    """(flow, functions by key, resolved edges, unresolved edges, skipped) for ``language``."""
    if language not in _LANGUAGES:
        raise ValueError(f"unsupported language {language!r}; choose one of {', '.join(supported_languages())}")
    module_name, loader_name, adapter_name, models_name = _LANGUAGES[language]
    module = importlib.import_module(f"aletheore.static_analysis.{module_name}")
    functions, skipped = getattr(module, loader_name)(Path(repo_path))
    if language == "c_cpp":
        raw = {key: values[0] for key, values in functions.items() if len(values) == 1}
        unique = {key: value["fn"] for key, value in raw.items()}
        models = module._c_models(raw)
    else:
        unique = {key: values[0] for key, values in functions.items() if len(values) == 1}
        models = getattr(module, models_name)()
    edges = list(call_graph.edges) if call_graph is not None else []
    resolved: dict[tuple[str, str], list[CallEdge]] = {}
    unresolved: dict[tuple[str, str], list[CallEdge]] = {}
    trusted = {id(edge) for edge in trusted_call_edges(call_graph)} if call_graph is not None else set()
    for edge in edges:
        bucket = resolved if id(edge) in trusted else unresolved
        caller = edge.caller.replace("::", ".") if language == "c_cpp" else edge.caller
        bucket.setdefault((edge.caller_file, caller), []).append(edge)
    flow = Flow(getattr(module, adapter_name), unique, resolved, models)
    # every indexed definition, overloads and same-named functions included, for consumers that place a call by line
    flow.functions_index = {
        key: [value["fn"] if language == "c_cpp" else value for value in values] for key, values in functions.items()
    }
    if call_graph is not None:
        from aletheore.static_analysis.graph_guard_facts import attach_inferred
        attach_inferred(flow, call_graph, (lambda caller: caller.replace("::", ".")) if language == "c_cpp" else None)
    return flow, unique, resolved, unresolved, skipped, models


def export_return_flow(repo_path: Path, call_graph: CallGraph | None, language: str) -> dict:
    """Return the return/alias summaries and call-site resolution for ``language``."""
    flow, unique, resolved, unresolved, skipped, models = build_flow(repo_path, call_graph, language)
    exported = []
    for key in sorted(unique):
        function = unique[key]
        summaries = flow.describe(function)
        calls = []
        for edge in sorted(resolved.get(key, ()), key=lambda item: (item.line, item.col or 0)):
            resolver = flow.adapter.resolve_target
            target = resolver(edge, unique) if resolver is not None else unique.get((edge.callee_file, edge.callee))
            summarized = target is not None and any(
                flow.summary(target, model) is not None for model in models.values()
            )
            calls.append({
                "line": edge.line, "callee": edge.callee, "callee_file": edge.callee_file,
                "resolution": "resolved",
                "effect": "summarized" if summarized else "conservative-fallback",
            })
        for edge in sorted(unresolved.get(key, ()), key=lambda item: (item.line, item.col or 0)):
            calls.append({
                "line": edge.line, "callee": edge.callee, "callee_file": edge.callee_file or None,
                "resolution": edge.confidence, "effect": "conservative-fallback",
            })
        exported.append({
            "file": function.path, "name": function.name, "line": function.line,
            "parameters": list(function.parameters), "summaries": summaries, "calls": calls,
        })
    return {"schema": SCHEMA, "language": language, "functions": exported, "skipped": skipped}
