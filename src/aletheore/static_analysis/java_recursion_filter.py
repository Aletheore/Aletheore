"""Use exact local call edges to remove Java overloads mistaken for recursion."""

from __future__ import annotations

from pathlib import Path

import tree_sitter_java
from tree_sitter import Language, Parser


_RULE_ID = "java-unbounded-recursion"


def _enclosing_method(source: bytes, line: int, column: int) -> tuple[int, str] | None:
    """Return the declaration line and name of the method containing a call."""
    lines = source.splitlines(keepends=True)
    if line < 1 or line > len(lines):
        return None
    offset = sum(len(item) for item in lines[: line - 1]) + max(column - 1, 0)
    tree = Parser(Language(tree_sitter_java.language())).parse(source)
    if tree.root_node.has_error:
        return None
    candidates = []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if node.type == "method_declaration" and node.start_byte <= offset <= node.end_byte:
            candidates.append(node)
        stack.extend(node.named_children)
    if not candidates:
        return None
    method = min(candidates, key=lambda node: node.end_byte - node.start_byte)
    name = method.child_by_field_name("name")
    if name is None:
        return None
    # Call-graph callee_line points at the method identifier, which can be
    # below an annotation such as @Override at the start of this AST node.
    return name.start_point[0] + 1, source[name.start_byte:name.end_byte].decode("utf-8", errors="replace")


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
    sources: dict[str, bytes | None] = {}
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
                sources[relative] = candidate.read_bytes()
            except OSError:
                sources[relative] = None
        source = sources[relative]
        enclosing = _enclosing_method(source, line, column) if source is not None else None
        if enclosing is None:
            filtered.append(item)
            continue
        method_line, method_name = enclosing
        method_edges = [edge for edge in matching if edge.caller.rsplit(".", 1)[-1] == method_name]
        if not method_edges or any(edge.callee_line == method_line for edge in method_edges):
            filtered.append(item)

    return filtered
