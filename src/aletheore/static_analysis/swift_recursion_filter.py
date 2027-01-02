"""Use exact Swift call edges to remove recursion candidates that call overloads."""

from __future__ import annotations

from pathlib import Path

import tree_sitter_swift
from tree_sitter import Language, Node, Parser


_RULE_ID = "swift-unbounded-recursion"
def _text(source: bytes, node: Node) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _walk(node: Node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.named_children))


def _function_at(root: Node, line: int) -> Node | None:
    candidates = []
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type == "function_declaration" and node.start_point.row + 1 <= line <= node.end_point.row + 1:
            candidates.append(node)
        stack.extend(reversed(node.named_children))
    return min(candidates, key=lambda node: node.end_byte - node.start_byte) if candidates else None


def _same_name_calls(function: Node, source: bytes, name: str) -> list[tuple[int, int]]:
    """Return (line, zero-based callee column) for directly named same-name calls."""
    body = function.child_by_field_name("body")
    if body is None:
        return []
    calls = []
    stack = [body]
    while stack:
        node = stack.pop()
        if node.type == "function_declaration":
            continue
        if node.type == "call_expression" and node.named_children:
            callee = node.named_children[0]
            identifiers = [item for item in _walk(callee) if item.type in {"simple_identifier", "identifier"}]
            if identifiers and _text(source, identifiers[-1]) == name:
                leaf = identifiers[-1]
                calls.append((leaf.start_point.row + 1, leaf.start_point.column))
        stack.extend(reversed(node.named_children))
    return calls


def filter_proven_swift_overload_recursion(results: list[dict], repo_path: Path) -> list[dict]:
    """Drop only Swift candidates whose same-name calls all resolve elsewhere.

    Missing, inferred, ambiguous, unparsable, or incomplete graph evidence keeps
    the Semgrep candidate. A different exact declaration line proves that a
    same-name call is an overload or another function, not self-recursion.
    """
    if not any(
        isinstance(item, dict)
        and str(item.get("check_id") or "").rsplit(".", 1)[-1] == _RULE_ID
        for item in results
    ):
        return results

    try:
        from aletheore.call_edges import build_call_graph

        graph = build_call_graph(repo_path, ["swift"])
    except Exception:  # noqa: BLE001 - graph precision evidence must fail open
        return results
    if "swift" in graph.failed_languages:
        return results

    edges_by_site: dict[tuple[str, int, int], list] = {}
    for edge in graph.edges:
        if edge.confidence in {"resolved", "exact"}:
            edges_by_site.setdefault((edge.caller_file, edge.line, edge.col), []).append(edge)

    root = repo_path.resolve()
    files: dict[str, tuple[bytes | None, Node | None]] = {}
    parser = Parser(Language(tree_sitter_swift.language()))
    filtered = []
    for item in results:
        if not isinstance(item, dict) or str(item.get("check_id") or "").rsplit(".", 1)[-1] != _RULE_ID:
            filtered.append(item)
            continue
        raw_path = item.get("path")
        start = item.get("start") or {}
        line = start.get("line")
        if not isinstance(raw_path, str) or not isinstance(line, int):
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

        if relative not in files:
            try:
                source = candidate.read_bytes()
                files[relative] = (source, parser.parse(source).root_node)
            except OSError:
                files[relative] = (None, None)
        source, syntax = files[relative]
        function = _function_at(syntax, line) if syntax is not None else None
        name_node = function.child_by_field_name("name") if function is not None else None
        if source is None or function is None or name_node is None or syntax is None or syntax.has_error:
            filtered.append(item)
            continue
        name = _text(source, name_node)
        calls = _same_name_calls(function, source, name)
        if not calls:
            filtered.append(item)
            continue
        declaration_line = name_node.start_point.row + 1
        proven_overload = True
        for call_line, call_column in calls:
            edges = edges_by_site.get((relative, call_line, call_column), [])
            if len(edges) != 1:
                proven_overload = False
                break
            edge = edges[0]
            if not isinstance(edge.callee_line, int) or edge.callee_line <= 0:
                proven_overload = False
                break
            if edge.callee_file == relative and edge.callee_line == declaration_line:
                proven_overload = False
                break
        if not proven_overload:
            filtered.append(item)
    return filtered
