"""Use exact local call edges to remove Java overloads mistaken for recursion."""

from __future__ import annotations

import re
from pathlib import Path

import tree_sitter_java
from tree_sitter import Language, Parser


_RULE_ID = "java-unbounded-recursion"


def _java_methods(source: bytes):
    """Parse Java method declarations once; parse errors fail open."""
    tree = Parser(Language(tree_sitter_java.language())).parse(source)
    if tree.root_node.has_error:
        return None
    methods = []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if node.type == "method_declaration":
            methods.append(node)
        stack.extend(node.named_children)
    return methods


def _method_at(source: bytes, methods, line: int, column: int):
    """Return the smallest Java method declaration containing a call site."""
    lines = source.splitlines(keepends=True)
    if line < 1 or line > len(lines):
        return None
    offset = sum(len(item) for item in lines[: line - 1]) + max(column - 1, 0)
    candidates = [node for node in methods if node.start_byte <= offset <= node.end_byte]
    if not candidates:
        return None
    return min(candidates, key=lambda node: node.end_byte - node.start_byte)


def _method_name(source: bytes, method) -> tuple[int, str] | None:
    name = method.child_by_field_name("name")
    if name is None:
        return None
    # Call-graph callee_line points at the method identifier, which can be
    # below an annotation such as @Override at the start of this AST node.
    return name.start_point[0] + 1, source[name.start_byte:name.end_byte].decode("utf-8", errors="replace")


_SET_OF_CLASS = re.compile(r"(?:^|[.<,])\w*Set<(?:java\.lang\.)?Class(?:<|>)")
_CLASS_TYPE = re.compile(r"(?:^|\.)Class(?:<|$)")


def _text(source: bytes, node) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _unwrap(node):
    while node is not None and node.type == "parenthesized_expression" and node.named_child_count == 1:
        node = node.named_children[0]
    return node


def _set_add_receiver(source: bytes, node, set_names: set[str]) -> str | None:
    """Return the visited-set name when ``node`` is exactly ``visited.add(...)``."""
    node = _unwrap(node)
    if node is None or node.type != "method_invocation":
        return None
    receiver = node.child_by_field_name("object")
    name = node.child_by_field_name("name")
    if receiver is None or name is None or receiver.type != "identifier" or _text(source, name) != "add":
        return None
    receiver_name = _text(source, receiver)
    return receiver_name if receiver_name in set_names else None


def _operands(source: bytes, node, operator: str) -> list:
    """Flatten a chain of one boolean operator, such as ``a && (b && c)``."""
    node = _unwrap(node)
    if node is not None and node.type == "binary_expression":
        op = node.child_by_field_name("operator")
        if op is not None and _text(source, op) == operator:
            return _operands(source, node.child_by_field_name("left"), operator) + _operands(
                source, node.child_by_field_name("right"), operator
            )
    return [node]


def _condition_requires_new_entry(source: bytes, condition, set_names: set[str]) -> bool:
    """True when the branch runs only after ``visited.add(...)`` returned true."""
    return any(_set_add_receiver(source, part, set_names) for part in _operands(source, condition, "&&"))


def _condition_holds_for_seen_entry(source: bytes, condition, set_names: set[str]) -> bool:
    """True when the branch runs whenever ``visited.add(...)`` returned false."""
    for part in _operands(source, condition, "||"):
        part = _unwrap(part)
        if part is None or part.type != "unary_expression":
            continue
        op = part.child_by_field_name("operator")
        if op is not None and _text(source, op) == "!" and _set_add_receiver(
            source, part.child_by_field_name("operand"), set_names
        ):
            return True
    return False


def _always_returns(node) -> bool:
    """True for ``return ...;`` or a block holding one as a direct statement."""
    if node is None:
        return False
    if node.type == "return_statement":
        return True
    return node.type == "block" and any(child.type == "return_statement" for child in node.named_children)


def _has_set_cycle_guard(source: bytes, method, call_offset: int) -> bool:
    """Recognize cycle guards only for finite Java class-metadata traversal."""
    parameters = method.child_by_field_name("parameters")
    if parameters is None:
        return False
    set_names = set()
    class_names = set()
    for parameter in parameters.named_children:
        if parameter.type not in {"formal_parameter", "spread_parameter"}:
            continue
        type_node = parameter.child_by_field_name("type")
        name_node = parameter.child_by_field_name("name")
        if type_node is None or name_node is None:
            continue
        normalized_type = re.sub(r"\s+", "", _text(source, type_node))
        if _SET_OF_CLASS.search(normalized_type):
            set_names.add(_text(source, name_node))
        elif _CLASS_TYPE.search(normalized_type):
            class_names.add(_text(source, name_node))
    # A visited set alone does not cap a long acyclic input chain. Only
    # suppress the common reflection walkers whose nodes are loaded Java
    # Class objects and whose repeated visits are explicitly blocked.
    if not set_names or not class_names:
        return False

    stack = [method]
    while stack:
        node = stack.pop()
        if node is not method and node.type in {"method_declaration", "lambda_expression"}:
            continue
        if node.type == "if_statement":
            condition = node.child_by_field_name("condition")
            consequence = node.child_by_field_name("consequence")
            if condition is not None and consequence is not None:
                # The recursive call sits in a branch that only runs for a
                # newly added entry, so each Class is walked at most once.
                if consequence.start_byte <= call_offset <= consequence.end_byte and _condition_requires_new_entry(
                    source, condition, set_names
                ):
                    return True
                # A failed add means this object was already visited; an
                # unconditional return protects the fall-through recursive path.
                if (
                    node.end_byte <= call_offset
                    and _always_returns(consequence)
                    and _condition_holds_for_seen_entry(source, condition, set_names)
                ):
                    return True
        stack.extend(reversed(node.named_children))
    return False


def filter_proven_java_overload_recursion(results: list[dict], repo_path: Path) -> list[dict]:
    """Drop only findings whose exact call edge targets a different overload.

    Missing, inferred, ambiguous, or unparsable graph evidence preserves the
    Semgrep result. This filter therefore removes a candidate only when the
    local Java call graph resolves the flagged call to a different declaration
    from the method containing it.
    """
    candidates = [
        item for item in results
        if isinstance(item, dict)
        and str(item.get("check_id") or "").rsplit(".", 1)[-1] == _RULE_ID
    ]
    if not candidates:
        return results

    try:
        from aletheore.call_edges import build_call_graph

        graph = build_call_graph(repo_path, ["java"])
    except Exception:  # noqa: BLE001 - optional precision evidence must fail open
        return results
    if "java" in graph.failed_languages:
        return results

    edges_by_site: dict[tuple[str, int, int], list] = {}
    for edge in graph.edges:
        if edge.confidence not in {"resolved", "exact"}:
            continue
        edges_by_site.setdefault((edge.caller_file, edge.line, edge.col), []).append(edge)

    root = repo_path.resolve()
    sources: dict[str, tuple[bytes | None, list | None]] = {}
    filtered = []
    for item in results:
        if not isinstance(item, dict) or str(item.get("check_id") or "").rsplit(".", 1)[-1] != _RULE_ID:
            filtered.append(item)
            continue
        raw_path = item.get("path")
        start = item.get("start") or {}
        line, column = start.get("line"), start.get("col")
        if not isinstance(raw_path, str) or not isinstance(line, int) or not isinstance(column, int):
            filtered.append(item)
            continue
        candidate = Path(raw_path)
        if not candidate.is_absolute():
            candidate = root / candidate
        try:
            candidate = candidate.resolve()
            relative = candidate.relative_to(root).as_posix()
        except (OSError, ValueError):
            filtered.append(item)
            continue
        matching = edges_by_site.get((relative, line, column - 1), [])
        if not matching:
            filtered.append(item)
            continue
        if relative not in sources:
            try:
                source = candidate.read_bytes()
                sources[relative] = (source, _java_methods(source))
            except OSError:
                sources[relative] = (None, None)
        source, methods = sources[relative]
        method = _method_at(source, methods, line, column) if source is not None and methods is not None else None
        enclosing = _method_name(source, method) if source is not None and method is not None else None
        if enclosing is None or method is None or source is None:
            filtered.append(item)
            continue
        method_line, method_name = enclosing
        method_edges = [edge for edge in matching if edge.caller.rsplit(".", 1)[-1] == method_name]
        offset = sum(len(item) for item in source.splitlines(keepends=True)[: line - 1]) + column - 1
        if not method_edges:
            filtered.append(item)
        elif all(edge.callee_line != method_line for edge in method_edges):
            # A name-resolved edge to a different overload is not recursion.
            continue
        elif _has_set_cycle_guard(source, method, offset):
            continue
        else:
            filtered.append(item)

    return filtered
