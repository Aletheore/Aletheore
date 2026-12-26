"""Conservatively recognize resolved Python paths guarded by root containment."""

from __future__ import annotations

import ast
from pathlib import Path


def _walk(node: ast.AST):
    return ast.walk(node)


def _name(node: ast.AST) -> str | None:
    return node.id if isinstance(node, ast.Name) else None


def _same_expression(left: ast.AST, right: ast.AST) -> bool:
    return ast.dump(left, include_attributes=False) == ast.dump(right, include_attributes=False)


def _unwrap_str(node: ast.AST) -> ast.AST:
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "str"
        and len(node.args) == 1
        and not node.keywords
    ):
        return node.args[0]
    return node


def _is_resolve(node: ast.AST, candidate: str) -> bool:
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
        return False
    if node.func.attr == "resolve":
        return _name(node.func.value) == candidate
    return (
        node.func.attr == "realpath"
        and bool(node.args)
        and _name(node.args[0]) == candidate
        and isinstance(node.func.value, ast.Attribute)
        and node.func.value.attr == "path"
        and isinstance(node.func.value.value, ast.Name)
        and node.func.value.value.id == "os"
    )


def _is_resolved_before(scope: ast.AST, candidate: str, line: int) -> bool:
    latest: tuple[int, ast.AST] | None = None
    conditional_write = False
    control_types = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, getattr(ast, "TryStar", ast.Try), ast.Match, ast.With, ast.AsyncWith)
    stack: list[tuple[ast.AST, bool]] = [(scope, False)]
    while stack:
        node, conditional = stack.pop()
        nested_conditional = conditional or (node is not scope and isinstance(node, control_types))
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
            value = node.value
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if getattr(node, "lineno", line) < line and any(_name(target) == candidate for target in targets):
                if nested_conditional:
                    conditional_write = True
                else:
                    latest = (node.lineno, value)
        stack.extend((child, nested_conditional) for child in ast.iter_child_nodes(node))
    if latest is None or conditional_write or not isinstance(latest[1], ast.Call):
        return False
    value = latest[1]
    return (
        isinstance(value.func, ast.Attribute) and value.func.attr == "resolve"
    ) or (
        isinstance(value.func, ast.Attribute)
        and value.func.attr == "realpath"
        and isinstance(value.func.value, ast.Attribute)
        and value.func.value.attr == "path"
        and isinstance(value.func.value.value, ast.Name)
        and value.func.value.value.id == "os"
    )


def _contains_line(node: ast.AST, line: int) -> bool:
    start = getattr(node, "lineno", None)
    end = getattr(node, "end_lineno", start)
    return isinstance(start, int) and isinstance(end, int) and start <= line <= end


def _call_name(node: ast.AST) -> str | None:
    if not isinstance(node, ast.Call):
        return None
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    if isinstance(node.func, ast.Name):
        return node.func.id
    return None


def _commonpath_pair(test: ast.AST, candidate: str, scope: ast.AST, line: int) -> tuple[ast.AST, ast.AST] | None:
    """Return (root, checked path) for a positive commonpath == root guard."""
    if isinstance(test, ast.BoolOp):
        pairs = [_commonpath_pair(value, candidate, scope, line) for value in test.values]
        if isinstance(test.op, ast.And):
            return next((pair for pair in pairs if pair is not None), None)
        if isinstance(test.op, ast.Or) and pairs and all(pair is not None for pair in pairs):
            return pairs[0]
        return None
    if not isinstance(test, ast.Compare) or len(test.ops) != 1 or not isinstance(test.ops[0], (ast.Eq, ast.Is)):
        return None
    for common, root_expr in ((test.left, test.comparators[0]), (test.comparators[0], test.left)):
        root = _unwrap_str(root_expr)
        if not isinstance(common, ast.Call) or _call_name(common) != "commonpath" or len(common.args) != 1:
            continue
        sequence = common.args[0]
        if not isinstance(sequence, (ast.List, ast.Tuple)) or len(sequence.elts) != 2:
            continue
        first, second = sequence.elts
        if _name(_unwrap_str(first)) == candidate and _same_expression(_unwrap_str(second), root) and _root_is_resolved(root, scope, line):
            return root, first
        if _name(_unwrap_str(second)) == candidate and _same_expression(_unwrap_str(first), root) and _root_is_resolved(root, scope, line):
            return root, second
    return None


def _relative_to_guard(test: ast.AST, candidate: str, scope: ast.AST, line: int) -> bool:
    if isinstance(test, ast.BoolOp):
        proofs = [_relative_to_guard(value, candidate, scope, line) for value in test.values]
        if isinstance(test.op, ast.And):
            return any(proofs)
        return isinstance(test.op, ast.Or) and bool(proofs) and all(proofs)
    if not isinstance(test, ast.Call) or _call_name(test) != "is_relative_to" or len(test.args) != 1:
        return False
    path = test.func.value if isinstance(test.func, ast.Attribute) else None
    if path is None:
        return False
    resolved_candidate = _is_resolve(path, candidate)
    if not resolved_candidate and _name(path) != candidate:
        return False
    root = test.args[0]
    return _root_is_resolved(root, scope, line)


def _is_resolved_root(root: ast.AST) -> bool:
    if isinstance(root, ast.Call) and _call_name(root) == "resolve":
        return True
    return (
        isinstance(root, ast.Call)
        and _call_name(root) == "realpath"
        and isinstance(root.func, ast.Attribute)
        and isinstance(root.func.value, ast.Attribute)
        and root.func.value.attr == "path"
        and isinstance(root.func.value.value, ast.Name)
        and root.func.value.value.id == "os"
    )


def _root_is_resolved(root: ast.AST, scope: ast.AST, line: int) -> bool:
    name = _name(root)
    if _is_resolved_root(root):
        return _trusted_expression(root, scope, line, set())
    return name is not None and _is_resolved_before(scope, name, line) and _trusted_name(scope, name, line, set())


def _scope_parameters(scope: ast.AST) -> set[str]:
    if not isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return set()
    arguments = scope.args
    return {
        argument.arg
        for argument in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
    } | ({arguments.vararg.arg} if arguments.vararg else set()) | ({arguments.kwarg.arg} if arguments.kwarg else set())


def _trusted_name(scope: ast.AST, name: str, line: int, seen: set[str]) -> bool:
    if name in seen or name in _scope_parameters(scope):
        return False
    seen = {*seen, name}
    latest: ast.AST | None = None
    conditional_write = False
    control_types = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, getattr(ast, "TryStar", ast.Try), ast.Match, ast.With, ast.AsyncWith)
    stack: list[tuple[ast.AST, bool]] = [(scope, False)]
    while stack:
        node, conditional = stack.pop()
        nested_conditional = conditional or (node is not scope and isinstance(node, control_types))
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and getattr(node, "lineno", line) < line:
            value = node.value
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(_name(target) == name for target in targets):
                if nested_conditional:
                    conditional_write = True
                else:
                    latest = value
        stack.extend((child, nested_conditional) for child in ast.iter_child_nodes(node))
    return latest is not None and not conditional_write and _trusted_expression(latest, scope, line, seen)


def _trusted_expression(node: ast.AST, scope: ast.AST, line: int, seen: set[str]) -> bool:
    trusted_names = {"Path", "PurePath", "PurePosixPath", "PureWindowsPath", "os", "pathlib", "__file__"}
    external_attributes = {
        "args", "form", "values", "json", "query_params", "path_params", "headers",
        "data", "GET", "POST", "body", "get_json", "getQueryString",
    }
    for child in _walk(node):
        if isinstance(child, ast.Attribute) and child.attr in external_attributes:
            return False
        if isinstance(child, ast.Call) and _call_name(child) in {"input", "get_json", "json", "form", "getQueryString"}:
            return False
        if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load):
            if child.id in trusted_names:
                continue
            if not _trusted_name(scope, child.id, line, seen):
                return False
    return True


def _is_relative_to_validation(node: ast.AST, candidate: str, scope: ast.AST, line: int) -> bool:
    if not isinstance(node, ast.Call) or _call_name(node) != "relative_to" or len(node.args) != 1:
        return False
    path = node.func.value if isinstance(node.func, ast.Attribute) else None
    if path is None or not (_is_resolve(path, candidate) or _name(path) == candidate):
        return False
    return _root_is_resolved(node.args[0], scope, line)


def _reassigned_between(scope: ast.AST, candidate: str, after: int, before: int) -> bool:
    for node in _walk(scope):
        if not (after < getattr(node, "lineno", 0) < before):
            continue
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and node.id == candidate:
            return True
    return False


def _guard_proof(
    scope: ast.AST, candidate: str, sink_line: int, allow_early_exit: bool = False
) -> tuple[int, str] | None:
    """Return the exact guard that proves containment at ``sink_line``.

    Keep proof selection and evidence reporting together so callers cannot
    validate one guard and then accidentally report a different one.
    """
    for node in _walk(scope):
        if isinstance(node, ast.If) and _is_resolved_before(scope, candidate, node.lineno):
            sink_in_body = any(_contains_line(statement, sink_line) for statement in node.body)
            if sink_in_body and (
                _commonpath_pair(node.test, candidate, scope, node.lineno) is not None
                or _relative_to_guard(node.test, candidate, scope, node.lineno)
            ) and not _reassigned_between(scope, candidate, node.lineno, sink_line):
                return node.test.lineno, ast.unparse(node.test)
            rejects_unsafe = _rejects_unsafe_containment(node.test, candidate, scope, node.lineno)
            exits = bool(node.body) and isinstance(node.body[-1], (ast.Return, ast.Raise))
            # Only an unconditional top-level statement can dominate code
            # after it. A check nested under a branch, loop, or inner function
            # leaves a path to the sink that bypasses the validation.
            direct_statement = isinstance(scope, ast.Module) and node in scope.body or (
                isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)) and node in scope.body
            )
            if allow_early_exit and direct_statement and node.end_lineno is not None and node.end_lineno < sink_line and exits and rejects_unsafe \
                    and not _reassigned_between(scope, candidate, node.end_lineno, sink_line):
                return node.test.lineno, ast.unparse(node.test)
        try_nodes = (ast.Try, getattr(ast, "TryStar", ast.Try))
        if isinstance(node, try_nodes) and any(
            _contains_line(statement, sink_line) for statement in node.body
        ):
            if not _is_resolved_before(scope, candidate, node.lineno):
                continue
            validation_before_sink = any(
                _is_relative_to_validation(child, candidate, scope, getattr(child, "lineno", sink_line))
                and getattr(child, "lineno", sink_line) < sink_line
                for statement in node.body
                for child in _walk(statement)
            )
            if validation_before_sink and not _reassigned_between(scope, candidate, node.lineno, sink_line):
                validation = next(
                    child for statement in node.body for child in _walk(statement)
                    if _is_relative_to_validation(child, candidate, scope, getattr(child, "lineno", sink_line))
                    and getattr(child, "lineno", sink_line) < sink_line
                )
                return validation.lineno, ast.unparse(validation)
    return None


def _safe_guard(scope: ast.AST, candidate: str, sink_line: int, allow_early_exit: bool = False) -> bool:
    return _guard_proof(scope, candidate, sink_line, allow_early_exit) is not None


def _rejects_unsafe_containment(test: ast.AST, candidate: str, scope: ast.AST, line: int) -> bool:
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        return _relative_to_guard(test.operand, candidate, scope, line)
    if isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], ast.NotEq):
        equality = ast.Compare(left=test.left, ops=[ast.Eq()], comparators=test.comparators)
        return _commonpath_pair(equality, candidate, scope, line) is not None
    return False


def _sink_candidate(node: ast.Call) -> str | None:
    if node.args:
        return _name(node.args[0])
    if not isinstance(node.func, ast.Attribute) or node.func.attr not in {
        "open", "read_text", "write_text", "read_bytes", "write_bytes"
    }:
        return None
    receiver = node.func.value
    if isinstance(receiver, ast.Call) and _call_name(receiver) == "Path" and receiver.args:
        return _name(receiver.args[0])
    return _name(receiver)


def finding_uses_proven_python_path_containment(path: Path, line: int) -> bool:
    """True only for a sink guarded by resolved commonpath/relative_to proof."""
    try:
        tree = ast.parse(Path(path).read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError, ValueError):
        return False

    scopes = [
        node
        for node in _walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and _contains_line(node, line)
    ]
    scope: ast.AST = min(scopes, key=lambda node: getattr(node, "end_lineno", line) - node.lineno) if scopes else tree
    for node in _walk(scope):
        if not isinstance(node, ast.Call) or getattr(node, "lineno", 0) != line:
            continue
        if _call_name(node) not in {"open", "Path", "read_text", "write_text", "read_bytes", "write_bytes"}:
            continue
        candidate = _sink_candidate(node)
        if candidate and _safe_guard(scope, candidate, line):
            return True
    return False


def source_path_containment_check(source: bytes | str, line: int, candidate: str) -> tuple[int, str] | None:
    """Return the exact resolved containment check protecting ``candidate`` at a sink line.

    This shared entry point lets graph guard facts reuse the path traversal
    scanner's proof requirements without relying on call spelling alone.
    """
    text = source.decode("utf-8", errors="replace") if isinstance(source, bytes) else source
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    scopes = [
        node for node in _walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and _contains_line(node, line)
    ]
    scope: ast.AST = min(scopes, key=lambda node: getattr(node, "end_lineno", line) - node.lineno) if scopes else tree
    return _guard_proof(scope, candidate, line, allow_early_exit=True)
