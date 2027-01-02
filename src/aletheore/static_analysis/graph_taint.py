"""Conservative Aletheore call-graph taint candidates.

These checks complement per-file rule engines: they transfer explicit request
values through resolved local call edges and report only source-to-sink paths
that cross a file boundary. They remain INFO hints because this first model
does not prove complete aliasing, control flow, or framework semantics.
"""

from __future__ import annotations

import ast as python_ast
import re
import symtable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import tree_sitter_python
from tree_sitter import Language, Node, Parser

from aletheore.call_edges.model import CallGraph, CallEdge
from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import _iter_source_files
from aletheore.static_analysis.graph_guard_facts import attach_inferred, guard_annotation
from aletheore.static_analysis.graph_taint_flow import (
    Binding, ClassModel, Flow, LanguageAdapter, fx_contains, fx_event, fx_flows, fx_steps, use_fx,
)
from aletheore.static_analysis.graph_taint_models import (
    is_header_log_sanitizer,
    is_html_sanitizer,
    is_ldap_filter_sanitizer,
    is_structured_json_source,
    is_numeric_sanitizer,
    is_path_containment_guard,
    is_path_sanitizer,
    is_framework_handler_parameter_source,
    is_sensitive_request_source,
    is_sensitive_value_text,
    request_source_text,
)

def trusted_call_edges(call_graph: CallGraph) -> list[CallEdge]:
    """Return statically resolved and SCIP-exact edges; inferred edges stay out of taint paths."""
    return [edge for edge in call_graph.edges if edge.confidence in {"resolved", "exact"}]


_MAX_PYTHON_FILES = 5_000
_MAX_AST_NODES_PER_FILE = 500_000
_MAX_CALL_EDGES = 100_000
_MAX_FLOW_STATES = 100_000
_SQL_LITERAL = re.compile(
    r"\b(?:SELECT|INSERT|UPDATE|DELETE|REPLACE|ALTER|DROP|CREATE|CALL)\b"
    # CTEs are common in application SQL and begin with WITH, so matching only
    # the nested SELECT misses dynamic values in the CTE name/column prefix.
    r"|\bWITH(?:\s+RECURSIVE)?\s+[A-Z_][A-Z_0-9$]*(?:\s*\([^)]*\))?\s+AS\s*\("
    r"|\bMERGE\s+INTO\b"
    r"|\bTRUNCATE\s+(?:TABLE\s+)?[A-Z_][A-Z_0-9$]*(?:\s*;|\s+CASCADE\b|\s+RESTART\b|$)"
    r"|\bEXEC(?:UTE)?\s+[A-Z_][A-Z_0-9$]*"
    r"|\bPRAGMA\s+[A-Z_][A-Z_0-9$]*",
    re.IGNORECASE,
)
_SQL_SINKS = {"execute", "executemany", "executescript", "query", "raw", "executesql", "exec_driver_sql"}
_HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "request"}
_LOG_METHODS = {"debug", "info", "warning", "warn", "error", "exception", "critical", "log"}
_CALLABLES = {"function_definition", "async_function_definition"}
_ROUTE_PARAMETER = re.compile(
    r"\{(?:[A-Za-z_]\w*:)?([A-Za-z_]\w*)\}"
    r"|<(?:(?:int|float|path|string|uuid|any):)?([A-Za-z_]\w*)>"
    r"|(?<!:):([A-Za-z_]\w*)"
)


@dataclass(frozen=True)
class _Function:
    path: str
    name: str
    line: int
    node: Node
    source: bytes
    parameters: tuple[str, ...]
    assignments: tuple[Node, ...]
    calls: tuple[Node, ...]
    # Go attaches package-scope identifiers here so guard analysis can tell
    # predeclared builtins from package declarations in sibling source files.
    package_scope_names: frozenset[str] = frozenset()
    # Ruby attaches same-class exit overrides across reopened classes/files.
    ruby_exit_overrides: frozenset[str] = frozenset()
    # Rust macro resolution is lexical and can be affected by sibling modules.
    rust_exit_macro_scope_uncertain: bool = False

    @property
    def key(self) -> tuple[str, str]:
        return self.path, self.name


def _text(source: bytes, node: Node | None) -> str:
    if node is None:
        return ""
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _walk(node: Node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.named_children))


def _walk_scope(node: Node):
    """Walk one function body without attributing nested scopes to its caller."""
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        if current is not node and current.type in _CALLABLES:
            continue
        stack.extend(reversed(current.named_children))


def _qualified_function_name(node: Node, source: bytes) -> str:
    parts = [_text(source, node.child_by_field_name("name"))]
    current = node.parent
    while current is not None:
        if current.type in _CALLABLES | {"class_definition"}:
            name = current.child_by_field_name("name")
            if name is not None:
                parts.append(_text(source, name))
        current = current.parent
    return ".".join(reversed([part for part in parts if part]))


def _parameter_names(node: Node, source: bytes) -> tuple[str, ...]:
    parameters = node.child_by_field_name("parameters")
    if parameters is None:
        return ()
    names: list[str] = []
    for parameter in parameters.named_children:
        candidate = parameter
        if parameter.type in {"typed_parameter", "default_parameter", "typed_default_parameter", "list_splat_pattern", "dictionary_splat_pattern"}:
            candidate = parameter.child_by_field_name("name") or parameter.child_by_field_name("left") or (
                parameter.named_children[0] if parameter.named_children else parameter
            )
        if candidate.type == "identifier":
            names.append(_text(source, candidate))
    return tuple(names)


def _functions(repo_path: Path) -> tuple[dict[tuple[str, str], list[_Function]], list[dict]]:
    parser = Parser(Language(tree_sitter_python.language()))
    indexed: dict[tuple[str, str], list[_Function]] = {}
    skipped: list[dict] = []
    files_seen = 0
    for path in _iter_source_files(repo_path):
        if path.suffix != ".py":
            continue
        files_seen += 1
        relative = path.relative_to(repo_path).as_posix()
        if files_seen > _MAX_PYTHON_FILES:
            skipped.append({"reason": f"Python graph-taint pass reached its {_MAX_PYTHON_FILES}-file limit"})
            break
        source = read_bytes_or_none(path)
        if source is None:
            skipped.append({"path": relative, "reason": "Python file was unreadable"})
            continue
        tree = parser.parse(source)
        if tree.root_node.has_error:
            skipped.append({"path": relative, "reason": "Python file did not parse cleanly for graph-taint analysis"})
            continue
        if sum(1 for _ in _walk(tree.root_node)) > _MAX_AST_NODES_PER_FILE:
            skipped.append({"path": relative, "reason": f"Python AST exceeded its {_MAX_AST_NODES_PER_FILE}-node graph-taint limit"})
            continue
        for node in _walk(tree.root_node):
            if node.type not in _CALLABLES:
                continue
            name = _qualified_function_name(node, source)
            body = node.child_by_field_name("body")
            scoped_nodes = tuple(_walk_scope(body)) if body is not None else ()
            function = _Function(
                relative, name, node.start_point[0] + 1, node, source,
                _parameter_names(node, source),
                tuple(sorted((item for item in scoped_nodes if item.type == "assignment"), key=lambda item: item.start_byte)),
                tuple(sorted((item for item in scoped_nodes if item.type == "call"), key=lambda item: item.start_byte)),
            )
            indexed.setdefault(function.key, []).append(function)
    return indexed, skipped


def _is_request_source(node: Node, source: bytes) -> bool:
    return request_source_text("python", _text(source, node))


def _python_sensitive_request_source(node: Node, source: bytes) -> bool:
    return is_sensitive_request_source("python", _text(source, node))


def _python_sensitive_names_at(
    function: _Function, seeds: set[str], before_byte: int | None = None, fx=None,
) -> set[str]:
    """Track only request fields or request bodies that visibly contain sensitive values."""
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left = assignment.child_by_field_name("left")
        right = assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        if fx_flows(fx, right, function.source, names, _python_sensitive_request_source, _contains_identifier):
            names.add(name)
        else:
            names.discard(name)
    return names


def _python_sensitive_log_sink(function: _Function, call: Node, sensitive_names: set[str]) -> bool:
    qualified = _text(function.source, call.child_by_field_name("function")).casefold()
    method = qualified.rsplit(".", 1)[-1]
    receiver = qualified.rsplit(".", 1)[0] if "." in qualified else ""
    if method not in _LOG_METHODS or not re.search(r"(?:^|\.)(?:log|logger|logging)$", receiver):
        return False
    positional, keywords = _call_arguments(call, function.source)
    values = positional[1:] if method == "log" else positional
    if keywords.get("msg") is not None:
        values = [*values, keywords["msg"]]
    return any(
        _python_sensitive_request_source(value, function.source)
        or _contains_identifier(value, function.source, sensitive_names)
        for value in values
    )


def _taint_binding_name(node: Node, source: bytes) -> str | None:
    """Return a stable local or explicit field name across supported tree-sitter grammars."""
    if node.type in {
        "identifier", "simple_identifier", "attribute", "member_expression", "field_access",
        "member_access_expression", "selector_expression", "field_expression",
        "nullsafe_member_access_expression", "navigation_expression",
        "directly_assignable_expression", "instance_variable", "variable_name",
    }:
        name = _text(source, node)
        return name.lstrip("$") if node.type in {
            "variable_name", "member_access_expression", "nullsafe_member_access_expression",
        } else name
    return None


def _contains_identifier_base(node: Node, source: bytes, names: set[str]) -> bool:
    return any(current.type == "identifier" and _text(source, current) in names for current in _walk(node))


_contains_identifier = fx_contains(_contains_identifier_base)


def _is_sanitized(node: Node, source: bytes) -> bool:
    if node.type != "call":
        return False
    function = node.child_by_field_name("function")
    name = _text(source, function).rsplit(".", 1)[-1]
    return is_numeric_sanitizer("python", name)


def _is_html_sanitized(node: Node, source: bytes) -> bool:
    if node.type != "call":
        return False
    return is_html_sanitizer("python", _text(source, node.child_by_field_name("function")))


def _tainted_names_at(function: _Function, seeds: set[str], before_byte: int | None = None, fx=None) -> set[str]:
    """Propagate simple ordered Python assignments within one function body."""
    names = set(seeds)
    body = function.node.child_by_field_name("body")
    if body is None:
        return names
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left = assignment.child_by_field_name("left")
        right = assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        if _is_sanitized(right, function.source):
            names.discard(name)
        elif fx_flows(fx, right, function.source, names, _is_request_source, _contains_identifier):
            names.add(name)
        else:
            names.discard(name)
    return names


def _html_tainted_names_at(function: _Function, seeds: set[str], before_byte: int | None = None, fx=None) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if before_byte is not None and assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        name = _text(function.source, left)
        if _is_html_sanitized(right, function.source):
            names.discard(name)
        elif fx_flows(fx, right, function.source, names, _is_request_source, _contains_identifier):
            names.add(name)
        else:
            names.discard(name)
    return names


def _call_nodes(function: _Function) -> list[Node]:
    return list(function.calls)


def _call_function_name(node: Node, source: bytes) -> str:
    function = node.child_by_field_name("function")
    return _text(source, function).rsplit(".", 1)[-1]


@lru_cache(maxsize=512)
def _python_imported_call_aliases(source: bytes) -> dict[str, str]:
    """Resolve module-level Python import aliases to their qualified targets."""
    try:
        module = python_ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return {}
    aliases: dict[str, str] = {}
    for statement in module.body:
        if isinstance(statement, python_ast.Import):
            for imported in statement.names:
                bound_name = imported.asname or imported.name.split(".", 1)[0]
                target = imported.name if imported.asname else imported.name.split(".", 1)[0]
                aliases[bound_name.casefold()] = target.casefold()
            continue
        if isinstance(statement, python_ast.ImportFrom) and statement.module:
            for imported in statement.names:
                if imported.name == "*":
                    continue
                aliases[(imported.asname or imported.name).casefold()] = (
                    f"{statement.module}.{imported.name}".casefold()
                )
            continue
        names: set[str] = set()
        if isinstance(statement, (python_ast.FunctionDef, python_ast.AsyncFunctionDef, python_ast.ClassDef)):
            names.add(statement.name)
        elif isinstance(statement, (python_ast.Assign, python_ast.AnnAssign, python_ast.AugAssign)):
            targets = statement.targets if isinstance(statement, python_ast.Assign) else [statement.target]
            names.update(
                item.id for target in targets for item in python_ast.walk(target)
                if isinstance(item, python_ast.Name)
            )
        for name in names:
            aliases.pop(name.casefold(), None)
    return aliases


def _python_qualified_call(node: Node, source: bytes, scope: _Function | None = None) -> str:
    """Return the qualified call name, resolving common direct import aliases."""
    function = _text(source, node.child_by_field_name("function")).casefold()
    parts = function.split(".")
    if scope is not None:
        raw_name = _text(source, node.child_by_field_name("function")).split(".", 1)[0]
        if raw_name in scope.parameters or _python_scope_binds_name(scope, raw_name):
            return function
        # Fall back to the parsed assignment list if Python's symbol-table
        # compiler rejects syntax that tree-sitter accepted.
        for assignment in scope.assignments:
            left = assignment.child_by_field_name("left")
            if left is not None and _python_target_binds_name(left, parts[0], source):
                return function
    imported = _python_imported_call_aliases(source).get(parts[0])
    return ".".join([imported, *parts[1:]]) if imported else function


def _python_target_binds_name(target: Node, name: str, source: bytes) -> bool:
    """Match Python local binding targets without confusing attributes or indexes."""
    if target.type == "identifier":
        return _text(source, target).casefold() == name
    if target.type in {"pattern_list", "pattern_tuple", "list_pattern", "tuple_pattern"}:
        return any(_python_target_binds_name(child, name, source) for child in target.named_children)
    if target.type == "list_splat_pattern":
        return any(_python_target_binds_name(child, name, source) for child in target.named_children)
    return False


@lru_cache(maxsize=512)
def _python_scope_local_names(source: bytes) -> dict[tuple[int, str], frozenset[str]]:
    """Index compiler-recognized names bound inside each Python function scope."""
    try:
        tables = symtable.symtable(source.decode("utf-8"), "<graph-taint>", "exec")
    except (SyntaxError, UnicodeDecodeError, ValueError, RecursionError):
        return {}

    result: dict[tuple[int, str], frozenset[str]] = {}

    def visit(table) -> None:
        for child in table.get_children():
            if child.get_type() == "function":
                result[(child.get_lineno(), child.get_name())] = frozenset(
                    symbol.get_name()
                    for symbol in child.get_symbols()
                    if symbol.is_local() or symbol.is_nonlocal() or symbol.is_declared_global()
                )
            visit(child)

    visit(tables)
    return result


def _python_scope_binds_name(scope: _Function, name: str) -> bool:
    function_name = _text(scope.source, scope.node.child_by_field_name("name"))
    names = _python_scope_local_names(scope.source).get((scope.line, function_name))
    return names is not None and name in names


def _ssrf_sink(function: _Function, call: Node, tainted: set[str]) -> bool:
    """Recognize common Python outbound HTTP calls with a tainted URL argument."""
    qualified = _python_qualified_call(call, function.source, function)
    name = qualified.rsplit(".", 1)[-1]
    if name == "urlopen":
        if not any(prefix in qualified for prefix in ("urllib", "urlopen")):
            return False
        url_index = 0
    elif name in _HTTP_METHODS and any(
        prefix in qualified for prefix in ("requests.", "httpx.", "aiohttp.", "session.", "client.")
    ):
        url_index = 1 if name == "request" else 0
    else:
        return False
    positional, keywords = _call_arguments(call, function.source)
    url = positional[url_index] if len(positional) > url_index else keywords.get("url")
    return url is not None and not _is_sanitized(url, function.source) and (
        _is_request_source(url, function.source) or _contains_identifier(url, function.source, tainted)
    )


def _command_injection_sink(function: _Function, call: Node, tainted: set[str]) -> bool:
    """Recognize request-tainted strings passed to Python shell execution APIs."""
    qualified = _python_qualified_call(call, function.source, function)
    positional, keywords = _call_arguments(call, function.source)
    if qualified in {"os.system", "os.popen", "popen"}:
        command = positional[0] if positional else keywords.get("cmd")
        shell_enabled = True
    elif qualified in {
        "subprocess.run", "subprocess.popen", "subprocess.call",
        "subprocess.check_call", "subprocess.check_output",
    }:
        command = positional[0] if positional else keywords.get("args")
        shell = keywords.get("shell")
        shell_enabled = shell is not None and _text(function.source, shell).strip().casefold() == "true"
    else:
        return False
    if not shell_enabled or command is None or _shell_escaped(command, function.source, tainted):
        return False
    return not _is_sanitized(command, function.source) and (
        _is_request_source(command, function.source) or _contains_identifier(command, function.source, tainted)
    )


def _path_is_contained(node: Node, source: bytes) -> bool:
    """Recognize explicit path construction APIs that constrain an untrusted path."""
    for current in _walk(node):
        if current.type != "call":
            continue
        name = _call_function_name(current, source).casefold()
        qualified = _text(source, current.child_by_field_name("function")).casefold()
        imported_sanitizers = _python_imported_path_sanitizers(source)
        if name == "safe_join":
            if (qualified, "safe_join") in imported_sanitizers or (name, "safe_join") in imported_sanitizers:
                return True
        elif name == "secure_filename":
            if (
                (qualified, "secure_filename") in imported_sanitizers
                or (name, "secure_filename") in imported_sanitizers
            ):
                return True
        elif any(imported_name == name for imported_name, _sanitizer in imported_sanitizers):
            return True
        elif is_path_sanitizer("python", name) and name != "relative_to":
            return True
    return False


@lru_cache(maxsize=512)
def _python_imported_path_sanitizers(source: bytes) -> frozenset[tuple[str, str]]:
    """Return direct imports of documented path sanitizers in a Python file."""
    try:
        tree = python_ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return frozenset()
    imports = set()
    shadowed: set[str] = set()
    allowed = {
        "werkzeug.utils": {"safe_join", "secure_filename"},
        "django.utils._os": {"safe_join"},
    }
    for node in tree.body:
        if isinstance(node, python_ast.ImportFrom):
            for alias in node.names:
                if node.module in allowed and alias.name in allowed[node.module]:
                    imports.add(((alias.asname or alias.name).casefold(), alias.name))
                else:
                    shadowed.add((alias.asname or alias.name).casefold())
        elif isinstance(node, python_ast.Import):
            for alias in node.names:
                module_parts = alias.name.split(".")
                bound_name = alias.asname or module_parts[0]
                if alias.name in allowed:
                    prefix = alias.asname or ".".join(module_parts)
                    imports.update((f"{prefix}.{name}".casefold(), name) for name in allowed[alias.name])
                else:
                    shadowed.add(bound_name.casefold())
        elif isinstance(node, (python_ast.FunctionDef, python_ast.AsyncFunctionDef, python_ast.ClassDef)):
            shadowed.add(node.name.casefold())
        elif isinstance(node, (python_ast.Assign, python_ast.AnnAssign, python_ast.AugAssign)):
            targets = node.targets if isinstance(node, python_ast.Assign) else [node.target]
            shadowed.update(
                item.id.casefold() for target in targets for item in python_ast.walk(target)
                if isinstance(item, python_ast.Name)
            )
    return frozenset(item for item in imports if item[0] not in shadowed)


def _python_relative_to_is_safe(
    function: _Function,
    node: Node,
    tainted: set[str],
    before_byte: int,
) -> bool:
    """Prove relative_to uses a resolved candidate and a trusted resolved root."""
    for current in _walk(node):
        if current.type != "call" or _call_function_name(current, function.source).rsplit(".", 1)[-1] != "relative_to":
            continue
        call_function = current.child_by_field_name("function")
        receiver = call_function.child_by_field_name("object") if call_function is not None else None
        arguments, _keywords = _call_arguments(current, function.source)
        if receiver is None or len(arguments) != 1:
            continue
        receiver_is_resolved = (
            receiver.type == "call" and _call_function_name(receiver, function.source) == "resolve"
        )
        if not receiver_is_resolved:
            continue
        root = arguments[0]
        if _is_request_source(root, function.source) or _contains_identifier(root, function.source, tainted):
            continue
        root_is_resolved = root.type == "call" and _call_function_name(root, function.source) == "resolve"
        if not root_is_resolved and root.type == "identifier":
            root_name = _text(function.source, root)
            root_assignments = [
                assignment for assignment in function.assignments
                if assignment.start_byte < min(before_byte, current.start_byte)
                and (left := assignment.child_by_field_name("left")) is not None
                and left.type == "identifier"
                and _text(function.source, left) == root_name
            ]
            if root_assignments:
                latest = max(root_assignments, key=lambda assignment: assignment.start_byte)
                right = latest.child_by_field_name("right")
                root_is_resolved = (
                    right is not None
                    and not any(
                        item.type == "augmented_assignment"
                        and item.start_byte > latest.start_byte
                        and item.start_byte < current.start_byte
                        and (left := item.child_by_field_name("left")) is not None
                        and left.type == "identifier"
                        and _text(function.source, left) == root_name
                        for item in _walk_scope(function.node.child_by_field_name("body"))
                    )
                    and _python_assignment_is_unconditional(function, latest)
                    and any(
                        nested.type == "call" and _call_function_name(nested, function.source) == "resolve"
                        for nested in _walk(right)
                    )
                    and not _is_request_source(right, function.source)
                    and not _contains_identifier(right, function.source, tainted)
                )
        if root_is_resolved:
            return True
    return False


def _path_tainted_names_at(function: _Function, seeds: set[str], before_byte: int, fx=None) -> set[str]:
    """Propagate path taint while dropping values assigned through known containment helpers."""
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left = assignment.child_by_field_name("left")
        right = assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        if _path_is_contained(right, function.source) or _python_relative_to_is_safe(
            function, right, names, assignment.start_byte,
        ):
            names.discard(name)
        elif fx_flows(fx, right, function.source, names, _is_request_source, _contains_identifier):
            names.add(name)
        else:
            names.discard(name)
    return names


def _path_traversal_sink(function: _Function, call: Node, tainted: set[str]) -> bool:
    """Recognize file operations receiving request-derived paths."""
    qualified = _python_qualified_call(call, function.source, function)
    name = qualified.rsplit(".", 1)[-1]
    positional, keywords = _call_arguments(call, function.source)
    path = None
    if qualified in {"open", "builtins.open", "io.open"}:
        path = positional[0] if positional else keywords.get("file")
    elif qualified in {
        "os.open", "os.remove", "os.unlink", "os.mkdir", "os.makedirs",
        "os.rmdir", "os.stat", "os.lstat", "os.chmod", "os.chown", "os.truncate",
    }:
        path = positional[0] if positional else keywords.get("path")
    elif qualified.endswith(".open") and name == "open":
        receiver = call.child_by_field_name("function")
        path = receiver.child_by_field_name("object") if receiver is not None else None
    elif name in {"read_text", "read_bytes", "write_text", "write_bytes", "unlink", "mkdir", "rmdir"}:
        receiver = call.child_by_field_name("function")
        receiver = receiver.child_by_field_name("object") if receiver is not None else None
        path = receiver
    if path is None or _path_is_contained(path, function.source) or _python_relative_to_is_safe(
        function, path, tainted, call.start_byte,
    ):
        return False
    return _is_request_source(path, function.source) or _contains_identifier(path, function.source, tainted)


def _python_assignment_is_unconditional(function: _Function, assignment: Node) -> bool:
    return _python_node_is_unconditional(function, assignment)


def _python_node_is_unconditional(function: _Function, node: Node) -> bool:
    """Return whether a node executes on every normal path through its function."""
    body = function.node.child_by_field_name("body")
    current = node.parent
    conditional = {
        "if_statement", "for_statement", "async_for_statement", "while_statement",
        "try_statement", "with_statement", "async_with_statement", "match_statement",
        "conditional_expression",
    }
    while current is not None and current != body:
        if current.type in conditional:
            return False
        current = current.parent
    return current == body


def _python_path_is_guarded(function: _Function, sink: Node, tainted: set[str]) -> bool:
    """Suppress path flow only inside a branch proving canonical containment."""
    sink_function = _python_qualified_call(sink, function.source, function)
    positional, keywords = _call_arguments(sink, function.source)
    if sink_function in {"open", "builtins.open", "io.open"}:
        sink_path = positional[0] if positional else keywords.get("file")
    elif sink_function in {
        "os.open", "os.remove", "os.unlink", "os.mkdir", "os.makedirs",
        "os.rmdir", "os.stat", "os.lstat", "os.chmod", "os.chown", "os.truncate",
    }:
        sink_path = positional[0] if positional else keywords.get("path")
    elif sink_function.endswith(".open"):
        receiver = sink.child_by_field_name("function")
        sink_path = receiver.child_by_field_name("object") if receiver is not None else None
    else:
        receiver = sink.child_by_field_name("function")
        sink_path = receiver.child_by_field_name("object") if receiver is not None else None
    if sink_path is None:
        return False
    sink_names = {
        _text(function.source, item) for item in _walk(sink_path)
        if item.type == "identifier" and _text(function.source, item) in tainted
    }
    if not sink_names:
        return False
    canonical_names: set[str] = set()
    trusted_canonical_names: set[str] = set()
    untrusted_names = set(function.parameters)
    body = function.node.child_by_field_name("body")
    writes = list(function.assignments)
    writes.extend(item for item in _walk_scope(body) if item.type == "augmented_assignment")
    for assignment in sorted(writes, key=lambda item: item.start_byte):
        if assignment.start_byte >= sink.start_byte:
            break
        left = assignment.child_by_field_name("left")
        right = assignment.child_by_field_name("right")
        if left is not None and left.type == "identifier" and right is not None:
            name = _text(function.source, left)
            if assignment.type == "augmented_assignment":
                canonical_names.discard(name)
                trusted_canonical_names.discard(name)
                untrusted_names.add(name)
                continue
            if not _python_assignment_is_unconditional(function, assignment):
                canonical_names.discard(name)
                trusted_canonical_names.discard(name)
                untrusted_names.add(name)
                continue
            untrusted = _is_request_source(right, function.source) or _contains_identifier(
                right, function.source, untrusted_names,
            )
            if any(
                item.type == "call" and _call_function_name(item, function.source) in {"realpath", "resolve"}
                for item in _walk(right)
            ):
                canonical_names.add(name)
                if not untrusted:
                    trusted_canonical_names.add(name)
                else:
                    trusted_canonical_names.discard(name)
            else:
                canonical_names.discard(name)
                trusted_canonical_names.discard(name)
            if untrusted:
                untrusted_names.add(name)
            else:
                untrusted_names.discard(name)
    sink_is_canonical = bool(sink_names.intersection(canonical_names)) or any(
        item.type == "call" and _call_function_name(item, function.source) == "resolve"
        for item in _walk(sink_path)
    )
    if not sink_is_canonical:
        return False
    # ``Path.relative_to`` raises ValueError when the resolved candidate is
    # outside the trusted root. A preceding unconditional call therefore
    # prevents the sink from executing for escaping paths, even when the
    # returned relative path is discarded. Keep the proof tied to the exact
    # canonical sink value and invalidate it after any later reassignment.
    for candidate in _walk_scope(function.node.child_by_field_name("body")):
        if (
            candidate.type != "call"
            or candidate.start_byte >= sink.start_byte
            or _call_function_name(candidate, function.source).rsplit(".", 1)[-1] != "relative_to"
            or not _python_node_is_unconditional(function, candidate)
        ):
            continue
        call_function = candidate.child_by_field_name("function")
        receiver = call_function.child_by_field_name("object") if call_function is not None else None
        arguments, _keywords = _call_arguments(candidate, function.source)
        if (
            receiver is None or len(arguments) != 1
            or not _contains_identifier(receiver, function.source, sink_names)
            or not _contains_identifier(receiver, function.source, canonical_names)
        ):
            continue
        root = arguments[0]
        root_is_untrusted = _is_request_source(root, function.source) or _contains_identifier(
            root, function.source, untrusted_names,
        )
        root_is_canonical = (
            root.type == "call" and _call_function_name(root, function.source) == "resolve"
        ) or any(
            item.type == "identifier" and _text(function.source, item) in trusted_canonical_names
            for item in _walk(root)
        )
        if root_is_untrusted or not root_is_canonical:
            continue
        overwritten = False
        for assignment in writes:
            if not candidate.end_byte < assignment.start_byte < sink.start_byte:
                continue
            left = assignment.child_by_field_name("left")
            if left is None:
                continue
            overwritten_names = {
                _text(function.source, item) for item in _walk(left)
                if item.type == "identifier"
            }
            if overwritten_names.intersection(sink_names):
                overwritten = True
                break
        if not overwritten:
            return True
    for ancestor in _walk_scope(function.node.child_by_field_name("body")):
        if ancestor.type != "if_statement":
            continue
        condition = ancestor.child_by_field_name("condition")
        body = ancestor.child_by_field_name("consequence")
        if condition is None or body is None or not (body.start_byte <= sink.start_byte < body.end_byte):
            continue
        # A containment comparison nested under ``not``, ``or`` or another
        # expression does not prove that the protected branch is contained.
        # Until the condition is evaluated path-sensitively, accept only a
        # direct guard whose truth means the candidate is under its root.
        if condition.type not in {"comparison_operator", "call"}:
            continue
        for candidate in _walk(condition):
            if candidate.type == "call":
                function_node = candidate.child_by_field_name("function")
                name = _text(function.source, function_node).rsplit(".", 1)[-1]
                if is_path_containment_guard("python", name) and name == "is_relative_to":
                    receiver = function_node.child_by_field_name("object") if function_node is not None else None
                    call_args = _call_arguments(candidate, function.source)[0]
                    canonical_receiver = bool(sink_names.intersection(canonical_names))
                    root_is_untrusted = any(
                        _contains_identifier(arg, function.source, untrusted_names)
                        or _is_request_source(arg, function.source)
                        for arg in call_args
                    )
                    canonical_root = any(
                        item.type == "identifier" and _text(function.source, item) in trusted_canonical_names
                        for arg in call_args for item in _walk(arg)
                    )
                    if (
                        receiver is not None
                        and not root_is_untrusted
                        and _contains_identifier(receiver, function.source, sink_names)
                        and (
                            sum(1 for item in _walk(condition) if item.type == "call" and _call_function_name(item, function.source) == "resolve") >= 2
                            or (canonical_receiver and canonical_root)
                        )
                    ):
                        return True
            if candidate.type == "comparison_operator":
                operands = [item for item in candidate.named_children if item.type != "operator"]
                if len(operands) != 2:
                    continue
                operator = function.source[operands[0].end_byte:operands[1].start_byte].decode("utf-8", errors="replace").strip()
                if operator not in {"==", "is"}:
                    continue
                for checked, root in (operands, operands[::-1]):
                    if checked.type != "call":
                        continue
                    if _call_function_name(checked, function.source) != "commonpath":
                        continue
                    if (
                        _contains_identifier(root, function.source, untrusted_names)
                        or _is_request_source(root, function.source)
                    ):
                        continue
                    root_is_canonical = (
                        root.type == "call" and _call_function_name(root, function.source) == "realpath"
                    ) or (root.type == "identifier" and _text(function.source, root) in trusted_canonical_names)
                    if not root_is_canonical:
                        continue
                    direct_realpaths = sum(
                        1 for item in _walk(checked)
                        if item.type == "call" and _call_function_name(item, function.source) == "realpath"
                    )
                    canonical_input = canonical_names.intersection(sink_names)
                    checked_input_is_canonical = any(
                        _contains_identifier(checked, function.source, {name}) for name in canonical_input
                    )
                    if direct_realpaths < 2 and not checked_input_is_canonical:
                        continue
                    if _contains_identifier(checked, function.source, sink_names):
                        return True
    if sink_names.intersection(canonical_names):
        for statement in _walk_scope(function.node.child_by_field_name("body")):
            if statement.type != "try_statement" or not statement.named_children:
                continue
            protected_body = statement.named_children[0]
            if sink.start_byte < statement.end_byte:
                continue
            has_relative_to_check = False
            for candidate in _walk(protected_body):
                if candidate.type != "call" or candidate.end_byte > sink.start_byte:
                    continue
                if _call_function_name(candidate, function.source).rsplit(".", 1)[-1] != "relative_to":
                    continue
                function_node = candidate.child_by_field_name("function")
                receiver = function_node.child_by_field_name("object") if function_node is not None else None
                arguments, _keywords = _call_arguments(candidate, function.source)
                if (
                    receiver is None
                    or not arguments
                    or not _contains_identifier(receiver, function.source, sink_names)
                    or not _contains_identifier(receiver, function.source, canonical_names)
                ):
                    continue
                root = arguments[0]
                root_is_untrusted = (
                    _contains_identifier(root, function.source, untrusted_names)
                    or _is_request_source(root, function.source)
                )
                root_is_canonical = (
                    any(
                        item.type == "identifier"
                        and _text(function.source, item) in trusted_canonical_names
                        for item in _walk(root)
                    )
                    or any(
                        item.type == "call" and _call_function_name(item, function.source) == "resolve"
                        for item in _walk(root)
                    )
                )
                if not root_is_untrusted and root_is_canonical:
                    has_relative_to_check = True
                    break
            if not has_relative_to_check:
                continue
            for clause in statement.named_children[1:]:
                if clause.type != "except_clause":
                    continue
                clause_header = function.source[clause.start_byte:clause.end_byte].decode("utf-8", errors="replace").split(":", 1)[0]
                if not re.search(r"\bValueError\b", clause_header):
                    continue
                handler_body = next((child for child in clause.named_children if child.type == "block"), None)
                if handler_body is not None and any(
                    child.type in {"return_statement", "raise_statement"}
                    for child in handler_body.named_children
                ):
                    return True
    return False


def _shell_escaped(node: Node, source: bytes, tainted: set[str]) -> bool:
    """Return true when every propagated tainted identifier is inside shlex.quote."""
    tainted_nodes = [current for current in _walk(node)
                     if current.type == "identifier" and _text(source, current) in tainted]
    if not tainted_nodes:
        return False
    for current in tainted_nodes:
        parent = current.parent
        escaped = False
        while parent is not None and parent != node.parent:
            if parent.type == "call":
                function = parent.child_by_field_name("function")
                if function is not None and _text(source, function).casefold() == "shlex.quote":
                    escaped = True
                    break
            if parent == node:
                break
            parent = parent.parent
        if not escaped:
            return False
    return True


def _call_arguments(node: Node, source: bytes) -> tuple[list[Node], dict[str, Node]]:
    arguments = node.child_by_field_name("arguments")
    positional: list[Node] = []
    keywords: dict[str, Node] = {}
    if arguments is None:
        return positional, keywords
    for argument in arguments.named_children:
        if argument.type == "keyword_argument":
            name = argument.child_by_field_name("name")
            value = argument.child_by_field_name("value")
            if name is not None and value is not None:
                keywords[_text(source, name)] = value
        else:
            positional.append(argument)
    return positional, keywords


def _python_header_log_sanitized(node: Node, source: bytes) -> bool:
    """Prove a complete chained replace removes both CR and LF from one value."""
    controls: set[str] = set()
    current = node
    while current.type == "call":
        function = current.child_by_field_name("function")
        if function is None or function.type != "attribute":
            return False
        method = function.child_by_field_name("attribute")
        receiver = function.child_by_field_name("object")
        if method is None or receiver is None or _text(source, method).casefold() != "replace":
            return False
        if not is_header_log_sanitizer("python", "replace"):
            return False
        positional, _keywords = _call_arguments(current, source)
        if len(positional) != 2 or any(argument.type != "string" for argument in positional):
            return False
        try:
            control = python_ast.literal_eval(_text(source, positional[0]))
            replacement = python_ast.literal_eval(_text(source, positional[1]))
        except (RecursionError, SyntaxError, ValueError):
            return False
        if control not in {"\\r", "\\n", "\r", "\n"} or not isinstance(replacement, str):
            return False
        if "\\r" in replacement or "\\n" in replacement or "\r" in replacement or "\n" in replacement:
            return False
        controls.add(control)
        current = receiver
    return controls in ({"\\r", "\\n"}, {"\r", "\n"})


def _python_header_log_sink(function: _Function, call: Node, tainted: set[str]) -> str | None:
    qualified = _text(function.source, call.child_by_field_name("function")).casefold()
    method = qualified.rsplit(".", 1)[-1]
    receiver = qualified.rsplit(".", 1)[0] if "." in qualified else ""
    positional, keywords = _call_arguments(call, function.source)
    if method in _LOG_METHODS and re.search(r"(?:^|\.)(?:log|logger|logging)$", receiver):
        values = positional[1:] if method == "log" else positional
        if keywords.get("msg") is not None:
            values = [*values, keywords["msg"]]
        return "log" if any(
            not _python_header_log_sanitized(value, function.source)
            and (_is_request_source(value, function.source) or _contains_identifier(value, function.source, tainted))
            for value in values
        ) else None

    is_header_collection = bool(re.search(r"(?:^|\.)headers$", receiver))
    is_response_header_method = method in {"set_header", "add_header"} and bool(
        re.search(r"(?:^|\.)(?:response|resp|headers)$", receiver)
    )
    if not (is_header_collection and method in {"add", "set", "append"}) and not is_response_header_method:
        return None
    value = keywords.get("value") or keywords.get("header")
    if value is None and positional:
        value = positional[-1]
    if value is None:
        return None
    return "header" if (
        not _python_header_log_sanitized(value, function.source)
        and (_is_request_source(value, function.source) or _contains_identifier(value, function.source, tainted))
    ) else None


def _python_header_assignment_sink(function: _Function, assignment: Node, tainted: set[str]) -> bool:
    target = assignment.child_by_field_name("left")
    value = assignment.child_by_field_name("right")
    if target is None or value is None:
        return False
    target_text = re.sub(r"\s+", "", _text(function.source, target)).casefold()
    header_target = bool(re.fullmatch(r"(?:response|resp)\.headers\[[^\]]+\]", target_text))
    response_mapping_target = bool(re.fullmatch(r"(?:response|resp)\[[^\]]+\]", target_text))
    if not (header_target or response_mapping_target):
        return False
    return (
        not _python_header_log_sanitized(value, function.source)
        and (_is_request_source(value, function.source) or _contains_identifier(value, function.source, tainted))
    )


_PYTHON_ORIGIN_SOURCE = re.compile(
        r"\b(?:request|req)\s*(?:\.\s*headers\s*(?:\.\s*get\s*\(\s*['\"]origin['\"]\s*\)|\[\s*['\"]origin['\"]\s*\])|"
        r"\.\s*META\s*\.\s*get\s*\(\s*['\"]HTTP_ORIGIN['\"]\s*\))",
        re.IGNORECASE,
)


def _python_is_origin_source(node: Node, source: bytes) -> bool:
    return bool(_PYTHON_ORIGIN_SOURCE.search(_text(source, node)))


def _python_origin_names_at(
    function: _Function,
    seeds: set[str],
    before_byte: int | None,
    fx=None,
) -> set[str]:
    """Resolve request-Origin aliases and graph-transferred values up to a sink."""
    names = set(seeds)
    conditional_nodes = {
        "if_statement", "elif_clause", "else_clause", "for_statement", "while_statement",
        "try_statement", "except_clause", "finally_clause", "with_statement", "match_statement",
        "case_clause",
    }
    for item in function.assignments:
        if before_byte is not None and item.start_byte >= before_byte:
            break
        left, right = item.child_by_field_name("left"), item.child_by_field_name("right")
        if left is None or right is None or left.type != "identifier":
            continue
        target = _text(function.source, left)
        parent = item.parent
        conditional = False
        while parent is not None and parent != function.node:
            if parent.type in conditional_nodes:
                conditional = True
                break
            parent = parent.parent
        flows = _python_is_origin_source(right, function.source) or (
            fx.flows(right, names) if fx is not None else _contains_identifier_base(right, function.source, names)
        )
        if flows or conditional and target in names:
            names.add(target)
        else:
            names.discard(target)
    return names


def _python_cors_reflection_sink(function: _Function, assignment: Node, origin_names: set[str], origin_fx=None) -> bool:
    """Match request Origin reflection, including simple local aliases, with credentials."""
    target = assignment.child_by_field_name("left")
    value = assignment.child_by_field_name("right")
    if target is None or value is None:
        return False
    target_text = re.sub(r"\s+", "", _text(function.source, target))
    match = re.fullmatch(
        r"(?P<receiver>(?:response|resp)(?:\.headers)?)\[(?P<quote>['\"])(?P<header>[^'\"]+)(?P=quote)\]",
        target_text,
        re.IGNORECASE,
    )
    if match is None or match.group("header").casefold() != "access-control-allow-origin":
        return False
    local_origin_names = _python_origin_names_at(function, origin_names, assignment.start_byte)
    if not _python_is_origin_source(value, function.source) and not _contains_identifier_base(
        value, function.source, local_origin_names,
    ) and not (origin_fx is not None and origin_fx.flows(value, origin_names)):
        return False
    receiver = match.group("receiver").casefold()
    for other in function.assignments:
        if other == assignment:
            continue
        other_target = other.child_by_field_name("left")
        other_value = other.child_by_field_name("right")
        if other_target is None or other_value is None:
            continue
        other_text = re.sub(r"\s+", "", _text(function.source, other_target))
        other_match = re.fullmatch(
            r"(?P<receiver>(?:response|resp)(?:\.headers)?)\[(?P<quote>['\"])(?P<header>[^'\"]+)(?P=quote)\]",
            other_text,
            re.IGNORECASE,
        )
        if (
            other_match is None
            or other_match.group("receiver").casefold() != receiver
            or other_match.group("header").casefold() != "access-control-allow-credentials"
        ):
            continue
        try:
            credential_value = python_ast.literal_eval(_text(function.source, other_value))
        except (RecursionError, SyntaxError, ValueError):
            continue
        if credential_value is True or isinstance(credential_value, str) and credential_value.casefold() == "true":
            return True
    return False


def _html_sink(function: _Function, call: Node, tainted: set[str]) -> bool:
    qualified = _text(function.source, call.child_by_field_name("function"))
    name = qualified.rsplit(".", 1)[-1]
    if name == "mark_safe" and qualified not in {"mark_safe", "django.utils.safestring.mark_safe"}:
        return False
    if name == "Markup" and qualified not in {"Markup", "markupsafe.Markup"}:
        return False
    if name not in {"mark_safe", "Markup"}:
        return False
    positional, keywords = _call_arguments(call, function.source)
    value = positional[0] if positional else keywords.get("s")
    return value is not None and not _is_html_sanitized(value, function.source) and (
        _is_request_source(value, function.source) or _contains_identifier(value, function.source, tainted)
    )


def _edge_call(function: _Function, edge: CallEdge) -> Node | None:
    possible = []
    for call in _call_nodes(function):
        callee = _call_function_name(call, function.source)
        function_node = call.child_by_field_name("function")
        if call.start_point[0] + 1 != edge.line and (function_node is None or function_node.start_point[0] + 1 != edge.line):
            continue
        if callee != edge.callee.rsplit(".", 1)[-1]:
            continue
        if edge.col and function_node is not None:
            columns = {function_node.start_point[1]}
            attribute = function_node.child_by_field_name("attribute") or function_node.child_by_field_name("property")
            if attribute is not None:  # an edge on `obj.method(...)` points at the method name
                columns.add(attribute.start_point[1])
            if edge.col not in columns:
                continue
        possible.append(call)
    return possible[0] if len(possible) == 1 else None


def _route_functions(
    functions: dict[tuple[str, str], list[_Function]], endpoints: list[dict]
) -> list[_Function]:
    routes_by_file = _route_endpoint_index(endpoints)
    functions_by_file_and_name: dict[tuple[str, str], list[_Function]] = {}
    functions_by_terminal: dict[str, list[_Function]] = {}
    for (file_path, name), values in functions.items():
        terminal = re.split(r"[.#:\\\\]", name)[-1]
        functions_by_file_and_name.setdefault((file_path, terminal), []).extend(values)
        functions_by_terminal.setdefault(terminal, []).extend(values)
    roots: list[_Function] = []
    for routes in routes_by_file.values():
        for endpoint in routes:
            path, handler = endpoint["file"], endpoint["handler"]
            qualified_handler = endpoint.get("qualified_handler")
            if isinstance(qualified_handler, str) and qualified_handler:
                matches = [
                    function
                    for (file_path, qualified_name), values in functions.items()
                    if file_path == path
                    and (qualified_name == qualified_handler or qualified_name.endswith("." + qualified_handler))
                    for function in values
                ]
                if len(matches) == 1:
                    roots.append(matches[0])
                elif not matches and endpoint.get("framework") in {"fiber", "echo", "chi", "httprouter", "gin"}:
                    # Go routers commonly register controller methods from
                    # another file. Resolve only a unique terminal name;
                    # ambiguous references stay unresolved.
                    terminal = re.split(r"[.#:\\\\]", qualified_handler)[-1]
                    cross_file_matches = functions_by_terminal.get(terminal, [])
                    if len(cross_file_matches) == 1:
                        roots.append(cross_file_matches[0])
                continue
            terminal = re.split(r"[.#:\\\\]", handler)[-1]
            matches = functions_by_file_and_name.get((path, terminal), [])
            if len(matches) == 1:
                roots.append(matches[0])
            elif not matches and "." in handler and endpoint.get("framework") in {"fiber", "echo", "chi", "httprouter", "gin"}:
                cross_file_matches = functions_by_terminal.get(terminal, [])
                if len(cross_file_matches) == 1:
                    roots.append(cross_file_matches[0])
    return roots


def _route_endpoint_index(endpoints: list[dict]) -> dict[str, list[dict]]:
    """Group route evidence once so repeated per-handler lookups stay linear."""
    routes_by_file: dict[str, list[dict]] = {}
    for endpoint in endpoints:
        if isinstance(endpoint, dict) and isinstance(endpoint.get("file"), str) and isinstance(endpoint.get("handler"), str):
            routes_by_file.setdefault(endpoint["file"], []).append(endpoint)
    return routes_by_file


def _endpoint_matches_function(endpoint: dict, function: _Function) -> bool:
    """Match route evidence to a handler without merging same-named methods."""
    handler = endpoint.get("handler")
    if not isinstance(handler, str):
        return False
    qualified_handler = endpoint.get("qualified_handler")
    if isinstance(qualified_handler, str) and qualified_handler:
        return function.name == qualified_handler or function.name.endswith("." + qualified_handler)
    return re.split(r"[.#:\\\\]", handler)[-1] == re.split(r"[.#:\\\\]", function.name)[-1]


def _route_parameter_names(function: _Function, endpoints: list[dict] | dict[str, list[dict]]) -> set[str]:
    """Return handler arguments named by matched route-template parameters."""
    names: set[str] = set()
    route_entries = endpoints.get(function.path, []) if isinstance(endpoints, dict) else endpoints
    for endpoint in route_entries:
        if not isinstance(endpoint, dict) or endpoint.get("file") != function.path:
            continue
        route = endpoint.get("path")
        if not isinstance(route, str) or not _endpoint_matches_function(endpoint, function):
            continue
        route_names = {next(group for group in match.groups() if group) for match in _ROUTE_PARAMETER.finditer(route)}
        names.update(route_names.intersection(function.parameters))
        # Django and some adapters expose matched path values in kwargs.
        if route_names and any(parameter in {"kwargs", "path_params", "pathParameters"} for parameter in function.parameters):
            names.update({parameter for parameter in function.parameters if parameter in {"kwargs", "path_params", "pathParameters"}})
    return names


def _framework_parameter_sources(function: _Function, endpoints: list[dict] | dict[str, list[dict]]) -> tuple[set[str], list[int]]:
    """Find handler parameters explicitly modeled as request input by a framework."""
    parameters = function.node.child_by_field_name("parameters")
    if parameters is None:
        return set(), []
    names = set(function.parameters)
    sources: set[str] = set()
    lines: list[int] = []
    route_entries = endpoints.get(function.path, []) if isinstance(endpoints, dict) else endpoints
    for endpoint in route_entries:
        if not isinstance(endpoint, dict) or endpoint.get("file") != function.path:
            continue
        framework = endpoint.get("framework")
        if not isinstance(framework, str) or not _endpoint_matches_function(endpoint, function):
            continue
        for parameter in parameters.named_children:
            parameter_name = next(
                (_text(function.source, item) for item in _walk(parameter)
                 if item.type == "identifier" and _text(function.source, item) in names),
                None,
            )
            parameter_text = _text(function.source, parameter)
            if parameter_name and (
                request_source_text("python", parameter_text, framework)
                or is_framework_handler_parameter_source("python", parameter_text, framework)
            ):
                sources.add(parameter_name)
                lines.append(parameter.start_point[0] + 1)
    return sources, lines


def _sql_sink(function: _Function, call: Node, tainted: set[str]) -> bool:
    if _call_function_name(call, function.source).casefold() not in _SQL_SINKS:
        return False
    positional, _keywords = _call_arguments(call, function.source)
    if not positional:
        return False
    query = positional[0]
    if _is_sanitized(query, function.source):
        return False
    if not (_is_request_source(query, function.source) or _contains_identifier(query, function.source, tainted)):
        return False
    if any(
        node.type in {"string", "concatenated_string", "string_content"}
        and _SQL_LITERAL.search(_text(function.source, node))
        for node in _walk(query)
    ):
        return True
    for node in function.assignments:
        if node.start_byte >= call.start_byte:
            continue
        left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
        if left is None or right is None or left.type != "identifier" or _text(function.source, left) not in tainted:
            continue
        if any(
            child.type in {"string", "concatenated_string", "string_content"}
            and _SQL_LITERAL.search(_text(function.source, child))
            for child in _walk(right)
        ):
            return True
    return False


def _xpath_sink(function: _Function, call: Node, tainted: set[str]) -> bool:
    """Detect request-tainted expression text passed to common lxml XPath APIs."""
    function_node = call.child_by_field_name("function")
    qualified = _text(function.source, function_node).casefold()
    name = qualified.rsplit(".", 1)[-1]
    if name != "xpath" or "." not in qualified:
        return False
    positional, keywords = _call_arguments(call, function.source)
    expression = positional[0] if positional else keywords.get("_path") or keywords.get("path")
    if expression is None or _is_sanitized(expression, function.source):
        return False
    return _is_request_source(expression, function.source) or _contains_identifier(expression, function.source, tainted)


def _xxe_sink(function: _Function, call: Node, tainted: set[str]) -> bool:
    """Detect tainted XML passed to an lxml parser explicitly enabling entities or DTDs."""
    qualified = _text(function.source, call.child_by_field_name("function"))
    if qualified.rsplit(".", 1)[-1].casefold() not in {"fromstring", "fromstringlist", "xml"}:
        return False
    source_text = function.source.decode("utf-8", errors="replace")
    if "lxml" not in source_text:
        return False
    positional, keywords = _call_arguments(call, function.source)
    xml_input = positional[0] if positional else keywords.get("text")
    if xml_input is None or not (
        _is_request_source(xml_input, function.source)
        or _contains_identifier(xml_input, function.source, tainted)
    ):
        return False
    parser = keywords.get("parser") or (positional[1] if len(positional) > 1 else None)
    if parser is None:
        return False

    def entity_enabled(node) -> bool:
        text = _text(function.source, node)
        return any(
            re.search(rf"\b{option}\s*=\s*True\b", text)
            and not re.search(rf"\b{option}\s*=\s*False\b", text)
            for option in ("resolve_entities", "load_dtd")
        )

    if parser.type == "call" and entity_enabled(parser):
        return True
    if parser.type != "identifier":
        return False
    parser_name = _text(function.source, parser)
    enabled = False
    for assignment in sorted(function.assignments, key=lambda item: item.start_byte):
        if assignment.start_byte >= call.start_byte:
            break
        left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        if left is None or right is None or left.type != "identifier" or _text(function.source, left) != parser_name:
            continue
        function_node = right.child_by_field_name("function") if right.type == "call" else None
        if function_node is None or _text(function.source, function_node).rsplit(".", 1)[-1].casefold() != "xmlparser":
            enabled = False
        else:
            enabled = entity_enabled(right)
    return enabled


def _redos_pattern_text(function: _Function, pattern: Node, before_byte: int) -> str | None:
    if pattern.type == "string":
        try:
            value = python_ast.literal_eval(_text(function.source, pattern))
        except (RecursionError, SyntaxError, ValueError):
            return None
        return value if isinstance(value, str) else None
    if pattern.type != "identifier":
        return None
    name = _text(function.source, pattern)
    compiled: str | None = None
    for assignment in sorted(function.assignments, key=lambda item: item.start_byte):
        if assignment.start_byte >= before_byte:
            break
        left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        if left is None or right is None or left.type != "identifier" or _text(function.source, left) != name:
            continue
        compiled = None
        if right.type != "call":
            continue
        function_node = right.child_by_field_name("function")
        if function_node is None or _text(function.source, function_node).casefold().rsplit(".", 1)[-1] != "compile":
            continue
        receiver = function_node.child_by_field_name("object")
        if receiver is None or _text(function.source, receiver).casefold() not in {"re", "regex"}:
            continue
        positional, _keywords = _call_arguments(right, function.source)
        if positional:
            compiled = _redos_pattern_text(function, positional[0], right.start_byte)
    return compiled


def _redos_has_unbounded_quantifier(pattern: str) -> bool:
    escaped = False
    in_class = False
    index = 0
    while index < len(pattern):
        character = pattern[index]
        if escaped:
            escaped = False
            index += 1
            continue
        if character == "\\":
            escaped = True
        elif character == "[":
            in_class = True
        elif character == "]":
            in_class = False
        elif not in_class and character in "+*":
            return True
        elif not in_class and character == "{":
            closing = pattern.find("}", index + 1)
            if closing != -1 and re.fullmatch(r"\d+,", pattern[index + 1:closing]):
                return True
        index += 1
    return False


def _redos_group_is_unbounded(pattern: str) -> bool:
    suffix = pattern.lstrip()
    if suffix.startswith(("+", "*")):
        return True
    if not suffix.startswith("{"):
        return False
    closing = suffix.find("}")
    return closing != -1 and bool(re.fullmatch(r"\{\d+,\}", suffix[:closing + 1]))


def _redos_pattern_is_dangerous(pattern: str) -> bool:
    pairs: list[tuple[int, int]] = []
    stack: list[int] = []
    escaped = False
    in_class = False
    for index, character in enumerate(pattern):
        if escaped:
            escaped = False
            continue
        if character == "\\":
            escaped = True
            continue
        if character == "[":
            in_class = True
        elif character == "]":
            in_class = False
        elif not in_class and character == "(":
            stack.append(index)
        elif not in_class and character == ")" and stack:
            pairs.append((stack.pop(), index))
    for start, end in pairs:
        suffix = pattern[end + 1:].lstrip()
        if not _redos_group_is_unbounded(suffix):
            continue
        inner = pattern[start + 1:end]
        if _redos_has_unbounded_quantifier(inner):
            return True
        alternatives: list[str] = []
        alternative_start = 0
        depth = 0
        escaped = False
        in_class = False
        for index, character in enumerate(inner):
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == "[":
                in_class = True
            elif character == "]":
                in_class = False
            elif character == "(":
                depth += 1
            elif character == ")":
                depth = max(0, depth - 1)
            elif character == "|" and depth == 0 and not in_class:
                alternatives.append(inner[alternative_start:index])
                alternative_start = index + 1
        if alternatives:
            alternatives.append(inner[alternative_start:])
            if any(
                left and right and (left.startswith(right) or right.startswith(left))
                for index, left in enumerate(alternatives)
                for right in alternatives[index + 1:]
            ):
                return True
    return False


def _redos_sink(function: _Function, call: Node, tainted: set[str]) -> bool:
    """Detect request input tested against a constant nested-quantifier regex."""
    function_node = call.child_by_field_name("function")
    if function_node is None:
        return False
    qualified = _text(function.source, function_node).casefold()
    method = qualified.rsplit(".", 1)[-1]
    regex_methods = {"search", "match", "fullmatch", "findall", "finditer", "split", "sub", "subn"}
    if method not in regex_methods:
        return False
    positional, keywords = _call_arguments(call, function.source)
    if qualified.rsplit(".", 1)[0] in {"re", "regex"}:
        if len(positional) < 2:
            return False
        pattern, value = positional[0], positional[1]
    else:
        receiver = function_node.child_by_field_name("object") if function_node.type == "attribute" else None
        if receiver is None or receiver.type != "identifier" or not positional:
            return False
        value = positional[0]
        pattern = receiver
    if not (_is_request_source(value, function.source) or _contains_identifier(value, function.source, tainted)):
        return False
    timeout = keywords.get("timeout")
    regex_module = qualified.rsplit(".", 1)[0] == "regex"
    if not regex_module and pattern.type == "identifier":
        pattern_name = _text(function.source, pattern)
        for assignment in sorted(function.assignments, key=lambda item: item.start_byte):
            if assignment.start_byte >= call.start_byte:
                break
            left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
            if left is None or right is None or left.type != "identifier" or _text(function.source, left) != pattern_name:
                continue
            if right.type != "call":
                regex_module = False
                continue
            compile_function = right.child_by_field_name("function")
            receiver = compile_function.child_by_field_name("object") if compile_function is not None else None
            regex_module = (
                compile_function is not None
                and _text(function.source, compile_function).casefold().rsplit(".", 1)[-1] == "compile"
                and receiver is not None
                and _text(function.source, receiver).casefold() == "regex"
            )
    if regex_module and timeout is not None:
        try:
            timeout_value = python_ast.literal_eval(_text(function.source, timeout))
        except (RecursionError, SyntaxError, ValueError):
            timeout_value = None
        if isinstance(timeout_value, (int, float)) and not isinstance(timeout_value, bool) and 0 < timeout_value <= 1:
            return False
    pattern_text = _redos_pattern_text(function, pattern, call.start_byte)
    return pattern_text is not None and _redos_pattern_is_dangerous(pattern_text)


def _redirect_sink(function: _Function, call: Node, tainted: set[str]) -> bool:
    """Detect request-tainted destinations passed to common Python redirect APIs."""
    qualified = _text(function.source, call.child_by_field_name("function")).casefold()
    name = qualified.rsplit(".", 1)[-1]
    if name not in {"redirect", "httpresponseredirect", "redirectresponse"}:
        return False
    positional, keywords = _call_arguments(call, function.source)
    destination = positional[0] if positional else (
        keywords.get("to") or keywords.get("url") or keywords.get("location")
    )
    if destination is None or _is_sanitized(destination, function.source):
        return False
    return _is_request_source(destination, function.source) or _contains_identifier(destination, function.source, tainted)


def _template_sink(function: _Function, call: Node, tainted: set[str]) -> bool:
    """Detect request-derived text used as template source, not template context."""
    qualified = _text(function.source, call.child_by_field_name("function")).casefold()
    if qualified.rsplit(".", 1)[-1] not in {"template", "from_string", "render_template_string"}:
        return False
    positional, keywords = _call_arguments(call, function.source)
    template = positional[0] if positional else keywords.get("source")
    return template is not None and (
        _is_request_source(template, function.source)
        or _contains_identifier(template, function.source, tainted)
    )


def _ldap_tainted_names_at(function: _Function, seeds: set[str], before_byte: int, fx=None) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left = assignment.child_by_field_name("left")
        right = assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        if right.type == "call" and is_ldap_filter_sanitizer(
            "python", _text(function.source, right.child_by_field_name("function")),
        ):
            names.discard(name)
        elif fx_flows(fx, right, function.source, names, _is_request_source, _contains_identifier):
            names.add(name)
        else:
            names.discard(name)
    return names


def _ldap_sink(function: _Function, call: Node, tainted: set[str]) -> bool:
    qualified = _text(function.source, call.child_by_field_name("function")).casefold()
    if qualified.rsplit(".", 1)[-1] not in {"search", "search_s"}:
        return False
    positional, keywords = _call_arguments(call, function.source)
    filter_expression = positional[2] if len(positional) >= 3 else (
        keywords.get("filterstr") or keywords.get("search_filter")
    )
    if filter_expression is None:
        return False
    if filter_expression.type == "call" and is_ldap_filter_sanitizer(
        "python", _text(function.source, filter_expression.child_by_field_name("function")),
    ):
        return False
    return _is_request_source(filter_expression, function.source) or _contains_identifier(
        filter_expression, function.source, tainted,
    )


def _structured_source(node: Node, source: bytes) -> bool:
    return is_structured_json_source("python", _text(source, node))


def _structured_json_names_at(function: _Function, seeds: set[str], before_byte: int, fx=None) -> set[str]:
    names = set(seeds)
    for assignment in fx_steps(function, fx):
        if assignment.start_byte >= before_byte:
            break
        if fx_event(assignment, names, fx):
            continue
        left = assignment.child_by_field_name("left")
        right = assignment.child_by_field_name("right")
        name = _taint_binding_name(left, function.source) if left is not None else None
        if name is None or right is None:
            continue
        name = _text(function.source, left)
        if fx_flows(fx, right, function.source, names, _structured_source, _contains_identifier):
            names.add(name)
        else:
            names.discard(name)
    return names


def _nosql_sink(function: _Function, call: Node, structured_names: set[str]) -> bool:
    if _call_function_name(call, function.source).casefold() not in {
        "find", "find_one", "update_one", "update_many", "replace_one", "delete_one", "delete_many", "aggregate",
    }:
        return False
    positional, keywords = _call_arguments(call, function.source)
    query = positional[0] if positional else keywords.get("filter") or keywords.get("query") or keywords.get("pipeline")
    if query is None:
        return False
    return is_structured_json_source("python", _text(function.source, query)) or _contains_identifier(
        query, function.source, structured_names,
    )


# -- return-value and alias flow adapter ---------------------------------------

_PY_MUTATORS = frozenset({
    "append", "extend", "add", "update", "insert", "setdefault", "appendleft", "extendleft",
    "write", "writelines", "push", "put",
})
_PY_PATH_TEXT = re.compile(r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*$")


def _py_path(node: Node, source: bytes) -> str | None:
    if node.type not in {"identifier", "attribute"}:
        return None
    text = re.sub(r"\s+", "", _text(source, node))
    return text if _PY_PATH_TEXT.match(text) else None


def _py_base(node: Node, source: bytes) -> str | None:
    current: Node | None = node
    while current is not None:
        if current.type == "identifier":
            return _text(source, current)
        if current.type == "attribute":
            current = current.child_by_field_name("object")
        elif current.type == "subscript":
            current = current.child_by_field_name("value")
        elif current.type in {"call", "parenthesized_expression", "await"}:
            inner = current.child_by_field_name("function") if current.type == "call" else (
                current.named_children[0] if current.named_children else None
            )
            current = inner
        else:
            return None
    return None


def _py_call_parts(call: Node, source: bytes) -> tuple[str, Node | None]:
    function = call.child_by_field_name("function")
    if function is None:
        return "", None
    if function.type == "attribute":
        return _text(source, function.child_by_field_name("attribute")), function.child_by_field_name("object")
    return _text(source, function), None


def _py_return_expressions(function: _Function) -> list[Node] | None:
    body = function.node.child_by_field_name("body")
    if body is None:
        return None
    expressions: list[Node] = []
    for node in _walk_scope(body):
        if node.type == "return_statement" and node.named_children:
            expressions.append(node.named_children[0])
        elif node.type == "yield" and node.named_children:
            expressions.append(node.named_children[-1])
    return expressions


def _py_target_names(node: Node, source: bytes) -> list[tuple[str, bool]]:
    """Alias targets in a store: (name, exact-path store)."""
    if node.type == "identifier":
        return [(_text(source, node), False)]
    if node.type == "attribute":
        path = _py_path(node, source)
        if path is not None:
            return [(path, True)]
        base = _py_base(node, source)
        return [(base, False)] if base else []
    if node.type == "subscript":
        base = _py_base(node, source)
        return [(base, False)] if base else []
    if node.type in {"pattern_list", "tuple_pattern", "list_pattern", "tuple", "list", "list_splat_pattern", "parenthesized_expression", "expression_list", "list_splat"}:
        found: list[tuple[str, bool]] = []
        for child in node.named_children:
            found.extend((name, False) for name, _ in _py_target_names(child, source))
        return found
    return []


def _py_bindings(function: _Function) -> list[Binding]:
    body = function.node.child_by_field_name("body")
    if body is None:
        return []
    source = function.source
    found: list[Binding] = []
    for node in _walk_scope(body):
        kind = node.type
        if kind in {"assignment", "augmented_assignment"}:
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            if left is None or right is None or (kind == "assignment" and left.type == "identifier"):
                continue
            targets = _py_target_names(left, source)
            if targets:
                found.append(Binding(
                    node.start_byte, tuple(name for name, _ in targets), (right,),
                    strong=kind == "assignment" and all(strong for _, strong in targets),
                ))
        elif kind in {"for_statement", "for_in_clause"}:
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            if left is not None and right is not None:
                targets = _py_target_names(left, source)
                if targets:
                    found.append(Binding(node.start_byte, tuple(name for name, _ in targets), (right,)))
        elif kind == "named_expression":
            name, value = node.child_by_field_name("name"), node.child_by_field_name("value")
            if name is not None and value is not None:
                found.append(Binding(node.start_byte, (_text(source, name),), (value,)))
        elif kind == "as_pattern":
            children = node.named_children
            alias = node.child_by_field_name("alias") or (children[-1] if len(children) > 1 else None)
            if alias is not None and children:
                targets = _py_target_names(alias.named_children[0] if alias.type == "as_pattern_target" and alias.named_children else alias, source)
                if targets:
                    found.append(Binding(node.start_byte, tuple(name for name, _ in targets), (children[0],)))
    return found


def _py_receiver_parameters(function: _Function) -> frozenset[str]:
    first = function.parameters[0] if function.parameters else ""
    return frozenset({first}) if first in {"self", "cls"} else frozenset()


def _py_constructor_target(call: Node, function, by_key):
    name, _receiver = _py_call_parts(call, function.source)
    if not name or not name[:1].isupper():
        return None
    matches = _constructors_by_class(by_key).get(name, ())
    return matches[0] if len(matches) == 1 else None


_constructor_index: tuple[dict | None, int, dict] = (None, 0, {})


def _constructors_by_class(by_key: dict) -> dict:
    """`__init__` definitions by class name, built once per index: searching the whole index per call is quadratic."""
    global _constructor_index
    held, size, index = _constructor_index
    if held is by_key and size == len(by_key):
        return index
    index = {}
    for (_path, key), item in by_key.items():
        parts = key.rsplit(".", 2)[-2:]
        if len(parts) == 2 and parts[1] == "__init__":
            index.setdefault(parts[0], []).append(item)
    _constructor_index = (by_key, len(by_key), index)
    return index


def _py_constructed_variable(call: Node, source: bytes):
    parent = call.parent
    if parent is not None and parent.type == "assignment" and parent.child_by_field_name("right") == call:
        left = parent.child_by_field_name("left")
        return _py_path(left, source) if left is not None else None
    return None


_PYTHON_ADAPTER = LanguageAdapter(
    language="python",
    walk_scope=_walk_scope,
    return_expressions=_py_return_expressions,
    arguments=lambda call, source: _call_arguments(call, source),
    edge_call=lambda function, edge: _edge_call(function, edge),
    bindings=_py_bindings,
    call_parts=_py_call_parts,
    path_types=frozenset({"attribute"}),
    identifier_types=frozenset({"identifier"}),
    mutators=_PY_MUTATORS,
    state_pattern=re.compile(r"\b(?:self|cls)\b"),
    this_names=frozenset({"self", "cls"}),
    receiver_parameters=_py_receiver_parameters,
    state_reads=True,
    constructor_target=_py_constructor_target,
    constructed_variable=_py_constructed_variable,
    path_of=_py_path,
    base_of=_py_base,
    plain_targets=lambda function: frozenset(
        _text(function.source, left)
        for assignment in function.assignments
        if (left := assignment.child_by_field_name("left")) is not None and left.type == "identifier"
    ),
)


def _py_structured_source(node: Node, source: bytes) -> bool:
    return is_structured_json_source("python", _text(source, node))


def _py_call_is(check):
    def clean(node: Node, source: bytes) -> bool:
        return node.type == "call" and check(node, source)
    return clean


def _python_models() -> dict[str, ClassModel]:
    return {
        "general": ClassModel(
            "general", _tainted_names_at, _is_request_source, _contains_identifier_base,
            _py_call_is(lambda node, source: _is_sanitized(node, source)),
        ),
        "html": ClassModel(
            "html", _html_tainted_names_at, _is_request_source, _contains_identifier_base,
            _py_call_is(lambda node, source: _is_html_sanitized(node, source)),
        ),
        "path": ClassModel(
            "path", _path_tainted_names_at, _is_request_source, _contains_identifier_base,
            _py_call_is(lambda node, source: _path_is_contained(node, source)),
        ),
        "ldap": ClassModel(
            "ldap", _ldap_tainted_names_at, _is_request_source, _contains_identifier_base,
            _py_call_is(lambda node, source: is_ldap_filter_sanitizer(
                "python", _text(source, node.child_by_field_name("function")),
            )),
        ),
        "structured": ClassModel(
            "structured", _structured_json_names_at, _py_structured_source, _contains_identifier_base,
            lambda node, source: False,
        ),
        "sensitive": ClassModel(
            "sensitive", _python_sensitive_names_at, _python_sensitive_request_source,
            _contains_identifier_base, lambda _node, _source: False,
        ),
    }



def find_python_graph_sql_candidates(
    repo_path: Path,
    call_graph: CallGraph | None,
    endpoints: list[dict],
) -> tuple[list[dict], list[dict]]:
    """Find direct request-to-dynamic-SQL flows crossing resolved Python calls."""
    if call_graph is None:
        return [], [{"reason": "Aletheore call graph is unavailable for Python graph-taint analysis"}]
    if "python" in set(getattr(call_graph, "failed_languages", ())):
        return [], [{"reason": "Aletheore Python call-graph extraction failed"}]
    edges = trusted_call_edges(call_graph)
    if len(edges) > _MAX_CALL_EDGES:
        return [], [{"reason": f"Python graph-taint pass exceeded its {_MAX_CALL_EDGES}-edge limit"}]
    functions, skips = _functions(repo_path)
    if not functions:
        return [], skips
    by_key = {key: values[0] for key, values in functions.items() if len(values) == 1}
    outgoing: dict[tuple[str, str], list[CallEdge]] = {}
    for edge in edges:
        outgoing.setdefault((edge.caller_file, edge.caller), []).append(edge)
    models = _python_models()
    origin_model = ClassModel(
        "request_origin", _python_origin_names_at, _python_is_origin_source,
        _contains_identifier_base, lambda _node, _source: False,
    )
    models[origin_model.name] = origin_model
    flow = Flow(_PYTHON_ADAPTER, by_key, outgoing, models)
    attach_inferred(flow, call_graph)

    findings: list[dict] = []
    seen: set[tuple[str, int, str, int, str]] = set()
    states_seen: set[tuple[tuple[str, str], frozenset[str], frozenset[str], frozenset[str], frozenset[str], str, int]] = set()
    route_endpoints = _route_endpoint_index(endpoints)
    for root in _route_functions(functions, endpoints):
        root_body = root.node.child_by_field_name("body")
        route_parameters = _route_parameter_names(root, route_endpoints)
        framework_parameters, parameter_source_lines = _framework_parameter_sources(root, route_endpoints)
        route_parameters.update(framework_parameters)
        root_sources = [
            node for node in _walk_scope(root_body)
            if node.type in {"call", "attribute", "subscript"} and _is_request_source(node, root.source)
        ] if root_body is not None else []
        sensitive_sources = [
            node for node in _walk_scope(root_body)
            if node.type in {"call", "attribute", "subscript"}
            and _python_sensitive_request_source(node, root.source)
        ] if root_body is not None else []
        returned_sources = flow.returned_sources(root)
        if not root_sources and not route_parameters and not returned_sources:
            continue
        source_line = min(
            [node.start_point[0] + 1 for node in root_sources] + parameter_source_lines,
            default=root.line,
        )
        flow_source_file = root.path
        if not root_sources and not parameter_source_lines and returned_sources:
            first = returned_sources[0]
            flow_source_file, source_line = first.source_file or root.path, first.source_line or root.line
        root_origin_names = _python_origin_names_at(
            root, set(), None, flow.effects(root, origin_model),
        )
        sensitive_parameters = {
            name for name in route_parameters if is_sensitive_value_text(name)
        }
        sensitive_source_line = min(
            [node.start_point[0] + 1 for node in sensitive_sources], default=root.line,
        )
        pending: list[tuple[_Function, frozenset[str], frozenset[str], frozenset[str], frozenset[str], frozenset[str], frozenset[str], tuple[dict, ...]]] = [
            (root, frozenset(route_parameters), frozenset(route_parameters), frozenset(), frozenset(route_parameters), frozenset(root_origin_names), frozenset(sensitive_parameters), flow.returned_source_hops(root, flow_source_file))
        ]
        while pending and len(states_seen) < _MAX_FLOW_STATES:
            current, current_names_frozen, html_names_frozen, structured_names_frozen, path_names_frozen, origin_names_frozen, sensitive_names_frozen, path = pending.pop()
            state = (current.key, current_names_frozen, html_names_frozen, structured_names_frozen, path_names_frozen, origin_names_frozen, sensitive_names_frozen, root.path, source_line)
            if state in states_seen:
                continue
            states_seen.add(state)
            cross_file = flow_source_file != root.path or any(item["file"] != root.path for item in path) or current.path != root.path
            fx = {name: flow.effects(current, model) for name, model in models.items()}
            if cross_file or current.key == root.key or bool(path):
                for sink in [*_call_nodes(current), *(item for item in current.assignments if item.type == "assignment")]:
                    sink_names = _tainted_names_at(current, set(current_names_frozen), sink.start_byte, fx["general"])
                    sensitive_log_flow = False
                    if sink.type == "assignment":
                        html_names = set()
                        sql_flow = ssrf_flow = command_flow = xpath_flow = False
                        redos_flow = False
                        redirect_flow = template_flow = path_flow = xss_flow = False
                        ldap_flow = nosql_flow = False
                        xxe_flow = False
                        header_log_flow = "header" if cross_file and _python_header_assignment_sink(current, sink, sink_names) else None
                        cors_flow = _python_cors_reflection_sink(
                            current, sink, set(origin_names_frozen), flow.effects(current, origin_model),
                        )
                        ldap_names = structured_names = path_names = set()
                    else:
                        html_names = _html_tainted_names_at(current, set(html_names_frozen), sink.start_byte, fx["html"])
                        with use_fx(fx["general"]):
                            sql_flow = _sql_sink(current, sink, sink_names)
                            ssrf_flow = _ssrf_sink(current, sink, sink_names)
                            command_flow = _command_injection_sink(current, sink, sink_names)
                            xpath_flow = _xpath_sink(current, sink, sink_names)
                            redirect_flow = (cross_file or current.key == root.key or bool(path)) and _redirect_sink(
                                current, sink, sink_names,
                            )
                            template_flow = _template_sink(current, sink, sink_names)
                            xxe_flow = _xxe_sink(current, sink, sink_names)
                            redos_flow = _redos_sink(current, sink, sink_names)
                        sensitive_names = _python_sensitive_names_at(
                            current, set(sensitive_names_frozen), sink.start_byte, fx["sensitive"],
                        )
                        sensitive_log_flow = _python_sensitive_log_sink(current, sink, sensitive_names)
                        path_names = _path_tainted_names_at(current, set(path_names_frozen), sink.start_byte, fx["path"])
                        with use_fx(fx["path"]):
                            path_flow = _path_traversal_sink(current, sink, path_names) and not _python_path_is_guarded(
                                current, sink, path_names,
                            )
                        with use_fx(fx["html"]):
                            xss_flow = _html_sink(current, sink, html_names)
                        header_log_flow = _python_header_log_sink(current, sink, sink_names)
                        ldap_names = _ldap_tainted_names_at(current, set(current_names_frozen), sink.start_byte, fx["ldap"])
                        with use_fx(fx["ldap"]):
                            ldap_flow = _ldap_sink(current, sink, ldap_names)
                        structured_names = _structured_json_names_at(
                            current, set(structured_names_frozen), sink.start_byte, fx["structured"],
                        )
                        with use_fx(fx["structured"]):
                            nosql_flow = _nosql_sink(current, sink, structured_names)
                        cors_flow = False
                    if not cross_file and not cors_flow:
                        sql_flow = ssrf_flow = xss_flow = xpath_flow = False
                        template_flow = xxe_flow = redos_flow = ldap_flow = nosql_flow = False
                        header_log_flow = None
                    if not sql_flow and not ssrf_flow and not command_flow and not path_flow and not xss_flow and not xpath_flow and not redirect_flow and not template_flow and not xxe_flow and not redos_flow and not ldap_flow and not nosql_flow and not header_log_flow and not cors_flow and not sensitive_log_flow:
                        continue
                    sink_line = sink.start_point[0] + 1
                    cors_value = sink.child_by_field_name("right") if cors_flow else None
                    candidate_source_file = current.path if cors_flow else flow_source_file
                    candidate_source_line = cors_value.start_point[0] + 1 if cors_value is not None else source_line
                    rule_id = (
                        "python-graph-sensitive-data-in-logs"
                        if sensitive_log_flow else "python-graph-cors-origin-reflection"
                        if cors_flow else "python-graph-cross-file-ssrf"
                        if ssrf_flow else ("python-graph-cross-file-command-injection" if cross_file else "python-graph-route-command-injection")
                        if command_flow else ("python-graph-cross-file-path-traversal" if cross_file else "python-graph-route-path-traversal")
                        if path_flow else "python-graph-cross-file-reflected-xss"
                        if xss_flow else "python-graph-cross-file-xpath-injection"
                        if xpath_flow else ("python-graph-cross-file-open-redirect" if cross_file else "python-graph-route-open-redirect")
                        if redirect_flow else "python-graph-cross-file-template-injection"
                        if template_flow else "python-graph-cross-file-ldap-injection"
                        if ldap_flow else "python-graph-cross-file-nosql-injection"
                        if nosql_flow else "python-graph-cross-file-xxe"
                        if xxe_flow else "python-graph-cross-file-redos"
                        if redos_flow else "python-graph-cross-file-header-log-injection"
                        if header_log_flow else "python-graph-cross-file-sql-injection"
                    )
                    identity = (current.path, sink_line, candidate_source_file, candidate_source_line, rule_id)
                    if identity in seen:
                        continue
                    seen.add(identity)
                    guard = guard_annotation("python", flow, root, path, current, sink, set(sink_names | html_names | path_names), rule_id)
                    findings.append({
                        "tool": "aletheore_graph",
                        "rule_id": rule_id,
                        "rule_name": (
                            "Request Origin may be reflected into Access-Control-Allow-Origin while credentials are enabled"
                            if cors_flow else
                            "Request input may reach an outbound HTTP URL through a resolved cross-file call path"
                            if ssrf_flow else
                            "Request input may reach shell execution through Aletheore's route-reachable call graph"
                            if command_flow else
                            "Request input may reach a filesystem operation through a resolved cross-file call path"
                            if path_flow else
                            "Request input may reach an unsafe HTML-marking function through a resolved cross-file call path"
                            if xss_flow else
                            "Request input may reach an XPath expression through a resolved cross-file call path"
                            if xpath_flow else
                            "Request input may reach a redirect destination through a resolved cross-file call path"
                            if redirect_flow else
                            "Request input may reach dynamic template source through a resolved cross-file call path"
                            if template_flow else
                            "Request input may reach an lxml parser with entity resolution or DTD loading enabled through a resolved cross-file call path"
                            if xxe_flow else
                            "Request input may reach a regular expression with nested or overlapping quantifiers through a resolved cross-file call path"
                            if redos_flow else
                            "Request input may reach an LDAP search filter through a resolved cross-file call path"
                            if ldap_flow else
                            "Client-controlled JSON structure may reach a document database query through a resolved cross-file call path"
                            if nosql_flow else
                            "Request input may reach a Python response header through a resolved cross-file call path"
                            if header_log_flow == "header" else
                            "Sensitive request data may reach a Python logger through Aletheore's resolved call graph"
                            if sensitive_log_flow else
                            "Request input may reach a Python logger through a resolved cross-file call path"
                            if header_log_flow else
                            "Request input may reach dynamic SQL through a resolved cross-file call path"
                        ),
                        "severity": "info",
                        "type": "vulnerability",
                        "category": "security",
                        "cwe": ["CWE-942" if cors_flow else "CWE-918" if ssrf_flow else "CWE-78" if command_flow else "CWE-22" if path_flow else "CWE-79" if xss_flow else "CWE-643" if xpath_flow else "CWE-601" if redirect_flow else "CWE-1336" if template_flow else "CWE-611" if xxe_flow else "CWE-1333" if redos_flow else "CWE-90" if ldap_flow else "CWE-943" if nosql_flow else "CWE-532" if sensitive_log_flow else "CWE-113" if header_log_flow == "header" else "CWE-117" if header_log_flow else "CWE-89"],
                        "confidence": "LOW",
                        "hint": True,
                        "evidence_type": "internal_graph_taint_candidate",
                        "request_input_flow": True,
                        "path": current.path,
                        "line": sink_line,
                        "column": sink.start_point[1] + 1,
                        "message": (
                            "Request-derived Origin is reflected into Access-Control-Allow-Origin while Access-Control-Allow-Credentials is enabled; validate Origin against an explicit allowlist and return only an approved origin."
                            if cors_flow else
                            "Request-derived Python input reaches an outbound HTTP URL through Aletheore's resolved cross-file call graph; validate the destination against an explicit allowlist."
                            if ssrf_flow else
                            "Request-derived Python input reaches shell execution through Aletheore's route-reachable call graph; pass arguments without a shell or use a strict allowlist."
                            if command_flow else
                            "Request-derived Python input reaches a filesystem operation through Aletheore's resolved cross-file call graph; constrain it to an approved base directory."
                            if path_flow else
                            "Request-derived Python input reaches Markup or mark_safe through Aletheore's resolved cross-file call graph; HTML-escape the value before marking it safe."
                            if xss_flow else
                            "Request-derived Python input reaches an XPath expression through Aletheore's resolved cross-file call graph; keep the expression fixed and bind values through XPath variables."
                            if xpath_flow else
                            "Request-derived Python input reaches a redirect destination through Aletheore's resolved cross-file call graph; accept only local paths or validate the destination against an explicit origin allowlist."
                            if redirect_flow else
                            "Request-derived Python input reaches dynamic template source through Aletheore's resolved cross-file call graph; keep template source static and pass input as escaped context data."
                            if template_flow else
                            "Request-derived XML reaches an lxml parser with entity resolution or DTD loading enabled; disable both options or use a hardened XML parser."
                            if xxe_flow else
                            "Request-derived Python input is tested by a regex with nested or overlapping quantifiers; simplify the pattern or use a linear-time regex engine."
                            if redos_flow else
                            "Request-derived Python input reaches an LDAP search filter through Aletheore's resolved cross-file call graph; escape assertion values and keep filter structure server-controlled."
                            if ldap_flow else
                            "Client-controlled JSON structure reaches a document database query through Aletheore's resolved cross-file call graph; build query operators server-side and validate scalar values."
                            if nosql_flow else
                            "Request-derived Python input reaches a response header through Aletheore's resolved cross-file call graph; remove both CR and LF before writing the header."
                            if header_log_flow == "header" else
                            "Sensitive request data reaches a Python logger through Aletheore's resolved call graph; omit it or redact it before logging."
                            if sensitive_log_flow else
                            "Request-derived Python input reaches a logger through Aletheore's resolved cross-file call graph; remove CR and LF before logging and prefer structured fields."
                            if header_log_flow else
                            "Request-derived Python input reaches dynamic SQL through Aletheore's resolved cross-file call graph; bind values as parameters."
                        ),
                        "flow_source": {
                            "file": root.path if sensitive_log_flow else candidate_source_file,
                            "line": sensitive_source_line if sensitive_log_flow else candidate_source_line,
                        },
                        "flow_hops": [] if cors_flow else list(path),
                    })
                    findings[-1]["guard"] = guard

            for edge in outgoing.get(current.key, ()):
                target_key = (edge.callee_file, edge.callee)
                target = by_key.get(target_key)
                if target is None or target.line != edge.callee_line:
                    continue
                call = _edge_call(current, edge)
                if call is None:
                    continue
                call_names = _tainted_names_at(current, set(current_names_frozen), call.start_byte, fx["general"])
                html_names = _html_tainted_names_at(current, set(html_names_frozen), call.start_byte, fx["html"])
                structured_names = _structured_json_names_at(
                    current, set(structured_names_frozen), call.start_byte, fx["structured"],
                )
                path_names = _path_tainted_names_at(current, set(path_names_frozen), call.start_byte, fx["path"])
                origin_fx = flow.effects(current, origin_model)
                origin_names = _python_origin_names_at(
                    current, set(origin_names_frozen), call.start_byte, origin_fx,
                )
                transferred = flow.transfer(current, call, target, call_names, models["general"])
                html_transferred = flow.transfer(current, call, target, html_names, models["html"])
                structured_transferred = flow.transfer(current, call, target, structured_names, models["structured"])
                path_transferred = flow.transfer(current, call, target, path_names, models["path"])
                origin_transferred = flow.transfer(current, call, target, origin_names, origin_model)
                sensitive_names = _python_sensitive_names_at(
                    current, set(sensitive_names_frozen), call.start_byte, fx["sensitive"],
                )
                sensitive_transferred = flow.transfer(
                    current, call, target, sensitive_names, models["sensitive"],
                )
                if transferred or html_transferred or structured_transferred or path_transferred or origin_transferred or sensitive_transferred:
                    next_path = (*path, {"file": current.path, "line": edge.line, "callee": edge.callee})
                    pending.append((target, frozenset(transferred), frozenset(html_transferred), frozenset(structured_transferred), frozenset(path_transferred), frozenset(origin_transferred), frozenset(sensitive_transferred), next_path))
        if len(states_seen) >= _MAX_FLOW_STATES:
            skips.append({"reason": f"Python graph-taint pass reached its {_MAX_FLOW_STATES}-state limit"})
            break
    return findings, skips

