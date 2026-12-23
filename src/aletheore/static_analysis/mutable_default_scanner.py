"""Native Python checks for mutable function parameter defaults."""

from __future__ import annotations

import ast
from pathlib import Path

from aletheore.safe_io import read_text_or_none
from aletheore.scanner.graph import _iter_source_files

_MUTABLE_FACTORIES = {"list", "dict", "set", "bytearray", "deque", "defaultdict"}


def _mutable_factories(tree: ast.Module) -> tuple[set[str], dict[str, set[str]]]:
    names = set(_MUTABLE_FACTORIES)
    modules: dict[str, set[str]] = {}
    for node in tree.body:
        if isinstance(node, ast.Import):
            for item in node.names:
                if item.name == "collections":
                    modules[item.asname or item.name] = {"deque", "defaultdict"}
        elif isinstance(node, ast.ImportFrom):
            if node.module in {"builtins", "collections"}:
                names.update(item.asname or item.name for item in node.names if item.name in _MUTABLE_FACTORIES)
    return names, modules


def _contains_mutable_default(node: ast.AST, factory_names: set[str], factory_modules: dict[str, set[str]]) -> bool:
    pending = [node]
    while pending:
        current = pending.pop()
        if isinstance(current, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            return True
        if isinstance(current, ast.Call):
            if isinstance(current.func, ast.Name) and current.func.id in factory_names:
                return True
            if isinstance(current.func, ast.Attribute) and current.func.attr in {"deque", "defaultdict"}:
                if isinstance(current.func.value, ast.Name) and current.func.attr in factory_modules.get(current.func.value.id, set()):
                    return True
        pending.extend(ast.iter_child_nodes(current))
    return False


def _mutable_parameters(function: ast.FunctionDef | ast.AsyncFunctionDef, factory_names: set[str], factory_modules: dict[str, set[str]]) -> list[str]:
    parameters = [*function.args.posonlyargs, *function.args.args]
    defaults = list(zip(parameters[-len(function.args.defaults):], function.args.defaults)) if function.args.defaults else []
    keyword_defaults = [
        (parameter, default)
        for parameter, default in zip(function.args.kwonlyargs, function.args.kw_defaults)
        if default is not None
    ]
    return [
        parameter.arg
        for parameter, default in [*defaults, *keyword_defaults]
        if _contains_mutable_default(default, factory_names, factory_modules)
    ]


def _analyze(path: Path, relative: str) -> tuple[list[dict], str | None]:
    source = read_text_or_none(path, errors="replace")
    if source is None:
        return [], "source file could not be read"
    try:
        tree = ast.parse(source, filename=relative)
    except (SyntaxError, RecursionError, ValueError) as exc:
        return [], f"Python source could not be parsed ({type(exc).__name__})"

    findings = []
    factory_names, factory_modules = _mutable_factories(tree)
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        parameters = _mutable_parameters(node, factory_names, factory_modules)
        if not parameters:
            continue
        joined = ", ".join(parameters)
        findings.append({
            "tool": "aletheore_mutable_default",
            "rule_id": "python-mutable-default",
            "rule_name": "Mutable function default is shared between calls",
            "severity": "warning",
            "type": "correctness",
            "category": "correctness",
            "confidence": "MEDIUM",
            "hint": True,
            "path": relative,
            "line": node.lineno,
            "message": (
                f"Mutable default for {joined!r} is created once when the function is defined and shared by later calls. "
                "Use None (or a sentinel) and create the mutable value inside the function."
            ),
        })
    return findings, None


def check_mutable_defaults(repo_path: Path) -> dict:
    """Find functions whose default arguments contain mutable values."""
    repo = Path(repo_path).resolve()
    findings: list[dict] = []
    skipped: list[str] = []
    for path in _iter_source_files(repo):
        if path.suffix.lower() != ".py":
            continue
        relative = path.relative_to(repo).as_posix()
        try:
            file_findings, reason = _analyze(path, relative)
            findings.extend(file_findings)
            if reason:
                skipped.append(f"{relative}: {reason}")
        except Exception as exc:  # malformed repository input must not abort a scan
            skipped.append(f"{relative}: mutable-default analysis failed ({type(exc).__name__})")
    return {"checked": True, "reason": None, "findings": findings, "tools_skipped": skipped}
