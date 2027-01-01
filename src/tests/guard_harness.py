"""Shared harness for guard-fact tests: parse one file, pick the sink call, run the engine."""

from __future__ import annotations

import importlib
import tempfile
from pathlib import Path

from aletheore.static_analysis.graph_guard_facts import analyze_sink
from aletheore.static_analysis.graph_taint_return_export import _LANGUAGES

EXTENSIONS = {
    "python": ".py", "javascript": ".js", "java": ".java", "kotlin": ".kt", "csharp": ".cs", "go": ".go",
    "php": ".php", "ruby": ".rb", "rust": ".rs", "swift": ".swift", "c_cpp": ".cpp",
}


def guard(language: str, code: str, function: str, sink: str, tainted: set[str], sink_class: str = "sql"):
    """Guard fact for the first call named ``sink`` inside ``function``."""
    module_name, loader, adapter_name, _models = _LANGUAGES[language]
    module = importlib.import_module(f"aletheore.static_analysis.{module_name}")
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        (root / f"main{EXTENSIONS[language]}").write_text(code)
        functions, _skipped = getattr(module, loader)(root)
        target = None
        for (_path, name), values in functions.items():
            fn = values[0]["fn"] if language == "c_cpp" else values[0]
            if name == function or name.endswith("." + function):
                target = fn
        assert target is not None, f"function {function} not found in {sorted(n for _p, n in functions)}"
        adapter = getattr(module, adapter_name)
        node = None
        for call in target.calls:
            name, _recv = adapter.call_parts(call, target.source)
            if name == sink:
                node = call
                break
        assert node is not None, f"sink call {sink} not found"
        return analyze_sink(language, adapter, target, node, tainted, sink_class)


def guard_repo(language: str, files: dict[str, str], function: str, sink: str, tainted: set[str], sink_class: str = "sql"):
    """Guard fact for ``sink`` inside ``function`` of a small repo, with helper summaries resolved through the real call graph."""
    from aletheore.call_edges import build_call_graph
    from aletheore.static_analysis.graph_guard_facts import summaries_for
    from aletheore.static_analysis.graph_taint_return_export import build_flow

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        for name, text in files.items():
            if language == "rust":
                (root / "src").mkdir(exist_ok=True)
                (root / "src" / name).write_text(text)
            else:
                (root / name).write_text(text)
        if language == "rust":
            (root / "Cargo.toml").write_text('[package]\nname = "sample"\nversion = "0.1.0"\nedition = "2021"\n')
        if language == "go":
            (root / "go.mod").write_text("module example.test/app\n\ngo 1.21\n")
        graph = build_call_graph(root, None if language == "python" else ["cpp" if language == "c_cpp" else language])
        flow, unique, _resolved, _unresolved, _skipped, _models = build_flow(root, graph, language)
        target = next(fn for (_p, name), fn in unique.items() if name == function or name.endswith("." + function) or name.endswith("::" + function))
        node = None
        for call in target.calls:
            name, _recv = flow.adapter.call_parts(call, target.source)
            if name == sink:
                node = call
                break
        assert node is not None, f"sink call {sink} not found"
        return analyze_sink(language, flow.adapter, target, node, tainted, sink_class,
                            summaries=summaries_for(language, flow, target))
