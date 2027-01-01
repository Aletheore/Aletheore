"""Native same-path check-then-use analysis for Python, Go, C and C++."""

from __future__ import annotations

import re
from pathlib import Path

from tree_sitter import Parser

from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION, _iter_source_files
from aletheore.static_analysis.native_file_cache import cached_findings

_EXTENSIONS = {".py", ".go", ".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx"}
_CALL_NODES = {"call", "call_expression"}
_IF_NODES = {"if_statement", "if_expression"}


def _text(source: bytes, node) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _walk(node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.named_children))


def _call_parts(node, source: bytes) -> tuple[str, list[str]]:
    function = node.child_by_field_name("function")
    arguments = node.child_by_field_name("arguments")
    if function is None or arguments is None:
        return "", []
    return _text(source, function).replace(" ", "").casefold(), [
        _text(source, child).strip() for child in arguments.named_children
    ]


def _path_expr(value: str) -> str:
    value = re.sub(r"\s+", "", value)
    # pathlib.Path(path).exists() and open(Path(path)) denote the same path.
    match = re.fullmatch(r"(?:pathlib\.)?Path\((.*)\)", value, re.IGNORECASE)
    return match.group(1) if match else value


def _check_path(language: str, call, source: bytes) -> str | None:
    name, args = _call_parts(call, source)
    if language == "python":
        if name in {"os.path.exists", "os.path.isfile", "os.path.isdir", "os.path.lexists", "os.access"}:
            return _path_expr(args[0]) if args else None
        if name.endswith((".exists", ".is_file", ".is_dir")) and "." in name:
            receiver = call.child_by_field_name("function").child_by_field_name("object")
            return _path_expr(_text(source, receiver)) if receiver is not None else None
    elif language == "go" and name in {"os.stat", "os.lstat"}:
        return _path_expr(args[0]) if args else None
    elif language in {"c", "cpp"} and name in {"access", "stat", "lstat", "faccessat", "fstatat"}:
        index = 1 if name in {"faccessat", "fstatat"} else 0
        return _path_expr(args[index]) if len(args) > index else None
    return None


def _sink_path(language: str, call, source: bytes) -> str | None:
    name, args = _call_parts(call, source)
    if language == "python":
        if name in {"open", "io.open", "os.open"}:
            return _path_expr(args[0]) if args else None
        if name.endswith((".open", ".read_text", ".read_bytes")) and "." in name:
            receiver = call.child_by_field_name("function").child_by_field_name("object")
            return _path_expr(_text(source, receiver)) if receiver is not None else None
    elif language == "go" and name in {"os.open", "os.openfile", "os.create"}:
        return _path_expr(args[0]) if args else None
    elif language in {"c", "cpp"}:
        if name in {"open", "open64", "fopen", "freopen"}:
            return _path_expr(args[0]) if args else None
        if name in {"openat", "openat64"}:
            return _path_expr(args[1]) if len(args) > 1 else None
    return None


def _if_parts(node):
    condition = node.child_by_field_name("condition")
    consequence = node.child_by_field_name("consequence") or node.child_by_field_name("body")
    if condition is None:
        # Go's short declaration may be represented as a separate named child.
        children = node.named_children
        consequence = consequence or (children[-1] if children else None)
        condition = children[0] if children else None
    return (condition, consequence) if condition is not None and consequence is not None else (None, None)


def _terminates(node) -> bool:
    if node.type in {"return_statement", "throw_statement", "break_statement", "continue_statement"}:
        return True
    if node.type in {"block", "statement_list"}:
        return bool(node.named_children) and _terminates(node.named_children[-1])
    return False


def _rejects_check_failure(language: str, condition, initializer, source: bytes) -> bool:
    if language == "python":
        return condition.type == "not_operator"
    if language in {"c", "cpp"}:
        for node in _walk(condition):
            if node.type != "binary_expression":
                continue
            operator = node.child_by_field_name("operator")
            right = node.child_by_field_name("right")
            if operator is None or right is None:
                continue
            if _text(source, operator) == "!=" and _text(source, right).strip() in {"0", "-1"}:
                return True
            if _text(source, operator) == "==" and _text(source, right).strip() == "-1":
                return True
    if language == "go" and initializer is not None:
        operator = next((node for node in _walk(condition) if node.type == "binary_expression"), None)
        left = initializer.child_by_field_name("left")
        right = initializer.child_by_field_name("right")
        if operator is None or left is None or right is None:
            return False
        operator_name = operator.child_by_field_name("operator")
        if operator_name is None or _text(source, operator_name) != "!=":
            return False
        names = re.findall(r"\b[A-Za-z_]\w*\b", _text(source, left))
        condition_text = _text(source, condition)
        return bool(names) and names[-1] in condition_text and re.search(r"!=\s*nil\b", condition_text)
    return False


def _following_statement(node):
    parent = node.parent
    if parent is None:
        return None
    siblings = parent.named_children
    try:
        index = next(index for index, sibling in enumerate(siblings) if sibling == node)
    except StopIteration:
        return None
    return siblings[index + 1] if index + 1 < len(siblings) else None


def _analyze(path: Path, relative: str) -> tuple[list[dict], str | None]:
    source = read_bytes_or_none(path)
    if source is None:
        return [], "source file could not be read"
    language_info = LANGUAGE_BY_EXTENSION.get(path.suffix.lower())
    if language_info is None or language_info[0] not in {"python", "go", "c", "cpp"}:
        return [], None
    language = language_info[0]
    try:
        root = Parser(language_info[1]).parse(source).root_node
    except (RecursionError, ValueError, TypeError) as exc:
        return [], f"source could not be parsed ({type(exc).__name__})"
    findings = []
    for statement in _walk(root):
        if statement.type not in _IF_NODES:
            continue
        condition, consequence = _if_parts(statement)
        if condition is None or consequence is None:
            continue
        check_expressions = [condition]
        initializer = statement.child_by_field_name("initializer")
        if initializer is not None:
            check_expressions.append(initializer)
        checked = {
            value for expression in check_expressions for call in _walk(expression)
            if call.type in _CALL_NODES
            if (value := _check_path(language, call, source)) is not None
        }
        if not checked:
            continue
        sink_calls = [
            call for call in _walk(consequence)
            if call.type in _CALL_NODES and _sink_path(language, call, source) in checked
        ]
        following_use = False
        initializer = statement.child_by_field_name("initializer")
        if (
            not sink_calls and _terminates(consequence)
            and _rejects_check_failure(language, condition, initializer, source)
        ):
            following = _following_statement(statement)
            if following is not None:
                sink_calls = [
                    call for call in _walk(following)
                    if call.type in _CALL_NODES and _sink_path(language, call, source) in checked
                ]
                following_use = bool(sink_calls)
        for call in sink_calls:
            if call.type not in _CALL_NODES:
                continue
            used = _sink_path(language, call, source)
            if used is None:
                continue
            rule_id = {
                "python": "python-check-then-use-race",
                "go": "go-check-then-use-race",
                "c": "c-check-then-use-race",
                "cpp": "c-check-then-use-race",
            }[language]
            location = call if language == "python" or following_use else statement
            findings.append({
                "tool": "aletheore_toctou",
                "rule_id": rule_id,
                "rule_name": "Same path checked before file use",
                "severity": "warning",
                "type": "security",
                "category": "security",
                "cwe": ["CWE-367"],
                "confidence": "MEDIUM",
                "hint": True,
                "path": relative,
                "line": location.start_point[0] + 1,
                "column": location.start_point[1] + 1,
                "message": (
                    "The same path expression is checked before it is opened or read. "
                    "Another process can replace it between the check and use; operate on one opened file descriptor."
                ),
            })
    return findings, None


def check_toctou_paths(repo_path: Path) -> dict:
    """Find a path check and file open/read of the identical expression in one branch."""
    repo = Path(repo_path).resolve()
    jobs = [
        (path, path.relative_to(repo).as_posix())
        for path in _iter_source_files(repo)
        if path.suffix.lower() in _EXTENSIONS
    ]
    return cached_findings(
        repo,
        kind="static_toctou_paths",
        module_file=__file__,
        jobs=jobs,
        analyze=_analyze,
        failure_label="TOCTOU path",
    )
