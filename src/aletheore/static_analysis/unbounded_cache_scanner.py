"""Native checks for Python unbounded decorators and cache-like Maps."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import tree_sitter_javascript
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import _iter_source_files

_JS = Language(tree_sitter_javascript.language())
_TS = Language(tree_sitter_typescript.language_typescript())
_TSX = Language(tree_sitter_typescript.language_tsx())
_JS_EXTENSIONS = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}


def _finding(relative: str, line: int, language: str) -> dict:
    python = language == "python"
    return {
        "tool": "aletheore_unbounded_cache",
        "rule_id": "python-unbounded-lru-cache" if python else "javascript-unbounded-cache",
        "rule_name": "Cache has no eviction bound",
        "severity": "warning" if python else "info",
        "type": "performance",
        "category": "performance",
        "confidence": "HIGH" if python else "LOW",
        "path": relative,
        "line": line,
        "message": (
            "This cache has no eviction bound. Choose a finite capacity or add an explicit eviction policy."
        ),
    }


def _python_findings(source: str, relative: str) -> tuple[list[dict], str | None]:
    try:
        tree = ast.parse(source, filename=relative)
    except (SyntaxError, RecursionError, ValueError) as exc:
        return [], f"Python source could not be parsed ({type(exc).__name__})"

    modules: dict[str, str] = {}
    direct: dict[str, str] = {}
    for statement in tree.body:
        if isinstance(statement, ast.Import):
            for alias in statement.names:
                if alias.name == "functools":
                    modules[alias.asname or alias.name] = "functools"
        elif isinstance(statement, ast.ImportFrom) and statement.module == "functools":
            for alias in statement.names:
                if alias.name in {"cache", "lru_cache"}:
                    direct[alias.asname or alias.name] = alias.name

    def decorator_kind(node: ast.expr) -> str | None:
        if isinstance(node, ast.Call):
            function = node.func
            if isinstance(function, ast.Name):
                kind = direct.get(function.id)
            elif isinstance(function, ast.Attribute) and function.attr in {"cache", "lru_cache"} and isinstance(function.value, ast.Name):
                if modules.get(function.value.id) == "functools":
                    kind = function.attr
                else:
                    kind = None
            else:
                kind = None
            if kind == "cache":
                return kind
            if kind == "lru_cache" and (
                any(keyword.arg == "maxsize" and isinstance(keyword.value, ast.Constant) and keyword.value.value is None for keyword in node.keywords)
                or len(node.args) == 1 and isinstance(node.args[0], ast.Constant) and node.args[0].value is None
            ):
                return kind
            return None
        if isinstance(node, ast.Name):
            return direct.get(node.id) if direct.get(node.id) == "cache" else None
        if isinstance(node, ast.Attribute) and node.attr == "cache" and isinstance(node.value, ast.Name):
            return "cache" if modules.get(node.value.id) == "functools" else None
        return None

    findings = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if any(decorator_kind(decorator) is not None for decorator in node.decorator_list):
                decorator = next(decorator for decorator in node.decorator_list if decorator_kind(decorator) is not None)
                findings.append(_finding(relative, decorator.lineno, "python"))
    return findings, None


def _text(source: bytes, node: Node | None) -> str:
    return "" if node is None else source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _javascript_findings(source: bytes, relative: str, language: str, parser_language: Language) -> tuple[list[dict], str | None]:
    tree = Parser(parser_language).parse(source)
    if tree.root_node.has_error:
        return [], "JavaScript/TypeScript source did not parse cleanly"
    findings = []
    for node in tree.root_node.children:
        # Declarations can also be nested in namespaces and export wrappers;
        # walk the tree but only match the declaration that owns the Map.
        stack = [node]
        while stack:
            current = stack.pop()
            if current.type == "variable_declarator":
                name = _text(source, current.child_by_field_name("name"))
                value = current.child_by_field_name("value")
                if re.search(r"cache|memo|store", name, flags=re.IGNORECASE) and value is not None and value.type == "new_expression":
                    constructor = value.child_by_field_name("constructor")
                    if _text(source, constructor) == "Map":
                        findings.append(_finding(relative, current.start_point.row + 1, language))
            stack.extend(reversed(current.named_children))
    return findings, None


def _analyze(path: Path, relative: str) -> tuple[list[dict], str | None]:
    source = read_bytes_or_none(path)
    if source is None:
        return [], "source file could not be read"
    suffix = path.suffix.lower()
    if suffix == ".py":
        return _python_findings(source.decode("utf-8", errors="replace"), relative)
    if suffix in _JS_EXTENSIONS:
        language = "typescript" if suffix in {".ts", ".tsx", ".mts", ".cts"} else "javascript"
        parser_language = _TSX if suffix == ".tsx" else _TS if language == "typescript" else _JS
        return _javascript_findings(source, relative, language, parser_language)
    return [], None


def check_unbounded_caches(repo_path: Path) -> dict:
    """Find explicit Python unbounded decorators and named JS/TS Maps."""
    repo = Path(repo_path).resolve()
    findings: list[dict] = []
    skipped: list[str] = []
    for path in _iter_source_files(repo):
        if path.suffix.lower() not in _JS_EXTENSIONS | {".py"}:
            continue
        relative = path.relative_to(repo).as_posix()
        try:
            file_findings, reason = _analyze(path, relative)
            findings.extend(file_findings)
            if reason:
                skipped.append(f"{relative}: {reason}")
        except Exception as exc:  # malformed repository input must not abort a scan
            skipped.append(f"{relative}: unbounded-cache analysis failed ({type(exc).__name__})")
    return {"checked": True, "reason": None, "findings": findings, "tools_skipped": skipped}
