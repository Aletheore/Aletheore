"""Find directly evidenced opposite lock acquisition orders across functions.

This deliberately emits review hints: it matches simple lock identifiers and
lexically overlapping critical sections, without claiming alias or path
conditions it cannot prove.
"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

from tree_sitter import Parser

from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION, _iter_source_files

_MAX_FILES = 5_000
_MAX_FILE_BYTES = 2 * 1024 * 1024
_MAX_TOTAL_BYTES = 32 * 1024 * 1024
_MAX_FINDINGS = 200
_FUNCTION_NODES = {
    "function_definition", "function_declaration", "function_item", "method_declaration",
    "method", "arrow_function", "function_expression", "function", "constructor_declaration",
}
_BODY_NODES = {
    "function_body", "block_body", "body_statement", "compound_statement", "statement_block", "block",
}
_LAMBDA_NODES = {"lambda_expression", "lambda_literal", "lambda"}
_CALL_NODES = {
    "call", "call_expression", "method_invocation", "invocation_expression",
    "function_call_expression", "member_call_expression", "scoped_call_expression",
}
_ACQUIRE = {"acquire", "acquirelock", "lock", "lockinterruptibly"}
_RELEASE = {"release", "releaselock", "unlock"}
_IDENTIFIER = re.compile(r"^[\w$]+(?:\s*(?:\.|->|::)\s*[\w$]+)*$", re.UNICODE)


def _text(node, source: bytes) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace").strip()


def _lock_path(value: str) -> str | None:
    value = value.strip().strip("`()[]{}")
    value = value.lstrip("&*").strip()
    if not _IDENTIFIER.fullmatch(value):
        return None
    return re.sub(r"\s+", "", value)


def _body(function):
    body = function.child_by_field_name("body")
    if body is None:
        body = next((child for child in function.named_children if child.type in _BODY_NODES), None)
    return body


def _function_name(function, source: bytes) -> str:
    name = function.child_by_field_name("name")
    if name is not None:
        return _text(name, source)
    declarator = function.child_by_field_name("declarator")
    return _text(declarator, source) if declarator is not None else "<anonymous>"


def _call_lock_event(node, source: bytes) -> tuple[str, bool] | None:
    value = _text(node, source)
    # C and PHP use named lock functions, while most languages use methods.
    named = re.match(r"(?P<callee>pthread_mutex_(?:lock|unlock))\s*\(\s*(?P<lock>[^,\s)]+)", value)
    if named:
        lock = _lock_path(named.group("lock"))
        if lock:
            return lock, named.group("callee").endswith("_lock")
    named = re.match(r"flock\s*\(\s*(?P<lock>[^,\s)]+)\s*,\s*LOCK_(?P<mode>EX|UN)\s*\)", value)
    if named:
        lock = _lock_path(named.group("lock"))
        if lock:
            return lock, named.group("mode") == "EX"

    match = re.match(r"(?P<receiver>[\w$]+(?:\s*(?:\.|->|::)\s*[\w$]+)*)\s*\.\s*(?P<method>\w+)\s*\(", value)
    if not match:
        return None
    method = match.group("method").lower()
    if method not in _ACQUIRE | _RELEASE:
        return None
    receiver = _lock_path(match.group("receiver"))
    if receiver is None:
        return None
    return receiver, method in _ACQUIRE


def _critical_scope(node, source: bytes) -> tuple[str, list[str]] | None:
    """Return lock name and nested body for structured critical sections."""
    if node.type in {"with_statement", "synchronized_statement", "lock_statement"}:
        expression = node.child_by_field_name("condition") or node.child_by_field_name("value")
        body = node.child_by_field_name("body")
        if expression is None:
            # Python's with_clause has no named field on some grammar versions.
            expression = next((
                child for child in node.named_children
                if child.type in {"with_clause", "parenthesized_expression", "identifier", "field_identifier"}
            ), None)
        if body is None:
            body = next((child for child in reversed(node.named_children) if child.type in _BODY_NODES), None)
        if expression is not None and body is not None:
            raw = _text(expression, source)
            if node.type == "with_statement":
                names = [_lock_path(part) for part in re.split(r",\s*", raw.removeprefix("with ").rstrip(":"))]
                names = [name for name in names if name]
                if names:
                    return names[0], names
            name = _lock_path(raw.removeprefix("synchronized").strip())
            if name:
                return name, [name]

    if node.type in _CALL_NODES:
        value = _text(node, source)
        match = re.match(r"(?P<lock>[\w$]+(?:\s*(?:\.|->|::)\s*[\w$]+)*)\s*\.\s*synchronize\s*\{", value)
        if match:
            name = _lock_path(match.group("lock"))
            if name:
                return name, [name]
        # Kotlin's synchronized(lock) { ... } is represented as nested calls.
        if re.match(r"synchronized\s*\(", value):
            match = re.match(r"synchronized\s*\(\s*([^)]*)\s*\)", value)
            name = _lock_path(match.group(1)) if match else None
            if name:
                return name, [name]
    return None


def _body_lock_order(body, source: bytes) -> set[tuple[str, str]]:
    events: list[tuple[int, str, bool]] = []
    scopes: list[tuple[object, str, list[str]]] = []
    stack = [(body, False)]
    while stack:
        node, inside_structured_lock = stack.pop()
        if node is not body and node.type in _FUNCTION_NODES:
            continue
        if node.type in _LAMBDA_NODES and not inside_structured_lock:
            continue
        critical = _critical_scope(node, source)
        if critical:
            name, names = critical
            scopes.append((node, name, names))
        if node.type in _CALL_NODES:
            event = _call_lock_event(node, source)
            if event:
                lock, acquire = event
                events.append((node.start_byte, lock, acquire))
        child_lock_context = inside_structured_lock or bool(critical)
        stack.extend((child, child_lock_context) for child in reversed(node.named_children))

    edges: set[tuple[str, str]] = set()
    # Structured scopes are direct evidence that the outer lock remains held
    # while the nested critical section begins.
    for outer_node, outer, names in scopes:
        for left, right in zip(names, names[1:]):
            if left != right:
                edges.add((left, right))
        outer_body = outer_node.child_by_field_name("body")
        if outer_body is None:
            outer_body = next((child for child in reversed(outer_node.named_children) if child.type in _BODY_NODES or child.type in {"lambda_literal", "annotated_lambda", "do_block"}), None)
        if outer_body is None:
            continue
        descendants = [entry for entry in scopes if entry[0] is not outer_node and outer_body.start_byte <= entry[0].start_byte and entry[0].end_byte <= outer_body.end_byte]
        for inner_node, inner, _inner_names in descendants:
            if outer != inner:
                edges.add((outer, inner))

    # For explicit acquire/release APIs, only retain an edge when source spans
    # prove that one lock is still held at the other's acquisition.
    active: dict[str, list[int]] = defaultdict(list)
    intervals: list[tuple[int, int, str]] = []
    end_byte = body.end_byte
    for position, lock, acquire in sorted(events):
        if acquire:
            active[lock].append(position)
        elif active[lock]:
            intervals.append((active[lock].pop(), position, lock))
    for lock, starts in active.items():
        intervals.extend((start, end_byte, lock) for start in starts)
    for start, end, lock in intervals:
        for position, other, acquire in events:
            if acquire and start < position < end and other != lock:
                edges.add((lock, other))
    return edges


def find_lock_order_inversions(repo_path: Path) -> dict:
    repo = Path(repo_path).resolve()
    parser_by_language: dict[str, Parser] = {}
    functions: dict[tuple[str, str], dict[tuple[str, str, int], tuple[int, str]]] = defaultdict(dict)
    skipped: list[str] = []
    checked_languages: set[str] = set()
    files = total_bytes = 0

    for path in _iter_source_files(repo):
        language_info = LANGUAGE_BY_EXTENSION.get(path.suffix.lower())
        if language_info is None:
            continue
        if files >= _MAX_FILES:
            skipped.append(f"lock-order review reached its {_MAX_FILES}-file cap")
            break
        try:
            size = path.stat().st_size
        except OSError:
            skipped.append(f"{path.relative_to(repo).as_posix()}: could not stat source")
            continue
        if size > _MAX_FILE_BYTES or total_bytes + size > _MAX_TOTAL_BYTES:
            skipped.append(f"{path.relative_to(repo).as_posix()}: lock-order source budget exceeded")
            continue
        source = read_bytes_or_none(path, max_bytes=_MAX_FILE_BYTES)
        if source is None:
            skipped.append(f"{path.relative_to(repo).as_posix()}: source could not be read")
            continue
        files += 1
        total_bytes += size
        language, grammar = language_info
        checked_languages.add(language)
        parser = parser_by_language.setdefault(language, Parser(grammar))
        tree = parser.parse(source)
        if tree.root_node.has_error:
            skipped.append(f"{path.relative_to(repo).as_posix()}: syntax errors prevent lock-order analysis")
            continue
        stack = [tree.root_node]
        while stack:
            node = stack.pop()
            if node.type in _FUNCTION_NODES:
                body = _body(node)
                if body is not None:
                    relative = path.relative_to(repo).as_posix()
                    key = (relative, _function_name(node, source), node.start_point.row + 1)
                    for left, right in _body_lock_order(body, source):
                        functions[(left, right)][key] = (node.start_point.row + 1, language)
            stack.extend(reversed(node.named_children))

    findings: list[dict] = []
    seen: set[tuple[str, str, int, str, str]] = set()
    for (left, right), forward_sites in sorted(functions.items()):
        if left >= right:
            continue  # Emit each unordered lock pair once.
        reverse_sites = functions.get((right, left), {})
        if not reverse_sites:
            continue
        for reverse_site, (line, language) in sorted(reverse_sites.items()):
            forward_site = next((site for site in sorted(forward_sites) if site != reverse_site), None)
            if forward_site is None:
                continue
            identity = (*reverse_site, left, right)
            if identity in seen:
                continue
            seen.add(identity)
            findings.append({
                "tool": "lock_order",
                "rule_id": "opposite-lock-order",
                "severity": "minor",
                "type": "code_smell",
                "path": reverse_site[0],
                "line": line,
                "message": (
                    f"{reverse_site[1]} acquires {right} before {left}, while "
                    f"{forward_site[1]} acquires {left} before {right}; review whether both locks "
                    "can be held concurrently."
                ),
                "hint": True,
            })
            if len(findings) >= _MAX_FINDINGS:
                skipped.append(f"lock-order results capped at {_MAX_FINDINGS} findings")
                break
        if len(findings) >= _MAX_FINDINGS:
            break

    return {
        "checked": True,
        "findings": sorted(findings, key=lambda item: (item["path"], item["line"], item["message"])),
        "files_scanned": files,
        "bytes_scanned": total_bytes,
        "languages_checked": sorted(checked_languages),
        "tools_skipped": skipped[:100],
    }
