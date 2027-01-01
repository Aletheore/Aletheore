"""Export of per-function guard summaries (what each resolved helper validates) for one language."""

from __future__ import annotations

from pathlib import Path

from aletheore.call_edges import CallGraph
from aletheore.static_analysis.graph_guard_facts import SCHEMA, function_summary
from aletheore.static_analysis.graph_taint_return_export import build_flow, supported_languages

__all__ = ["export_guard_summaries", "supported_languages"]


def export_guard_summaries(repo_path: Path, call_graph: CallGraph | None, language: str) -> dict:
    """What each function guarantees about its parameters when it returns, returns true, or returns false.

    ``validates_on_return`` holds on every normal return (a raise, panic or exit does not return);
    ``validates_when_true`` / ``validates_when_false`` hold when the returned boolean (or ok/err result)
    is truthy / falsy; ``returned_value_checks`` are the checks the returned value has passed.
    """
    flow, unique, _resolved, _unresolved, skipped, _models = build_flow(repo_path, call_graph, language)
    functions = []
    for key in sorted(unique):
        summary = function_summary(language, flow, unique[key])
        if summary is None:
            functions.append({"file": key[0], "function": unique[key].name, "summary": None})
        else:
            functions.append({"file": key[0], "function": unique[key].name, "summary": summary.to_dict()})
    return {"schema": SCHEMA, "language": language, "functions": functions, "skipped": skipped}
