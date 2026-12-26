"""Route-scoped hints for non-atomic sensitive state checks and updates."""

from __future__ import annotations

import re
from pathlib import Path

from tree_sitter import Parser

from aletheore.safe_io import read_text_or_none
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION
from aletheore.static_analysis.openapi_contract_scanner import _handler_body
from aletheore.static_analysis.webhook_signature_scanner import _handler_declaration

_MAX_ENDPOINTS = 500
_MAX_FINDINGS = 200
_SENSITIVE = re.compile(
    r"(?:balance|permission|authori[sz]ed|admin|role|quota|credit|stock|inventory|"
    r"available|remaining|owner|tenant|limit|approved)",
    re.IGNORECASE,
)
_SENSITIVE_ACTION = re.compile(
    r"\b(delete|remove|update|modify|transfer|withdraw|debit|credit|grant|revoke|"
    r"approve|save|write|persist|execute|send)\s*\(",
    re.IGNORECASE,
)
_PATH = re.compile(
    r"(?<![\w$])(?:@[A-Za-z_]\w*|\$[A-Za-z_]\w*|[A-Za-z_$][\w$]*)"
    r"(?:\s*(?:\.|->|::)\s*(?:@[A-Za-z_]\w*|\$[A-Za-z_]\w*|[A-Za-z_$][\w$]*))+"
)
_ASSIGNMENTS = {
    "assignment", "assignment_expression", "augmented_assignment", "assignment_statement",
    "update_expression", "augmented_assignment_expression", "compound_assignment_expr",
    "operator_assignment",
}


def _text(source: bytes, node) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _walk(node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.named_children))


def _sensitive_paths(source: bytes, node) -> set[str]:
    text = _text(source, node)
    paths = set()
    for match in _PATH.finditer(text):
        path = re.sub(r"\s+", "", match.group()).casefold()
        if _SENSITIVE.search(path.rsplit(".", 1)[-1]):
            paths.add(path)
    # A checked scalar such as `balance` is useful only when the expression
    # contains no receiver chain. This avoids equating unrelated objects that
    # happen to expose a field with the same name.
    if not paths:
        for token in re.findall(r"(?<![\w$])(?:\$[A-Za-z_]\w*|[A-Za-z_$][\w$]*)(?![\w$])", text):
            if _SENSITIVE.search(token):
                paths.add(token.casefold())
    return paths


def _assignment_target(source: bytes, node) -> str | None:
    left = node.child_by_field_name("left") or node.child_by_field_name("target")
    if left is None and node.type == "update_expression" and node.named_children:
        left = node.named_children[-1]
    if left is None:
        return None
    return re.sub(r"\s+", "", _text(source, left)).casefold()


def _is_guarded(node, function_body, source: bytes) -> bool:
    parent = node.parent
    while parent is not None and parent != function_body:
        if parent.type in {"synchronized_statement", "lock_statement", "critical_section"}:
            return True
        if parent.type == "with_statement":
            clause = next((child for child in parent.named_children if child.type == "with_clause"), None)
            if clause is not None:
                context_names = set()
                for item in clause.named_children:
                    value = item.child_by_field_name("value") or item
                    expression = (
                        value.child_by_field_name("function")
                        if value.type == "call" else value
                    )
                    if expression is not None:
                        context_names.update(
                            _text(source, name).casefold()
                            for name in _walk(expression)
                            if name.type in {"identifier", "attribute", "field_identifier"}
                        )
                if any(
                    name in {"lock", "mutex", "synchronized", "transaction", "atomic", "critical"}
                    or name.endswith(("_lock", "_mutex"))
                    or name.startswith(("lock_", "mutex_"))
                    for name in context_names
                ):
                    return True
        parent = parent.parent
    return False


def _if_parts(node):
    condition = node.child_by_field_name("condition")
    consequence = node.child_by_field_name("consequence") or node.child_by_field_name("body")
    if condition is not None and consequence is not None:
        return condition, consequence
    children = node.named_children
    if len(children) >= 2:
        return children[0], children[1]
    return None


def _ast_handler(language_info, text: str, handler: object) -> tuple[str, str] | None:
    """Find a named function body from the language AST when regex extraction misses it."""
    if not isinstance(handler, str) or not handler:
        return None
    name = re.split(r"[.:#]", handler.strip())[-1]
    if not re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", name):
        return None
    source = text.encode("utf-8")
    try:
        root = Parser(language_info[1]).parse(source).root_node
    except (RecursionError, ValueError, TypeError):
        return None
    for node in _walk(root):
        named = node.child_by_field_name("name")
        body = node.child_by_field_name("body")
        if body is None and node.type == "function_declaration":
            body = next((child for child in node.named_children if child.type == "function_body"), None)
        if named is None or body is None or _text(source, named) != name:
            continue
        if node.type not in {
            "function_declaration", "function_definition", "method_declaration",
            "constructor_declaration", "function_item", "function_definition", "method",
        }:
            continue
        return _text(source, body), _text(source, node)[:body.start_byte - node.start_byte]
    return None


def _race_sites(body, source: bytes) -> list[tuple[int, str]]:
    sites = []
    for node in _walk(body):
        if node.type not in {"if_statement", "if_expression", "if"}:
            continue
        parts = _if_parts(node)
        if parts is None or _is_guarded(node, body, source):
            continue
        condition, consequence = parts
        checked = _sensitive_paths(source, condition)
        if not checked:
            continue
        for candidate in _walk(consequence):
            if candidate.type not in _ASSIGNMENTS:
                continue
            target = _assignment_target(source, candidate)
            if target is None:
                continue
            if any(target == path or target.endswith("." + path) or path.endswith("." + target) for path in checked):
                sites.append((candidate.start_point[0] + 1, target))
        if any(_SENSITIVE.search(path.rsplit(".", 1)[-1]) for path in checked):
            consequence_text = _text(source, consequence)
            for action in _SENSITIVE_ACTION.finditer(consequence_text):
                line = consequence.start_point[0] + 1 + consequence_text[:action.start()].count("\n")
                sites.append((line, f"action:{action.group(1).casefold()}"))
    return sites


def check_security_race_hints(repo_path: Path, endpoints: list[dict]) -> dict:
    """Flag route handlers that check sensitive state then mutate that same state.

    This is deliberately a review hint: it does not prove concurrent execution,
    transaction isolation, cross-process locking, or absence of guards outside
    the handler body.
    """
    root = Path(repo_path).resolve()
    findings: list[dict] = []
    skipped: list[str] = []
    for endpoint in endpoints[:_MAX_ENDPOINTS]:
        if endpoint.get("unresolved"):
            continue
        file_name = endpoint.get("file")
        route = endpoint.get("path")
        if not isinstance(file_name, str) or not isinstance(route, str):
            continue
        candidate = root / file_name
        if candidate.is_symlink():
            skipped.append(f"{file_name}: security-race handler path is a symlink")
            continue
        path = candidate.resolve()
        if not path.is_relative_to(root):
            skipped.append(f"{file_name}: security-race handler path is outside the repository")
            continue
        language_info = LANGUAGE_BY_EXTENSION.get(path.suffix.lower())
        if language_info is None:
            continue
        text = read_text_or_none(path, encoding="utf-8", errors="strict")
        if text is None:
            skipped.append(f"{file_name}: security-race handler source could not be read")
            continue
        extracted = _ast_handler(language_info, text, endpoint.get("handler"))
        if extracted is not None:
            body, declaration = extracted
            declaration = _handler_declaration(
                language_info[0], text, endpoint.get("handler")
            ) or declaration
        else:
            body = _handler_body(language_info[0], text, endpoint.get("handler"))
            declaration = _handler_declaration(language_info[0], text, endpoint.get("handler")) or ""
            if body is None:
                continue
        declaration_guarded = bool(re.search(
            r"(?i)\bsynchronized\b|@(?:org\.springframework\.transaction\.annotation\.)?Transactional\b|"
            r"@transaction\.atomic\b",
            declaration,
        ))
        parse_body = "<?php " + body if language_info[0] == "php" and not body.lstrip().startswith("<?php") else body
        source = parse_body.encode("utf-8")
        try:
            tree = Parser(language_info[1]).parse(source)
        except (RecursionError, ValueError, TypeError):
            skipped.append(f"{file_name}: security-race handler could not be parsed")
            continue
        sites = [] if declaration_guarded else _race_sites(tree.root_node, source)
        if not sites:
            continue
        body_offset = text.find(body)
        body_line = text.count("\n", 0, body_offset) if body_offset >= 0 else 0
        for line, state in sites:
            findings.append({
                "tool": "security_race_hints",
                "rule_id": "route-sensitive-state-check-then-update",
                "severity": "info",
                "type": "security",
                "category": "security",
                "cwe": ["CWE-362"],
                "confidence": "LOW",
                "hint": True,
                "path": file_name,
                "line": body_line + line,
                "message": (
                    f"Mapped route {str(endpoint.get('method') or 'ANY').upper()} {route} checks and then updates "
                    f"sensitive state {state!r}; verify the operation is atomic under concurrent requests."
                ),
                "race_candidate": True,
                "confidence_basis": "same sensitive state appears in a route check and a guarded update; concurrency proof is incomplete",
            })
            if len(findings) >= _MAX_FINDINGS:
                skipped.append(f"security-race hints reached their {_MAX_FINDINGS}-finding cap")
                return {"checked": True, "findings": findings, "tools_skipped": skipped[:100]}
    if len(endpoints) > _MAX_ENDPOINTS:
        skipped.append(f"security-race review was capped at {_MAX_ENDPOINTS} mapped routes")
    return {"checked": True, "findings": findings, "tools_skipped": skipped[:100]}
