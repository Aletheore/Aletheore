"""Native Python checks for parent-relative paths serialized without normalization."""

from __future__ import annotations

import ast
from pathlib import Path

from aletheore.safe_io import read_text_or_none
from aletheore.scanner.graph import _iter_source_files


def _imports(tree: ast.Module) -> tuple[set[str], set[str], set[str], set[str]]:
    path_names = {"Path"}
    pathlib_modules = {"pathlib"}
    posixpath_modules = {"posixpath"}
    normpath_names: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            for item in node.names:
                if item.name == "pathlib":
                    pathlib_modules.add(item.asname or "pathlib")
                elif item.name == "posixpath":
                    posixpath_modules.add(item.asname or "posixpath")
        elif isinstance(node, ast.ImportFrom):
            if node.module == "pathlib":
                path_names.update(item.asname or item.name for item in node.names if item.name == "Path")
            elif node.module == "posixpath":
                normpath_names.update(item.asname or item.name for item in node.names if item.name == "normpath")
    return path_names, pathlib_modules, posixpath_modules, normpath_names


def _is_path_constructor(node: ast.AST, path_names: set[str], pathlib_modules: set[str]) -> bool:
    if not isinstance(node, ast.Call):
        return False
    if isinstance(node.func, ast.Name):
        return node.func.id in path_names
    return (
        isinstance(node.func, ast.Attribute)
        and node.func.attr == "Path"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id in pathlib_modules
    )


def _is_normpath(node: ast.AST, posixpath_modules: set[str], normpath_names: set[str]) -> bool:
    if not isinstance(node, ast.Call):
        return False
    function = node.func
    if isinstance(function, ast.Name):
        return function.id in normpath_names
    if isinstance(function, ast.Attribute) and function.attr == "normpath":
        if isinstance(function.value, ast.Name) and function.value.id in posixpath_modules:
            return True
        if isinstance(function.value, ast.Attribute) and function.value.attr == "path":
            owner = function.value.value
            return isinstance(owner, ast.Name) and owner.id == "os"
    return False


def _candidate(call: ast.Call, path_names: set[str], pathlib_modules: set[str]) -> bool:
    function = call.func
    if not isinstance(function, ast.Attribute) or function.attr != "as_posix":
        return False
    joined = function.value
    if not isinstance(joined, ast.BinOp) or not isinstance(joined.op, ast.Div):
        return False
    parent = joined.left
    return (
        isinstance(parent, ast.Attribute)
        and parent.attr == "parent"
        and _is_path_constructor(parent.value, path_names, pathlib_modules)
    )


def _normalized(call: ast.Call, parents: dict[int, ast.AST], posixpath_modules: set[str], normpath_names: set[str]) -> bool:
    current: ast.AST | None = call
    while current is not None:
        if _is_normpath(current, posixpath_modules, normpath_names):
            return True
        current = parents.get(id(current))
    return False


def _analyze(path: Path, relative: str) -> tuple[list[dict], str | None]:
    source = read_text_or_none(path, errors="replace")
    if source is None:
        return [], "source file could not be read"
    try:
        tree = ast.parse(source, filename=relative)
    except (SyntaxError, RecursionError, ValueError) as exc:
        return [], f"Python source could not be parsed ({type(exc).__name__})"

    path_names, pathlib_modules, posixpath_modules, normpath_names = _imports(tree)
    parents = {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    findings = []
    for call in (node for node in ast.walk(tree) if isinstance(node, ast.Call)):
        if not _candidate(call, path_names, pathlib_modules):
            continue
        if _normalized(call, parents, posixpath_modules, normpath_names):
            continue
        findings.append({
            "tool": "aletheore_relative_path",
            "rule_id": "python-relative-path-not-normalized",
            "rule_name": "Parent-relative path is not normalized",
            "severity": "info",
            "type": "correctness",
            "category": "correctness",
            "confidence": "MEDIUM",
            "hint": True,
            "path": relative,
            "line": call.lineno,
            "message": (
                "This parent-relative path keeps '..' segments when converted to a lookup string. "
                "Normalize it with posixpath.normpath(...) before comparing or using it as a "
                "repository-relative key."
            ),
        })
    return findings, None


def check_relative_path_normalization(repo_path: Path) -> dict:
    """Find Python parent-relative ``as_posix`` paths missing normpath."""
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
            skipped.append(f"{relative}: relative-path analysis failed ({type(exc).__name__})")
    return {"checked": True, "reason": None, "findings": findings, "tools_skipped": skipped}
