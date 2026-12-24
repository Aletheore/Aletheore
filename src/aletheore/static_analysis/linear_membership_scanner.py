"""Native hints for linear membership checks repeated inside loops."""

from __future__ import annotations

import ast
from pathlib import Path

from tree_sitter import Parser

from aletheore.safe_io import read_text_or_none
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION, _iter_source_files


def _finding(language: str, relative: str, line: int) -> dict:
    rule = "python-linear-membership-in-loop" if language == "python" else "javascript-linear-membership-in-loop"
    return {
        "tool": "aletheore_linear_membership",
        "rule_id": rule,
        "rule_name": "Linear membership check inside a loop",
        "severity": "info",
        "type": "performance",
        "category": "performance",
        "cwe": ["CWE-407"],
        "confidence": "LOW",
        "hint": True,
        "path": relative,
        "line": line,
        "message": "Membership in a list or array inside a loop can become quadratic as both inputs grow. Use a set for repeated membership checks when appropriate.",
    }


def _python_scope_nodes(root: ast.AST):
    pending = [(root, False)]
    while pending:
        node, in_loop = pending.pop()
        if node is not root and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        nested_loop = in_loop or isinstance(node, (ast.For, ast.AsyncFor, ast.While))
        yield node, nested_loop
        pending.extend((child, nested_loop) for child in ast.iter_child_nodes(node))


def _is_list_annotation(node: ast.AST) -> bool:
    if isinstance(node, ast.Name):
        return node.id == "list"
    if isinstance(node, ast.Attribute):
        return node.attr == "List"
    return isinstance(node, ast.Subscript) and _is_list_annotation(node.value)


def _python_findings(path: Path, relative: str) -> tuple[list[dict], str | None]:
    source = read_text_or_none(path, errors="replace")
    if source is None:
        return [], "source file could not be read"
    try:
        tree = ast.parse(source, filename=relative)
    except (SyntaxError, RecursionError, ValueError) as exc:
        return [], f"Python source could not be parsed ({type(exc).__name__})"

    roots: list[ast.AST] = [tree]
    roots.extend(node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)))
    findings: list[dict] = []
    seen: set[int] = set()
    for root in roots:
        nodes = list(_python_scope_nodes(root))
        list_names = {
            node.target.id
            for node, _in_loop in nodes
            if isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and _is_list_annotation(node.annotation)
        }
        for node, in_loop in nodes:
            if not in_loop or not isinstance(node, ast.Compare) or id(node) in seen:
                continue
            if any(
                isinstance(operator, ast.In) and isinstance(value, ast.Name) and value.id in list_names
                for operator, value in zip(node.ops, node.comparators)
            ):
                seen.add(id(node))
                findings.append(_finding("python", relative, node.lineno))
    return findings, None


def _walk_tree(root):
    pending = [(root, False)]
    while pending:
        node, in_loop = pending.pop()
        if in_loop and node.type in {"function_declaration", "function_expression", "arrow_function", "method_definition"}:
            continue
        nested_loop = in_loop or node.type in {"for_statement", "for_in_statement", "while_statement", "do_statement"}
        yield node, nested_loop
        pending.extend((child, nested_loop) for child in reversed(node.named_children))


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
    findings = []
    for node, in_loop in _walk_tree(tree.root_node):
        if not in_loop or node.type != "call_expression":
            continue
        function = node.child_by_field_name("function")
        if function is None:
            continue
        call_name = source[function.start_byte:function.end_byte].decode("utf-8", "replace").replace(" ", "")
        if call_name.endswith(".includes"):
            findings.append(_finding(language, relative, node.start_point.row + 1))
    return findings, None


def check_linear_membership(repo_path: Path) -> dict:
    """Find Python list and JavaScript array membership checks inside loops."""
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
            skipped.append(f"{relative}: linear membership analysis failed ({type(exc).__name__})")
    return {"checked": True, "reason": None, "findings": findings, "tools_skipped": skipped}
