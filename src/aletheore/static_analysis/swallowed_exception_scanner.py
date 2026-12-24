"""Native checks for exception handlers that discard the failure."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import tree_sitter_c_sharp
import tree_sitter_java
import tree_sitter_javascript
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import _iter_source_files

_JS = Language(tree_sitter_javascript.language())
_TS = Language(tree_sitter_typescript.language_typescript())
_TSX = Language(tree_sitter_typescript.language_tsx())
_JAVA = Language(tree_sitter_java.language())
_CSHARP = Language(tree_sitter_c_sharp.language())
_JS_EXTENSIONS = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}
_TRY_NODES = (ast.Try, getattr(ast, "TryStar", ast.Try))


def _text(source: bytes, node: Node | None) -> str:
    return "" if node is None else source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _walk(root: Node):
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.named_children))


def _finding(relative: str, line: int, language: str) -> dict:
    rule_id = {
        "python": "python-swallowed-exception",
        "javascript": "javascript-swallowed-exception",
        "typescript": "javascript-swallowed-exception",
        "java": "java-swallowed-exception",
        "csharp": "csharp-swallowed-exception",
    }[language]
    low = language == "java"
    return {
        "tool": "aletheore_swallowed_exception",
        "rule_id": rule_id,
        "rule_name": "Exception handler discards the failure",
        "severity": "info" if low else "warning",
        "type": "correctness",
        "category": "correctness",
        "cwe": ["CWE-390"],
        "confidence": "LOW" if low else "MEDIUM",
        **({"hint": True} if language in {"python", "java"} else {}),
        "path": relative,
        "line": line,
        "message": "This exception handler discards the failure. Handle it, add context, or re-raise it so callers can respond correctly.",
    }


def _python_findings(source: str, relative: str) -> tuple[list[dict], str | None]:
    try:
        tree = ast.parse(source, filename=relative)
    except (SyntaxError, RecursionError, ValueError) as exc:
        return [], f"Python source could not be parsed ({type(exc).__name__})"
    found = []
    for statement in (item for item in ast.walk(tree) if isinstance(item, _TRY_NODES)):
        for handler in statement.handlers:
            if len(handler.body) == 1 and isinstance(handler.body[0], ast.Pass):
                found.append(_finding(relative, statement.lineno, "python"))
    return found, None


def _java_intentional_empty_catch(source: bytes, catch: Node) -> bool:
    parameter = catch.child_by_field_name("parameter") or next(
        (child for child in catch.named_children if child.type == "catch_formal_parameter"),
        None,
    )
    catch_type = next((c for c in parameter.named_children if c.type == "catch_type"), None) if parameter else None
    type_text = _text(source, catch_type).replace(" ", "")
    parent_try = catch.parent
    try_body = parent_try.child_by_field_name("body") if parent_try is not None else None
    try_text = _text(source, try_body)
    if type_text == "UnsupportedEncodingException" and "URLDecoder.decode" in try_text and '"UTF-8"' in try_text:
        return True

    if type_text == "Throwable":
        ancestor = catch.parent
        while ancestor is not None and ancestor.type != "method_declaration":
            ancestor = ancestor.parent
        if ancestor is not None and _text(source, ancestor.child_by_field_name("name")) == "getDefaultClassLoader":
            body = _text(source, ancestor.child_by_field_name("body"))
            if "getContextClassLoader" in body and "return loader" in body and "loader == null" in body:
                return True

    if type_text.endswith("ClassNotFoundException"):
        ancestor = catch.parent
        while ancestor is not None:
            if ancestor.type == "catch_clause" and ancestor is not catch:
                outer_parameter = ancestor.child_by_field_name("parameter") or next(
                    (child for child in ancestor.named_children if child.type == "catch_formal_parameter"),
                    None,
                )
                outer_name = outer_parameter.child_by_field_name("name") if outer_parameter is not None else None
                outer_body = _text(source, ancestor.child_by_field_name("body"))
                if outer_name is not None and re.search(rf"\bthrow\s+{re.escape(_text(source, outer_name))}\s*;", outer_body):
                    return True
            ancestor = ancestor.parent
    return False


def _tree_findings(source: bytes, relative: str, language: str, parser_language: Language) -> tuple[list[dict], str | None]:
    tree = Parser(parser_language).parse(source)
    if tree.root_node.has_error:
        return [], f"{language} source did not parse cleanly"
    found = []
    catch_types = {"catch_clause"}
    body_types = {"statement_block", "block"}
    for node in _walk(tree.root_node):
        if node.type not in catch_types:
            continue
        body = node.child_by_field_name("body")
        if body is None or body.type not in body_types or any(
            child.type not in {"comment", "line_comment", "block_comment"}
            for child in body.named_children
        ):
            continue
        if language == "java" and _java_intentional_empty_catch(source, node):
            continue
        found.append(_finding(relative, node.start_point.row + 1, language))
    return found, None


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
        return _tree_findings(source, relative, language, parser_language)
    if suffix == ".java":
        return _tree_findings(source, relative, "java", _JAVA)
    if suffix == ".cs":
        return _tree_findings(source, relative, "csharp", _CSHARP)
    return [], None


def check_swallowed_exceptions(repo_path: Path) -> dict:
    """Find empty Python, JS/TS, Java, and C# exception handlers."""
    repo = Path(repo_path).resolve()
    findings: list[dict] = []
    skipped: list[str] = []
    suffixes = _JS_EXTENSIONS | {".py", ".java", ".cs"}
    for path in _iter_source_files(repo):
        if path.suffix.lower() not in suffixes:
            continue
        relative = path.relative_to(repo).as_posix()
        try:
            file_findings, reason = _analyze(path, relative)
            findings.extend(file_findings)
            if reason:
                skipped.append(f"{relative}: {reason}")
        except Exception as exc:  # malformed repository input must not abort a scan
            skipped.append(f"{relative}: swallowed-exception analysis failed ({type(exc).__name__})")
    return {"checked": True, "reason": None, "findings": findings, "tools_skipped": skipped}
