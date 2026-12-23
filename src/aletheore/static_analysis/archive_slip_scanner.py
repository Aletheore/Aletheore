"""Native Python checks for archive member paths written outside extraction roots."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from aletheore.scanner.graph import _iter_source_files

_ARCHIVE_ITERATORS = {"infolist", "getmembers", "getnames", "namelist"}
_WRITE_METHODS = {"write_bytes", "write_text"}
_WRITE_MODES = {"w", "wb", "a", "ab", "x", "xb"}
_ARCHIVE_ITERATOR_TEXT = re.compile(r"\.(?:infolist|getmembers|getnames|namelist)\s*\(")


def _call_name(call: ast.Call) -> str:
    function = call.func
    return function.id if isinstance(function, ast.Name) else function.attr if isinstance(function, ast.Attribute) else ""


def _member_value(node: ast.AST, member: str) -> bool:
    return any(
        isinstance(item, ast.Name) and item.id == member
        or isinstance(item, ast.Attribute) and isinstance(item.value, ast.Name)
        and item.value.id == member and item.attr in {"name", "filename"}
        for item in ast.walk(node)
    )


def _member_loop(node: ast.For) -> tuple[str, str] | None:
    if not isinstance(node.target, ast.Name) or not isinstance(node.iter, ast.Call):
        return None
    function = node.iter.func
    if not isinstance(function, ast.Attribute) or function.attr not in _ARCHIVE_ITERATORS:
        return None
    if not isinstance(function.value, ast.Name):
        return None
    return node.target.id, function.value.id


def _path_assignments(loop: ast.For, member: str) -> tuple[dict[str, tuple[int, set[str]]], set[str], set[str]]:
    paths: dict[str, tuple[int, set[str]]] = {}
    roots: set[str] = set()
    canonical_paths: set[str] = set()
    assignments = sorted(
        (node for node in ast.walk(loop) if isinstance(node, (ast.Assign, ast.AnnAssign))),
        key=lambda node: (node.lineno, node.col_offset),
    )
    for statement in assignments:
        value = statement.value
        targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
        if value is None:
            continue
        prior_path_names = set(paths)
        depends_on_member_path = _member_value(value, member) or any(
            isinstance(item, ast.Name) and item.id in prior_path_names for item in ast.walk(value)
        )
        if not depends_on_member_path:
            continue
        value_names = {item.id for item in ast.walk(value) if isinstance(item, ast.Name)}
        depends_on_root = _member_value(value, member) or bool(value_names.intersection(prior_path_names))
        root_names = value_names - {member} - prior_path_names if depends_on_root else set()
        for target in targets:
            if not isinstance(target, ast.Name):
                continue
            paths[target.id] = (statement.lineno, root_names)
            roots.update(root_names)
            resolved = (
                isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute)
                and value.func.attr == "resolve"
            )
            if resolved and depends_on_member_path:
                canonical_paths.add(target.id)
            else:
                canonical_paths.discard(target.id)
    return paths, roots, canonical_paths


def _writes_path(node: ast.AST, path_names: set[str], member: str) -> bool:
    for item in ast.walk(node):
        if not isinstance(item, ast.Call):
            continue
        function = item.func
        if isinstance(function, ast.Attribute) and function.attr in _WRITE_METHODS:
            if isinstance(function.value, ast.Name) and function.value.id in path_names:
                return True
        if isinstance(function, ast.Attribute) and function.attr == "open":
            path_argument = function.value
        elif _call_name(item) == "open" and item.args:
            path_argument = item.args[0]
        else:
            continue
        if isinstance(path_argument, ast.Name) and path_argument.id in path_names:
            mode_node = item.args[1] if len(item.args) > 1 else next(
                (keyword.value for keyword in item.keywords if keyword.arg == "mode"), None,
            )
            mode = mode_node.value if isinstance(mode_node, ast.Constant) else "r"
            if mode in _WRITE_MODES:
                return True
        elif not isinstance(function, ast.Attribute) and item.args and _member_value(item.args[0], member):
            mode_node = item.args[1] if len(item.args) > 1 else next(
                (keyword.value for keyword in item.keywords if keyword.arg == "mode"), None,
            )
            mode = mode_node.value if isinstance(mode_node, ast.Constant) else "r"
            if mode in _WRITE_MODES:
                return True
    return False


def _contained_before_write(
    loop: ast.For, path_names: set[str], root_names: set[str], canonical_paths: set[str],
) -> bool:
    """Recognize an explicit is_relative_to guard whose body performs the write."""
    for guard in ast.walk(loop):
        if not isinstance(guard, ast.If):
            continue
        for check in ast.walk(guard.test):
            if not isinstance(check, ast.Call) or not isinstance(check.func, ast.Attribute):
                continue
            if check.func.attr != "is_relative_to" or not isinstance(check.func.value, ast.Name):
                continue
            if check.func.value.id not in path_names.intersection(canonical_paths) or not check.args:
                continue
            if not any(
                isinstance(item, ast.Call) and isinstance(item.func, ast.Attribute)
                and item.func.attr == "resolve"
                and any(isinstance(name, ast.Name) and name.id in root_names for name in ast.walk(item.func.value))
                for item in ast.walk(check.args[0])
            ):
                continue
            if _writes_path(ast.Module(body=guard.body, type_ignores=[]), path_names, ""):
                return True
    return False


def _analyze_file(path: Path, relative: str) -> tuple[list[dict], str | None]:
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
        if not _ARCHIVE_ITERATOR_TEXT.search(source):
            return [], None
        tree = ast.parse(source, filename=relative)
    except OSError:
        return [], "file could not be read"
    except (SyntaxError, RecursionError, UnicodeError) as exc:
        return [], f"Python source could not be parsed ({type(exc).__name__})"
    findings: list[dict] = []
    for loop in (node for node in ast.walk(tree) if isinstance(node, ast.For)):
        binding = _member_loop(loop)
        if binding is None:
            continue
        member, _archive = binding
        paths, roots, canonical_paths = _path_assignments(loop, member)
        if not paths:
            continue
        path_names = set(paths)
        if not _writes_path(loop, path_names, member):
            continue
        if _contained_before_write(loop, path_names, roots, canonical_paths):
            continue
        line = min(line for line, _root_names in paths.values())
        findings.append({
            "rule_id": "python-archive-member-path-traversal",
            "rule_name": "Archive member path may escape its extraction directory",
            "severity": "info",
            "type": "vulnerability",
            "category": "security",
            "cwe": ["CWE-22"],
            "confidence": "LOW",
            "hint": True,
            "path": relative,
            "line": line,
            "message": (
                "A Python archive member name is joined to an output path and written without a recognized "
                "resolved-path containment check. Resolve the destination and require it to remain under the extraction root."
            ),
        })
    return findings, None


def check_archive_slip(repo_path: Path) -> dict:
    """Flag manual Python ZIP/TAR member writes without a recognized path guard."""
    findings: list[dict] = []
    skipped: list[str] = []
    for path in _iter_source_files(repo_path):
        if path.suffix != ".py":
            continue
        relative = path.relative_to(repo_path).as_posix()
        try:
            file_findings, skip_reason = _analyze_file(path, relative)
            findings.extend(file_findings)
            if skip_reason:
                skipped.append(f"{relative}: {skip_reason}")
        except Exception as exc:  # a malformed hostile file must not abort the scan
            skipped.append(f"{relative}: archive path analysis failed ({type(exc).__name__})")
    return {"checked": True, "reason": None, "findings": findings, "tools_skipped": skipped}
