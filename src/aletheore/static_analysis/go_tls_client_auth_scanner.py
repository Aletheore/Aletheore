"""Native review hints for Go servers that accept unverified client certificates."""

from __future__ import annotations

import re
from pathlib import Path

import tree_sitter_go
from tree_sitter import Language, Node, Parser

from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import _iter_source_files
from aletheore.static_analysis.native_file_cache import cached_findings

_GO = Language(tree_sitter_go.language())
_FUNCTION_TYPES = {"function_declaration", "method_declaration", "func_literal"}
_UNVERIFIED_CLIENT_MODES = {"RequestClientCert", "RequireAnyClientCert"}


def _text(source: bytes, node: Node | None) -> str:
    return "" if node is None else source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _walk(root: Node):
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.named_children))


def _selector(node: Node | None, source: bytes) -> tuple[str, str] | None:
    if node is None or node.type != "selector_expression":
        return None
    operand = node.child_by_field_name("operand")
    field = node.child_by_field_name("field")
    if operand is None or field is None:
        return None
    return _text(source, operand), _text(source, field)


def _function_ancestor(node: Node) -> Node | None:
    current = node.parent
    while current is not None:
        if current.type in _FUNCTION_TYPES:
            return current
        current = current.parent
    return None


def _imports_crypto_tls(root: Node, source: bytes) -> set[str]:
    aliases: set[str] = set()
    for node in _walk(root):
        if node.type != "import_spec":
            continue
        path = node.child_by_field_name("path")
        if path is None or _text(source, path).strip('"`') != "crypto/tls":
            continue
        alias = node.child_by_field_name("name")
        aliases.add(_text(source, alias) if alias is not None else "tls")
    return aliases


def _assignment_pairs(node: Node) -> list[tuple[Node, Node]]:
    left = node.child_by_field_name("left")
    right = node.child_by_field_name("right")
    if left is None or right is None:
        return []
    left_values = left.named_children if left.type == "expression_list" else [left]
    right_values = right.named_children if right.type == "expression_list" else [right]
    return list(zip(left_values, right_values)) if len(left_values) == len(right_values) else []


def _is_tls_config_literal(node: Node, source: bytes, tls_aliases: set[str]) -> bool:
    expression = _text(source, node)
    return any(re.search(rf"\b{re.escape(alias)}\s*\.\s*Config\s*\{{", expression) for alias in tls_aliases)


def _tls_config_literal_fields(node: Node, source: bytes, tls_aliases: set[str]) -> dict[str, Node]:
    for candidate in _walk(node):
        if candidate.type != "composite_literal":
            continue
        literal_type = candidate.child_by_field_name("type")
        if literal_type is None or not any(
            re.fullmatch(rf"{re.escape(alias)}\s*\.\s*Config", _text(source, literal_type))
            for alias in tls_aliases
        ):
            continue
        body = candidate.child_by_field_name("body")
        fields: dict[str, Node] = {}
        if body is None:
            return fields
        for item in body.named_children:
            if item.type != "keyed_element":
                continue
            key = item.child_by_field_name("key")
            value = item.child_by_field_name("value")
            if key is not None and value is not None:
                while value.type == "literal_element" and len(value.named_children) == 1:
                    value = value.named_children[0]
                fields[_text(source, key).strip('"`')] = value
        return fields
    return {}


def _callback_returns_nil(node: Node, source: bytes) -> bool:
    if node.type in {"parenthesized_expression", "expression_list"} and len(node.named_children) == 1:
        return _callback_returns_nil(node.named_children[0], source)
    if node.type != "func_literal":
        return False
    body = node.child_by_field_name("body")
    statements = [child for child in body.named_children if child.type != "comment"] if body is not None else []
    if len(statements) == 1 and statements[0].type == "statement_list":
        statements = [child for child in statements[0].named_children if child.type != "comment"]
    if len(statements) != 1 or statements[0].type != "return_statement":
        return False
    values = statements[0].named_children
    return len(values) == 1 and _text(source, values[0]).strip() == "nil"


def _analyze(path: Path, relative: str) -> tuple[list[dict], str | None]:
    source = read_bytes_or_none(path)
    if source is None:
        return [], "Go source file could not be read"
    tree = Parser(_GO).parse(source)
    if tree.root_node.has_error:
        return [], "Go source did not parse cleanly"
    tls_aliases = _imports_crypto_tls(tree.root_node, source)
    if not tls_aliases:
        return [], None

    findings: list[dict] = []
    for function in (node for node in _walk(tree.root_node) if node.type in {"function_declaration", "method_declaration"}):
        assignments = sorted(
            (
                node for node in _walk(function)
                if node.type in {"assignment_statement", "short_var_declaration"}
                and _function_ancestor(node) == function
            ),
            key=lambda node: node.start_byte,
        )
        config_receivers: set[str] = set()
        client_modes: dict[str, tuple[bool, int]] = {}
        has_client_ca: set[str] = set()
        nil_verifier: dict[str, bool] = {}
        for assignment in assignments:
            for left, right in _assignment_pairs(assignment):
                if left.type == "identifier":
                    receiver = _text(source, left)
                    is_config = _is_tls_config_literal(right, source, tls_aliases)
                    if assignment.type == "short_var_declaration":
                        if is_config:
                            config_receivers.add(receiver)
                            client_modes.pop(receiver, None)
                            has_client_ca.discard(receiver)
                            nil_verifier.pop(receiver, None)
                            fields = _tls_config_literal_fields(right, source, tls_aliases)
                            if "ClientCAs" in fields and _text(source, fields["ClientCAs"]).strip() != "nil":
                                has_client_ca.add(receiver)
                            if "ClientAuth" in fields:
                                mode = _selector(fields["ClientAuth"], source)
                                if mode is not None and mode[0] in tls_aliases:
                                    client_modes[receiver] = (
                                        mode[1] in _UNVERIFIED_CLIENT_MODES,
                                        fields["ClientAuth"].start_point.row + 1,
                                    )
                            if "VerifyConnection" in fields:
                                nil_verifier[receiver] = _callback_returns_nil(fields["VerifyConnection"], source)
                    elif receiver in config_receivers:
                        client_modes.pop(receiver, None)
                        has_client_ca.discard(receiver)
                        nil_verifier.pop(receiver, None)
                        if is_config:
                            config_receivers.add(receiver)
                            fields = _tls_config_literal_fields(right, source, tls_aliases)
                            if "ClientCAs" in fields and _text(source, fields["ClientCAs"]).strip() != "nil":
                                has_client_ca.add(receiver)
                            if "ClientAuth" in fields:
                                mode = _selector(fields["ClientAuth"], source)
                                if mode is not None and mode[0] in tls_aliases:
                                    client_modes[receiver] = (
                                        mode[1] in _UNVERIFIED_CLIENT_MODES,
                                        fields["ClientAuth"].start_point.row + 1,
                                    )
                            if "VerifyConnection" in fields:
                                nil_verifier[receiver] = _callback_returns_nil(fields["VerifyConnection"], source)
                        else:
                            config_receivers.discard(receiver)
                    elif is_config:
                        config_receivers.add(receiver)
                        fields = _tls_config_literal_fields(right, source, tls_aliases)
                        if "ClientCAs" in fields and _text(source, fields["ClientCAs"]).strip() != "nil":
                            has_client_ca.add(receiver)
                        if "ClientAuth" in fields:
                            mode = _selector(fields["ClientAuth"], source)
                            if mode is not None and mode[0] in tls_aliases:
                                client_modes[receiver] = (
                                    mode[1] in _UNVERIFIED_CLIENT_MODES,
                                    fields["ClientAuth"].start_point.row + 1,
                                )
                        if "VerifyConnection" in fields:
                            nil_verifier[receiver] = _callback_returns_nil(fields["VerifyConnection"], source)
                    continue
                target = _selector(left, source)
                value = _selector(right, source)
                if target is None:
                    continue
                receiver, field = target
                if receiver not in config_receivers:
                    continue
                if field == "ClientCAs":
                    if _text(source, right).strip() == "nil":
                        has_client_ca.discard(receiver)
                    else:
                        has_client_ca.add(receiver)
                elif field == "ClientAuth":
                    insecure = value is not None and value[0] in tls_aliases and value[1] in _UNVERIFIED_CLIENT_MODES
                    client_modes[receiver] = (insecure, assignment.start_point.row + 1)
                elif field == "VerifyConnection":
                    nil_verifier[receiver] = _callback_returns_nil(right, source)

        for receiver, (insecure, line) in client_modes.items():
            if not insecure or receiver not in has_client_ca or not nil_verifier.get(receiver, False):
                continue
            findings.append({
                "tool": "aletheore_tls_client_auth",
                "rule_id": "go-tls-client-certificate-not-verified",
                "rule_name": "Go TLS server accepts client certificates without verifying them",
                "severity": "info",
                "type": "security",
                "category": "security",
                "cwe": ["CWE-295"],
                "confidence": "LOW",
                "path": relative,
                "line": line,
                "message": "RequestClientCert and RequireAnyClientCert do not verify the client certificate chain. This config also installs a verifier that returns nil; verify the certificate before using it as an authenticated identity.",
            })
    return findings, None


def check_go_tls_client_auth(repo_path: Path) -> dict:
    """Find Go TLS configs that request client certs but accept them unverified."""
    repo = Path(repo_path).resolve()
    jobs = [
        (path, path.relative_to(repo).as_posix())
        for path in _iter_source_files(repo)
        if path.suffix.lower() == ".go"
    ]
    return cached_findings(
        repo,
        kind="static_go_tls_client_auth",
        module_file=__file__,
        jobs=jobs,
        analyze=_analyze,
        failure_label="Go TLS client-auth",
    )
