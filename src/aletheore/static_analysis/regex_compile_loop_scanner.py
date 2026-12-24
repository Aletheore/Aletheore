"""Native checks for non-literal regular expressions compiled inside loops."""

from __future__ import annotations

import ast
from pathlib import Path

from tree_sitter import Parser

from aletheore.safe_io import read_text_or_none
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION, _iter_source_files


def _finding(language: str, relative: str, line: int) -> dict:
    return {
        "tool": "aletheore_regex_compile_loop",
        "rule_id": f"{language}-regex-compile-in-loop",
        "rule_name": "Non-literal regular expression compiled inside a loop",
        "severity": "info",
        "type": "performance",
        "category": "performance",
        "cwe": [],
        "confidence": "MEDIUM",
        "hint": True,
        "path": relative,
        "line": line,
        "message": "This non-literal regular expression is compiled inside a loop. Compile it once before the loop and reuse the pattern object.",
    }


def _python_dynamic_compile(call: ast.Call) -> bool:
    function = call.func
    if not isinstance(function, ast.Attribute) or function.attr != "compile":
        return False
    if not isinstance(function.value, ast.Name) or function.value.id not in {"re", "regex"}:
        return False
    if not call.args:
        return False
    pattern = call.args[0]
    return not (isinstance(pattern, ast.Constant) and isinstance(pattern.value, (str, bytes)))


def _python_findings(path: Path, relative: str) -> tuple[list[dict], str | None]:
    source = read_text_or_none(path, errors="replace")
    if source is None:
        return [], "source file could not be read"
    try:
        tree = ast.parse(source, filename=relative)
    except (SyntaxError, RecursionError, ValueError) as exc:
        return [], f"Python source could not be parsed ({type(exc).__name__})"

    findings = []
    pending: list[tuple[ast.AST, bool]] = [(tree, False)]
    while pending:
        node, in_loop = pending.pop()
        if in_loop and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        nested_loop = in_loop or isinstance(node, (ast.For, ast.AsyncFor, ast.While))
        if nested_loop and isinstance(node, ast.Call) and _python_dynamic_compile(node):
            findings.append(_finding("python", relative, node.lineno))
        pending.extend((child, nested_loop) for child in ast.iter_child_nodes(node))
    return findings, None


def _walk_nodes(root):
    pending = [(root, False)]
    while pending:
        node, in_loop = pending.pop()
        if in_loop and node.type in {"function_declaration", "function_expression", "arrow_function", "method_definition"}:
            continue
        nested_loop = in_loop or node.type in {"for_statement", "for_in_statement", "while_statement", "do_statement"}
        yield node, nested_loop
        pending.extend((child, nested_loop) for child in reversed(node.named_children))


def _js_dynamic_regexp(node, source: bytes) -> bool:
    if node.type != "new_expression":
        return False
    constructor = node.child_by_field_name("constructor")
    if constructor is None or source[constructor.start_byte:constructor.end_byte] != b"RegExp":
        return False
    arguments = node.child_by_field_name("arguments")
    if arguments is None or not arguments.named_children:
        return False
    pattern = arguments.named_children[0]
    if pattern.type in {"string", "regex"}:
        return False
    if pattern.type == "template_string":
        return b"${" in source[pattern.start_byte:pattern.end_byte]
    return True


def _javascript_findings(path: Path, relative: str, grammar, language: str) -> tuple[list[dict], str | None]:
    try:
        source = path.read_bytes()
        tree = Parser(grammar).parse(source)
    except OSError:
        return [], "source file could not be read"
    except (ValueError, RecursionError) as exc:
        return [], f"source file could not be parsed ({type(exc).__name__})"
    if tree.root_node.has_error:
        return [], "source file did not parse cleanly"
    return [
        _finding(language, relative, node.start_point.row + 1)
        for node, in_loop in _walk_nodes(tree.root_node)
        if in_loop and _js_dynamic_regexp(node, source)
    ], None


def check_regex_compiled_in_loops(repo_path: Path) -> dict:
    """Find dynamic regex compilation inside Python and JavaScript loops."""
    repo = Path(repo_path).resolve()
    findings: list[dict] = []
    skipped: list[str] = []
    for path in _iter_source_files(repo):
        extension = path.suffix.lower()
        relative = path.relative_to(repo).as_posix()
        try:
            if extension == ".py":
                file_findings, reason = _python_findings(path, relative)
            else:
                mapped = LANGUAGE_BY_EXTENSION.get(extension)
                if mapped is None:
                    continue
                language, grammar = mapped
                if language not in {"javascript", "typescript"}:
                    continue
                file_findings, reason = _javascript_findings(path, relative, grammar, language)
            findings.extend(file_findings)
            if reason:
                skipped.append(f"{relative}: {reason}")
        except Exception as exc:  # malformed repository input must not abort a scan
            skipped.append(f"{relative}: regex compile loop analysis failed ({type(exc).__name__})")
    return {"checked": True, "reason": None, "findings": findings, "tools_skipped": skipped}
