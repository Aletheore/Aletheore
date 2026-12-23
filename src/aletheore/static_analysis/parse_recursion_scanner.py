"""Native checks for Python parser handlers that miss recursion failures."""

from __future__ import annotations

import ast
from pathlib import Path

from aletheore.safe_io import read_text_or_none
from aletheore.scanner.graph import _iter_source_files

_PARSER_MODULES = {"json", "yaml", "tomllib", "tomli", "toml"}
_PARSER_FUNCTIONS = {"load", "loads", "full_load", "safe_load", "unsafe_load"}
_PARSER_ERRORS = {"ValueError", "TypeError", "JSONDecodeError", "YAMLError", "TomlDecodeError"}
_BROAD_ERRORS = {"Exception", "BaseException"}


def _imports(tree: ast.Module) -> tuple[dict[str, str], dict[str, str]]:
    modules: dict[str, str] = {}
    functions: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                module = alias.name.split(".", 1)[0]
                if module in _PARSER_MODULES:
                    modules[alias.asname or module] = module
        elif isinstance(node, ast.ImportFrom) and node.module in _PARSER_MODULES:
            for alias in node.names:
                if alias.name in _PARSER_FUNCTIONS:
                    functions[alias.asname or alias.name] = node.module
    return modules, functions


def _parser_call(node: ast.Call, modules: dict[str, str], functions: dict[str, str]) -> bool:
    function = node.func
    if isinstance(function, ast.Attribute) and isinstance(function.value, ast.Name):
        # A syntax scan has no import-resolution guarantee. Keep the common
        # parser module spelling usable even when examples or partial files
        # omit their import, while still resolving explicit aliases first.
        module = modules.get(function.value.id, function.value.id)
        return module is not None and function.attr in _PARSER_FUNCTIONS
    return isinstance(function, ast.Name) and function.id in functions


def _walk_protected_body(nodes: list[ast.stmt]):
    """Visit the try suite but never descend into deferred function bodies."""
    stack: list[ast.AST] = list(reversed(nodes))
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        yield node
        stack.extend(reversed(list(ast.iter_child_nodes(node))))


def _exception_names(node: ast.AST | None) -> set[str]:
    if node is None:
        return {"BaseException"}
    if isinstance(node, ast.Tuple):
        names: set[str] = set()
        for item in node.elts:
            names.update(_exception_names(item))
        return names
    if isinstance(node, ast.Name):
        return {node.id}
    if isinstance(node, ast.Attribute):
        return {node.attr}
    return set()


def _handles_parser_error(handler: ast.ExceptHandler) -> bool:
    names = _exception_names(handler.type)
    return bool(names & (_PARSER_ERRORS | _BROAD_ERRORS))


def _covers_recursion(handler: ast.ExceptHandler) -> bool:
    return bool(_exception_names(handler.type) & (_BROAD_ERRORS | {"RecursionError"}))


def _analyze(path: Path, relative: str) -> tuple[list[dict], str | None]:
    source = read_text_or_none(path, errors="replace", max_bytes=2_000_000)
    if source is None:
        return [], "file could not be read or exceeds 2000000-byte limit"
    try:
        tree = ast.parse(source, filename=relative)
    except (SyntaxError, RecursionError, ValueError) as exc:
        return [], f"Python source could not be parsed ({type(exc).__name__})"

    modules, functions = _imports(tree)
    findings: list[dict] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Try) or not any(_handles_parser_error(h) for h in node.handlers):
            continue
        if any(_covers_recursion(h) for h in node.handlers):
            continue
        call = next(
            (item for item in _walk_protected_body(node.body)
             if isinstance(item, ast.Call) and _parser_call(item, modules, functions)),
            None,
        )
        if call is None:
            continue
        findings.append({
            "tool": "aletheore_parse_recursion",
            "rule_id": "python-parse-missing-recursionerror",
            "rule_name": "Parser handler omits RecursionError",
            "severity": "info",
            "type": "reliability",
            "category": "reliability",
            "confidence": "MEDIUM",
            "hint": True,
            "path": relative,
            "line": node.lineno,
            "message": (
                "This Python parser can raise RecursionError on deeply nested input, but the surrounding "
                "handler only covers parse and type errors. Handle RecursionError as invalid or skipped input."
            ),
        })
    return findings, None


def check_parse_recursion(repo_path: Path) -> dict:
    """Find parser calls protected by a handler that leaves recursion uncaught."""
    findings: list[dict] = []
    skipped: list[str] = []
    for path in _iter_source_files(repo_path):
        if path.suffix.lower() != ".py":
            continue
        relative = path.relative_to(repo_path).as_posix()
        try:
            file_findings, reason = _analyze(path, relative)
            findings.extend(file_findings)
            if reason:
                skipped.append(f"{relative}: {reason}")
        except Exception as exc:  # malformed repository input must not abort a scan
            skipped.append(f"{relative}: parse-recursion analysis failed ({type(exc).__name__})")
    return {"checked": True, "reason": None, "findings": findings, "tools_skipped": skipped}
