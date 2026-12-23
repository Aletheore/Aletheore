"""Native Python hints for whole-file reads without a visible size guard."""

from __future__ import annotations

import ast
from pathlib import Path

from tree_sitter import Parser

from aletheore.safe_io import read_text_or_none
from aletheore.scanner.graph import (
    LANGUAGE_BY_EXTENSION,
    _iter_source_files,
)


def _walk_without_nested_functions(node: ast.AST):
    pending = [node]
    while pending:
        current = pending.pop()
        if current is not node and isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        yield current
        pending.extend(reversed(list(ast.iter_child_nodes(current))))


def _path_identity(node: ast.AST | None):
    if node is None:
        return None
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"Path", "PurePath"} and node.args:
        return _path_identity(node.args[0])
    if isinstance(node, ast.Name):
        return ("name", node.id)
    if isinstance(node, ast.Attribute):
        return ("attribute", _path_identity(node.value), node.attr)
    if isinstance(node, ast.Subscript):
        return ("subscript", _path_identity(node.value), ast.dump(node.slice, include_attributes=False))
    return ("expression", ast.dump(node, include_attributes=False))


def _stat_path(node: ast.AST):
    if not isinstance(node, ast.Attribute) or node.attr != "st_size":
        return None
    stat_call = node.value
    if not isinstance(stat_call, ast.Call) or not isinstance(stat_call.func, ast.Attribute):
        return None
    if stat_call.func.attr != "stat" or stat_call.args or stat_call.keywords:
        return None
    return _path_identity(stat_call.func.value)


def _path_read(node: ast.Call):
    function = node.func
    if isinstance(function, ast.Attribute) and function.attr in {"read_text", "read_bytes"}:
        return _path_identity(function.value), "path"
    if isinstance(function, ast.Attribute) and function.attr == "read" and not node.args and not node.keywords:
        receiver = function.value
        if isinstance(receiver, ast.Call) and isinstance(receiver.func, ast.Name) and receiver.func.id == "open" and receiver.args:
            return _path_identity(receiver.args[0]), "stream"
        return None, "stream"
    if isinstance(function, ast.Attribute) and function.attr == "read_csv":
        owner = function.value
        if isinstance(owner, ast.Name) and owner.id in {"pd", "pandas"} and node.args:
            if any(item.arg in {"chunksize", "iterator"} for item in node.keywords):
                return None
            return _path_identity(node.args[0]), "csv"
    if isinstance(function, ast.Attribute) and function.attr == "load" and isinstance(function.value, ast.Name) and function.value.id == "json" and node.args:
        source = node.args[0]
        if isinstance(source, ast.Call) and isinstance(source.func, ast.Name) and source.func.id == "open" and source.args:
            return _path_identity(source.args[0]), "json"
        return None, "json"
    if isinstance(function, ast.Attribute) and function.attr == "mmap" and isinstance(function.value, ast.Name) and function.value.id == "mmap":
        if len(node.args) > 1 and isinstance(node.args[1], ast.Constant) and node.args[1].value == 0:
            return None, "mmap"
    return None


def _raises_in_suite(nodes: list[ast.stmt]) -> bool:
    return any(isinstance(item, ast.Raise) for statement in nodes for item in _walk_without_nested_functions(statement))


def _has_size_guard(function: ast.AST, call: ast.Call, path_identity) -> bool:
    if path_identity is None or not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False
    body_nodes = list(_walk_without_nested_functions(function))
    aliases: dict[str, object] = {}
    for item in body_nodes:
        if isinstance(item, (ast.Assign, ast.AnnAssign)) and item.lineno < call.lineno:
            value = item.value
            checked_path = _stat_path(value) if value is not None else None
            if checked_path is not None:
                targets = item.targets if isinstance(item, ast.Assign) else [item.target]
                aliases.update({target.id: checked_path for target in targets if isinstance(target, ast.Name)})

    for item in body_nodes:
        if not isinstance(item, ast.If) or item.end_lineno is None or item.end_lineno >= call.lineno:
            continue
        if not _raises_in_suite(item.body):
            continue
        for comparison in (part for part in ast.walk(item.test) if isinstance(part, ast.Compare)):
            for candidate in [comparison.left, *comparison.comparators]:
                checked_path = _stat_path(candidate)
                if checked_path == path_identity:
                    return True
                if isinstance(candidate, ast.Name) and aliases.get(candidate.id) == path_identity:
                    return True
    return False


def _analyze(path: Path, relative: str) -> tuple[list[dict], str | None]:
    source = read_text_or_none(path, errors="replace")
    if source is None:
        return [], "source file could not be read"
    try:
        tree = ast.parse(source, filename=relative)
    except (SyntaxError, RecursionError, ValueError) as exc:
        return [], f"Python source could not be parsed ({type(exc).__name__})"

    findings = []
    functions = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
    call_to_function: dict[int, ast.AST] = {}
    for function in functions:
        for node in _walk_without_nested_functions(function):
            if isinstance(node, ast.Call):
                call_to_function[id(node)] = function

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        shape = _path_read(node)
        if shape is None:
            continue
        path_identity, _kind = shape
        function = call_to_function.get(id(node))
        if _has_size_guard(function, node, path_identity):
            continue
        findings.append({
            "tool": "aletheore_unbounded_read",
            "rule_id": "python-repository-file-read-without-visible-size-cap",
            "rule_name": "Whole-file read lacks a visible size check",
            "severity": "info",
            "type": "correctness",
            "category": "correctness",
            "cwe": ["CWE-400"],
            "confidence": "LOW",
            "hint": True,
            "path": relative,
            "line": node.lineno,
            "message": (
                "This whole-file read has no visible prior size check. Bound repository-controlled input "
                "or stream it to avoid excessive memory use."
            ),
        })
    return findings, None


_UNBOUNDED_READS = {
    "go": {"io.ReadAll", "ioutil.ReadAll", "os.ReadFile", "ioutil.ReadFile"},
    "java": {"Files.readAllBytes", "Files.readAllLines", "Files.readString", "readAllBytes"},
    "javascript": {"readFile", "readFileSync"},
    "typescript": {"readFile", "readFileSync"},
}


def _walk_nodes(root):
    pending = [root]
    while pending:
        node = pending.pop()
        yield node
        pending.extend(reversed(node.named_children))


def _tree_call_name(node, source: bytes, language: str) -> str | None:
    if language in {"javascript", "typescript", "go"} and node.type == "call_expression":
        function = node.child_by_field_name("function")
        return source[function.start_byte:function.end_byte].decode("utf-8", "replace") if function else None
    if language == "java" and node.type == "method_invocation":
        name = node.child_by_field_name("name")
        receiver = node.child_by_field_name("object")
        if name is None:
            return None
        method = source[name.start_byte:name.end_byte].decode("utf-8", "replace")
        owner = source[receiver.start_byte:receiver.end_byte].decode("utf-8", "replace") if receiver else ""
        return f"{owner}.{method}" if owner else method
    return None


def _contains_limited_reader(node, source: bytes) -> bool:
    pending = [node]
    while pending:
        current = pending.pop()
        if current.type == "call_expression":
            function = current.child_by_field_name("function")
            if function is not None and source[function.start_byte:function.end_byte].decode("utf-8", "replace").endswith("LimitReader"):
                return True
        pending.extend(current.named_children)
    return False


def _analyze_tree_language(path: Path, relative: str, language: str, grammar) -> tuple[list[dict], str | None]:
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
    supported = _UNBOUNDED_READS[language]
    for node in _walk_nodes(tree.root_node):
        if node.type not in {"call_expression", "method_invocation"}:
            continue
        name = _tree_call_name(node, source, language)
        if name is None:
            continue
        normalized = name.replace(" ", "")
        basename = normalized.rsplit(".", 1)[-1]
        matches = normalized in supported or language in {"java", "javascript", "typescript"} and basename in supported
        if not matches:
            continue
        arguments = node.child_by_field_name("arguments")
        if language == "go" and arguments is not None and _contains_limited_reader(arguments, source):
            continue
        line = node.start_point.row + 1
        javascript_rule = language in {"javascript", "typescript"}
        findings.append({
            "tool": "aletheore_unbounded_read",
            "rule_id": "unbounded-whole-file-read" if javascript_rule else f"{language}-whole-file-read-without-visible-size-cap",
            "rule_name": "Whole-file read lacks a visible size check",
            "severity": "info",
            "type": "correctness",
            "category": "correctness",
            "cwe": ["CWE-789" if javascript_rule else "CWE-400"],
            "confidence": "LOW",
            "hint": True,
            "path": relative,
            "line": line,
            "message": (
                "This whole-file read has no visible size limit. Bound repository-controlled input "
                "or stream it to avoid excessive memory use."
            ),
        })
    return findings, None


def check_unbounded_python_reads(repo_path: Path) -> dict:
    """Find common whole-file reads without a visible bound in supported languages."""
    repo = Path(repo_path).resolve()
    findings: list[dict] = []
    skipped: list[str] = []
    for path in _iter_source_files(repo):
        extension = path.suffix.lower()
        if extension != ".py" and extension not in LANGUAGE_BY_EXTENSION:
            continue
        if extension != ".py":
            language, grammar = LANGUAGE_BY_EXTENSION[extension]
            if language not in _UNBOUNDED_READS:
                continue
        relative = path.relative_to(repo).as_posix()
        try:
            if extension == ".py":
                file_findings, reason = _analyze(path, relative)
            else:
                file_findings, reason = _analyze_tree_language(path, relative, language, grammar)
            findings.extend(file_findings)
            if reason:
                skipped.append(f"{relative}: {reason}")
        except Exception as exc:  # malformed repository input must not abort a scan
            skipped.append(f"{relative}: unbounded-read analysis failed ({type(exc).__name__})")
    return {"checked": True, "reason": None, "findings": findings, "tools_skipped": skipped}
