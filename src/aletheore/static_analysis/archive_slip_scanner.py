"""Native Python checks for archive member paths written outside extraction roots."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from tree_sitter import Parser

from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION, _iter_source_files
from aletheore.static_analysis.native_file_cache import cached_findings

_ARCHIVE_ITERATORS = {"infolist", "getmembers", "getnames", "namelist"}
_WRITE_METHODS = {"write_bytes", "write_text"}
_WRITE_MODES = {"w", "wb", "a", "ab", "x", "xb"}
_ARCHIVE_ITERATOR_TEXT = re.compile(r"\.(?:infolist|getmembers|getnames|namelist)\s*\(")
_JS_ARCHIVE_ITERATORS = {"getEntries", "getEntriesSync", "getEntryNames", "getNames", "infolist", "namelist"}
_JS_ARCHIVE_ITERATOR_TEXT = re.compile(rb"\.\s*(?:getEntries|getEntriesSync|getEntryNames|getNames|infolist|namelist)\s*\(")
_JS_PATH_ASSIGNMENT = re.compile(
    r"\b(?:const|let|var)\s+(?P<path>[A-Za-z_$][\w$]*)\s*=\s*"
    r"(?:(?P<module>[A-Za-z_$][\w$]*)\s*\.\s*)?(?:join|resolve)\s*\((?P<args>[^;\n]*)"
)
_JS_WRITE_CALL = re.compile(
    r"\b(?:[A-Za-z_$][\w$]*\s*\.\s*)?(?:createWriteStream|writeFileSync|writeFile|writeFileAsync)\s*\(\s*"
    r"(?P<path>[A-Za-z_$][\w$]*)\b"
)
_GO_ARCHIVE_RANGE = re.compile(rb"range\s+[^{}\n]*\.(?:File|Entries|Members)\b|\b(?:tar\s*\.\s*Header|zip\s*\.\s*File)\b")
_GO_PATH_ASSIGNMENT = re.compile(
    r"\b(?P<path>[A-Za-z_]\w*)\s*:=\s*(?:filepath|path)\s*\.\s*Join\s*\(\s*"
    r"(?P<root>[A-Za-z_]\w*)\s*,(?P<args>[^;\n]*)"
)
_GO_WRITE_CALL = re.compile(
    r"\b(?:os|ioutil|fs)\s*\.\s*(?P<method>Create|OpenFile|WriteFile)\s*\(\s*"
    r"(?P<path>[A-Za-z_]\w*)\b(?P<args>[^;\n]*)"
)
_NATIVE_ARCHIVE_TOOL = "aletheore_archive_slip"
_JAVA_MEMBER_PATH = re.compile(
    r"\b(?:File|Path)\s+(?P<path>[A-Za-z_]\w*)\s*=\s*"
    r"(?:new\s+File|Paths\s*\.\s*get|Path\s*\.\s*of)\s*\(\s*"
    r"(?P<root>[A-Za-z_]\w*)\s*,\s*(?P<entry>[A-Za-z_]\w*(?:\s*\.\s*getName\s*\(\s*\))?)"
)
_JAVA_RESOLVED_MEMBER_PATH = re.compile(
    r"\bPath\s+(?P<path>[A-Za-z_]\w*)\s*=\s*(?P<root>[A-Za-z_]\w*)\s*\.\s*resolve\s*\(\s*"
    r"(?P<entry>[A-Za-z_]\w*(?:\s*\.\s*getName\s*\(\s*\))?)\s*\)"
)
_JAVA_WRITE_CALL = re.compile(
    r"(?:new\s+FileOutputStream|Files\s*\.\s*(?:copy|newOutputStream|write))\s*\("
    r"(?:[^,;]*,\s*)?(?P<path>[A-Za-z_]\w*)(?:\s*\.\s*toPath\s*\(\s*\))?"
)
_JAVA_MEMBER_NAME_ALIAS = re.compile(
    r"\bString\s+(?P<alias>[A-Za-z_]\w*)\s*=\s*(?P<member>[A-Za-z_]\w*)\s*\.\s*getName\s*\(\s*\)"
)
_JAVA_CREATE_FILE_CALL = re.compile(r"\b(?P<path>[A-Za-z_]\w*)\s*\.\s*createNewFile\s*\(")
_JAVA_FILE_UTILS_COPY = re.compile(
    r"\b[A-Za-z_][\w.]*FileUtils\s*\.\s*(?:copy|copyFile)\s*\([^;]*,\s*"
    r"(?P<path>[A-Za-z_]\w*)\b"
)
_KOTLIN_WRITE_TO_ZIP = re.compile(r"\bwriteToZip\s*\(")


def _kotlin_function_parts(function, source: bytes):
    name_node = next(
        (child for child in reversed(function.named_children) if child.type == "identifier"), None,
    )
    parameters = next(
        (child for child in function.named_children if child.type == "function_value_parameters"), None,
    )
    body = next(
        (child for child in function.named_children if child.type == "function_body"), None,
    )
    name = _js_node_text(name_node, source) if name_node is not None else ""
    return name, parameters, body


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
            # A later safe reassignment kills the old member-derived value.
            # Keeping stale path aliases here would report a write to a fixed
            # filename after the dangerous candidate had been overwritten.
            for target in targets:
                if isinstance(target, ast.Name):
                    paths.pop(target.id, None)
                    canonical_paths.discard(target.id)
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


def _write_line(node: ast.AST, path_names: set[str], member: str) -> int | None:
    calls = sorted(
        (item for item in ast.walk(node) if isinstance(item, ast.Call)),
        key=lambda item: (item.lineno, item.col_offset),
    )
    for item in calls:
        function = item.func
        if isinstance(function, ast.Attribute) and function.attr in _WRITE_METHODS:
            if isinstance(function.value, ast.Name) and function.value.id in path_names:
                return item.lineno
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
                return item.lineno
        elif not isinstance(function, ast.Attribute) and item.args and _member_value(item.args[0], member):
            mode_node = item.args[1] if len(item.args) > 1 else next(
                (keyword.value for keyword in item.keywords if keyword.arg == "mode"), None,
            )
            mode = mode_node.value if isinstance(mode_node, ast.Constant) else "r"
            if mode in _WRITE_MODES:
                return item.lineno
    return None


def _contained_before_write(
    loop: ast.For, path_names: set[str], root_names: set[str], canonical_paths: set[str],
) -> bool:
    """Recognize an explicit is_relative_to guard whose body performs the write."""
    for guard in ast.walk(loop):
        if not isinstance(guard, ast.If):
            continue
        rejecting = isinstance(guard.test, ast.UnaryOp) and isinstance(guard.test.op, ast.Not)
        test = guard.test.operand if rejecting else guard.test
        for check in ast.walk(test):
            if not isinstance(check, ast.Call) or not isinstance(check.func, ast.Attribute):
                continue
            if check.func.attr != "is_relative_to" or not isinstance(check.func.value, ast.Name):
                continue
            if check.func.value.id not in path_names.intersection(canonical_paths) or not check.args:
                continue
            root_is_resolved_call = any(
                isinstance(item, ast.Call) and isinstance(item.func, ast.Attribute)
                and item.func.attr == "resolve"
                and any(isinstance(name, ast.Name) and name.id in root_names for name in ast.walk(item.func.value))
                for item in ast.walk(check.args[0])
            )
            root_is_resolved_alias = (
                isinstance(check.args[0], ast.Name)
                and check.args[0].id in root_names
                and any(
                    isinstance(statement, (ast.Assign, ast.AnnAssign))
                    and isinstance(statement.value, ast.Call)
                    and isinstance(statement.value.func, ast.Attribute)
                    and statement.value.func.attr == "resolve"
                    and any(
                        isinstance(target, ast.Name) and target.id == check.args[0].id
                        for target in (statement.targets if isinstance(statement, ast.Assign) else [statement.target])
                    )
                    for statement in ast.walk(loop)
                )
            )
            if not (root_is_resolved_call or root_is_resolved_alias):
                continue
            if not rejecting and _writes_path(ast.Module(body=guard.body, type_ignores=[]), path_names, ""):
                return True
            if rejecting and any(
                isinstance(statement, (ast.Raise, ast.Return, ast.Continue)) for statement in guard.body
            ):
                after_guard = [node for node in loop.body if node.lineno > guard.end_lineno]
                if _writes_path(ast.Module(body=after_guard, type_ignores=[]), path_names, ""):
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
        line = _write_line(loop, path_names, member)
        if line is None:
            continue
        findings.append({
            "tool": _NATIVE_ARCHIVE_TOOL,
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


def _js_node_text(node, source: bytes) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _walk_nodes(root):
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.named_children))


def _js_member_loop(node, source: bytes) -> tuple[str, object] | None:
    if node.type != "for_in_statement":
        return None
    left = node.child_by_field_name("left")
    right = node.child_by_field_name("right")
    if left is None or right is None or left.type != "identifier":
        return None
    if right.type == "identifier":
        collection = _js_node_text(right, source)
        if collection not in {"entries", "members", "archiveEntries", "zipEntries"}:
            return None
        return _js_node_text(left, source), node.child_by_field_name("body")
    if right.type != "call_expression":
        return None
    function = right.child_by_field_name("function")
    if function is None or function.type != "member_expression":
        return None
    name = function.child_by_field_name("property")
    if name is None or _js_node_text(name, source) not in _JS_ARCHIVE_ITERATORS:
        return None
    return _js_node_text(left, source), node.child_by_field_name("body")


def _js_contained(body: str, member_path: str, root_name: str) -> bool:
    """Recognize resolved output/root paths and a separator-aware prefix guard."""
    root_real = re.search(
        rf"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*path\s*\.\s*resolve\s*\(\s*{re.escape(root_name)}\s*\)",
        body,
    )
    if root_real is None:
        return False
    root_resolved = root_real.group(1)
    guard = re.search(
        rf"if\s*\(\s*{re.escape(member_path)}\s*!==?\s*{re.escape(root_resolved)}\s*&&\s*"
        rf"{re.escape(member_path)}\s*\.\s*startsWith\s*\(\s*{re.escape(root_resolved)}\s*\+\s*path\s*\.\s*sep\s*\)\s*\)\s*\{{(?P<body>[^}}]*)\}}",
        body,
    )
    if guard is not None and re.search(
        rf"(?:createWriteStream|writeFileSync|writeFile|writeFileAsync)\s*\(\s*{re.escape(member_path)}\b",
        guard.group("body"),
    ) is not None:
        return True
    rejecting_guard = re.search(
        rf"if\s*\(\s*(?:{re.escape(member_path)}\s*===\s*{re.escape(root_resolved)}\s*\|\|\s*)?"
        rf"!\s*{re.escape(member_path)}\s*\.\s*startsWith\s*\(\s*{re.escape(root_resolved)}\s*\+\s*path\s*\.\s*sep\s*\)\s*\)\s*"
        r"(?:\{\s*(?:throw\b[^;]*;|return\s*;)[^}]*\}|throw\b[^;]*;|return\s*;)", body,
    )
    return rejecting_guard is not None and any(
        match.group("path") == member_path
        for match in _JS_WRITE_CALL.finditer(body, rejecting_guard.end())
    )


def _analyze_javascript_file(path: Path, relative: str) -> tuple[list[dict], str | None]:
    source = read_bytes_or_none(path)
    if source is None:
        return [], "file could not be read"
    if not _JS_ARCHIVE_ITERATOR_TEXT.search(source) and not (
        re.search(rb"\b(?:entryName|fileName)\b", source)
        and re.search(rb"\b(?:path|paths)\s*\.\s*(?:join|resolve)\s*\(", source)
        and re.search(rb"\b(?:createWriteStream|writeFileSync|writeFile)\s*\(", source)
    ):
        return [], None
    language_info = LANGUAGE_BY_EXTENSION.get(path.suffix.lower())
    if language_info is None:
        return [], None
    parser = Parser()
    parser.language = language_info[1]
    try:
        tree = parser.parse(source)
    except (RecursionError, ValueError) as exc:
        return [], f"JavaScript source could not be parsed ({type(exc).__name__})"
    if tree.root_node.has_error:
        return [], "JavaScript source did not parse cleanly"
    findings: list[dict] = []
    for loop in _walk_nodes(tree.root_node):
        binding = _js_member_loop(loop, source)
        if binding is not None:
            member, body_node = binding
        elif loop.type in {"function_declaration", "method_definition", "function_definition"}:
            parameters = loop.child_by_field_name("parameters")
            body_node = loop.child_by_field_name("body")
            if parameters is None or body_node is None:
                continue
            typed_parameter = re.search(
                r"\b([A-Za-z_$][\w$]*)\s*:\s*\{[^}]*\b(?:entryName|fileName)\b",
                _js_node_text(parameters, source),
            )
            if typed_parameter is None:
                continue
            member = typed_parameter.group(1)
        else:
            continue
        if body_node is None:
            continue
        body = _js_node_text(body_node, source)
        for assignment in _JS_PATH_ASSIGNMENT.finditer(body):
            target = assignment.group("path")
            args = assignment.group("args")
            if not re.search(rf"\b{re.escape(member)}\b", args):
                continue
            if re.search(
                rf"\bpath\s*\.\s*basename\s*\(\s*{re.escape(member)}\s*\.\s*(?:entryName|fileName|name)\s*\)",
                args,
            ):
                continue
            # A member-derived path must be the path consumed by a write API.
            write = next((match for match in _JS_WRITE_CALL.finditer(body) if match.group("path") == target), None)
            if write is None:
                continue
            call = re.search(r"\b(?:path|paths)\s*\.\s*(?:join|resolve)\s*\(\s*([A-Za-z_$][\w$]*)\s*,", assignment.group(0))
            root_name = call.group(1) if call is not None else ""
            resolved = assignment.group("module") == "path" and re.search(r"\bresolve\b", assignment.group(0))
            if resolved and root_name and _js_contained(body, target, root_name):
                continue
            absolute_line = source[:body_node.start_byte + write.start()].count(b"\n") + 1
            findings.append({
                "tool": _NATIVE_ARCHIVE_TOOL,
                "rule_id": "javascript-archive-member-path-traversal",
                "rule_name": "Archive member path may escape its extraction directory",
                "severity": "info",
                "type": "vulnerability",
                "category": "security",
                "cwe": ["CWE-22"],
                "confidence": "LOW",
                "hint": True,
                "path": relative,
                "line": absolute_line,
                "message": (
                    "A JavaScript archive member name is resolved into an output path and passed to a write API "
                    "without a recognized separator-aware containment check. Resolve both paths and verify the "
                    "destination remains inside the extraction root."
                ),
            })
            break
    return findings, None


def _go_contained(body: str, target: str, root: str) -> bool:
    relation = re.search(
        rf"\b[A-Za-z_]\w*\s*,\s*[A-Za-z_]\w*\s*:=\s*filepath\s*\.\s*Rel\s*\(\s*"
        rf"{re.escape(root)}\s*,\s*{re.escape(target)}\s*\)",
        body,
    )
    if relation is None:
        return False
    relative, error = re.match(
        r"\s*([A-Za-z_]\w*)\s*,\s*([A-Za-z_]\w*)", relation.group(0)
    ).groups()
    guard = re.search(r"if\s*(?P<condition>[^{}]+)\{(?P<body>[^{}]*)\}", body)
    if guard is None or not re.search(rf"\b{re.escape(error)}\s*!=\s*nil\b", guard.group("condition")):
        return False
    if not re.search(rf"\b{re.escape(relative)}\s*==\s*\"\.\.\"", guard.group("condition")):
        return False
    has_parent_prefix = re.search(
        rf"strings\s*\.\s*HasPrefix\s*\(\s*{re.escape(relative)}\s*,\s*"
        r"(?:\"\.\.(?:/|\\\\)?\"|\"\.\.\"\s*\+\s*string\s*\(\s*os\s*\.\s*PathSeparator\s*\))",
        guard.group("condition"),
    )
    if has_parent_prefix is None:
        return False
    return re.search(r"\b(?:return|continue|panic)\b", guard.group("body")) is not None


def _analyze_go_file(path: Path, relative: str) -> tuple[list[dict], str | None]:
    source = read_bytes_or_none(path)
    if source is None:
        return [], "file could not be read"
    if not _GO_ARCHIVE_RANGE.search(source):
        return [], None
    language_info = LANGUAGE_BY_EXTENSION.get(path.suffix.lower())
    if language_info is None:
        return [], None
    parser = Parser()
    parser.language = language_info[1]
    try:
        tree = parser.parse(source)
    except (RecursionError, ValueError) as exc:
        return [], f"Go source could not be parsed ({type(exc).__name__})"
    if tree.root_node.has_error:
        return [], "Go source did not parse cleanly"
    findings: list[dict] = []
    for loop in _walk_nodes(tree.root_node):
        body_node = None
        member = None
        if loop.type == "for_statement":
            range_clause = next((child for child in loop.named_children if child.type == "range_clause"), None)
            body_node = loop.child_by_field_name("body")
            left = range_clause.child_by_field_name("left") if range_clause is not None else None
            if left is not None:
                left_names = [
                    _js_node_text(node, source) for node in _walk_nodes(left)
                    if node.type == "identifier" and _js_node_text(node, source) != "_"
                ]
                member = left_names[-1] if left_names else None
        elif loop.type in {"function_declaration", "method_declaration", "function_definition"}:
            parameters = loop.child_by_field_name("parameters")
            body_node = loop.child_by_field_name("body")
            if parameters is not None and body_node is not None:
                params = _js_node_text(parameters, source)
                if re.search(r"(?:tar\s*\.\s*Header|zip\s*\.\s*File)\b", params):
                    name = re.search(r"([A-Za-z_]\w*)\s*\*?\s*(?:tar\s*\.\s*Header|zip\s*\.\s*File)", params)
                    if name is not None:
                        member = name.group(1)
        if body_node is None or member is None:
            continue
        body = _js_node_text(body_node, source)
        for assignment in _GO_PATH_ASSIGNMENT.finditer(body):
            target, root = assignment.group("path"), assignment.group("root")
            if not re.search(rf"\b{re.escape(member)}\s*\.\s*(?:Name|name|FileName)\b", assignment.group("args")):
                continue
            if re.search(
                rf"(?:filepath|path)\s*\.\s*Base\s*\(\s*{re.escape(member)}\s*\.\s*(?:Name|name|FileName)\s*\)",
                assignment.group("args"),
            ):
                continue
            write = next((match for match in _GO_WRITE_CALL.finditer(body) if match.group("path") == target), None)
            if write is None:
                continue
            if write.group("method") == "OpenFile" and not re.search(
                r"\b(?:O_CREATE|O_WRONLY|O_RDWR)\b", write.group("args"),
            ):
                continue
            if _go_contained(body, target, root):
                continue
            line = source[:body_node.start_byte + write.start()].count(b"\n") + 1
            findings.append({
                "tool": _NATIVE_ARCHIVE_TOOL,
                "rule_id": "go-archive-member-path-traversal",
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
                    "A Go archive member name is joined to an output path and passed to a filesystem write "
                    "without a recognized filepath.Rel containment guard. Verify the cleaned relative path "
                    "stays beneath the extraction root before writing."
                ),
            })
            break
    return findings, None


def _java_contained(body: str, target: str, root: str) -> bool:
    target_canonical = rf"{re.escape(target)}\s*\.\s*getCanonicalPath\s*\(\s*\)"
    root_canonical = rf"{re.escape(root)}\s*\.\s*getCanonicalPath\s*\(\s*\)"
    check = rf"{target_canonical}\s*\.\s*startsWith\s*\(\s*{root_canonical}\s*\+\s*File\s*\.\s*separator\s*\)"
    positive = re.search(rf"if\s*\(\s*{check}\s*\)\s*\{{(?P<body>[^{{}}]*)\}}", body)
    if positive and any(path == target for path, _match in _java_write_calls(positive.group("body"))):
        return True
    rejecting = re.search(
        rf"if\s*\(\s*!\s*{check}\s*\)\s*"
        r"(?:\{\s*(?:throw\b[^;]*;|return\b[^;]*;)[^}]*\}|throw\b[^;]*;|return\b[^;]*;)",
        body,
    )
    return rejecting is not None and any(
        path == target and match.start() >= rejecting.end()
        for path, match in _java_write_calls(body)
    )


def _java_write_calls(body: str) -> list[tuple[str, re.Match[str]]]:
    """Return path-bearing Java filesystem writes, including wrapped copies."""
    matches = [
        (match.group("path"), match)
        for pattern in (_JAVA_WRITE_CALL, _JAVA_CREATE_FILE_CALL, _JAVA_FILE_UTILS_COPY)
        for match in pattern.finditer(body)
    ]
    return sorted(matches, key=lambda item: item[1].start())


def _analyze_java_file(path: Path, relative: str) -> tuple[list[dict], str | None]:
    source = read_bytes_or_none(path)
    if source is None:
        return [], "file could not be read"
    if b"getName" not in source or not any(marker in source for marker in (b"ZipEntry", b"getNextEntry", b"nextElement")):
        return [], None
    language_info = LANGUAGE_BY_EXTENSION.get(".java")
    if language_info is None:
        return [], None
    parser = Parser()
    parser.language = language_info[1]
    try:
        tree = parser.parse(source)
    except (RecursionError, ValueError) as exc:
        return [], f"Java source could not be parsed ({type(exc).__name__})"
    if tree.root_node.has_error:
        return [], "Java source did not parse cleanly"
    findings: list[dict] = []
    for loop in _walk_nodes(tree.root_node):
        body_node = loop.child_by_field_name("body")
        member = None
        if loop.type in {"while_statement", "for_statement", "enhanced_for_statement"}:
            if body_node is None:
                continue
        elif loop.type in {"method_declaration", "constructor_declaration"}:
            parameters = loop.child_by_field_name("parameters")
            if body_node is None or parameters is None:
                continue
            params = _js_node_text(parameters, source)
            if not re.search(r"\bZipEntry\b", params):
                continue
            entry = re.search(r"\bZipEntry\s+(\w+)\b", params)
            member = entry.group(1) if entry else None
            if member is None:
                continue
        else:
            continue
        body = _js_node_text(body_node, source)
        if member is None and not any(marker in body for marker in ("nextElement", "getNextEntry", "ZipEntry")):
            continue
        member_names = {member} if member is not None else set()
        if member is not None:
            member_names.update(
                match.group("alias") for match in _JAVA_MEMBER_NAME_ALIAS.finditer(body)
                if match.group("member") == member
            )
        assignments = [*_JAVA_MEMBER_PATH.finditer(body), *_JAVA_RESOLVED_MEMBER_PATH.finditer(body)]
        for assignment in assignments:
            target, root = assignment.group("path"), assignment.group("root")
            entry_expression = assignment.group("entry").strip()
            entry_receiver = re.match(r"([A-Za-z_]\w*)", entry_expression)
            if member is not None and not (
                re.search(rf"\b{re.escape(member)}\s*\.\s*getName\s*\(", entry_expression)
                or (entry_receiver is not None and entry_receiver.group(1) in member_names)
            ):
                continue
            writes = _java_write_calls(body)
            if not any(path_name == target for path_name, _match in writes):
                continue
            if _java_contained(body, target, root):
                continue
            write = next((match for path_name, match in writes if path_name == target), None)
            if write is None:
                continue
            line = source[:body_node.start_byte].count(b"\n") + 1 + body[:write.start()].count("\n")
            findings.append({
                "tool": _NATIVE_ARCHIVE_TOOL,
                "rule_id": "java-archive-member-path-traversal",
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
                    "A Java archive member name is joined to an output path and written without a recognized "
                    "canonical-path containment check. Canonicalize the destination and require it to remain "
                    "inside the extraction root."
                ),
            })
            break
    return findings, None


def _analyze_kotlin_file(path: Path, relative: str) -> tuple[list[dict], str | None]:
    """Find FileCopyDetails paths forwarded into ZIP entries through local helpers."""
    source = read_bytes_or_none(path)
    if source is None:
        return [], "file could not be read"
    if b"FileCopyDetails" not in source or b"putNextEntry" not in source or b"writeToZip" not in source:
        return [], None
    language_info = LANGUAGE_BY_EXTENSION.get(".kt")
    if language_info is None:
        return [], None
    parser = Parser()
    parser.language = language_info[1]
    try:
        tree = parser.parse(source)
    except (RecursionError, ValueError) as exc:
        return [], f"Kotlin source could not be parsed ({type(exc).__name__})"
    if tree.root_node.has_error:
        return [], "Kotlin source did not parse cleanly"

    functions = [node for node in _walk_nodes(tree.root_node) if node.type == "function_declaration"]
    sinks: list[tuple[str, object]] = []
    for function in functions:
        name, parameters, body_node = _kotlin_function_parts(function, source)
        if not name or parameters is None or body_node is None:
            continue
        body = _js_node_text(body_node, source)
        if name != "writeToZip" or "putNextEntry" not in body or "zipEntry" not in body:
            continue
        parameter_match = re.search(r"\b([A-Za-z_]\w*)\s*:\s*String\b", _js_node_text(parameters, source))
        if parameter_match is None:
            continue
        entry_parameter = parameter_match.group(1)
        if not re.search(rf"\bzipEntry\s*\(\s*{re.escape(entry_parameter)}\b", body):
            continue
        put = next(
            (call for call in _walk_nodes(body_node) if call.type == "call_expression"
             and "putNextEntry" in _js_node_text(call, source)),
            None,
        )
        if put is not None:
            sinks.append((entry_parameter, put))
    if not sinks:
        return [], None

    findings: list[dict] = []
    for function in functions:
        name, parameters, body_node = _kotlin_function_parts(function, source)
        if not name or parameters is None or body_node is None:
            continue
        if name != "visitFile":
            continue
        params_text = _js_node_text(parameters, source)
        source_param = re.search(r"\b([A-Za-z_]\w*)\s*:\s*(?:FileCopyDetails|FileCopyDetailsInternal)\b", params_text)
        if source_param is None:
            continue
        source_name = source_param.group(1)
        call = next(
            (node for node in _walk_nodes(body_node) if node.type == "call_expression"
             and _KOTLIN_WRITE_TO_ZIP.search(_js_node_text(node, source))),
            None,
        )
        if call is None:
            continue
        tainted_names: set[str] = set()
        events = sorted(
            (node for node in _walk_nodes(body_node) if node.type in {"property_declaration", "assignment"}),
            key=lambda node: node.start_byte,
        )
        for event in events:
            if event.start_byte >= call.start_byte:
                break
            children = event.named_children
            if event.type == "property_declaration":
                declaration = next((child for child in children if child.type == "variable_declaration"), None)
                if declaration is None or len(children) < 2:
                    continue
                name_match = re.search(r"\b([A-Za-z_]\w*)\b", _js_node_text(declaration, source))
                if name_match is None:
                    continue
                target_name = name_match.group(1)
                value_node = children[-1]
            else:
                if len(children) < 2 or children[0].type != "identifier":
                    continue
                target_name = _js_node_text(children[0], source)
                value_node = children[-1]
            value_text = _js_node_text(value_node, source)
            member_path = bool(re.search(rf"\b{re.escape(source_name)}\s*\.\s*path\b", value_text))
            aliases_path = any(re.search(rf"\b{re.escape(alias)}\b", value_text) for alias in tainted_names)
            if member_path or aliases_path:
                tainted_names.add(target_name)
            else:
                tainted_names.discard(target_name)
        call_text = _js_node_text(call, source)
        if not re.search(rf"\b{re.escape(source_name)}\s*\.\s*path\b", call_text) and not any(
            re.search(rf"\b{re.escape(alias)}\b", call_text) for alias in tainted_names - {source_name}
        ):
            continue
        entry_parameter = sinks[0][0]
        sink = sinks[0][1]
        line = source[:sink.start_byte].count(b"\n") + 1
        findings.append({
            "tool": _NATIVE_ARCHIVE_TOOL,
            "rule_id": "kotlin-unsafe-archive-member-path",
            "rule_name": "External archive path is copied into an output ZIP entry",
            "severity": "info",
            "type": "vulnerability",
            "category": "security",
            "cwe": ["CWE-22"],
            "confidence": "LOW",
            "hint": True,
            "path": relative,
            "line": line,
            "message": (
                "A FileCopyDetails path reaches a ZIP entry writer through a local helper without a recognized "
                "entry-name validation. Verify the source path cannot contain traversal segments, especially "
                "when Gradle processes third-party archives."
            ),
        })
        break
    return findings, None


def check_archive_slip(repo_path: Path) -> dict:
    """Flag manual Python ZIP/TAR member writes without a recognized path guard."""
    repo = Path(repo_path).resolve()

    def analyze(path: Path, relative: str) -> tuple[list[dict], str | None]:
        if path.suffix == ".py":
            analyzer = _analyze_file
        elif path.suffix.lower() in {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"}:
            analyzer = _analyze_javascript_file
        elif path.suffix.lower() == ".go":
            analyzer = _analyze_go_file
        elif path.suffix.lower() == ".java":
            analyzer = _analyze_java_file
        elif path.suffix.lower() in {".kt", ".kts"}:
            analyzer = _analyze_kotlin_file
        else:
            return [], None
        return analyzer(path, relative)

    suffixes = {".py", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".go", ".java", ".kt", ".kts"}
    jobs = [(path, path.relative_to(repo).as_posix()) for path in _iter_source_files(repo)
            if path.suffix.lower() in suffixes]
    return cached_findings(
        repo, kind="static_archive_slip", module_file=__file__, jobs=jobs,
        analyze=analyze, failure_label="archive path",
    )
