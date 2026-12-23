"""Native hints for multiline regex anchors that reject CRLF line endings."""

from __future__ import annotations

import ast
from pathlib import Path

from tree_sitter import Parser

from aletheore.safe_io import read_bytes_or_none, read_text_or_none
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION, _iter_source_files


def _has_unsafe_line_end(pattern: str) -> bool:
    escaped = False
    in_character_class = False
    for index, char in enumerate(pattern):
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if char == "[":
            in_character_class = True
            continue
        if char == "]" and in_character_class:
            in_character_class = False
            continue
        if char == "$" and not in_character_class and pattern[max(0, index - 3):index] != r"\r?":
            return True
    return False


def _finding(relative: str, line: int) -> dict:
    return {
        "tool": "aletheore_crlf_regex",
        "rule_id": "crlf-sensitive-multiline-regex",
        "rule_name": "Multiline regex may reject CRLF line endings",
        "severity": "info",
        "type": "portability",
        "category": "portability",
        "confidence": "LOW",
        "hint": True,
        "path": relative,
        "line": line,
        "message": (
            "Check whether this multiline regular expression needs to accept a carriage return before the line ending; "
            "`$` alone can miss CRLF input."
        ),
    }


def _python_flags(node: ast.Call, aliases: set[str]) -> bool:
    for value in [*node.args[1:], *(item.value for item in node.keywords if item.arg == "flags")]:
        if isinstance(value, ast.Name) and value.id in aliases:
            return True
        if isinstance(value, ast.Attribute) and value.attr in {"M", "MULTILINE"}:
            return True
    return False


def _python_findings(path: Path, relative: str) -> tuple[list[dict], str | None]:
    source = read_text_or_none(path, errors="replace")
    if source is None:
        return [], "source file could not be read"
    try:
        tree = ast.parse(source, filename=relative)
    except (SyntaxError, RecursionError, ValueError) as exc:
        return [], f"Python source could not be parsed ({type(exc).__name__})"

    regex_modules = {"re"}
    compile_names: set[str] = set()
    multiline_names = {"MULTILINE", "M"}
    for node in tree.body:
        if isinstance(node, ast.Import):
            regex_modules.update(item.asname or item.name for item in node.names if item.name == "re")
        elif isinstance(node, ast.ImportFrom) and node.module == "re":
            for item in node.names:
                if item.name in {"compile", "search", "match", "findall"}:
                    compile_names.add(item.asname or item.name)
                elif item.name in {"M", "MULTILINE"}:
                    multiline_names.add(item.asname or item.name)

    findings = []
    for node in (item for item in ast.walk(tree) if isinstance(item, ast.Call)):
        function = node.func
        if isinstance(function, ast.Attribute):
            supported = function.attr in {"compile", "search", "match", "findall"} and isinstance(function.value, ast.Name) and function.value.id in regex_modules
        else:
            supported = isinstance(function, ast.Name) and function.id in compile_names
        if not supported or not node.args or not _python_flags(node, multiline_names):
            continue
        value = node.args[0]
        if isinstance(value, ast.Constant) and isinstance(value.value, str) and _has_unsafe_line_end(value.value):
            findings.append(_finding(relative, node.lineno))
    return findings, None


def _literal(node, source: bytes) -> str | None:
    raw = source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")
    try:
        value = ast.literal_eval(raw)
    except (SyntaxError, ValueError):
        return raw[1:-1] if len(raw) >= 2 else None
    return value if isinstance(value, str) else None


def _tree_sitter_findings(path: Path, relative: str, language: str, grammar) -> tuple[list[dict], str | None]:
    source = read_bytes_or_none(path)
    if source is None:
        return [], "source file could not be read"
    parser = Parser()
    parser.language = grammar
    try:
        root = parser.parse(source).root_node
    except (RecursionError, ValueError) as exc:
        return [], f"source parse failed ({type(exc).__name__})"
    findings = []
    pending = [root]
    while pending:
        node = pending.pop()
        if language in {"javascript", "typescript"} and node.type == "regex":
            pattern = node.child_by_field_name("pattern")
            flags = node.child_by_field_name("flags")
            if pattern is not None and flags is not None and "m" in _node_text(flags, source) and _has_unsafe_line_end(_node_text(pattern, source)):
                findings.append(_finding(relative, node.start_point.row + 1))
        elif language == "go" and node.type == "call_expression":
            function = node.child_by_field_name("function")
            arguments = node.child_by_field_name("arguments")
            if function is not None and arguments is not None:
                function_name = _node_text(function, source)
                args = arguments.named_children
                if function_name in {"regexp.Compile", "regexp.MustCompile"} and args:
                    pattern = _literal(args[0], source)
                    if pattern is not None and "(?m)" in pattern and _has_unsafe_line_end(pattern):
                        findings.append(_finding(relative, node.start_point.row + 1))
        pending.extend(reversed(node.named_children))
    return findings, None


def _node_text(node, source: bytes) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def check_crlf_sensitive_regexes(repo_path: Path) -> dict:
    """Find multiline regexes with an unescaped ``$`` lacking ``\\r?``."""
    repo = Path(repo_path).resolve()
    findings: list[dict] = []
    skipped: list[str] = []
    for path in _iter_source_files(repo):
        suffix = path.suffix.lower()
        if suffix not in {".py", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".go"}:
            continue
        relative = path.relative_to(repo).as_posix()
        try:
            if suffix == ".py":
                file_findings, reason = _python_findings(path, relative)
            else:
                info = LANGUAGE_BY_EXTENSION.get(suffix)
                if info is None:
                    continue
                file_findings, reason = _tree_sitter_findings(path, relative, info[0], info[1])
            findings.extend(file_findings)
            if reason:
                skipped.append(f"{relative}: {reason}")
        except Exception as exc:  # malformed repository input must not abort a scan
            skipped.append(f"{relative}: CRLF-regex analysis failed ({type(exc).__name__})")
    return {"checked": True, "reason": None, "findings": findings, "tools_skipped": skipped}
